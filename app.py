# -*- coding: utf-8 -*-
"""量价看盘 - 本地 Flask 小站：输入股票代码，拉取行情 + 量价分析。"""
import datetime
import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import requests
from flask import Flask, jsonify, render_template, request

# 直连会话：忽略环境代理，腾讯/新浪等国内源一律直连（线程各用各的 session）
_TLS = threading.local()


def _direct_get(url, **kwargs):
    session = getattr(_TLS, "session", None)
    if session is None:
        session = requests.Session()
        session.trust_env = False
        _TLS.session = session
    return session.get(url, **kwargs)

# 可选：本机有可用代理时设置 STOCK_PROXY（如 http://127.0.0.1:7890），
# 东财K线会额外尝试经代理请求（本机线路会拦截该接口）
_STOCK_PROXY = (os.environ.get("STOCK_PROXY") or "").strip() or None

BASE = os.path.dirname(os.path.abspath(__file__))
# 量价分析器已随项目内置，不再依赖 ~/.claude/skills 等本机路径
sys.path.insert(0, os.path.join(BASE, "lib"))

from volume_price_analyzer import analyze  # noqa: E402

app = Flask(__name__)
app.json.ensure_ascii = False

TENCENT_URL = "http://qt.gtimg.cn/q="
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
TENCENT_SUGGEST_URL = "https://smartbox.gtimg.cn/s3/"
SINA_KLINE_URL = ("https://money.finance.sina.com.cn/quotes_service/api/"
                  "json_v2.php/CN_MarketData.getKLineData")
EM_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EM_UT = "fa5fd1943c7b386f172d6893dbfba10b"

SINA_HEADERS = {"User-Agent": "Mozilla/5.0",
                "Referer": "https://finance.sina.com.cn"}
SINA_HY_URL = "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
SINA_CLASS_URL = "https://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class"
SINA_NODE_URL = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
                 "json_v2.php/Market_Center.getHQNodeData")

_board_cache = {}   # kind -> (timestamp, [board])
_stock_cache = {}   # node -> (timestamp, [stock])
_BOARD_LOCK = threading.Lock()


def _unescape_unicode(s):
    return re.sub(r"\\u([0-9a-fA-F]{4})",
                  lambda m: chr(int(m.group(1), 16)), s)


def search_code(keyword):
    """按名称/拼音搜索 A 股，返回 6 位代码；优先名称完全匹配。"""
    resp = _direct_get(
        TENCENT_SUGGEST_URL, params={"q": keyword, "t": "all"},
        timeout=5, headers={"User-Agent": "Mozilla/5.0"},
    )
    resp.raise_for_status()
    m = re.search(r'v_hint="([^"]*)"', resp.text)
    if not m or not m.group(1):
        raise ValueError("没有找到「{}」，试试完整名称或 6 位代码".format(keyword))

    items = []
    for part in m.group(1).split("^"):
        f = part.split("~")
        if len(f) >= 5:
            items.append({"code": f[1], "name": _unescape_unicode(f[2]),
                          "type": f[4]})

    stocks = [x for x in items if x["type"] == "GP-A"]
    if not stocks:
        raise ValueError("没有找到「{}」对应的 A 股".format(keyword))

    exact = [x for x in stocks if x["name"] == keyword]
    pick = (exact or stocks)[0]
    if not pick["code"].isdigit() or len(pick["code"]) != 6:
        raise ValueError("「{}」的代码异常：{}".format(keyword, pick["code"]))
    return pick["code"]


def resolve_code(raw):
    """输入可以是 6 位代码、带 sh/sz/bj 前缀的代码，或股票名称/拼音。"""
    text = (raw or "").strip()
    s = text.upper().replace(" ", "")
    if s.startswith(("SH", "SZ", "BJ")):
        s = s[2:]
    if s.isdigit() and len(s) == 6:
        return s
    if not text:
        raise ValueError("请输入股票代码或名称")
    return search_code(text)


def tencent_symbol(code):
    if code.startswith(("4", "8", "92")):
        return "bj" + code
    if code.startswith(("6", "9")):
        return "sh" + code
    return "sz" + code


def _f(fields, i):
    try:
        return float(fields[i])
    except (TypeError, ValueError, IndexError):
        return None


