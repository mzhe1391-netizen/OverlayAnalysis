#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
威科夫第7章 · 大盘-板块-个股相对强弱选股引擎 v0.1

依据：
  - 技能：wyckoff-relative-strength（《擒庄秘籍》第7章提炼）
  - 规格：wyckoff_strategy/参数草案_v0.md（仓库内）

做什么：
  日线收盘后，按“上证指数 → 申万一级行业 → 个股”三层比较，输出当日多头候选、
  板块强弱排名和“需求耗尽”市场风险评分。

不做什么（v0.1 边界）：
  - 不含回测、不含下单；
  - 止损方案（结构/固定/ATR）待定，未实现；
  - 抗压/跟涨阈值默认取草案建议值（+2pp / 60%），标记【待定】，可 CLI 覆盖。

用法：
  python wyckoff_relative_strength.py scan                      # 最新交易日扫描
  python wyckoff_relative_strength.py scan --date 2026-11-19
  python wyckoff_relative_strength.py scan --top-sectors 5 --max-per-sector 30 --top-stocks 10
  python wyckoff_relative_strength.py scan --relax-support      # 不要求高支撑（放宽）
  python wyckoff_relative_strength.py scan --allow-laggards     # 允许滞后股按吸筹条件入选
  python wyckoff_relative_strength.py sectors                   # 只看板块强弱
  python wyckoff_relative_strength.py selftest                  # 离线算法自检

数据源（国内可用优先）：
  - 上证指数：新浪 stock_zh_index_daily(sh000001)，失败回退东财
  - 申万行业：申万宏源 index_hist_sw / index_component_sw / sw_index_first_info
  - 个股日线：新浪 stock_zh_a_daily(hfq) → 腾讯 stock_zh_a_hist_tx(hfq) → 东财 stock_zh_a_hist(hfq)
  - 本地缓存：cache/ 目录，--refresh 强制刷新

