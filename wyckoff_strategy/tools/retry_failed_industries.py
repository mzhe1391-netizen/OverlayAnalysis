#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
补抓 fetch_ths_industry_members.py 失败的行业。

策略:
- 只处理还没有缓存文件的行业
- 更慢的节奏: 页间 2.5-4.0 秒, 行业间 5-8 秒
- 每页失败后刷新 cookie 并退避重试
- 全部缺失行业跑完后, 冷却 60 秒再进行下一轮, 最多 3 轮
- 最后合并所有单行业缓存到 data/ths_industry_members.csv
"""
from __future__ import annotations

import random
import time
from datetime import date
from pathlib import Path

import pandas as pd

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_ths_industry_members import (  # noqa: E402
    MEMBER_DIR,
    DATA_DIR,
    fetch_html,
    make_session,
    parse_members,
    parse_page_count,
)

PAGE_DELAY = (2.5, 4.0)
INDUSTRY_DELAY = (5.0, 8.0)
ROUND_COOLDOWN = 60.0
MAX_ROUNDS = 3


def cached_file(code: str, name: str) -> Path:
    return MEMBER_DIR / f"{code}_{name}.csv"


def fetch_board(name: str, code: str) -> pd.DataFrame | None:
    session, js = make_session()
    first_url = f"http://q.10jqka.com.cn/thshy/detail/code/{code}/"
    html = fetch_html(first_url, session, js, retries=3)
    if html is None:
        return None

    total_pages = parse_page_count(html)
    frames = [parse_members(html)]
    for page in range(2, total_pages + 1):
        time.sleep(random.uniform(*PAGE_DELAY))
        page_url = f"http://q.10jqka.com.cn/thshy/detail/code/{code}/page/{page}/"
        page_html = fetch_html(page_url, session, js, retries=3)
        if page_html is None:
            print(f"  page {page}/{total_pages} failed: {name} ({code})")
            return None
        frames.append(parse_members(page_html))

    members = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["代码"])
    members.to_csv(cached_file(code, name), index=False, encoding="utf-8-sig")
    return members


def load_industries() -> pd.DataFrame:
    path = DATA_DIR / "ths_industry_list.csv"
    if not path.exists():
        import akshare as ak
        df = ak.stock_board_industry_name_ths()
        df.to_csv(path, index=False, encoding="utf-8-sig")
        return df
    df = pd.read_csv(path, dtype={"code": str})
    return df.rename(columns={"name": "name"})


def merge_all(industries: pd.DataFrame) -> pd.DataFrame:
    frames = []
    for _, row in industries.iterrows():
        name, code = str(row["name"]), str(row["code"])
        path = cached_file(code, name)
        if not path.exists():
            continue
        df = pd.read_csv(path, dtype={"代码": str})
        df["代码"] = df["代码"].str.zfill(6)
        df["行业代码"] = code
        df["行业名称"] = name
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["代码"])
    combined["抓取日期"] = date.today().isoformat()
    combined.to_csv(DATA_DIR / "ths_industry_members.csv", index=False,
                    encoding="utf-8-sig")
    return combined


def main() -> None:
    MEMBER_DIR.mkdir(parents=True, exist_ok=True)
    industries = load_industries()
    missing = [
        (str(row["name"]), str(row["code"]))
        for _, row in industries.iterrows()
        if not cached_file(str(row["code"]), str(row["name"])).exists()
    ]
    print(f"missing industries: {len(missing)}", flush=True)

    for round_no in range(1, MAX_ROUNDS + 1):
        if not missing:
            break
        print(f"=== round {round_no}: {len(missing)} industries ===", flush=True)
        still_missing = []
        for name, code in missing:
            print(f"fetching {name} ({code})", flush=True)
            try:
                members = fetch_board(name, code)
            except Exception as exc:  # noqa: BLE001
                print(f"  error: {exc}", flush=True)
                members = None
            if members is None:
                still_missing.append((name, code))
                print(f"  FAILED {name} ({code})", flush=True)
            else:
                print(f"  ok rows={len(members)}", flush=True)
            time.sleep(random.uniform(*INDUSTRY_DELAY))
        missing = still_missing
        if missing and round_no < MAX_ROUNDS:
            print(f"cooldown {ROUND_COOLDOWN:.0f}s before next round", flush=True)
            time.sleep(ROUND_COOLDOWN)

    combined = merge_all(industries)
    total_files = len(list(MEMBER_DIR.glob("*.csv")))
    print(
        f"done: files={total_files}, members={len(combined)}, "
        f"unique={combined['代码'].nunique() if len(combined) else 0}, "
        f"still_missing={len(missing)}",
        flush=True,
    )
    for name, code in missing:
        print(f"  MISSING {name} ({code})", flush=True)


if __name__ == "__main__":
    main()
