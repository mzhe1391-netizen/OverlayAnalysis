#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
登录同花顺后，补齐缺失的行业板块成分股。

流程:
1. 打开可见浏览器（持久化 profile），跳到板块第 6 页触发登录
2. 等待用户在窗口内完成登录（最多 30 分钟）
3. 优先用登录 cookie + requests 抓取；若仍被反爬拦截，改用浏览器逐页抓取
4. 只补没有缓存的行业；抓完合并 ths_industry_members.csv
"""
from __future__ import annotations

import json
import random
import re
import time
from datetime import date
from io import StringIO
from pathlib import Path

import pandas as pd
import requests

from scrapling.fetchers import StealthySession

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
MEMBER_DIR = DATA / "ths_industry_members"
PROFILE = DATA / "ths_browser_profile"

LOGIN_URL = "https://q.10jqka.com.cn/thshy/detail/code/881121/page/6/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
PAGE_DELAY = (2.5, 4.0)
BOARD_DELAY = (3.0, 5.0)
LOGIN_TIMEOUT = 1800


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def missing_industries() -> list[tuple[str, str]]:
    path = DATA / "ths_industry_list.csv"
    ind = pd.read_csv(path, dtype={"code": str})
    out = []
    for _, row in ind.iterrows():
        name, code = str(row["name"]), str(row["code"])
        if not (MEMBER_DIR / f"{code}_{name}.csv").exists():
            out.append((name, code))
    return out


def parse_page_count(html: str) -> int:
    match = re.search(r"page_info[^>]*>\s*\d+\s*/\s*(\d+)", html)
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
        return pd.DataFrame(columns=["代码", "名称"])
    table = max(candidates, key=len)
    members = table[["代码", "名称"]].copy()
    members["代码"] = members["代码"].astype(str).str.strip().str.zfill(6)
    members = members[members["代码"].str.fullmatch(r"\d{6}")]
    return members


def save_board(name: str, code: str, frames: list[pd.DataFrame]) -> int:
    members = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["代码"])
    members.to_csv(MEMBER_DIR / f"{code}_{name}.csv", index=False,
                   encoding="utf-8-sig")
    return len(members)


def merge_all() -> None:
    frames = []
    ind = pd.read_csv(DATA / "ths_industry_list.csv", dtype={"code": str})
    for _, row in ind.iterrows():
        name, code = str(row["name"]), str(row["code"])
        path = MEMBER_DIR / f"{code}_{name}.csv"
        if not path.exists():
            continue
        df = pd.read_csv(path, dtype={"代码": str})
        df["代码"] = df["代码"].str.zfill(6)
        df["行业代码"] = code
        df["行业名称"] = name
        frames.append(df)
    if frames:
        combined = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["代码"])
        combined["抓取日期"] = date.today().isoformat()
        combined.to_csv(DATA / "ths_industry_members.csv", index=False,
                        encoding="utf-8-sig")
        log(f"merged: industries={len(frames)}, members={len(combined)}, "
            f"unique={combined['代码'].nunique()}")


def make_request_session(cookies: list[dict]) -> requests.Session:
    import py_mini_racer
    from akshare.stock_feature.stock_board_industry_ths import _get_file_content_ths

    js = py_mini_racer.MiniRacer()
    js.eval(_get_file_content_ths("ths.js"))
    v_code = js.call("v")
    cookie_str = "; ".join(
        f"{c['name']}={c['value']}" for c in cookies
        if "10jqka" in c.get("domain", ""))
    session = requests.Session()
    session.trust_env = False
    session.headers.update({
        "User-Agent": UA,
        "Cookie": cookie_str + "; v=" + v_code,
        "Referer": "https://q.10jqka.com.cn/thshy/",
    })
    return session


def scrape_with_requests(session: requests.Session, missing: list[tuple[str, str]]) -> None:
    for idx, (name, code) in enumerate(missing, 1):
        try:
            resp = session.get(
                f"http://q.10jqka.com.cn/thshy/detail/code/{code}/", timeout=20)
            html = resp.content.decode("gbk", "replace")
            if "<table" not in html:
                log(f"[{idx}/{len(missing)}] {name}: page1 blocked")
                time.sleep(random.uniform(*BOARD_DELAY))
                continue
            total = parse_page_count(html)
            frames = [parse_members(html)]
            ok = True
            for page in range(2, total + 1):
                time.sleep(random.uniform(*PAGE_DELAY))
                rp = session.get(
                    f"http://q.10jqka.com.cn/thshy/detail/code/{code}/page/{page}/",
                    timeout=20)
                hp = rp.content.decode("gbk", "replace")
                if "<table" not in hp:
                    ok = False
                    log(f"[{idx}/{len(missing)}] {name} page {page}/{total} failed")
                    break
                frames.append(parse_members(hp))
            if ok:
                rows = save_board(name, code, frames)
                if rows == 0:
                    log(f"[{idx}/{len(missing)}] {name} EMPTY, will retry later")
                    (MEMBER_DIR / f"{code}_{name}.csv").unlink(missing_ok=True)
                else:
                    log(f"[{idx}/{len(missing)}] {name} ok rows={rows} pages={total}")
        except Exception as exc:  # noqa: BLE001
            log(f"[{idx}/{len(missing)}] {name} ERR {type(exc).__name__}: {exc}")
        time.sleep(random.uniform(*BOARD_DELAY))


def scrape_with_browser(page, missing: list[tuple[str, str]]) -> None:
    for idx, (name, code) in enumerate(missing, 1):
        try:
            page.goto(f"https://q.10jqka.com.cn/thshy/detail/code/{code}/",
                      wait_until="domcontentloaded", timeout=60000)
            time.sleep(1)
            try:
                page.wait_for_selector("table tbody tr", timeout=15000)
            except Exception:
                pass
            html = page.content()
            if "<table" not in html or "成分股" not in html:
                log(f"[{idx}/{len(missing)}] {name}: no table (login lost?)")
                time.sleep(random.uniform(*BOARD_DELAY))
                continue
            total = parse_page_count(html)
            frames = [parse_members(html)]
            ok = True
            for p in range(2, total + 1):
                time.sleep(random.uniform(*PAGE_DELAY))
                page.goto(
                    f"https://q.10jqka.com.cn/thshy/detail/code/{code}/page/{p}/",
                    wait_until="domcontentloaded", timeout=60000)
                time.sleep(0.8)
                try:
                    page.wait_for_selector("table tbody tr", timeout=15000)
                except Exception:
                    pass
                hp = page.content()
                if "<table" not in hp:
                    ok = False
                    log(f"[{idx}/{len(missing)}] {name} page {p}/{total} failed")
                    break
                frames.append(parse_members(hp))
            if ok:
                rows = save_board(name, code, frames)
                if rows == 0:
                    log(f"[{idx}/{len(missing)}] {name} EMPTY, will retry later")
                    (MEMBER_DIR / f"{code}_{name}.csv").unlink(missing_ok=True)
                else:
                    log(f"[{idx}/{len(missing)}] {name} ok rows={rows} pages={total}")
        except Exception as exc:  # noqa: BLE001
            log(f"[{idx}/{len(missing)}] {name} ERR {type(exc).__name__}: {exc}")
        time.sleep(random.uniform(*BOARD_DELAY))


def main() -> None:
    MEMBER_DIR.mkdir(parents=True, exist_ok=True)
    PROFILE.mkdir(parents=True, exist_ok=True)
    missing = missing_industries()
    log(f"missing industries: {len(missing)}")
    if not missing:
        merge_all()
        return

    with StealthySession(headless=False, user_data_dir=str(PROFILE),
                         network_idle=True, timeout=60000) as session:
        ctx = session.context
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        log("浏览器已打开。请在弹出的窗口里登录同花顺（扫码/账号）。")
        log("登录成功后脚本会自动继续；若已登录，会直接开始抓取。")

        deadline = time.time() + LOGIN_TIMEOUT
        verified = False
        last_note = 0.0
        while time.time() < deadline:
            time.sleep(5)
            try:
                html = page.content()
                cookies_now = ctx.cookies()
            except Exception:
                continue
            names = {c["name"] for c in cookies_now}
            login_hint = ("退出" in html) or any(
                n in names for n in ("userid", "ticket", "usercookie", "logincode"))
            if login_hint:
                try:
                    page.goto(
                        "https://q.10jqka.com.cn/thshy/detail/code/881121/page/6/",
                        wait_until="domcontentloaded", timeout=45000)
                    time.sleep(1.5)
                    probe = page.content()
                    if "<table" in probe and ("成分股" in probe or "page_info" in probe):
                        verified = True
                        break
                    # 登录态还不完整，回到登录页继续等待
                    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
                except Exception:
                    pass
            if time.time() - last_note > 20:
                log("等待登录中……请在浏览器窗口完成同花顺登录（扫码/账号）")
                last_note = time.time()

        if not verified:
            log("30 分钟内未检测到可用登录态，退出。")
            return
        log("登录验证通过：第 6 页已可访问。")

        cookies = ctx.cookies()
        (DATA / "ths_login_cookies.json").write_text(
            json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"检测到登录，cookie 数 {len(cookies)}；先验证请求模式。")

        request_mode = False
        try:
            req_session = make_request_session(cookies)
            test = req_session.get(
                "http://q.10jqka.com.cn/thshy/detail/code/881121/page/6/",
                timeout=20)
            test_html = test.content.decode("gbk", "replace")
            if test.status_code == 200 and "<table" in test_html and "page_info" in test_html:
                request_mode = True
        except Exception as exc:  # noqa: BLE001
            log(f"请求模式验证异常: {type(exc).__name__}: {exc}")

        if request_mode:
            log("使用登录 cookie + requests 模式抓取。")
            scrape_with_requests(req_session, missing)
        else:
            log("请求模式被拦，改用浏览器逐页抓取。")
            # 回到板块页，确保浏览器本身处于登录后的可用状态
            page.goto("https://q.10jqka.com.cn/thshy/detail/code/881121/",
                      wait_until="domcontentloaded", timeout=60000)
            scrape_with_browser(page, missing)

        merge_all()
        log("done")


if __name__ == "__main__":
    main()