免责声明：仅供学习与研究，不构成投资建议。
"""

from __future__ import annotations

import argparse
import sys
import time
import warnings
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# Windows 控制台/被其他程序调用时统一 UTF-8，避免 ✓/✘、中文输出报 GBK 编码错误
try:
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

BASE_DIR = Path(__file__).resolve().parent
# 脚本可能放在 stock_web 根目录，也可能待在 wyckoff_strategy/ 里。
# cache/output 始终跟随 wyckoff_strategy 目录，搬动后不丢缓存、不产生第二份。
_SUB_DIR = BASE_DIR / "wyckoff_strategy"
STRATEGY_DIR = _SUB_DIR if _SUB_DIR.is_dir() else BASE_DIR
CACHE_DIR = STRATEGY_DIR / "cache"
OUTPUT_DIR = STRATEGY_DIR / "output"

pd.set_option("display.unicode.east_asian_width", True)
pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 60)


# =============================================================================
# 配置（全部来自参数草案；【待定】项用 suggested 默认值）
# =============================================================================

@dataclass
class Config:
    # --- P1 抗压 / 跟涨（60日窗口，5日非重叠采样） ---
    rs_window: int = 60                  # P1-1 强弱观察窗口（交易日）
    seg_len: int = 5                     # 5日收益采样步长
    down_threshold: float = -0.02        # P1-2 大盘下跌段：5日收益 ≤ -2%
    up_threshold: float = 0.02           # 大盘上涨段：5日收益 ≥ +2%
    min_down_segments: int = 3           # P1-5 至少 3 个下跌段
    min_down_excess: float = 0.02        # P1-3 【待定】抗压超额 ≥ +2pp
    min_down_win: float = 0.60           # P1-4 【待定】抗压胜率 ≥ 60%
    min_up_excess: float = 0.02          # P1-6 【待定】跟涨超额 ≥ +2pp
    min_up_win: float = 0.60             # P1-6 【待定】跟涨胜率 ≥ 60%

    # --- P2 高支撑 ---
    support_lookback: int = 40           # P2-1 个股参考低点：过去40日最低收盘
    breakdown_lookback: int = 20         # P2-2 大盘破位：跌破过去20日最低收盘
    hs_tolerance: float = 0.01           # P2-3 高支撑容差 1%
    hs_confirm_days: int = 3             # P2-4 破位后3个交易日内确认
    hs_valid_days: int = 10              # P2-5 成立后10个交易日内有效
    normal_pullback_ratio: float = 0.618 # P2-6 【待定】回调 ≤ 前波 61.8%
    require_high_support: bool = True    # 入场是否必须高支撑
    require_normal_pullback: bool = False

    # --- P3 板块强度 ---
    sector_rank_days: int = 20           # P3-1 板块20日超额排名
    sector_confirm_days: int = 60        # P3-1 板块60日超额 > 0 确认
    top_sector_count: int = 10           # P3-2 前1/3（31个约前10）

    # --- P4 吸筹量能（只用于滞后股） ---
    absorb_window: int = 20              # P4-1 横盘窗口
    absorb_max_range: float = 0.10       # P4-2 横盘幅度 ≤10%
    absorb_vol_ratio: float = 0.85       # P4-3 下跌日均额/上涨日均额 ≤0.85
    breakout_vol_mult: float = 1.5       # P4-4 突破日额 ≥ 20日均额×1.5
    allow_laggards: bool = False         # P4-5 【待定】是否允许滞后股半仓介入

    # --- 股票池过滤 ---
    min_amount_20d: float = 1e8          # D6 20日均成交额 ≥ 1亿元
    min_history_days: int = 120          # D6 上市 < 120 日剔除
    max_per_sector: int = 40             # 每个板块最多取权重前 N 只（控制请求量）
    top_stocks: int = 20                 # 输出候选数

    # --- 数据 ---
    lookback_calendar_days: int = 400    # 拉取历史（覆盖 ~250 个交易日）


# =============================================================================
# 通用工具
# =============================================================================

def _ak():
    import akshare as ak
    return ak


def _retry(fn: Callable[[], pd.DataFrame], tries: int = 3, delay: float = 0.8) -> pd.DataFrame:
    last: Optional[Exception] = None
    for i in range(tries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(delay * (i + 1))
    raise last  # type: ignore[misc]


def _norm_kline(df: pd.DataFrame) -> pd.DataFrame:
    """统一成 date/open/high/low/close/volume/amount（英文字段）。"""
    rename = {
        "日期": "date", "开盘": "open", "收盘": "close", "最高": "high",
        "最低": "low", "成交量": "volume", "成交额": "amount",
    }
    df = df.rename(columns=rename).copy()
    keep = [c for c in ["date", "open", "high", "low", "close", "volume", "amount"] if c in df.columns]
    df = df[keep]
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    for c in keep[1:]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["date", "close"]).sort_values("date").drop_duplicates("date")
    return df.reset_index(drop=True)


def _cache_file(name: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / name


def _read_csv(path: Path) -> Optional[pd.DataFrame]:
    if not path.exists():
        return None
    try:
        df = pd.read_csv(path)
    except Exception:  # noqa: BLE001
        return None
    if df.empty:
        return None
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
    return df


def _save_csv(df: pd.DataFrame, path: Path) -> None:
    df.to_csv(path, index=False, encoding="utf-8-sig")


def _pct(series: pd.Series, n: int) -> float:
    s = pd.to_numeric(series, errors="coerce").dropna()
    if len(s) <= n or s.iloc[-1 - n] == 0:
        return np.nan
    return float(s.iloc[-1] / s.iloc[-1 - n] - 1.0)


def _ret_n(arr: np.ndarray, n: int) -> float:
    a = np.asarray(arr, dtype=float)
    if len(a) <= n or a[-1 - n] == 0 or not np.isfinite(a[-1 - n]):
        return np.nan
    return float(a[-1] / a[-1 - n] - 1.0)


def _fmt_pct(x: float, digits: int = 1) -> str:
    return "-" if x is None or not np.isfinite(x) else f"{x * 100:.{digits}f}%"


def _jsonable(v):
    """把 numpy / NaN / Timestamp 转成 JSON 友好的值。"""
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.floating):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, float):
        return None if not np.isfinite(v) else v
    if isinstance(v, pd.Timestamp):
        return str(v.date())
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


# =============================================================================
# 数据获取
# =============================================================================

def fetch_benchmark(asof: pd.Timestamp, refresh: bool = False) -> pd.DataFrame:
    """上证指数日线（新浪优先，东财回退）。"""
    path = _cache_file("bench_sh000001.csv")
    if not refresh:
        cached = _read_csv(path)
        if cached is not None and cached["date"].max() >= asof:
            return cached[cached["date"] <= asof].reset_index(drop=True)
    ak = _ak()
    df: Optional[pd.DataFrame] = None
    try:
        df = _norm_kline(_retry(lambda: ak.stock_zh_index_daily(symbol="sh000001")))
    except Exception:  # noqa: BLE001
        df = None
    if df is None or df.empty:
        df = _norm_kline(_retry(lambda: ak.index_zh_a_hist(
            symbol="000001", period="daily", start_date="19900101",
            end_date=asof.strftime("%Y%m%d"))))
    df = df[df["date"] <= asof].reset_index(drop=True)
    _save_csv(df, path)
    return df


def fetch_industries(refresh: bool = False) -> pd.DataFrame:
    """申万一级行业列表：code / name。"""
    path = _cache_file("sw_industries.csv")
    if not refresh:
        cached = _read_csv(path)
        if cached is not None and len(cached) >= 20:
            cached["code"] = cached["code"].astype(str).str.zfill(6)
            return cached
    ak = _ak()
    raw = _retry(lambda: ak.sw_index_first_info())
    df = pd.DataFrame({
        "code": raw["行业代码"].astype(str).str.replace(".SI", "", regex=False).str.zfill(6),
        "name": raw["行业名称"].astype(str),
    })
    _save_csv(df, path)
    return df


def fetch_sector_history(code: str, start: pd.Timestamp, end: pd.Timestamp,
                         refresh: bool =False) -> pd.DataFrame:
    """申万行业指数日线。"""
    path = _cache_file(f"sw_{code}.csv")
    if not refresh:
        cached = _read_csv(path)
        if cached is not None and cached["date"].min() <= start and cached["date"].max() >= end:
            return cached[(cached["date"] >= start) & (cached["date"] <= end)].reset_index(drop=True)
    ak = _ak()
    full = _norm_kline(_retry(lambda: ak.index_hist_sw(symbol=code, period="day")))
    if full.empty:
        raise RuntimeError("empty sector history")
    _save_csv(full, path)
    return full[(full["date"] >= start) & (full["date"] <= end)].reset_index(drop=True)


def fetch_components(code: str, refresh: bool = False) -> pd.DataFrame:
    """申万行业成分股：code / name / weight。"""
    path = _cache_file(f"comp_{code}.csv")
    if not refresh:
        cached = _read_csv(path)
        if cached is not None and len(cached) > 0:
            cached["code"] = cached["code"].astype(str).str.zfill(6)
            return cached
    ak = _ak()
    raw = _retry(lambda: ak.index_component_sw(symbol=code))
    df = pd.DataFrame({
        "code": raw["证券代码"].astype(str).str.zfill(6),
        "name": raw["证券名称"].astype(str),
        "weight": pd.to_numeric(raw["最新权重"], errors="coerce"),
    }).dropna(subset=["code"])
    _save_csv(df, path)
    return df


def _exchange_prefix(code: str) -> Optional[str]:
    if code.startswith("6"):
        return "sh"
    if code.startswith(("0", "3")):
        return "sz"
    return None  # 北交所 4/8/9 开头，剔除


def fetch_stock(code: str, start: pd.Timestamp, end: pd.Timestamp,
                refresh: bool = False) -> tuple[pd.DataFrame, str, bool]:
    """个股后复权日线。返回 (df, source, amount_is_yuan)。"""
    path = _cache_file(f"stock_{code}.csv")
    if not refresh:
        cached = _read_csv(path)
        if cached is not None and cached["date"].min() <= start and cached["date"].max() >= end:
            src = str(cached["_source"].iloc[-1]) if "_source" in cached.columns else "cache"
            amount_yuan = bool(cached["_amount_yuan"].iloc[-1]) if "_amount_yuan" in cached.columns else True
            data = cached[(cached["date"] >= start) & (cached["date"] <= end)].reset_index(drop=True)
            return data, src, amount_yuan

    ak = _ak()
    prefix = _exchange_prefix(code)
    if prefix is None:
        raise RuntimeError("BJ stock skipped")
    symbol = prefix + code
    s8, e8 = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    df: Optional[pd.DataFrame] = None
    source = ""
    amount_yuan = True
    try:
        raw = _retry(lambda: ak.stock_zh_a_daily(symbol=symbol, start_date=s8, end_date=e8, adjust="hfq"))
        df = _norm_kline(raw)
        source = "sina"
    except Exception:  # noqa: BLE001
        df = None
    if df is None or df.empty:
        try:
            raw = _retry(lambda: ak.stock_zh_a_hist_tx(symbol=symbol, start_date=s8, end_date=e8, adjust="hfq"))
            df = _norm_kline(raw)
            source = "tencent"
            amount_yuan = False  # 腾讯 amount 列为量，不当作成交额
        except Exception:  # noqa: BLE001
            df = None
    if df is None or df.empty:
        raw = _retry(lambda: ak.stock_zh_a_hist(
            symbol=code, period="daily", start_date=s8, end_date=e8, adjust="hfq"))
        df = _norm_kline(raw)
        source = "eastmoney"
        amount_yuan = True

    df = df[(df["date"] >= start) & (df["date"] <= end)].reset_index(drop=True)
    if df.empty:
        return df, source, amount_yuan
    save = df.copy()
    save["_source"] = source
    save["_amount_yuan"] = amount_yuan
    _save_csv(save, path)
    return df, source, amount_yuan


# =============================================================================
# 算法：相对强弱、高支撑、吸筹、板块、需求耗尽
# =============================================================================

def segment_stats(s_close: np.ndarray, b_close: np.ndarray, cfg: Config) -> dict:
    """P1：60日窗口、每5个交易日采样一次的 5日收益，统计抗压/跟涨。"""
    s = np.asarray(s_close, dtype=float)
    b = np.asarray(b_close, dtype=float)
    downs: list[float] = []
    ups: list[float] = []
    last = len(b) - 1
    for k in range(0, cfg.rs_window, cfg.seg_len):
        t = last - k
        if t - cfg.seg_len < 0:
            break
        if b[t - cfg.seg_len] == 0 or s[t - cfg.seg_len] == 0:
            continue
        rb = b[t] / b[t - cfg.seg_len] - 1.0
        rs = s[t] / s[t - cfg.seg_len] - 1.0
        exc = rs - rb
        if rb <= cfg.down_threshold:
            downs.append(exc)
        elif rb >= cfg.up_threshold:
            ups.append(exc)
    return {
        "n_down": len(downs),
        "n_up": len(ups),
        "down_mean": float(np.mean(downs)) if downs else np.nan,
        "down_win": float(np.mean([x > 0 for x in downs])) if downs else np.nan,
        "up_mean": float(np.mean(ups)) if ups else np.nan,
        "up_win": float(np.mean([x > 0 for x in ups])) if ups else np.nan,
    }


def high_support_state(aligned: pd.DataFrame, cfg: Config) -> dict:
    """
    P2：大盘跌破过去20日最低收盘时，个股是否在破位后 3 日内
    始终高于自身过去40日最低收盘 × (1-容差)。
    """
    out = {"active": False, "breakdown_date": "", "support": np.nan, "days_since": np.nan}
    n = len(aligned)
    if n < cfg.support_lookback + cfg.breakdown_lookback + 2:
        return out
    s = aligned["s_close"].to_numpy(dtype=float)
    b = aligned["b_close"].to_numpy(dtype=float)
    dates = aligned["date"].to_numpy()
    best_tb = -1
    best_support = np.nan
    for tb in range(cfg.support_lookback, n):
        prior_min = np.min(b[tb - cfg.breakdown_lookback:tb])
        if not (b[tb] < prior_min):
            continue
        support = float(np.min(s[tb - cfg.support_lookback:tb]))
        end = min(tb + cfg.hs_confirm_days, n)
        if end <= tb:
            continue
        if np.all(s[tb:end] >= support * (1.0 - cfg.hs_tolerance)):
            if tb > best_tb:
                best_tb = tb
                best_support = support
    if best_tb < 0:
        return out
    days_since = n - 1 - best_tb
    out.update({
        "active": days_since <= cfg.hs_valid_days,
        "breakdown_date": str(pd.Timestamp(dates[best_tb]).date()),
        "support": float(best_support),
        "days_since": int(days_since),
    })
    return out


def normal_pullback_ratio(s_close: np.ndarray, cfg: Config) -> tuple[float, bool]:
    """P2-6：当前回撤 / 前一波涨幅（60日视野）。"""
    s = np.asarray(s_close, dtype=float)
    if len(s) < 30:
        return np.nan, False
    seg = s[-60:] if len(s) >= 60 else s
    hi_idx = int(np.argmax(seg))
    if hi_idx == 0:
        return np.nan, True
    low_before = float(np.min(seg[:hi_idx]))
    high = float(seg[hi_idx])
    if high <= low_before:
        return np.nan, True
    dd = (high - float(seg[-1])) / (high - low_before)
    return float(dd), bool(dd <= cfg.normal_pullback_ratio)


def absorption_metrics(stock_df: pd.DataFrame, cfg: Config, amount_yuan: bool) -> dict:
    """P4：横盘幅度、涨跌日量比、突破放量（用于滞后股）。"""
    out = {"range_pct": np.nan, "vol_ratio": np.nan, "breakout": False,
           "avg_amount": np.nan, "amount_yuan": amount_yuan}
    win = cfg.absorb_window
    df = stock_df.tail(win + 1).reset_index(drop=True)
    if len(df) < win + 1:
        return out
    today = df.iloc[-1]
    prior = df.iloc[:-1].copy()
    prior20 = df.iloc[-win - 1:-1] if len(df) >= win + 1 else df.iloc[:-1]
    if prior20["low"].min() > 0:
        out["range_pct"] = float((prior20["high"].max() - prior20["low"].min()) / prior20["low"].min())
    chg = df["close"].pct_change()
    amt = df.get("amount")
    if amt is not None:
        up = amt[(chg > 0) & amt.notna()]
        dn = amt[(chg < 0) & amt.notna()]
        if len(up) and len(dn) and up.mean() > 0:
            out["vol_ratio"] = float(dn.mean() / up.mean())
        out["avg_amount"] = float(prior20["amount"].mean()) if prior20["amount"].notna().any() else np.nan
        if np.isfinite(out["avg_amount"]) and out["avg_amount"] > 0 and today["amount"] == today["amount"]:
            prior_high = float(prior20["high"].max())
            out["breakout"] = bool(today["close"] > prior_high and
                                   today["amount"] >= prior20["amount"].mean() * cfg.breakout_vol_mult)
    return out


def sector_metrics(sector_df: pd.DataFrame, bench: pd.DataFrame, cfg: Config) -> dict:
    merged = pd.merge(
        sector_df[["date", "close"]].rename(columns={"close": "sec_close"}),
        bench[["date", "close"]].rename(columns={"close": "b_close"}),
        on="date", how="inner",
    ).dropna().reset_index(drop=True)
    r20 = _pct(merged["sec_close"], cfg.sector_rank_days) - _pct(merged["b_close"], cfg.sector_rank_days)
    r60 = _pct(merged["sec_close"], cfg.sector_confirm_days) - _pct(merged["b_close"], cfg.sector_confirm_days)
    r5 = _pct(merged["sec_close"], 5) - _pct(merged["b_close"], 5)
    return {
        "r20_excess": r20, "r60_excess": r60, "r5_excess": r5,
        "sec_20d": _pct(merged["sec_close"], cfg.sector_rank_days),
        "b_20d": _pct(merged["b_close"], cfg.sector_rank_days),
    }


def bench_state(bench: pd.DataFrame) -> str:
    c = bench["close"]
    if len(c) < 60:
        return "数据不足"
    ma20 = c.tail(20).mean()
    ma60 = c.tail(60).mean()
    last = c.iloc[-1]
    if last > ma20 > ma60:
        return "上涨"
    if last < ma20 < ma60:
        return "下跌"
    return "震荡"


def market_exhaustion(bench: pd.DataFrame, sector_table: pd.DataFrame,
                      stock_rows: list[dict], cfg: Config) -> dict:
    """
    P5 需求耗尽模板（4 个可计算代理，样本为本次已抓取的板块成分股，非全A，属近似）。
    S1 拉升迟钝 / S2 反弹失败 / S3 领涨降级 / S4 龙头不跟
    """
    details = {"S1": False, "S2": False, "S3": False, "S4": False, "notes": []}
    b5 = _pct(bench["close"], 5)
    b20 = _pct(bench["close"], 20)
    details["bench_r5"] = b5
    details["bench_r20"] = b20

    # S1：最近指数5日涨幅≥2%，而样本个股5日超额中位数<0
    if stock_rows and np.isfinite(b5) and b5 >= cfg.up_threshold:
        vals = [r["exc5"] for r in stock_rows if np.isfinite(r["exc5"])]
        if vals:
            med5 = float(np.median(vals))
            details["S1_median_exc5"] = med5
            details["S1"] = bool(med5 < 0)

    # S2：反弹高点低于前20日摆动高点，且收盘跌破反弹起点（近似）
    c = bench["close"].to_numpy(dtype=float)
    if len(c) >= 40:
        tail = c[-30:]
        low_idx = int(np.argmin(tail))
        start_price = float(tail[low_idx])
        after = tail[low_idx + 1:]
        prior = c[-50:-30] if len(c) >= 50 else c[:-30]
        if len(after) and len(prior):
            rebound_high = float(np.max(after))
            prior_high = float(np.max(prior))
            details["S2"] = bool(rebound_high < prior_high and c[-1] < start_price)
            details["S2_detail"] = f"反弹高点 {rebound_high:.2f} vs 前高 {prior_high:.2f}"

    # S3：前25%强势板块5日超额均值<0，同时后25%弱势板块5日超额均值>0
    if len(sector_table) >= 8:
        st = sector_table.sort_values("r20_excess", ascending=False)
        q = max(1, len(st) // 4)
        top_mean = float(st.head(q)["r5_excess"].mean())
        bot_mean = float(st.tail(q)["r5_excess"].mean())
        details["S3_top5"], details["S3_bot5"] = top_mean, bot_mean
        details["S3"] = bool(top_mean < 0 < bot_mean)

    # S4：20日强度前10%个股，5日超额均值<0，而同期指数5日涨≥2%
    if stock_rows and np.isfinite(b5) and b5 >= cfg.up_threshold:
        ranked = sorted(stock_rows, key=lambda r: r["exc20"] if np.isfinite(r["exc20"]) else -9e9,
                        reverse=True)
        k = max(1, int(len(ranked) * 0.10))
        vals = [r["exc5"] for r in ranked[:k] if np.isfinite(r["exc5"])]
        if vals:
            top_exc5 = float(np.mean(vals))
            details["S4_top_exc5"] = top_exc5
            details["S4"] = bool(top_exc5 < 0)

    score = int(sum(bool(details[k]) for k in ("S1", "S2", "S3", "S4")))
    details["score"] = score
    if score >= 3:
        details["action"] = "不开新多"
    elif score == 2:
        details["action"] = "新开仓位减半"
    else:
        details["action"] = "正常"
    return details


# =============================================================================
# 扫描主流程
# =============================================================================

def _build_sector_table(industries: pd.DataFrame, start: pd.Timestamp,
                        asof: pd.Timestamp, cfg: Config, refresh: bool) -> pd.DataFrame:
    rows = []
    for _, ind in industries.iterrows():
        code, name = str(ind["code"]), str(ind["name"])
        try:
            sdf = fetch_sector_history(code, start, asof, refresh)
            if len(sdf) < cfg.sector_confirm_days + 1:
                continue
            met = sector_metrics(sdf, _BENCH_CTX["bench"], cfg)
            rows.append({"code": code, "name": name, **met})
        except Exception as exc:  # noqa: BLE001
            print(f"  [warn] 板块 {code} {name} 数据失败：{type(exc).__name__}", file=sys.stderr)
    if not rows:
        raise RuntimeError("所有申万行业指数均获取失败")
    table = pd.DataFrame(rows)
    table["rank"] = table["r20_excess"].rank(ascending=False, method="min").astype(int)
    table = table.sort_values("rank").reset_index(drop=True)
    return table


_BENCH_CTX: dict = {}


def _bench_ctx_init(bench: pd.DataFrame) -> None:
    _BENCH_CTX.clear()
    _BENCH_CTX["bench"] = bench


def cmd_scan(args: argparse.Namespace) -> dict:
    cfg = cfg_from_args(args)
    refresh = args.refresh
    asof = pd.Timestamp(args.date).normalize() if args.date else pd.Timestamp.today().normalize()
    result = {
        "ok": True, "asof": None, "bench": {}, "bench_state": "",
        "sectors": [], "selected": [], "market": {}, "stocks": [],
        "candidates": [], "near_misses": [], "stats": {}, "skipped": {},
        "message": "",
    }

    print("=" * 78)
    print("威科夫相对强弱选股引擎 v0.1  （阈值默认值为草案建议值，【待定】可调）")
    print("=" * 78)

    bench = fetch_benchmark(asof, refresh)
    if bench.empty:
        print("无法获取上证指数数据。")
        result.update(ok=False, message="无法获取上证指数数据")
        return result
    real_asof = bench["date"].max()
    if real_asof < asof:
        print(f"[注] {asof.date()} 无行情，使用最近交易日 {real_asof.date()}")
        asof = real_asof
    start = asof - pd.Timedelta(days=cfg.lookback_calendar_days)
    bench = bench[bench["date"] >= start].reset_index(drop=True)
    _bench_ctx_init(bench)

    result["asof"] = str(asof.date())
    result["bench"] = {
        "close": _jsonable(bench["close"].iloc[-1]),
        "r5": _jsonable(_pct(bench["close"], 5)),
        "r20": _jsonable(_pct(bench["close"], 20)),
    }
    result["bench_state"] = bench_state(bench)

    print(f"信号日期：{asof.date()}  |  上证指数：{bench['close'].iloc[-1]:.2f}"
          f"  |  大盘状态：{bench_state(bench)}")

    # --- 板块 ---
    print("\n[1/3] 获取申万一级行业指数 …")
    industries = fetch_industries(refresh)
    sector_table = _build_sector_table(industries, start, asof, cfg, refresh)

    selected = sector_table[sector_table["r60_excess"] > 0].head(cfg.top_sector_count)
    sel_codes = set(selected["code"].astype(str)) if len(selected) else set()
    result["sectors"] = [
        {"rank": int(r["rank"]), "code": str(r["code"]), "name": str(r["name"]),
         "r20_excess": _jsonable(r["r20_excess"]),
         "r60_excess": _jsonable(r["r60_excess"]),
         "r5_excess": _jsonable(r["r5_excess"]),
         "selected": str(r["code"]) in sel_codes}
        for _, r in sector_table.iterrows()
    ]
    result["selected"] = [str(c) for c in selected["code"].tolist()]
    if selected.empty:
        print("没有板块通过 60 日超额 > 0 的确认，今日无候选。")
        _print_sector_table(sector_table, selected)
        result["message"] = "没有板块通过 60 日超额 > 0 的确认"
        return result
    _print_sector_table(sector_table, selected)

    # --- 成分股 ---
    print(f"\n[2/3] 获取板块成分股（前 {len(selected)} 个强势板块，每板块最多 {cfg.max_per_sector} 只）…")
    universe: list[dict] = []
    seen: set[str] = set()
    for _, sec in selected.iterrows():
        try:
            comps = fetch_components(str(sec["code"]), refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"  [warn] 成分股 {sec['name']} 失败：{type(exc).__name__}", file=sys.stderr)
            continue
        comps = comps.sort_values("weight", ascending=False).head(cfg.max_per_sector)
        for _, row in comps.iterrows():
            code = str(row["code"]).zfill(6)
            name = str(row["name"])
            if code in seen:
                continue
            seen.add(code)
            if "ST" in name.upper() or "退" in name:
                continue
            if _exchange_prefix(code) is None:
                continue
            universe.append({"code": code, "name": name, "sector": sec["name"],
                             "sector_code": str(sec["code"]), "sector_df": None})
    print(f"  候选股票：{len(universe)} 只")

    # --- 个股指标 ---
    print(f"[3/3] 拉取个股日线并计算指标（约 {len(universe)} 次请求，已缓存的可秒回）…")
    stock_rows: list[dict] = []
    skipped = {"no_data": 0, "new": 0, "suspended": 0, "short": 0, "error": 0}
    sector_df_cache: dict[str, pd.DataFrame] = {}
    for idx, item in enumerate(universe, 1):
        code = item["code"]
        sdf, source, amount_yuan = pd.DataFrame(), "", True
        try:
            sdf, source, amount_yuan = fetch_stock(code, start, asof, refresh)
        except Exception:  # noqa: BLE001
            skipped["error"] += 1
            continue
        if sdf.empty:
            skipped["no_data"] += 1
            continue
        if sdf["date"].max() < asof:
            skipped["suspended"] += 1
            continue
        if len(sdf) < cfg.min_history_days:
            skipped["new"] += 1
            continue

        # 以基准交易日历对齐：个股/板块个别缺失日最多前向填充 5 日，
        # 避免内连接丢日期导致 5 日窗口错位。
        cal = bench[["date", "close"]].rename(columns={"close": "b_close"}).reset_index(drop=True)
        cal60 = set(cal["date"].tail(60))
        coverage = float(sdf["date"].isin(cal60).sum()) / max(len(cal60), 1)
        if coverage < 0.90:
            skipped["suspended"] += 1
            continue

        sec_code = item["sector_code"]
        if sec_code not in sector_df_cache:
            sector_df_cache[sec_code] = fetch_sector_history(sec_code, start, asof, refresh)
        sec_df = sector_df_cache[sec_code]

        aligned = pd.merge(
            cal,
            sdf[["date", "close"]].rename(columns={"close": "s_close"}),
            on="date", how="left",
        )
        aligned["s_close"] = aligned["s_close"].ffill(limit=5)
        aligned = pd.merge(
            aligned,
            sec_df[["date", "close"]].rename(columns={"close": "sec_close"}),
            on="date", how="left",
        )
        aligned["sec_close"] = aligned["sec_close"].ffill(limit=5)
        aligned = aligned.dropna(subset=["s_close", "sec_close", "b_close"]).reset_index(drop=True)
        if len(aligned) < cfg.rs_window + cfg.seg_len + 1:
            skipped["short"] += 1
            continue

        seg = segment_stats(aligned["s_close"].to_numpy(), aligned["b_close"].to_numpy(), cfg)
        hs = high_support_state(aligned, cfg)
        p4 = absorption_metrics(sdf, cfg, amount_yuan)
        pullback, pullback_ok = normal_pullback_ratio(aligned["s_close"].to_numpy(), cfg)

        stock_20d = _ret_n(aligned["s_close"].to_numpy(), cfg.sector_rank_days)
        sector_20d = _ret_n(aligned["sec_close"].to_numpy(), cfg.sector_rank_days)
        exc5 = _ret_n(aligned["s_close"].to_numpy(), 5) - _ret_n(aligned["b_close"].to_numpy(), 5)
        exc20 = stock_20d - _ret_n(aligned["b_close"].to_numpy(), 20)

        amount20 = float(pd.to_numeric(sdf["amount"].tail(20), errors="coerce").mean()) if amount_yuan else np.nan
        liquidity_ok = (amount20 >= cfg.min_amount_20d) if amount_yuan else True

        stock_rows.append({
            "code": code,
            "symbol": (_exchange_prefix(code) or "").upper() + code,
            "name": item["name"], "sector": item["sector"],
            "source": source, "amount_yuan": amount_yuan,
            "close": float(sdf["close"].iloc[-1]),
            "stock_20d": stock_20d,
            "sector_20d": sector_20d,
            "exc5": exc5, "exc20": exc20,
            "vs_sector_20d": (stock_20d - sector_20d) if np.isfinite(stock_20d) and np.isfinite(sector_20d) else np.nan,
            "amount20": amount20,
            "liquidity_ok": bool(liquidity_ok),
            "down_mean": seg["down_mean"], "down_win": seg["down_win"], "n_down": seg["n_down"],
            "up_mean": seg["up_mean"], "up_win": seg["up_win"], "n_up": seg["n_up"],
            "high_support": hs["active"], "hs_date": hs["breakdown_date"],
            "hs_support": hs["support"], "hs_days_since": hs["days_since"],
            "pullback_ratio": pullback, "pullback_ok": pullback_ok,
            "p4_range": p4["range_pct"], "p4_vol_ratio": p4["vol_ratio"],
            "p4_breakout": p4["breakout"],
        })
        if idx % 25 == 0:
            print(f"  … 已处理 {idx}/{len(universe)}")

    if not stock_rows:
        print("没有可计算的个股（检查数据源/网络）。")
        result.update(ok=False, message="没有可计算的个股（检查数据源/网络）")
        return result

    # --- 滞后股标记（同板块内 20 日涨幅低于中位数） ---
    by_sector: dict[str, list[dict]] = {}
    for r in stock_rows:
        by_sector.setdefault(r["sector"], []).append(r)
    for _, rows in by_sector.items():
        vals = [x["stock_20d"] for x in rows if np.isfinite(x["stock_20d"])]
        med = float(np.median(vals)) if len(vals) >= 3 else np.nan
        for x in rows:
            x["laggard"] = bool(np.isfinite(x["stock_20d"]) and np.isfinite(med) and x["stock_20d"] < med)

    # --- 资格判定 ---
    for r in stock_rows:
        p1_ok = (
            r["n_down"] >= cfg.min_down_segments
            and np.isfinite(r["down_mean"]) and r["down_mean"] >= cfg.min_down_excess
            and np.isfinite(r["down_win"]) and r["down_win"] >= cfg.min_down_win
            and np.isfinite(r["up_mean"]) and r["up_mean"] >= cfg.min_up_excess
            and np.isfinite(r["up_win"]) and r["up_win"] >= cfg.min_up_win
            and np.isfinite(r["vs_sector_20d"]) and r["vs_sector_20d"] > 0
        )
        p2_ok = r["high_support"] if cfg.require_high_support else True
        p2_ok = p2_ok and (r["pullback_ok"] if cfg.require_normal_pullback else True)
        if r["laggard"]:
            p4_ok = (
                np.isfinite(r["p4_range"]) and r["p4_range"] <= cfg.absorb_max_range
                and np.isfinite(r["p4_vol_ratio"]) and r["p4_vol_ratio"] <= cfg.absorb_vol_ratio
                and r["p4_breakout"]
            )
        else:
            p4_ok = True
        r["p1_ok"], r["p2_ok"], r["p4_ok"] = bool(p1_ok), bool(p2_ok), bool(p4_ok)
        r["eligible"] = bool(
            p1_ok and p2_ok and p4_ok and r["liquidity_ok"]
            and (not r["laggard"] or cfg.allow_laggards)
        )
        r["score"] = (r["down_mean"] + r["up_mean"]) if (
            np.isfinite(r["down_mean"]) and np.isfinite(r["up_mean"])) else np.nan

    # --- P5 市场风险评分（样本近似） ---
    me = market_exhaustion(bench, sector_table, stock_rows, cfg)

    # --- 汇总结构化结果（供网页/其他程序调用） ---
    eligible = sorted([r for r in stock_rows if r["eligible"]],
                      key=lambda x: x["score"] if np.isfinite(x["score"]) else -9e9,
                      reverse=True)
    stock_keys = [
        "code", "symbol", "name", "sector", "source", "close", "score",
        "down_mean", "down_win", "n_down", "up_mean", "up_win", "n_up",
        "vs_sector_20d", "stock_20d", "exc5", "exc20", "high_support",
        "hs_date", "hs_support", "hs_days_since", "laggard",
        "p1_ok", "p2_ok", "p4_ok", "liquidity_ok", "eligible",
        "amount20", "p4_range", "p4_vol_ratio", "p4_breakout",
    ]

    def _brief(r, rank):
        d = {k: _jsonable(r.get(k)) for k in stock_keys}
        d["rank"] = rank
        return d

    non_eligible = sorted([r for r in stock_rows if not r["eligible"]],
                          key=lambda x: x["score"] if np.isfinite(x["score"]) else -9e9,
                          reverse=True)
    result["market"] = _jsonable(me)
    result["stocks"] = [_brief(r, i) for i, r in enumerate(
        sorted(stock_rows, key=lambda x: x["score"] if np.isfinite(x["score"]) else -9e9,
               reverse=True)[:200], 1)]
    result["candidates"] = [_brief(r, i) for i, r in enumerate(eligible[: cfg.top_stocks], 1)]
    result["near_misses"] = [_brief(r, i) for i, r in enumerate(non_eligible[:5], 1)]
    result["stats"] = {
        "universe": len(universe),
        "computed": len(stock_rows),
        "p1_pass": int(sum(r["p1_ok"] for r in stock_rows)),
        "high_support": int(sum(r["high_support"] for r in stock_rows)),
        "liquidity": int(sum(r["liquidity_ok"] for r in stock_rows)),
        "eligible": len(eligible),
        "n_up_zero": int(sum(1 for r in stock_rows if r["n_up"] == 0)),
    }
    result["skipped"] = dict(skipped)
    result["message"] = ("扫描完成" if eligible
                         else "今日没有同时满足 P1/P2/P3 的候选")

    # --- 输出 ---
    print("\n" + "-" * 78)
    print("需求耗尽模板（样本近似，4 项各 1 分）：")
    print(f"  S1 拉升迟钝：{'✔' if me['S1'] else '✘'}   "
          f"S2 反弹失败：{'✔' if me['S2'] else '✘'}   "
          f"S3 领涨降级：{'✔' if me['S3'] else '✘'}   "
          f"S4 龙头不跟：{'✔' if me['S4'] else '✘'}")
    print(f"  评分：{me['score']}/4  →  行动：{me['action']}   "
          f"（大盘5日 {_fmt_pct(me.get('bench_r5', np.nan))}，20日 {_fmt_pct(me.get('bench_r20', np.nan))}）")

    eligible = sorted([r for r in stock_rows if r["eligible"]],
                      key=lambda x: x["score"] if np.isfinite(x["score"]) else -9e9,
                      reverse=True)
    print(f"\n候选股：{len(eligible)} 只（P1 通过 {sum(r['p1_ok'] for r in stock_rows)}，"
          f"高支撑 {sum(r['high_support'] for r in stock_rows)}，"
          f"流动性过滤后 {sum(r['liquidity_ok'] for r in stock_rows)}）")
    if skipped:
        print("  跳过统计：" + "，".join(f"{k}={v}" for k, v in skipped.items()))
    if stock_rows and sum(1 for r in stock_rows if r["n_up"] == 0) == len(stock_rows):
        print("  [注] 近60日大盘没有 ≥+2% 的5日上涨段，跟涨条件无法评估，本轮 P1 无法通过；"
              "可等窗口内出现上涨段，或调整 P1 窗口/阈值。")

    if eligible:
        display_cols = [
            ("rank", "排名"), ("code", "代码"), ("name", "名称"), ("sector", "板块"),
            ("close", "收盘"), ("score", "综合分"), ("down_mean", "抗压超额"),
            ("down_win", "抗压胜率"), ("up_mean", "跟涨超额"), ("up_win", "跟涨胜率"),
            ("vs_sector_20d", "强于板块"), ("high_support", "高支撑"),
            ("laggard", "滞后股"),
        ]
        out_rows = []
        for i, r in enumerate(eligible[: cfg.top_stocks], 1):
            row = {"rank": i, "code": r["code"], "name": r["name"], "sector": r["sector"],
                   "close": f"{r['close']:.2f}", "score": _fmt_pct(r["score"], 2),
                   "down_mean": _fmt_pct(r["down_mean"]), "down_win": _fmt_pct(r["down_win"]),
                   "up_mean": _fmt_pct(r["up_mean"]), "up_win": _fmt_pct(r["up_win"]),
                   "vs_sector_20d": _fmt_pct(r["vs_sector_20d"]),
                   "high_support": "是" if r["high_support"] else "否",
                   "laggard": "是" if r["laggard"] else "否"}
            out_rows.append(row)
        disp = pd.DataFrame(out_rows)[[c[0] for c in display_cols]]
        disp.columns = [c[1] for c in display_cols]
        print("\n" + disp.to_string(index=False))
    else:
        print("今日没有同时满足 P1/P2/P3 的候选（阈值较严时可试 --relax-support 或放宽阈值参数）。")

    # 保存 CSV
    if args.out:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = Path(args.out) if Path(args.out).is_absolute() else OUTPUT_DIR / args.out
        flat = pd.DataFrame(stock_rows).drop(columns=["sector_df"], errors="ignore")
        flat.sort_values("score", ascending=False).to_csv(out_path, index=False, encoding="utf-8-sig")
        print(f"\n全部个股指标已保存：{out_path}")

    print("\n提示：抗压/跟涨阈值、回调比例、是否允许滞后股均为【待定】项；"
          "止损方案未实现。仅供研究，不构成投资建议。")
    return result


def _print_sector_table(table: pd.DataFrame, selected: pd.DataFrame) -> None:
    print("\n申万一级行业强弱（20日超额排名）：")
    disp = table.copy()
    sel_codes = set(selected["code"].astype(str)) if len(selected) else set()
    disp["入选"] = disp["code"].astype(str).map(lambda x: "★" if x in sel_codes else "")
    show = disp[["rank", "code", "name", "r20_excess", "r60_excess", "r5_excess", "入选"]].head(31)
    show = show.assign(
        r20_excess=show["r20_excess"].map(lambda x: _fmt_pct(x)),
        r60_excess=show["r60_excess"].map(lambda x: _fmt_pct(x)),
        r5_excess=show["r5_excess"].map(lambda x: _fmt_pct(x)),
    )
    print(show.to_string(index=False))
    if len(selected):
        print("\n入选强势板块：" + "、".join(selected["name"].tolist()))
    else:
        print("\n没有板块满足 60 日超额 > 0 的确认条件。")


def cmd_sectors(args: argparse.Namespace) -> None:
    cfg = cfg_from_args(args)
    asof = pd.Timestamp(args.date).normalize() if args.date else pd.Timestamp.today().normalize()
    bench = fetch_benchmark(asof, args.refresh)
    real_asof = bench["date"].max()
    if real_asof < asof:
        asof = real_asof
    start = asof - pd.Timedelta(days=cfg.lookback_calendar_days)
    bench = bench[bench["date"] >= start].reset_index(drop=True)
    _bench_ctx_init(bench)
    industries = fetch_industries(args.refresh)
    print(f"信号日期：{asof.date()}  |  上证指数：{bench['close'].iloc[-1]:.2f}  |  {bench_state(bench)}")
    table = _build_sector_table(industries, start, asof, cfg, args.refresh)
    selected = table[table["r60_excess"] > 0].head(cfg.top_sector_count)
    _print_sector_table(table, selected)


# =============================================================================
# 自检（不联网）
# =============================================================================

def cmd_selftest(_args: argparse.Namespace) -> None:
    cfg = Config()
    ok = 0

    # 1) 抗压/跟涨：每5个交易日一个块，块收益 -3% / +3% 交替；
    #    个股 -1.5% / +4.5% → 超额 +1.5pp、胜率100%
    blocks = 13
    daily_b, daily_s = [100.0], [100.0]
    for i in range(blocks):
        rb5, rs5 = (-0.03, -0.015) if i % 2 == 0 else (0.03, 0.045)
        db = (1 + rb5) ** (1 / 5) - 1
        ds = (1 + rs5) ** (1 / 5) - 1
        for _ in range(5):
            daily_b.append(daily_b[-1] * (1 + db))
            daily_s.append(daily_s[-1] * (1 + ds))
    seg = segment_stats(np.array(daily_s), np.array(daily_b), cfg)
    assert seg["n_down"] >= cfg.min_down_segments, seg
    assert seg["down_mean"] > 0.01 and seg["down_win"] == 1.0, seg
    assert seg["up_mean"] > 0.01 and seg["up_win"] == 1.0, seg
    print(f"  ✓ 抗压/跟涨统计  down_mean={seg['down_mean']:.3%} "
          f"down_win={seg['down_win']:.0%} up_mean={seg['up_mean']:.3%}")
    ok += 1

    # 2) 高支撑：基准跌破前20日低点，个股守住自身40日支撑
    n = 120
    dates = pd.bdate_range("2026-01-01", periods=n)
    tb = n - 3                               # 破位日：距最新仅 2 个交易日（在10日有效期内）
    bench = np.full(n, 100.0)
    bench[tb:] = 97.0                        # 破位（低于前20日最低100）
    stock_hold = np.full(n, 100.0)           # 守在高支撑
    stock_break = np.full(n, 100.0)
    stock_break[tb:] = 95.0                  # 同一天跌破自身支撑（40日最低=100，容差1%）
    aligned_ok = pd.DataFrame({"date": dates, "s_close": stock_hold, "b_close": bench})
    aligned_bad = pd.DataFrame({"date": dates, "s_close": stock_break, "b_close": bench})
    hs_ok = high_support_state(aligned_ok, cfg)
    hs_bad = high_support_state(aligned_bad, cfg)
    assert hs_ok["active"], hs_ok
    assert not hs_bad["active"], hs_bad
    print(f"  ✓ 高支撑识别  守支撑=active({hs_ok['days_since']}日) / 跌破=inactive")
    ok += 1

    # 3) 吸筹量能：20日窄幅横盘 + 下跌缩量 + 突破放量
    m = 30
    d = pd.bdate_range("2026-01-01", periods=m)
    close = np.full(m, 10.0)
    for i in range(1, m - 1):
        close[i] = 10.0 + (0.05 if i % 2 == 0 else -0.05)
    close[-1] = 10.8                          # 突破前20日高点
    amount = np.full(m, 1000.0)
    amount[[i for i in range(1, m - 1) if close[i] < close[i - 1]]] = 400.0  # 下跌日缩量
    amount[-1] = 3000.0                       # 突破日放量 ≥1.5×均额
    sdf = pd.DataFrame({"date": d, "open": close, "high": close * 1.01,
                        "low": close * 0.99, "close": close, "volume": 1.0, "amount": amount})
    p4 = absorption_metrics(sdf, cfg, amount_yuan=True)
    assert p4["range_pct"] <= cfg.absorb_max_range, p4
    assert p4["vol_ratio"] is not None and p4["vol_ratio"] <= cfg.absorb_vol_ratio, p4
    assert p4["breakout"] is True, p4
    print(f"  ✓ 吸筹量能  range={p4['range_pct']:.2%} vol_ratio={p4['vol_ratio']:.2f} breakout=True")
    ok += 1

    # 4) 板块排名：20日超额高者排前
    dates2 = pd.bdate_range("2026-01-01", periods=80)
    bench_close = np.linspace(100, 110, 80)
    strong = np.linspace(100, 130, 80)
    weak = np.linspace(100, 105, 80)
    bench_df = pd.DataFrame({"date": dates2, "close": bench_close})
    _bench_ctx_init(bench_df)
    met_s = sector_metrics(pd.DataFrame({"date": dates2, "close": strong}), bench_df, cfg)
    met_w = sector_metrics(pd.DataFrame({"date": dates2, "close": weak}), bench_df, cfg)
    assert met_s["r20_excess"] > met_w["r20_excess"], (met_s, met_w)
    print(f"  ✓ 板块强弱  强板块 {met_s['r20_excess']:.2%} > 弱板块 {met_w['r20_excess']:.2%}")
    ok += 1

    print(f"\n自检通过：{ok}/4 组算法测试")


# =============================================================================
# CLI
# =============================================================================

def cfg_from_args(args: argparse.Namespace) -> Config:
    cfg = Config()
    mapping = {
        "window": "rs_window",
        "down_excess": "min_down_excess",
        "down_win": "min_down_win",
        "up_excess": "min_up_excess",
        "up_win": "min_up_win",
        "top_sectors": "top_sector_count",
        "max_per_sector": "max_per_sector",
        "top_stocks": "top_stocks",
        "min_amount": "min_amount_20d",
    }
    for attr, field_name in mapping.items():
        if hasattr(args, attr) and getattr(args, attr) is not None:
            setattr(cfg, field_name, getattr(args, attr))
    if getattr(args, "relax_support", False):
        cfg.require_high_support = False
    if getattr(args, "allow_laggards", False):
        cfg.allow_laggards = True
    if getattr(args, "require_pullback", False):
        cfg.require_normal_pullback = True
    return cfg


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="威科夫第7章 相对强弱选股引擎 v0.1")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--date", help="信号日期 YYYY-MM-DD（默认最近交易日）")
        sp.add_argument("--refresh", action="store_true", help="强制刷新缓存")
        sp.add_argument("--top-sectors", type=int, dest="top_sectors", help="强势板块数量（默认10）")
##这里没有用到
    sp_scan = sub.add_parser("scan", help="扫描当日候选股")  
    add_common(sp_scan)
    sp_scan.add_argument("--max-per-sector", type=int, dest="max_per_sector", help="每板块最多取权重前N只")
    sp_scan.add_argument("--top-stocks", type=int, dest="top_stocks", help="输出候选数")
    sp_scan.add_argument("--window", type=int, help="强弱窗口（交易日，默认60）")
    sp_scan.add_argument("--down-excess", type=float, dest="down_excess", help="抗压超额阈值（默认0.02）")
    sp_scan.add_argument("--down-win", type=float, dest="down_win", help="抗压胜率阈值（默认0.60）")
    sp_scan.add_argument("--up-excess", type=float, dest="up_excess", help="跟涨超额阈值（默认0.02）")
    sp_scan.add_argument("--up-win", type=float, dest="up_win", help="跟涨胜率阈值（默认0.60）")
    sp_scan.add_argument("--min-amount", type=float, dest="min_amount", help="20日均成交额下限（元，默认1e8）")
    sp_scan.add_argument("--relax-support", action="store_true", help="不要求高支撑")
    sp_scan.add_argument("--allow-laggards", action="store_true", help="允许滞后股按吸筹条件入选")
    sp_scan.add_argument("--require-pullback", action="store_true", help="要求回调≤61.8%")
    sp_scan.add_argument("--out", help="保存全部个股指标 CSV（默认目录 output/）")

    sp_sec = sub.add_parser("sectors", help="只看板块强弱")
    add_common(sp_sec)

    sub.add_parser("selftest", help="离线算法自检")

    return p


def main() -> None:
    try:  # Windows 控制台默认 GBK，统一成 UTF-8 避免中文/符号报错
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = build_parser()
    args = parser.parse_args()
    if args.cmd == "scan":
        cmd_scan(args)
    elif args.cmd == "sectors":
        cmd_sectors(args)
    elif args.cmd == "selftest":
        cmd_selftest(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
