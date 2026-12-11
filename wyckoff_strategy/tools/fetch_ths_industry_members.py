#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
抓取同花顺行业板块的当前成分股名单（90 个行业），本地缓存。

数据源: http://q.10jqka.com.cn/thshy/
- 行业列表: akshare.stock_board_industry_name_ths()
- 成分股:   板块详情页静态分页（20 只/页），需 ths.js 生成的 v cookie
- 限速:     1.2-2.2 秒/请求；403 时退避重试
- 输出:     data/ths_industry_members.csv（全部行业的合并名单）
           data/ths_industry_members/<代码>_<行业名>.csv（单行业缓存，支持断点续跑）

注意: 这是“当前”成分名单，不含历史成分。回测使用会有幸存者偏差，
      详见 参数草案_v0.md 的说明。
"""
from __future__ import annotations

import random
import re
import time
from datetime import date
from io import StringIO
from pathlib import Path

import pandas as pd
import py_mini_racer
import requests
from bs4 import BeautifulSoup

from akshare.stock_feature.stock_board_industry_ths import _get_file_content_ths

BASE = Path(__file__).resolve().parents[1]
DATA_DIR = BASE / "data"
MEMBER_DIR = DATA_DIR / "ths_industry_members"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MIN_DELAY, MAX_DELAY = 1.2, 2.2
MAX_RETRY = 3


def make_session():
    js = py_mini_racer.MiniRacer()
    js.eval(_get_file_content_ths("ths.js"))
    v_code = js.call("v")
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": UA,
            "Cookie": f"v={v_code}",
            "Referer": "http://q.10jqka.com.cn/thshy/",
        }
    )
    return session, js


def refresh_cookie(session, js) -> None:
    v_code = js.call("v")
    session.headers["Cookie"] = f"v={v_code}"


def fetch_html(url: str, session, js, retries: int = MAX_RETRY) -> str | None:
    for attempt in range(1, retries + 1):
        try:
            resp = session.get(url, timeout=20)
            if resp.status_code == 200 and "<table" in resp.text:
                return resp.text
            refresh_cookie(session, js)
        except requests.RequestException:
            pass
        time.sleep(4 * attempt + random.random() * 2)
    return None


def parse_page_count(html: str) -> int:
    soup = BeautifulSoup(html, "lxml")
    el = soup.find("span", class_="page_info")
    if el:
        text = el.get_text(strip=True)
        if "/" in text:
            return max(1, int(text.split("/")[-1]))
    match = re.search(r"page_info[^>]*>\s*\d+/(\d+)", html)
    return int(match.group(1)) if match else 1


def parse_members(html: str) -> pd.DataFrame:
    tables = pd.read_html(StringIO(html))
    candidates = []
    for table in tables:
        if "代码" in table.columns and "名称" in table.columns and len(table):
            candidates.append(table)
        elif len(table) and len(table.columns) == 14:
            header = table.iloc[0].astype(str).tolist()
            t2 = table.iloc[1:].copy()
            t2.columns = header
            if "代码" in t2.columns and "名称" in t2.columns:
                candidates.append(t2)
    if not candidates:
        raise ValueError("no constituent table found")
    table = max(candidates, key=len)
    members = table[["代码", "名称"]].copy()
    members["代码"] = members["代码"].astype(str).str.strip().str.zfill(6)
    members = members[members["代码"].str.fullmatch(r"\d{6}")]
    return members


def fetch_industry(name: str, code: str) -> pd.DataFrame | None:
    out_file = MEMBER_DIR / f"{code}_{name}.csv"
    if out_file.exists() and out_file.stat().st_size > 50:
        cached = pd.read_csv(out_file, dtype={"代码": str})
        cached["代码"] = cached["代码"].str.zfill(6)
        return cached

    session, js = make_session()
    first_url = f"http://q.10jqka.com.cn/thshy/detail/code/{code}/"
    html = fetch_html(first_url, session, js)
    if html is None:
        return None

    total_pages = parse_page_count(html)
    frames = [parse_members(html)]
    for page in range(2, total_pages + 1):
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
        page_url = f"http://q.10jqka.com.cn/thshy/detail/code/{code}/page/{page}/"
        page_html = fetch_html(page_url, session, js)
        if page_html is None:
            return None
        frames.append(parse_members(page_html))

    members = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["代码"])
    members.to_csv(out_file, index=False, encoding="utf-8-sig")
    return members


def main() -> None:
    import akshare as ak

    MEMBER_DIR.mkdir(parents=True, exist_ok=True)
    industries = ak.stock_board_industry_name_ths()
    industries.to_csv(DATA_DIR / "ths_industry_list.csv", index=False, encoding="utf-8-sig")
    print(f"industries: {len(industries)}")

    all_frames: list[pd.DataFrame] = []
    failures: list[tuple[str, str, str]] = []

    for idx, row in industries.iterrows():
        name, code = str(row["name"]), str(row["code"])
        try:
            members = fetch_industry(name, code)
        except Exception as exc:  # noqa: BLE001 - keep batch running
            failures.append((code, name, f"error: {exc}"))
            print(f"[{idx + 1}/{len(industries)}] FAIL {name} ({code}): {exc}")
            time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
            continue

        if members is None:
            failures.append((code, name, "fetch failed"))
            print(f"[{idx + 1}/{len(industries)}] FAIL {name} ({code})")
        else:
            members = members.copy()
            members["行业代码"] = code
            members["行业名称"] = name
            all_frames.append(members)
            print(f"[{idx + 1}/{len(industries)}] {name} ({code}) rows={len(members)}")
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    if all_frames:
        combined = pd.concat(all_frames, ignore_index=True)
        combined = combined.drop_duplicates(subset=["代码"])
        combined["抓取日期"] = date.today().isoformat()
        combined.to_csv(DATA_DIR / "ths_industry_members.csv", index=False, encoding="utf-8-sig")
        print(f"done: industries={len(all_frames)}, members={len(combined)}, unique={combined['代码'].nunique()}")
    else:
        print("done: no members fetched")

    print(f"failures: {len(failures)}")
    for code, name, reason in failures:
        print(f"  FAIL {name} ({code}): {reason}")


if __name__ == "__main__":
    main()
