# -*- coding: utf-8 -*-
"""量价分析器：读取 cn-stock-data 输出的 K 线 JSON，计算量价指标与信号。

用法:
  python volume_price_analyzer.py --data kline.json --window 20 --recent 10
"""
import argparse
import json
import statistics


def _num(x):
    try:
        v = float(x)
        return v
    except (TypeError, ValueError):
        return None


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _zscore(x, xs):
    if x is None or len(xs) < 2:
        return None
    m = _mean(xs)
    s = statistics.pstdev(xs)
    if not s:
        return None
    return (x - m) / s


def _read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_rows(path):
    obj = json.loads(_read_text(path))
    rows = obj.get("data", []) if isinstance(obj, dict) else obj
    rows = [r for r in rows if _num(r.get("close")) is not None]
    rows.sort(key=lambda r: str(r.get("date", "")))
    return rows


def build_series(rows):
    s = {"date": [], "open": [], "close": [], "high": [], "low": [],
         "volume": [], "amount": [], "turnover": [], "pct": []}
    for r in rows:
        s["date"].append(str(r.get("date", "")))
        for key, col in (("open", "open"), ("close", "close"),
                         ("high", "high"), ("low", "low")):
            s[key].append(_num(r.get(key)))
        s["volume"].append(_num(r.get("volume")))
        s["amount"].append(_num(r.get("amount")))
        s["turnover"].append(_num(r.get("turnover_rate")))
        s["pct"].append(_num(r.get("pct_change")))

    n = len(s["close"])
    for i in range(n):
        if s["pct"][i] is None and i > 0 and s["close"][i - 1]:
            s["pct"][i] = (s["close"][i] / s["close"][i - 1] - 1) * 100
    for i in range(n):
        if s["pct"][i] is None:
            s["pct"][i] = 0.0
    return s


def compute_obv(s):
    obv = [0.0]
    for i in range(1, len(s["close"])):
        v = s["volume"][i] or 0.0
        if s["close"][i] > s["close"][i - 1]:
            obv.append(obv[-1] + v)
        elif s["close"][i] < s["close"][i - 1]:
            obv.append(obv[-1] - v)
        else:
            obv.append(obv[-1])
    return obv


def daily_vwap(s, i):
    """A 股 kline 的 volume 单位通常是手(100股)，amount 单位是元。"""
    amount, volume = s["amount"][i], s["volume"][i]
    if amount and volume:
        vwap = amount / (volume * 100.0)
        low, high = s["low"][i], s["high"][i]
        # 单位异常时退回典型价格
        if low and high and low * 0.8 <= vwap <= high * 1.2:
            return vwap
    if s["high"][i] and s["low"][i] and s["close"][i]:
        return (s["high"][i] + s["low"][i] + s["close"][i]) / 3.0
    return s["close"][i]


def classify_pattern(pct, vol_ratio):
    if pct > 0.3:
        price = "升"
    elif pct < -0.3:
        price = "跌"
    else:
        price = "平"
    if vol_ratio > 1.1:
        vol = "增"
    elif vol_ratio < 0.9:
        vol = "缩"
    else:
        vol = "平"
    return "量{}价{}".format(vol, price)