def fetch_quote(code, symbol=None):
    """腾讯实时行情：标题、现价、昨收、开高低、量额、换手、涨跌停。"""
    resp = _direct_get(TENCENT_URL + (symbol or tencent_symbol(code)), timeout=5,
                       headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    resp.encoding = "gbk"
    text = resp.text.strip()
    if "=" not in text:
        raise RuntimeError("腾讯行情返回为空")
    f = text.split("=", 1)[1].strip().strip('";').split("~")
    if len(f) < 49:
        raise RuntimeError("行情字段不完整")
    price, prev = _f(f, 3), _f(f, 4)
    if not price or not prev:
        raise RuntimeError("停牌或无有效报价")
    return {
        "code": f[2] or code,
        "name": f[1],
        "price": price,
        "prev_close": prev,
        "change": round(price - prev, 2),
        "pct": round((price / prev - 1) * 100, 2),
        "open": _f(f, 5),
        "high": _f(f, 33),
        "low": _f(f, 34),
        "volume": _f(f, 36),        # 手
        "amount": _f(f, 37),        # 万元
        "turnover": _f(f, 38),      # %
        "limit_up": _f(f, 47),
        "limit_down": _f(f, 48),
    }


CURL_BIN = shutil.which("curl")


def _em_params(code, count):
    secid = ("1." if code.startswith(("6", "9")) else "0.") + code
    return {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": "101", "fqt": "1", "beg": "0", "end": "20500101",
        "lmt": str(count), "ut": EM_UT,
    }


def _em_rows(obj, code):
    data = obj.get("data") or {}
    klines = data.get("klines") or []
    if not klines:
        raise RuntimeError("东财K线返回为空")

    rows = []
    for line in klines:
        p = str(line).split(",")
        if len(p) < 11:
            continue
        try:
            rows.append({
                "股票名称": data.get("name"), "股票代码": code, "date": p[0],
                "open": float(p[1]), "close": float(p[2]),
                "high": float(p[3]), "low": float(p[4]),
                "volume": float(p[5]), "amount": float(p[6]),
                "pct_change": float(p[8]), "turnover_rate": float(p[10]),
            })
        except (TypeError, ValueError):
            continue
    if not rows:
        raise RuntimeError("东财K线数据为空")
    return rows


def fetch_kline_eastmoney(code, count=160):
    """东财前复权日线（直连），字段最全（含真实成交额、换手率）。"""
    resp = _direct_get(
        EM_KLINE_URL, params=_em_params(code, count), timeout=4,
        headers={"User-Agent": "Mozilla/5.0",
                 "Referer": "https://quote.eastmoney.com/"},
    )
    resp.raise_for_status()
    return _em_rows(resp.json(), code)


def fetch_kline_eastmoney_curl(code, count=160, proxy=None):
    """经代理用 curl 请求东财（东财会按 TLS 指纹/线路拦截 requests）。"""
    if not CURL_BIN:
        raise RuntimeError("系统未找到 curl")
    if not proxy:
        raise RuntimeError("未配置代理")
    url = EM_KLINE_URL + "?" + urlencode(_em_params(code, count))
    proc = subprocess.run(
        [CURL_BIN, "-sS", "--max-time", "12", "--proxy", proxy,
         "-A", "Mozilla/5.0", "-e", "https://quote.eastmoney.com/", url],
        capture_output=True, timeout=20,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "ignore").strip()
        raise RuntimeError("curl 失败: " + err[:120])
    return _em_rows(json.loads(proc.stdout.decode("utf-8", "replace")), code)


def fetch_kline_tencent_symbol(sym, code, count=160):
    """腾讯日线（支持 sh000001 等指数代码）。amount 为近似值。"""
    resp = _direct_get(
        TENCENT_KLINE_URL,
        params={"param": "{},day,,,{},qfq".format(sym, count)},
        timeout=10, headers={"User-Agent": "Mozilla/5.0"},
    )
    resp.raise_for_status()
    node = ((resp.json().get("data") or {}).get(sym)) or {}
    raw = node.get("qfqday") or node.get("day") or []
    qt = (node.get("qt") or {}).get(sym) or []
    name = qt[1] if len(qt) > 1 else None
    if not raw:
        raise RuntimeError("腾讯K线返回为空")

    rows = []
    for r in raw:
        if len(r) < 6:
            continue
        try:
            o, c, h, l, v = (float(r[1]), float(r[2]), float(r[3]),
                             float(r[4]), float(r[5]))
        except (TypeError, ValueError):
            continue
        rows.append({
            "股票名称": name, "股票代码": code, "date": r[0],
            "open": o, "close": c, "high": h, "low": l,
            "volume": v, "amount": v * 100.0 * c,
        })
    if not rows:
        raise RuntimeError("腾讯K线数据为空")
    return rows


def fetch_kline_tencent(code, count=160):
    return fetch_kline_tencent_symbol(tencent_symbol(code), code, count)


def fetch_kline_sina_symbol(sym, code, count=160):
    """新浪日线兜底（成交量股 -> 手）。"""
    resp = _direct_get(
        SINA_KLINE_URL,
        params={"symbol": sym, "scale": 240, "ma": "no", "datalen": count},
        headers={"User-Agent": "Mozilla/5.0",
                 "Referer": "https://finance.sina.com.cn"},
        timeout=10,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list) or not data:
        raise RuntimeError("新浪K线返回为空")
    rows = []
    for d in data:
        try:
            o = float(d["open"])
            c = float(d["close"])
            h = float(d["high"])
            l = float(d["low"])
            v = float(d["volume"]) / 100.0  # 股 -> 手
        except (KeyError, TypeError, ValueError):
            continue
        rows.append({
            "股票名称": None, "股票代码": code, "date": str(d.get("day", "")),
            "open": o, "close": c, "high": h, "low": l,
            "volume": v, "amount": v * 100.0 * c,
        })
    if not rows:
        raise RuntimeError("新浪K线数据为空")
    return rows[-count:]


def fetch_kline_sina(code, count=160):
    return fetch_kline_sina_symbol(tencent_symbol(code), code, count)


def fetch_kline(code, count=120):
    """东财直连 → 东财经代理(curl) → 腾讯兜底。"""
    errors = []
    try:
        rows = fetch_kline_eastmoney(code, count)
        return {"ok": True, "source": "eastmoney", "data": rows}
    except Exception as exc:
        errors.append("东财: " + str(exc)[:120])

    if _STOCK_PROXY:
        try:
            rows = fetch_kline_eastmoney_curl(code, count, _STOCK_PROXY)
            return {"ok": True, "source": "eastmoney(代理)", "data": rows}
        except Exception as exc:
            errors.append("东财代理: " + str(exc)[:120])

    try:
        rows = fetch_kline_tencent(code, count)
        return {"ok": True, "source": "tencent", "data": rows,
                "other_errors": errors}
    except Exception as exc:
        errors.append("腾讯: " + str(exc)[:120])

    try:
        rows = fetch_kline_sina(code, count)
        return {"ok": True, "source": "sina", "data": rows,
                "other_errors": errors}
    except Exception as exc:
        errors.append("新浪: " + str(exc)[:120])
        raise RuntimeError("所有K线数据源均失败（" + "；".join(errors) + "）")


def _clean(v):
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


def _bars_param(default=60):
    try:
        value = int(request.args.get("bars", default))
    except (TypeError, ValueError):
        value = default
    return max(10, min(value, 250))


def _drop_partial_today(rows):
    """盘中最后一根日线成交量不完整，做量价分析时先剔除当天。"""
    if not rows:
        return rows
    now = time.localtime()
    after_close = now.tm_hour * 60 + now.tm_min >= 15 * 60
    if now.tm_wday < 5 and not after_close:
        today = time.strftime("%Y-%m-%d")
        if str(rows[-1].get("date", "")) == today:
            return rows[:-1]
    return rows


def _series_from_rows(rows, limit=60):
    """把 K 线行整理成前端图表用的最近 N 日序列。"""
    start = max(0, len(rows) - limit)
    series = []
    for i in range(start, len(rows)):
        r = rows[i]
        close = _clean(r.get("close"))
        pct = _clean(r.get("pct_change"))
        if pct is None and i > 0:
            prev = _clean(rows[i - 1].get("close"))
            if prev:
                pct = round((close / prev - 1) * 100, 2)
        series.append({
            "date": str(r.get("date", "")),
            "open": _clean(r.get("open")),
            "high": _clean(r.get("high")),
            "low": _clean(r.get("low")),
            "close": close,
            "volume": _clean(r.get("volume")),
            "pct": pct,
        })
    return series


def _to_num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _decode_sina(raw):
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


THS_INDUSTRY_PAGE = "http://q.10jqka.com.cn/thshy/detail/page/{page}/code/{code}/"
THS_CONCEPT_PAGE = "http://q.10jqka.com.cn/gn/detail/page/{page}/code/{code}/"
THS_INDEX_URL = "https://d.10jqka.com.cn/v4/line/bk_{code}/01/{year}.js"

# 同花顺行业分类与指数的本地缓存（仓库内 data_ths/，开机即可用）
_THS_DATA_DIR = os.environ.get("THS_DATA_DIR") or os.path.join(BASE, "data_ths")
_THS_DATA_FALLBACK = os.path.join(BASE, "wyckoff_strategy", "data")
_THS_INDEX_DIR = os.path.join(_THS_DATA_DIR, "ths_industry_index")
_THS_INDEX_FALLBACK_DIR = os.path.join(_THS_DATA_FALLBACK, "ths_industry_index")
_ths_local_cache = {"stamp": None, "boards": [], "members": {}}
_ths_index_day_guard = {}
_ths_index_lock = threading.Lock()
_ths_refresh_state = {"thread": None, "date": None, "probe_ts": 0}
_THS_UPDATE_AFTER_HOUR = int(os.environ.get("THS_INDEX_UPDATE_HOUR", "18"))

_ths_cookie = {"ts": 0, "value": None}
_ths_clid_cache = {}
_sector_index_cache = {}


def _get_sina_boards(kind):
    url = SINA_HY_URL if kind == "industry" else SINA_CLASS_URL
    resp = _direct_get(url, headers=SINA_HEADERS, timeout=10)
    resp.raise_for_status()
    text = _decode_sina(resp.content)
    m = re.search(r"=\s*(\{.*\})", text, re.S)
    if not m:
        raise RuntimeError("板块列表解析失败")
    obj = json.loads(m.group(1))

    boards = []
    for value in obj.values():
        p = str(value).split(",")
        if len(p) < 13:
            continue
        try:
            count = int(float(p[2]))
        except ValueError:
            count = 0
        boards.append({
            "node": p[0], "name": p[1], "count": count,
            "source": "sina", "kind": kind,
            "pct": _to_num(p[5]),
            "leader_code": p[8], "leader_pct": _to_num(p[9]),
            "leader_price": _to_num(p[10]), "leader_name": p[12],
        })
    if not boards:
        raise RuntimeError("板块列表为空")
    boards.sort(key=lambda b: b["name"])
    return boards


def _get_ths_boards(kind):
    import akshare as ak
    df = (ak.stock_board_industry_name_ths() if kind == "industry"
          else ak.stock_board_concept_name_ths())
    boards = []
    for _, row in df.iterrows():
        name = str(row["name"]).strip()
        code = str(row["code"]).strip()
        if not name or not code:
            continue
        boards.append({
            "node": code, "name": name, "count": None,
            "source": "ths", "kind": kind,
            "pct": None, "leader_name": None, "leader_pct": None,
        })
    if not boards:
        raise RuntimeError("同花顺板块列表为空")
    boards.sort(key=lambda b: b["name"])
    return boards


def _ths_data_file(name):
    for base in (_THS_DATA_DIR, _THS_DATA_FALLBACK):
        path = os.path.join(base, name)
        if os.path.exists(path):
            return path
    return os.path.join(_THS_DATA_DIR, name)


def _load_ths_industry_cache(force=False):
    """读取同花顺 90 行业列表 + 已爬成分股；返回 (boards, members)。"""
    list_path = _ths_data_file("ths_industry_list.csv")
    members_path = _ths_data_file("ths_industry_members.csv")
    if not os.path.exists(list_path):
        raise RuntimeError("缺少同花顺行业列表缓存")
    stamp = (os.path.getmtime(list_path),
             os.path.getmtime(members_path) if os.path.exists(members_path) else 0)
    if (not force and _ths_local_cache["boards"]
            and _ths_local_cache["stamp"] == stamp):
        return _ths_local_cache["boards"], _ths_local_cache["members"]

    counts, members = {}, {}
    if os.path.exists(members_path):
        with open(members_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                industry = (row.get("行业代码") or "").strip()
                code = (row.get("代码") or "").strip().zfill(6)
                if not industry or not code:
                    continue
                counts[industry] = counts.get(industry, 0) + 1
                members.setdefault(industry, []).append(
                    (code, (row.get("名称") or "").strip()))

    boards = []
    with open(list_path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name = (row.get("name") or "").strip()
            code = (row.get("code") or "").strip()
            if not name or not code:
                continue
            boards.append({
                "node": code, "name": name, "count": counts.get(code),
                "source": "ths", "kind": "industry",
                "pct": None, "leader_name": None, "leader_pct": None,
            })
    if not boards:
        raise RuntimeError("同花顺行业缓存为空")
    boards.sort(key=lambda b: b["name"])
    _ths_local_cache.update(stamp=stamp, boards=boards, members=members)
    return boards, members


def _get_sw_boards():
    """申万一级/二级行业：成分股完整且有官方指数K线。"""
    import akshare as ak
    last_error = None
    for attempt in range(2):
        try:
            boards = []
            for level, fetch in (("一级行业", ak.sw_index_first_info),
                                 ("二级行业", ak.sw_index_second_info)):
                df = fetch()
                for _, row in df.iterrows():
                    code = str(row["行业代码"]).split(".")[0].zfill(6)
                    name = (str(row["行业名称"])
                            .replace("Ⅱ", "").replace("Ⅲ", "").strip())
                    if not name or not code.isdigit():
                        continue
                    try:
                        count = int(row["成份个数"])
                    except (TypeError, ValueError):
                        count = None
                    boards.append({
                        "node": code, "name": name, "count": count,
                        "source": "sw", "kind": "industry", "level": level,
                        "pct": None, "leader_name": None, "leader_pct": None,
                    })
            if boards:
                boards.sort(key=lambda b: b["name"])
                return boards
            last_error = RuntimeError("申万行业列表为空")
        except Exception as exc:
            last_error = exc
            time.sleep(0.5)
    raise last_error or RuntimeError("申万行业列表获取失败")


def get_boards(kind):
    """行业用同花顺本地分类缓存；概念仍用新浪；缓存缺失时回退新浪。"""
    cached = _board_cache.get(kind)
    if cached and time.time() - cached[0] < 600:
        return cached[1]

    with _BOARD_LOCK:
        cached = _board_cache.get(kind)
        if cached and time.time() - cached[0] < 600:
            return cached[1]
        if kind == "industry":
            try:
                boards, _ = _load_ths_industry_cache()
            except Exception:
                # 同花顺缓存缺失时回退新浪，保证页面可用
                boards = _get_sina_boards(kind)
        else:
            boards = _get_sina_boards(kind)
        _board_cache[kind] = (time.time(), boards)
        return boards


def _ths_headers():
    now = time.time()
    if not _ths_cookie["value"] or now - _ths_cookie["ts"] > 600:
        import akshare.stock_feature.stock_board_industry_ths as ths_mod
        from py_mini_racer import py_mini_racer
        js = py_mini_racer.MiniRacer()
        js.eval(ths_mod._get_file_content_ths("ths.js"))
        _ths_cookie["value"] = js.call("v")
        _ths_cookie["ts"] = now
    return {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0 Safari/537.36",
        "Referer": "http://q.10jqka.com.cn",
        "Cookie": "v=" + _ths_cookie["value"],
    }


def _decode_html(raw):
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _parse_ths_number(text):
    s = (text or "").strip().replace(",", "").replace("%", "")
    if not s or s in ("--", "-"):
        return None
    mult = 1.0
    if s.endswith("亿"):
        mult, s = 1e8, s[:-1]
    elif s.endswith("万"):
        mult, s = 1e4, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def _parse_ths_stocks(html):
    stocks = []
    tbody = re.search(r"<tbody>(.*?)</tbody>", html, re.S)
    if not tbody:
        return stocks
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbody.group(1), re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 11:
            continue
        cells = [re.sub(r"<[^>]+>", "", c).replace("&nbsp;", " ").strip()
                 for c in tds]
        code = cells[1]
        if code.isdigit():
            code = code.zfill(6)
        if not code:
            continue
        stocks.append({
            "code": code,
            "name": cells[2],
            "price": _parse_ths_number(cells[3]),
            "pct": _parse_ths_number(cells[4]),
            "turnover": _parse_ths_number(cells[7]),
            "amount": _parse_ths_number(cells[10]),
        })
    return stocks


def _ths_page_count(html):
    m = re.search(r"page_info[^>]*>([^<]+)<", html)
    if m:
        mm = re.match(r"\s*\d+\s*/\s*(\d+)", m.group(1))
        if mm:
            return int(mm.group(1))
    return 1


def fetch_ths_stocks(board):
    """抓同花顺板块全部成分股（分页并发）。"""
    code, kind = board["node"], board["kind"]
    key = "ths:" + kind + ":" + code
    now = time.time()
    cached = _stock_cache.get(key)
    if cached and now - cached[0] < 600:
        return cached[1]

    base = THS_INDUSTRY_PAGE if kind == "industry" else THS_CONCEPT_PAGE
    headers = _ths_headers()
    resp = _direct_get(base.format(page=1, code=code),
                       headers=headers, timeout=15)
    resp.raise_for_status()
    html = _decode_html(resp.content)
    pages = _ths_page_count(html)
    stocks = _parse_ths_stocks(html)
    seen = {s["code"] for s in stocks}

    def fetch_page(page):
        try:
            r = _direct_get(base.format(page=page, code=code),
                            headers=headers, timeout=15)
            if r.status_code != 200:
                return []
            return _parse_ths_stocks(_decode_html(r.content))
        except Exception:
            return []

    if pages > 1:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for rows in pool.map(fetch_page, range(2, min(pages, 60) + 1)):
                for s in rows:
                    if s["code"] not in seen:
                        seen.add(s["code"])
                        stocks.append(s)

    _stock_cache[key] = (now, stocks)
    return stocks


def fetch_ths_cached_stocks(board):
    """同花顺行业成分股：读已爬缓存 + 腾讯实时报价（不再请求同花顺）。"""
    code = board["node"]
    key = "ths-cache:" + code
    now = time.time()
    cached = _stock_cache.get(key)
    if cached and now - cached[0] < 60:
        return cached[1]

    _, members = _load_ths_industry_cache()
    rows = members.get(code) or []
    if not rows:
        raise RuntimeError("同花顺行业成分缓存缺失：" + code)

    quotes = _tencent_batch_quotes([c for c, _ in rows])
    stocks = []
    for stock_code, stock_name in rows:
        q = quotes.get(stock_code) or {}
        stocks.append({
            "code": stock_code, "name": stock_name,
            "price": q.get("price"), "pct": q.get("pct"),
            "turnover": q.get("turnover"), "amount": q.get("amount"),
        })
    _stock_cache[key] = (now, stocks)
    return stocks


def fetch_sector_stocks(node, expected):
    """新浪板块成分股（同花顺失败时的兜底）。"""
    now = time.time()
    cached = _stock_cache.get(node)
    if cached and now - cached[0] < 60:
        return cached[1]

    stocks, seen, page = [], set(), 1
    target = expected if expected > 0 else 5000
    while len(stocks) < target and page <= 50:
        resp = _direct_get(
            SINA_NODE_URL,
            params={"page": page, "num": 100, "sort": "symbol", "asc": 1,
                    "node": node, "symbol": "", "_s_r_a": "page"},
            headers=SINA_HEADERS, timeout=15,
        )
        resp.raise_for_status()
        try:
            rows = resp.json()
        except ValueError:
            break
        if not rows:
            break
        added = 0
        for it in rows:
            code = str(it.get("code") or "")
            if not code or code in seen:
                continue
            seen.add(code)
            stocks.append({
                "code": code,
                "name": str(it.get("name") or ""),
                "price": _to_num(it.get("trade")),
                "pct": _to_num(it.get("changepercent")),
                "turnover": _to_num(it.get("turnoverratio")),
                "amount": _to_num(it.get("amount")),
            })
            added += 1
        if added == 0:
            break
        page += 1

    _stock_cache[node] = (now, stocks)
    return stocks


def _tencent_batch_quotes(codes):
    """腾讯批量报价：价格、涨跌幅、换手、成交额（元）。"""
    quotes = {}
    for i in range(0, len(codes), 60):
        chunk = codes[i:i + 60]
        syms = ",".join(tencent_symbol(c) for c in chunk)
        try:
            resp = _direct_get(TENCENT_URL + syms, timeout=10,
                               headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
            resp.encoding = "gbk"
        except Exception:
            continue
        for line in resp.text.strip().splitlines():
            if "=" not in line:
                continue
            f = line.split("=", 1)[1].strip().strip('";').split("~")
            if len(f) < 49:
                continue
            code = (f[2] or "").strip()
            amount = _f(f, 37)
            quotes[code] = {
                "price": _f(f, 3), "pct": _f(f, 32),
                "turnover": _f(f, 38),
                "amount": amount * 10000 if amount is not None else None,
            }
    return quotes


def fetch_sw_stocks(board):
    """申万行业成分股（官方接口，完整）+ 腾讯批量报价。"""
    key = "sw:" + board["node"]
    now = time.time()
    cached = _stock_cache.get(key)
    if cached and now - cached[0] < 600:
        return cached[1]

    import akshare as ak
    df = ak.index_component_sw(symbol=board["node"])
    codes, names = [], {}
    for _, row in df.iterrows():
        code = str(row["证券代码"]).strip()
        if code.isdigit():
            code = code.zfill(6)
        if len(code) != 6 or not code.isdigit():
            continue
        codes.append(code)
        names[code] = str(row["证券名称"]).strip()
    if not codes:
        raise RuntimeError("申万成分股为空")

    quotes = _tencent_batch_quotes(codes)
    stocks = []
    for code in codes:
        q = quotes.get(code) or {}
        stocks.append({
            "code": code, "name": names.get(code, ""),
            "price": q.get("price"), "pct": q.get("pct"),
            "turnover": q.get("turnover"), "amount": q.get("amount"),
        })
    _stock_cache[key] = (now, stocks)
    return stocks


def fetch_sw_index(board):
    """申万官方行业指数日线（东财/腾讯之外最完整的官方板块指数）。"""
    key = "sw-index:" + board["node"]
    now = time.time()
    cached = _sector_index_cache.get(key)
    if cached and now - cached[0] < 600:
        return cached[1]

    import akshare as ak
    df = ak.index_hist_sw(symbol=board["node"], period="day")
    rows = []
    for _, r in df.tail(320).iterrows():
        try:
            vals = [float(r["开盘"]), float(r["最高"]),
                    float(r["最低"]), float(r["收盘"]),
                    float(r["成交量"]), float(r["成交额"])]
        except (TypeError, ValueError):
            continue
        if any(math.isnan(v) for v in vals):
            continue
        rows.append({
            "date": str(r["日期"])[:10],
            "open": vals[0], "high": vals[1], "low": vals[2],
            "close": vals[3],
            # 申万成交量单位是亿股，换算成股，和个股/同花顺口径一致
            "volume": vals[4] * 1e8,
            "amount": vals[5] * 1e8,
        })
    if not rows:
        raise RuntimeError("申万指数K线为空")

    prev = None
    for r in rows:
        r["pct"] = round((r["close"] / prev - 1) * 100, 2) if prev else 0.0
        prev = r["close"]
    series = rows[-260:]
    _sector_index_cache[key] = (now, series)
    return series


def _build_synthetic_index(stocks, limit=120, bars=260):
    """无官方板块指数时，用成分股日线合成等权指数（近似值）。"""
    picks = sorted(stocks, key=lambda s: (s.get("amount") or 0),
                   reverse=True)[:limit]

    def job(code):
        try:
            return fetch_kline_tencent(code, count=bars + 20)
        except Exception:
            try:
                return fetch_kline_sina(code, count=bars + 20)
            except Exception:
                return []

    series_by_stock = []
    with ThreadPoolExecutor(max_workers=10) as pool:
        for rows in pool.map(job, [s["code"] for s in picks]):
            if rows:
                series_by_stock.append(rows)
    if len(series_by_stock) < 2:
        raise RuntimeError("成分股K线不足，无法合成板块指数")

    by_date = {}
    for rows in series_by_stock:
        prev = None
        for r in rows:
            if prev and prev.get("close") and r.get("close"):
                pc = prev["close"]
                by_date.setdefault(r["date"], []).append({
                    "or": r["open"] / pc - 1,
                    "hr": r["high"] / pc - 1,
                    "lr": r["low"] / pc - 1,
                    "cr": r["close"] / pc - 1,
                    "vol": (r.get("volume") or 0) * 100.0,  # 手 -> 股
                })
            prev = r
    if not by_date:
        raise RuntimeError("成分股K线无法对齐")

    out = []
    last = None
    for d in sorted(by_date):
        items = by_date[d]
        n = len(items)
        avg = lambda key: sum(x[key] for x in items) / n
        if last is None:
            o = h = l = c = 1000.0
        else:
            o = last * (1 + avg("or"))
            h = last * (1 + avg("hr"))
            l = last * (1 + avg("lr"))
            c = last * (1 + avg("cr"))
        pct = round((c / last - 1) * 100, 2) if last else 0.0
        vol = sum(x["vol"] for x in items)
        out.append({
            "date": d, "open": round(o, 2), "high": round(h, 2),
            "low": round(l, 2), "close": round(c, 2),
            "volume": vol, "amount": vol * c, "pct": pct,
        })
        last = c
    return out[-bars:]


def get_synthetic_index(board, stocks, limit=80, ttl=600):
    key = ("synthetic:" + str(board.get("kind", "")) + ":"
           + board["name"] + ":" + str(limit))
    now = time.time()
    cached = _sector_index_cache.get(key)
    if cached and now - cached[0] < ttl:
        return cached[1]
    series = _build_synthetic_index(stocks, limit=limit)
    _sector_index_cache[key] = (now, series)
    return series


_ths_concept_cache = {"ts": 0, "boards": []}


def _ths_name_variants(name):
    base = name
    for suffix in ("概念股", "概念", "板块", "行业"):
        base = base.replace(suffix, "")
    return {name, base, base + "概念股", base + "概念"}


def _match_ths_concept(name):
    now = time.time()
    cache = _ths_concept_cache
    if not cache["boards"] or now - cache["ts"] > 3600:
        cache["boards"] = _get_ths_boards("concept")
        cache["ts"] = now
    boards = cache["boards"]

    want = _ths_name_variants(name)
    exact = [b for b in boards if b["name"] in want]
    if exact:
        return exact[0]
    for b in boards:
        if _ths_name_variants(b["name"]) & want:
            return b
    sub = [b for b in boards if name in b["name"] or b["name"] in name]
    if len(sub) == 1:
        return sub[0]
    return None


def fetch_board_stocks(board):
    source = board.get("source")
    if source == "sw":
        return fetch_sw_stocks(board)
    if source == "ths":
        if board.get("kind") == "industry":
            return fetch_ths_cached_stocks(board)
        return fetch_ths_stocks(board)
    return fetch_sector_stocks(board["node"], board.get("count") or 0)


def _ths_index_code(board):
    """概念板块需要从详情页取指数 inner code（clid）。"""
    if board["kind"] == "industry":
        return board["node"]
    code = board["node"]
    now = time.time()
    cached = _ths_clid_cache.get(code)
    if cached and now - cached[0] < 3600:
        return cached[1]
    url = "http://q.10jqka.com.cn/gn/detail/code/{}/".format(code)
    resp = _direct_get(url, headers=_ths_headers(), timeout=15)
    resp.raise_for_status()
    html = _decode_html(resp.content)
    m = re.search(r'id="clid"[^>]*value=[\'"]([^\'"]+)[\'"]', html)
    if not m:
        raise RuntimeError("未找到概念板块指数代码")
    _ths_clid_cache[code] = (now, m.group(1))
    return m.group(1)


def fetch_ths_index(board):
    """同花顺官方板块指数日线（最近两年），缓存 10 分钟。"""
    idx_code = _ths_index_code(board)
    key = "ths-index:" + idx_code
    now = time.time()
    cached = _sector_index_cache.get(key)
    if cached and now - cached[0] < 600:
        return cached[1]

    headers = _ths_headers()
    headers["Host"] = "d.10jqka.com.cn"
    year = time.localtime().tm_year
    rows = []
    for y in (year - 1, year):
        url = THS_INDEX_URL.format(code=idx_code, year=y)
        try:
            resp = _direct_get(url, headers=headers, timeout=10)
            text = resp.text
            i, j = text.find("{"), text.rfind("}")
            if i < 0 or j <= i:
                continue
            obj = json.loads(text[i:j + 1])
        except Exception:
            continue
        for line in (obj.get("data") or "").split(";"):
            p = line.split(",")
            if len(p) < 7:
                continue
            try:
                date = "{}-{}-{}".format(p[0][:4], p[0][4:6], p[0][6:8])
                rows.append({
                    "date": date,
                    "open": float(p[1]), "high": float(p[2]),
                    "low": float(p[3]), "close": float(p[4]),
                    "volume": float(p[5]), "amount": float(p[6]),
                })
            except (ValueError, IndexError):
                continue

    deduped = {r["date"]: r for r in rows}
    ordered = [deduped[d] for d in sorted(deduped)]
    if not ordered:
        raise RuntimeError("板块指数K线为空")
    prev = None
    for r in ordered:
        r["pct"] = round((r["close"] / prev - 1) * 100, 2) if prev else 0.0
        prev = r["close"]

    series = ordered[-260:]
    _sector_index_cache[key] = (now, series)
    return series


def _ths_index_path(code):
    code = str(code)
    for base in (_THS_INDEX_DIR, _THS_INDEX_FALLBACK_DIR):
        if not os.path.isdir(base):
            continue
        for filename in os.listdir(base):
            if filename.startswith(code + "_") and filename.endswith(".csv"):
                return os.path.join(base, filename)
    return os.path.join(_THS_INDEX_DIR, code + ".csv")


def _read_ths_index_series(board, limit=320):
    """读本地缓存的同花顺行业指数日线。"""
    path = _ths_index_path(board["node"])
    if not os.path.exists(path):
        raise RuntimeError("该行业暂无指数缓存")
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                rows.append({
                    "date": str(row["date"])[:10],
                    "open": float(row["open"]), "high": float(row["high"]),
                    "low": float(row["low"]), "close": float(row["close"]),
                    "volume": float(row.get("volume") or 0),
                    "amount": float(row.get("amount") or 0),
                    "pct": float(row.get("pct") or 0),
                })
            except (KeyError, TypeError, ValueError):
                continue
    if len(rows) < 2:
        raise RuntimeError("该行业指数缓存不足")
    return rows[-limit:]


def _save_ths_index_series(board, series):
    path = _ths_index_path(board["node"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fields = ["date", "open", "high", "low", "close", "volume", "amount", "pct"]
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(series)
    os.replace(tmp, path)


def _fetch_ths_index_year(board, year):
    """只抓同花顺某一年的行业指数（每日更新用，一次请求）。"""
    idx_code = _ths_index_code(board)
    headers = _ths_headers()
    headers["Host"] = "d.10jqka.com.cn"
    url = THS_INDEX_URL.format(code=idx_code, year=year)
    resp = _direct_get(url, headers=headers, timeout=10)
    text = resp.text
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        return []
    obj = json.loads(text[i:j + 1])
    rows = []
    for line in (obj.get("data") or "").split(";"):
        p = line.split(",")
        if len(p) < 7:
            continue
        try:
            rows.append({
                "date": "{}-{}-{}".format(p[0][:4], p[0][4:6], p[0][6:8]),
                "open": float(p[1]), "high": float(p[2]),
                "low": float(p[3]), "close": float(p[4]),
                "volume": float(p[5]), "amount": float(p[6]),
            })
        except (ValueError, IndexError):
            continue
    rows.sort(key=lambda r: r["date"])
    return rows


def _ths_update_ready():
    return time.localtime().tm_hour >= _THS_UPDATE_AFTER_HOUR


def _ensure_ths_index_today(board):
    """收盘数据发布后（默认 18:00）每 30 分钟最多更新一次，只抓当年指数。"""
    if not _ths_update_ready():
        return
    code = board["node"]
    now = time.time()
    with _ths_index_lock:
        last = _ths_index_day_guard.get(code)
        if last and now - last < 1800:
            return
        _ths_index_day_guard[code] = now

    try:
        cached = _read_ths_index_series(board, 320)
    except Exception:
        cached = []
    today = time.strftime("%Y-%m-%d")
    if cached and str(cached[-1].get("date"))[:10] >= today:
        return

    rows = []
    try:
        if board.get("kind") == "industry":
            rows = _fetch_ths_index_year(board, int(today[:4]))
        else:
            rows = fetch_ths_index(board)
    except Exception:
        rows = []
    if not rows:
        return

    merged = {r["date"]: r for r in (cached + rows)}
    ordered = [merged[d] for d in sorted(merged)]
    prev = None
    for r in ordered:
        r["pct"] = round((r["close"] / prev - 1) * 100, 2) if prev else 0.0
        prev = r["close"]
    try:
        _save_ths_index_series(board, ordered[-320:])
    except Exception:
        pass


def _refresh_all_ths_indices():
    os.makedirs(_THS_INDEX_DIR, exist_ok=True)
    lock_path = os.path.join(_THS_INDEX_DIR, ".updating")
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        return
    try:
        boards, _ = _load_ths_industry_cache()
        for board in boards:
            _ensure_ths_index_today(board)
            time.sleep(0.35)
        stamp = os.path.join(_THS_INDEX_DIR,
                             ".updated_" + time.strftime("%Y%m%d"))
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S"))
        # 让下一次强弱请求用更新后的指数重算
        try:
            _industry_strength_cache.clear()
        except Exception:
            pass
    except Exception:
        pass
    finally:
        try:
            os.remove(lock_path)
        except OSError:
            pass


def _maybe_start_ths_index_refresh():
    """18:00 后首次打开：先用一个行业探测新数据，再后台更新 90 个行业指数。"""
    if not _ths_update_ready():
        return
    today = time.strftime("%Y%m%d")
    state = _ths_refresh_state
    if state["date"] == today:
        return
    stamp = os.path.join(_THS_INDEX_DIR, ".updated_" + today)
    if os.path.exists(stamp):
        state["date"] = today
        return

    now = time.time()
    if now - state.get("probe_ts", 0) < 1800:
        return
    state["probe_ts"] = now

    try:
        boards, _ = _load_ths_industry_cache()
    except Exception:
        return
    if not boards:
        return
    probe_board = boards[0]
    try:
        old = _read_ths_index_series(probe_board, 5)
        old_date = str(old[-1].get("date"))[:10]
    except Exception:
        old_date = ""
    try:
        probe_rows = _fetch_ths_index_year(probe_board,
                                           int(time.strftime("%Y")))
    except Exception:
        return
    if not probe_rows:
        return
    if old_date and probe_rows[-1]["date"] <= old_date:
        # 同花顺当天数据还没发布，半小时后再探测
        return

    with _ths_index_lock:
        if state["date"] == today:
            return
        state["date"] = today
        thread = threading.Thread(target=_refresh_all_ths_indices,
                                  name="ths-index-refresh", daemon=True)
        state["thread"] = thread
        thread.start()


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/stock")
def stock():
    return render_template("index.html")


@app.route("/multi")
def multi():
    return render_template("multi.html")


@app.route("/overview")
def overview():
    return render_template("overview.html")


def _watch_version():
    """开发模式下，用源码文件 mtime 生成版本号，供页面轮询自动刷新。"""
    h = hashlib.md5()
    targets = [os.path.join(BASE, "app.py")]
    for folder in ("templates", "static"):
        for root, _, files in os.walk(os.path.join(BASE, folder)):
            targets.extend(os.path.join(root, f) for f in sorted(files))
    for path in targets:
        try:
            h.update(str(os.path.getmtime(path)).encode())
        except OSError:
            continue
    return h.hexdigest()


@app.route("/__livereload")
def livereload_version():
    if not app.debug:
        return jsonify({"ok": False}), 404
    return jsonify({"v": _watch_version()})


@app.route("/api/analyze")
def api_analyze():
    raw = request.args.get("code", "")
    window = request.args.get("window", type=int) or 20
    window = min(max(window, 5), 120)
    try:
        code = resolve_code(raw)
        kline = fetch_kline(code, count=max(160, window * 4, _bars_param() + 20))
        rows = kline["data"]
        result = analyze(_drop_partial_today(rows), window=window, recent=10)

        quote, quote_error = None, None
        try:
            quote = fetch_quote(code)
        except Exception as exc:  # 报价失败不影响量价分析
            quote_error = str(exc)

        series = _series_from_rows(rows, limit=_bars_param())

        return jsonify({
            "ok": True,
            "code": code,
            "name": (quote or {}).get("name") or rows[-1].get("股票名称"),
            "source": kline.get("source"),
            "quote": quote,
            "quote_error": quote_error,
            "analysis": result,
            "series": series,
        })
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/resolve")
def api_resolve():
    """统一搜索：自动判断输入是个股还是板块。"""
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify({"ok": False, "error": "请输入股票或板块名称"}), 400

    raw = q.upper().replace(" ", "")
    code_part = raw[2:] if raw.startswith(("SH", "SZ", "BJ")) else raw
    if code_part.isdigit() and len(code_part) == 6:
        return jsonify({"ok": True, "type": "stock", "code": code_part})

    all_fuzzy = []
    for kind in ("concept", "industry"):
        try:
            boards = get_boards(kind)
        except Exception:
            continue
        exact = [b for b in boards if b["name"] == q]
        if exact:
            return jsonify({"ok": True, "type": "board",
                            "kind": kind, "name": exact[0]["name"]})
        for b in boards:
            if q in b["name"] or b["name"] in q:
                all_fuzzy.append({"name": b["name"], "kind": kind,
                                  "count": b["count"]})

    try:
        stock_code = search_code(q)
    except Exception:
        stock_code = None

    if len(all_fuzzy) == 1 and not stock_code:
        f = all_fuzzy[0]
        return jsonify({"ok": True, "type": "board",
                        "kind": f["kind"], "name": f["name"]})
    if stock_code:
        return jsonify({"ok": True, "type": "stock", "code": stock_code})
    if all_fuzzy:
        return jsonify({"ok": True, "type": "board_candidates",
                        "candidates": all_fuzzy[:20]})
    return jsonify({"ok": False,
                    "error": "没有找到「{}」对应的股票或板块".format(q)}), 404


@app.route("/api/index_analysis")
def api_index_analysis():
    """固定上证指数：K 线 + 量价分析。"""
    try:
        try:
            rows = fetch_kline_tencent_symbol("sh000001", "000001", count=280)
        except Exception:
            rows = fetch_kline_sina_symbol("sh000001", "000001", count=280)
        result = analyze(_drop_partial_today(rows), window=20, recent=10)
        quote = None
        try:
            quote = fetch_quote("000001", symbol="sh000001")
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "name": "上证指数",
            "code": "000001",
            "quote": quote,
            "analysis": result,
            "series": _series_from_rows(rows, limit=_bars_param()),
        })
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/sectors")
def api_sectors():
    """板块名称列表，供输入框提示。"""
    kind = request.args.get("kind", "industry")
    if kind not in ("industry", "concept"):
        return jsonify({"ok": False, "error": "kind 参数错误"}), 400
    try:
        boards = get_boards(kind)
        return jsonify({"ok": True, "boards": [
            {"name": b["name"], "count": b["count"], "source": b.get("source")}
            for b in boards
        ]})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


def _find_board(kind, name):
    boards = get_boards(kind)
    exact = [b for b in boards if b["name"] == name]
    if exact:
        return exact[0], []
    fuzzy = [b for b in boards if name in b["name"] or b["name"] in name]
    if len(fuzzy) == 1:
        return fuzzy[0], []
    return None, fuzzy[:20]


@app.route("/api/sector")
def api_sector():
    """按名称查询板块，返回全部成分股。"""
    kind = request.args.get("kind", "industry")
    name = (request.args.get("name") or "").strip()
    if kind not in ("industry", "concept"):
        return jsonify({"ok": False, "error": "kind 参数错误"}), 400
    try:
        if not name:
            raise ValueError("请输入板块名称")
        board, fuzzy = _find_board(kind, name)
        if board is None:
            if fuzzy:
                return jsonify({
                    "ok": True, "board": None, "stocks": [],
                    "candidates": [{"name": b["name"], "count": b["count"]}
                                   for b in fuzzy],
                })
            raise ValueError("没有找到板块「{}」，可输入行业或概念名称".format(name))

        stocks = fetch_board_stocks(board)
        board_out = dict(board)
        board_out["count"] = len(stocks)
        return jsonify({
            "ok": True,
            "board": board_out,
            "stocks": stocks,
            "expected": len(stocks),
            "fetched": len(stocks),
        })
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/sector_index")
def api_sector_index():
    """板块官方指数 K 线（同花顺，缓存 10 分钟）。"""
    kind = request.args.get("kind", "industry")
    name = (request.args.get("name") or "").strip()
    if kind not in ("industry", "concept"):
        return jsonify({"ok": False, "error": "kind 参数错误"}), 400
    try:
        if not name:
            raise ValueError("请输入板块名称")
        board, fuzzy = _find_board(kind, name)
        if board is None:
            if fuzzy:
                return jsonify({"ok": True, "board": None, "series": [],
                                "candidates": [{"name": b["name"], "count": b["count"]}
                                               for b in fuzzy]})
            raise ValueError("没有找到板块「{}」".format(name))

        source = board.get("source")
        raw_series = None
        label = None
        synthetic = False
        if source == "sw":
            try:
                raw_series = fetch_sw_index(board)
                label = "申万官方指数"
            except Exception:
                pass
        elif source == "ths":
            try:
                if kind == "industry":
                    _ensure_ths_index_today(board)
                    raw_series = _read_ths_index_series(board)
                    label = "同花顺行业指数（本地缓存）"
                else:
                    raw_series = fetch_ths_index(board)
                    label = "同花顺板块指数"
            except Exception:
                pass
        else:
            matched = (_match_ths_concept(board["name"])
                       if kind == "concept" else None)
            if matched:
                try:
                    raw_series = fetch_ths_index(matched)
                    label = "同花顺概念指数（同名）"
                except Exception:
                    pass

        if raw_series is None:
            # 官方指数缺失时，用板块成分股合成等权指数兜底
            try:
                raw_series = get_synthetic_index(
                    board, fetch_board_stocks(board),
                    limit=30 if kind == "industry" else 100, ttl=21600)
                label = "成分股等权指数（合成）"
                synthetic = True
            except Exception as exc:
                return jsonify({
                    "ok": True, "board": board["name"], "series": [],
                    "note": "暂无官方K线，合成指数也失败：" + str(exc)[:80],
                })

        series = raw_series[-_bars_param():]
        analysis = None
        try:
            analysis_rows = []
            for r in _drop_partial_today(raw_series):
                rr = dict(r)
                # 分析器按“手”计算 VWAP；板块指数成交量单位是股。
                # 指数点位与成分股成交额不同量纲，amount 用收盘价折算，得到点位均价。
                if rr.get("volume") is not None:
                    rr["volume"] = rr["volume"] / 100.0
                    if rr.get("close") is not None:
                        rr["amount"] = rr["volume"] * 100.0 * rr["close"]
                analysis_rows.append(rr)
            analysis = analyze(analysis_rows, window=20, recent=10)
        except Exception:
            pass

        return jsonify({
            "ok": True,
            "board": board["name"],
            "series": series,
            "source": source,
            "label": label,
            "synthetic": synthetic,
            "analysis": analysis,
        })
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


# ================= 相对强弱：行业 vs 大盘 / 个股 vs 板块 =================

def _index_rows(count=260):
    """上证指数日线（腾讯 → 新浪）。"""
    try:
        return fetch_kline_tencent_symbol("sh000001", "000001", count=count)
    except Exception:
        return fetch_kline_sina_symbol("sh000001", "000001", count=count)


def _series_excess(rows, base_rows, n):
    """rows 的 n 日收益 − base_rows 的 n 日收益（按共同交易日对齐）。"""
    base = {r.get("date"): r.get("close") for r in base_rows
            if r.get("close") is not None}
    pairs = [(r.get("date"), r.get("close"), base.get(r.get("date")))
             for r in rows
             if r.get("close") is not None and base.get(r.get("date")) is not None]
    if len(pairs) <= n:
        return None
    pairs = pairs[-n - 1:]
    _, c0, b0 = pairs[0]
    _, c1, b1 = pairs[-1]
    if not c0 or not b0 or not c1 or not b1:
        return None
    return (c1 / c0 - 1) - (b1 / b0 - 1)


def _parse_date_arg(name, label):
    raw = (request.args.get(name) or "").strip()
    if not raw:
        return None
    try:
        d = datetime.date.fromisoformat(raw)
    except ValueError:
        raise ValueError(label + "格式应为 YYYY-MM-DD")
    if d > datetime.date.today():
        raise ValueError(label + "不能晚于今天")
    return d.isoformat()


def _range_bounds(dates, start_iso=None, end_iso=None, default_n=20):
    ds = sorted({str(d)[:10] for d in dates if d})
    if end_iso:
        ds = [d for d in ds if d <= end_iso]
    if start_iso:
        ds = [d for d in ds if d >= start_iso]
    elif ds:
        ds = ds[-(default_n + 1):]
    if len(ds) < 2:
        return None, None
    return ds[0], ds[-1]


def _series_range_excess(rows, base_rows, start_iso=None, end_iso=None,
                         default_n=20):
    """rows 在 [start, end] 区间内与 base_rows 对齐后的超额。
    只给结束日期时，取结束日前 default_n 个交易日作为区间。"""
    base = {str(r.get("date"))[:10]: r.get("close") for r in base_rows
            if r.get("close") is not None}
    pairs = []
    for r in rows:
        d = str(r.get("date") or "")[:10]
        close = r.get("close")
        if not d or close is None or base.get(d) is None:
            continue
        if start_iso and d < start_iso:
            continue
        if end_iso and d > end_iso:
            continue
        pairs.append((d, close, base[d]))
    if len(pairs) < 2:
        return None, None, None
    pairs.sort(key=lambda x: x[0])
    if not start_iso:
        pairs = pairs[-(default_n + 1):]
        if len(pairs) < 2:
            return None, None, None
    _, c0, b0 = pairs[0]
    _, c1, b1 = pairs[-1]
    if not c0 or not b0 or not c1 or not b1:
        return None, None, None
    return (c1 / c0 - 1) - (b1 / b0 - 1), pairs[0][0], pairs[-1][0]


_industry_strength_cache = {}   # kind -> {"ts": ..., "data": ...}
_strength_kline_cache = {}      # code -> (timestamp, rows)
_strength_kline_lock = threading.Lock()
_industry_strength_lock = threading.Lock()


def _industry_strength_from_ths(start, end, range_mode, cache_key, now):
    """同花顺 90 个行业指数 vs 上证：20/60 日或区间超额（读本地指数缓存）。"""
    cached = _industry_strength_cache.get(cache_key)
    if cached and now - cached["ts"] < 600:
        return jsonify(cached["data"])
    with _industry_strength_lock:
        cached = _industry_strength_cache.get(cache_key)
        if cached and now - cached["ts"] < 600:
            return jsonify(cached["data"])
        try:
            _maybe_start_ths_index_refresh()
            bench = _index_rows(260)
            if len(bench) < 62:
                raise RuntimeError("上证指数K线不足")
            boards, _ = _load_ths_industry_cache()
            items = []
            actual_start = actual_end = None
            for board in boards:
                try:
                    series = _read_ths_index_series(board, 320)
                except Exception:
                    continue
                if len(series) < 22:
                    continue
                item = {
                    "name": board["name"], "code": board["node"],
                    "count": board.get("count"), "pct": series[-1].get("pct"),
                }
                if range_mode:
                    value, _, _ = _series_range_excess(series, bench, start, end)
                    if value is None:
                        continue
                    item["excess"] = value
                else:
                    e20 = _series_excess(series, bench, 20)
                    e60 = _series_excess(series, bench, 60)
                    if e20 is None:
                        continue
                    item["excess20"] = e20
                    item["excess60"] = e60
                items.append(item)

            if range_mode:
                dates = [str(r.get("date"))[:10] for r in bench if r.get("date")]
                actual_start, actual_end = _range_bounds(dates, start, end)
                if actual_start is None:
                    raise RuntimeError("上证指数K线不覆盖所选区间")
                items.sort(key=lambda x: x["excess"], reverse=True)
                strong = [x for x in items if x["excess"] > 0]
                criterion = ("同花顺行业指数区间超额 > 0（"
                             + actual_start + " → " + actual_end + "）")
            else:
                items.sort(key=lambda x: x["excess20"], reverse=True)
                strong = [x for x in items if x["excess20"] > 0]
                criterion = "同花顺行业指数20日超额 > 0"

            bench_pct = None
            if len(bench) >= 2 and bench[-2].get("close"):
                bench_pct = round(
                    (bench[-1]["close"] / bench[-2]["close"] - 1) * 100, 2)
            data = {
                "ok": True, "kind": "industry",
                "mode": "range" if range_mode else "auto",
                "start": start, "end": end,
                "actual_start": actual_start, "actual_end": actual_end,
                "asof": bench[-1].get("date"),
                "bench": {"close": bench[-1]["close"], "pct": bench_pct},
                "sectors": items, "strong": strong, "strong_count": len(strong),
                "source": "ths", "criterion": criterion,
                "note": "同花顺行业指数 · 本地缓存 · 每日后台更新",
            }
            _industry_strength_cache[cache_key] = {"ts": now, "data": data}
            return jsonify(data)
        except Exception as exc:  # noqa: BLE001
            return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/industry_strength")
def api_industry_strength():
    """行业/概念板块 vs 上证：用成分股样本估算 20日/60日超额（缓存 6 小时）。"""
    kind = request.args.get("kind", "industry")
    if kind not in ("industry", "concept"):
        return jsonify({"ok": False, "error": "kind 参数错误"}), 400
    try:
        start = _parse_date_arg("start", "起始日期")
        end = _parse_date_arg("end", "结束日期")
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if start and end and end < start:
        return jsonify({"ok": False, "error": "结束日期不能早于起始日期"}), 400
    range_mode = bool(start or end)
    cache_key = kind + ":" + (start or "-") + ":" + (end or "-")
    now = time.time()
    if kind == "industry":
        return _industry_strength_from_ths(start, end, range_mode, cache_key, now)
    cached = _industry_strength_cache.get(cache_key)
    if cached and now - cached["ts"] < 21600:
        return jsonify(cached["data"])

    with _industry_strength_lock:
        cached = _industry_strength_cache.get(cache_key)
        if cached and now - cached["ts"] < 21600:
            return jsonify(cached["data"])
        try:
            bench = _index_rows(260)
            if len(bench) < 62:
                raise RuntimeError("上证指数K线不足")
            boards = get_boards(kind)
            if not boards:
                raise RuntimeError("板块列表不可用")
            picks_n = 8 if kind == "industry" else 6

            rows_need = 90 if not range_mode else 480

            def stock_rows(code):
                ts = time.time()
                cache_k = (code, rows_need)
                with _strength_kline_lock:
                    hit = _strength_kline_cache.get(cache_k)
                if hit and ts - hit[0] < 21600:
                    return hit[1]
                rows = None
                try:
                    rows = fetch_kline_tencent(code, count=rows_need)
                except Exception:
                    try:
                        rows = fetch_kline_sina(code, count=rows_need)
                    except Exception:
                        rows = None
                if rows:
                    with _strength_kline_lock:
                        _strength_kline_cache[cache_k] = (ts, rows)
                return rows

            def job(board):
                try:
                    stocks = fetch_sector_stocks(
                        board["node"], board.get("count") or 0)
                    picks = sorted(stocks, key=lambda s: s.get("amount") or 0,
                                   reverse=True)[:picks_n]
                    e20, e60, erng = [], [], []
                    for s in picks:
                        rows = stock_rows(s["code"])
                        if not rows:
                            continue
                        if range_mode:
                            v, _, _ = _series_range_excess(
                                rows, bench, start, end)
                            if v is not None:
                                erng.append(v)
                        else:
                            v20 = _series_excess(rows, bench, 20)
                            v60 = _series_excess(rows, bench, 60)
                            if v20 is not None:
                                e20.append(v20)
                            if v60 is not None:
                                e60.append(v60)
                    item = {
                        "name": board["name"],
                        "code": board.get("node"),
                        "count": board.get("count"),
                        "pct": board.get("pct"),
                    }
                    if range_mode:
                        if not erng:
                            return None
                        item["excess"] = sum(erng) / len(erng)
                        item["sampled"] = len(erng)
                    else:
                        if not e20:
                            return None
                        item["excess20"] = sum(e20) / len(e20)
                        item["excess60"] = (sum(e60) / len(e60)) if e60 else None
                        item["sampled"] = len(e20)
                    return item
                except Exception:
                    return None

            workers = 10 if kind == "concept" else 8
            with ThreadPoolExecutor(max_workers=workers) as pool:
                items = [x for x in pool.map(job, boards) if x]
            actual_start = actual_end = None
            if range_mode:
                dates = [str(r.get("date"))[:10] for r in bench if r.get("date")]
                actual_start, actual_end = _range_bounds(dates, start, end)
                if actual_start is None:
                    raise RuntimeError("上证指数K线不覆盖所选区间")
                items.sort(key=lambda x: x["excess"], reverse=True)
                strong = [x for x in items if x["excess"] > 0]
            else:
                items.sort(key=lambda x: x["excess20"], reverse=True)
                strong = [x for x in items if x["excess20"] > 0]
            bench_pct = None
            if len(bench) >= 2 and bench[-2].get("close"):
                bench_pct = round((bench[-1]["close"] / bench[-2]["close"] - 1) * 100, 2)
            label = "行业板块" if kind == "industry" else "概念板块"
            if range_mode:
                criterion = ("成分股样本区间超额 > 0（"
                             + actual_start + " → " + actual_end + "）")
            else:
                criterion = "成分股样本20日平均超额 > 0"
            data = {
                "ok": True,
                "kind": kind,
                "mode": "range" if range_mode else "auto",
                "start": start,
                "end": end,
                "actual_start": actual_start,
                "actual_end": actual_end,
                "asof": bench[-1].get("date"),
                "bench": {"close": bench[-1]["close"], "pct": bench_pct},
                "sectors": items,
                "strong": strong,
                "strong_count": len(strong),
                "source": "sina",
                "criterion": criterion,
                "note": "新浪" + label + "·按成交额前" + str(picks_n) + "只成分股等权估算，缓存6小时",
            }
            _industry_strength_cache[cache_key] = {"ts": now, "data": data}
            return jsonify(data)
        except Exception as exc:  # noqa: BLE001
            return jsonify({"ok": False, "error": str(exc)}), 500


def _board_index_series(board, kind):
    """板块指数序列：申万官方 → 同花顺 → 成分股等权合成。"""
    source = board.get("source")
    if source == "sw":
        try:
            return fetch_sw_index(board), "申万官方指数", False
        except Exception:
            pass
    elif source == "ths":
        try:
            if kind == "industry":
                _ensure_ths_index_today(board)
                return _read_ths_index_series(board), "同花顺行业指数（本地缓存）", False
            return fetch_ths_index(board), "同花顺板块指数", False
        except Exception:
            pass
    else:
        matched = _match_ths_concept(board["name"]) if kind == "concept" else None
        if matched:
            try:
                return fetch_ths_index(matched), "同花顺概念指数（同名）", False
            except Exception:
                pass
    series = get_synthetic_index(
        board, fetch_board_stocks(board),
        limit=30 if kind == "industry" else 80, ttl=21600)
    return series, "成分股等权指数（合成）", True


_stock_strength_cache = {}   # "kind:name" -> (timestamp, data)
_stock_strength_lock = threading.Lock()
_stock_strength_locks = {}   # 每个板块一把锁，允许不同板块并行计算
_STOCK_STRENGTH_LIMIT = 80


@app.route("/api/sector_relative_stocks")
def api_sector_relative_stocks():
    """板块成分股 vs 板块指数：只返回 20 日收益跑赢板块的个股。"""
    kind = request.args.get("kind", "industry")
    name = (request.args.get("name") or "").strip()
    if kind not in ("industry", "concept"):
        return jsonify({"ok": False, "error": "kind 参数错误"}), 400
    if not name:
        return jsonify({"ok": False, "error": "请输入板块名称"}), 400
    try:
        start = _parse_date_arg("start", "起始日期")
        end = _parse_date_arg("end", "结束日期")
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if start and end and end < start:
        return jsonify({"ok": False, "error": "结束日期不能早于起始日期"}), 400
    range_mode = bool(start or end)
    try:
        limit = int(request.args.get("limit") or _STOCK_STRENGTH_LIMIT)
    except ValueError:
        limit = _STOCK_STRENGTH_LIMIT
    limit = max(5, min(limit, _STOCK_STRENGTH_LIMIT))
    try:
        board, _ = _find_board(kind, name)
        if board is None:
            return jsonify({"ok": False,
                            "error": "没有找到板块「{}」".format(name)}), 404

        key = (kind + ":" + board["name"] + ":" + str(limit) + ":"
               + (start or "-") + ":" + (end or "-"))
        ttl = 21600 if range_mode else 600
        now = time.time()
        cached = _stock_strength_cache.get(key)
        if cached and now - cached[0] < ttl:
            return jsonify(cached[1])

        sector_lock = _stock_strength_locks.setdefault(key, threading.Lock())
        with sector_lock:
            cached = _stock_strength_cache.get(key)
            if cached and now - cached[0] < ttl:
                return jsonify(cached[1])

            series, label, synthetic = _board_index_series(board, kind)
            actual_start = actual_end = None
            if range_mode and series:
                dates = [str(r.get("date"))[:10] for r in series if r.get("date")]
                actual_start, actual_end = _range_bounds(dates, start, end)
            if range_mode and actual_start is None:
                data = {"ok": True, "board": board["name"], "label": label,
                        "synthetic": synthetic, "strong": [], "computed": 0,
                        "mode": "range", "start": start, "end": end,
                        "actual_start": None, "actual_end": None,
                        "note": "板块K线不覆盖所选区间，请选择更近的区间"}
            elif not series or len(series) < 22:
                data = {"ok": True, "board": board["name"], "label": label,
                        "strong": [], "computed": 0,
                        "note": "板块K线不足，无法比较"}
            else:
                stocks = fetch_board_stocks(board)
                total = len(stocks)
                picks = sorted(stocks, key=lambda s: s.get("amount") or 0,
                               reverse=True)[:limit]

                rows_need = 45 if not range_mode else 480

                def job(stock):
                    rows = []
                    try:
                        rows = fetch_kline_tencent(stock["code"], count=rows_need)
                    except Exception:
                        try:
                            rows = fetch_kline_sina(stock["code"], count=rows_need)
                        except Exception:
                            return None
                    item = {
                        "code": stock["code"],
                        "name": stock.get("name"),
                        "price": stock.get("price"),
                        "pct": stock.get("pct"),
                        "amount": stock.get("amount"),
                    }
                    if range_mode:
                        excess, _, _ = _series_range_excess(
                            rows, series, start, end)
                        if excess is None:
                            return None
                        item["excess"] = excess
                    else:
                        e20 = _series_excess(rows, series, 20)
                        if e20 is None:
                            return None
                        item["excess20"] = e20
                    return item

                with ThreadPoolExecutor(max_workers=10) as pool:
                    results = [x for x in pool.map(job, picks) if x]
                if range_mode:
                    strong = [x for x in results if x["excess"] > 0]
                    strong.sort(key=lambda x: x["excess"], reverse=True)
                    criterion = ("个股区间收益 − 板块区间收益 > 0（"
                                 + str(actual_start) + " → "
                                 + str(actual_end) + "）")
                else:
                    strong = [x for x in results if x["excess20"] > 0]
                    strong.sort(key=lambda x: x["excess20"], reverse=True)
                    criterion = "个股20日收益 − 板块20日收益 > 0"
                data = {
                    "ok": True,
                    "board": board["name"],
                    "label": label,
                    "synthetic": synthetic,
                    "mode": "range" if range_mode else "auto",
                    "start": start,
                    "end": end,
                    "actual_start": actual_start,
                    "actual_end": actual_end,
                    "computed": len(results),
                    "strong": strong,
                    "criterion": criterion,
                    "note": ("板块共 {} 只，按成交额取前 {} 只计算".format(total, len(picks))
                             if total > len(picks) else ""),
                }
            _stock_strength_cache[key] = (now, data)
            return jsonify(data)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(exc)}), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
