#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""预抓同花顺 90 个行业板块指数（约 260 根日线），缓存到 stock_web/data_ths/ths_industry_index/。

网站只读这份缓存绘图；每日更新时只重新抓指数，不碰个股。
"""
from __future__ import annotations

import random
import sys
import time
from pathlib import Path

import pandas as pd

STOCK_WEB = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(STOCK_WEB))

import app  # noqa: E402  # 复用同花顺指数抓取与 cookie 逻辑

DATA_THS = STOCK_WEB / "data_ths"
OUT_DIR = DATA_THS / "ths_industry_index"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ind = pd.read_csv(DATA_THS / "ths_industry_list.csv", dtype={"code": str})
    ok = failed = 0
    for idx, row in ind.iterrows():
        name, code = str(row["name"]), str(row["code"])
        out = OUT_DIR / f"{code}_{name}.csv"
        board = {"kind": "industry", "node": code, "name": name}
        series = None
        for attempt in range(1, 3):
            try:
                series = app.fetch_ths_index(board)
                if series and len(series) >= 20:
                    break
            except Exception as exc:  # noqa: BLE001
                print(f"[{idx+1}/{len(ind)}] {name} attempt {attempt} ERR {type(exc).__name__}: {str(exc)[:80]}", flush=True)
            time.sleep(1.5 * attempt)
        if not series or len(series) < 20:
            failed += 1
            print(f"[{idx+1}/{len(ind)}] {name} FAILED", flush=True)
        else:
            pd.DataFrame(series).to_csv(out, index=False, encoding="utf-8-sig")
            ok += 1
            print(f"[{idx+1}/{len(ind)}] {name} ok bars={len(series)} "
                  f"last={series[-1].get('date')}", flush=True)
        time.sleep(random.uniform(0.4, 0.9))
    print(f"done: ok={ok}, failed={failed}", flush=True)


if __name__ == "__main__":
    main()