def analyze(rows, window=20, recent=10):
    s = build_series(rows)
    n = len(s["close"])
    window = min(max(5, window), n)
    recent = min(max(1, recent), n)
    obv = compute_obv(s)

    vol_ma = [None] * n
    for i in range(n):
        prior = [v for v in s["volume"][max(0, i - window):i] if v is not None]
        vol_ma[i] = _mean(prior)

    vwaps = [daily_vwap(s, i) for i in range(n)]
    i = n - 1
    win = s["volume"][max(0, i - window + 1):i + 1]
    win_vol = [v for v in win if v is not None]
    vol_z = _zscore(s["volume"][i], win_vol)
    vr = s["volume"][i] / vol_ma[i] if vol_ma[i] else None

    turns = [t for t in s["turnover"][max(0, i - window + 1):i + 1] if t is not None]
    turnover_z = _zscore(s["turnover"][i], turns)

    w_amount = sum(a for a in s["amount"][max(0, i - window + 1):i + 1] if a)
    w_volume = sum(v for v in s["volume"][max(0, i - window + 1):i + 1] if v)
    cum_vwap = w_amount / (w_volume * 100.0) if w_amount and w_volume else None

    closes = s["close"][max(0, i - window + 1):i + 1]
    highs = [h for h in s["high"][max(0, i - window + 1):i + 1] if h]
    lows = [l for l in s["low"][max(0, i - window + 1):i + 1] if l]
    win_high = max(highs) if highs else None
    win_low = min(lows) if lows else None

    pattern = classify_pattern(s["pct"][i], vr if vr is not None else 1.0)
    recent_patterns = []
    for j in range(max(0, n - recent), n):
        ratio = s["volume"][j] / vol_ma[j] if vol_ma[j] else 1.0
        recent_patterns.append({
            "date": s["date"][j],
            "close": s["close"][j],
            "pct_change": round(s["pct"][j], 2),
            "vr": round(ratio, 2),
            "pattern": classify_pattern(s["pct"][j], ratio),
        })

    anomalies = []
    if vol_z is not None:
        if vol_z >= 3:
            anomalies.append("极端放量：成交量 z={:.1f}，远超窗口均值".format(vol_z))
        elif vol_z >= 2:
            anomalies.append("放量异常：成交量 z={:.1f}".format(vol_z))
        if vol_z <= -1.5:
            anomalies.append("极度缩量：成交量 z={:.1f}".format(vol_z))

    if win_high and win_low and win_high > win_low:
        pos = (s["close"][i] - win_low) / (win_high - win_low)
        if vol_z is not None and vol_z >= 2 and pos >= 0.9:
            anomalies.append("天量天价：巨量出现在窗口高位")
        if vol_z is not None and vol_z <= -1.5 and pos <= 0.1:
            anomalies.append("地量地价：极缩量出现在窗口低位")

    divergence = {"top": False, "bottom": False, "obv_top": False, "obv_bottom": False}
    if n >= 10 and win_high and win_low:
        recent_vol = _mean([v for v in s["volume"][-5:] if v is not None])
        prev_vol = _mean([v for v in s["volume"][-10:-5] if v is not None])
        price_new_high = s["close"][i] >= win_high * 0.999
        price_new_low = s["close"][i] <= win_low * 1.001
        if price_new_high and prev_vol and recent_vol:
            divergence["top"] = recent_vol < prev_vol * 0.95
            divergence["obv_top"] = obv[i] < max(obv[max(0, i - window + 1):i + 1])
        if price_new_low:
            divergence["bottom"] = obv[i] > min(obv[max(0, i - window + 1):i + 1])
            divergence["obv_bottom"] = divergence["bottom"]

    obv_5d = obv[i] - obv[i - 5] if n > 5 else 0.0
    if obv_5d > 0:
        obv_trend = "up"
    elif obv_5d < 0:
        obv_trend = "down"
    else:
        obv_trend = "flat"

    vwap_dev = ((s["close"][i] - cum_vwap) / cum_vwap * 100.0) if cum_vwap else None

    result = {
        "code": rows[i].get("股票代码") or rows[i].get("code"),
        "date": s["date"][i],
        "window": window,
        "close": s["close"][i],
        "pct_change": round(s["pct"][i], 2),
        "indicators": {
            "vwap_window": round(cum_vwap, 3) if cum_vwap else None,
            "close_vs_vwap_pct": round(vwap_dev, 2) if vwap_dev is not None else None,
            "vr": round(vr, 2) if vr is not None else None,
            "volume_zscore": round(vol_z, 2) if vol_z is not None else None,
            "turnover_zscore": round(turnover_z, 2) if turnover_z is not None else None,
            "obv": round(obv[i], 0),
            "obv_5d_delta": round(obv_5d, 0),
            "obv_trend": obv_trend,
        },
        "pattern": pattern,
        "anomalies": anomalies,
        "divergence": divergence,
        "recent_patterns": recent_patterns,
    }

    parts = ["{} {} 收 {}".format(result["date"], result["code"] or "", result["close"])]
    parts.append("({:+.2f}%)".format(result["pct_change"]))
    parts.append("，{}".format(pattern))
    if vr is not None:
        parts.append("，VR={:.2f}".format(vr))
    if vol_z is not None:
        parts.append("，量能z={:.1f}".format(vol_z))
    if cum_vwap:
        side = "上方" if vwap_dev and vwap_dev > 0 else "下方"
        parts.append("，收盘位于窗口VWAP({:.2f}){}{:.1f}%".format(
            cum_vwap, side, abs(vwap_dev or 0)))
    parts.append("，OBV 5日{}".format({"up": "上行", "down": "下行", "flat": "走平"}[obv_trend]))

    if divergence["top"] or divergence["obv_top"]:
        parts.append("；警告：疑似量价顶背离")
    if divergence["bottom"]:
        parts.append("；提示：疑似量价底背离")
    if anomalies:
        parts.append("；异常：{}".format("、".join(anomalies)))

    result["summary"] = "".join(parts) + "。"
    return result


def main():
    parser = argparse.ArgumentParser(description="A股量价分析器")
    parser.add_argument("--data", required=True, help="cn-stock-data 输出的 kline JSON 文件")
    parser.add_argument("--window", type=int, default=20)
    parser.add_argument("--recent", type=int, default=10)
    args = parser.parse_args()

    result = analyze(load_rows(args.data), window=args.window, recent=args.recent)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
