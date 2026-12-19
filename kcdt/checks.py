"""Checks run on every build; the results are shown on 說明及數據狀態 (nothing here stops a publish)."""
import pandas as pd
from .mkt import NY, adjacent_session, close_due, close_minute, is_trading_day

KC_FIELDS = ("mcap", "sq", "sa", "inst", "beta")  # fundamentals KC's default screener reads


def coverage(stocks):
    """(stocks with any fundamentals, stocks with every field the default screener needs)."""
    part = sum(1 for s in stocks if s.get("fts"))
    full = sum(1 for s in stocks if all(s.get(k) is not None for k in KC_FIELDS))
    return part, full


OLD_DAYS = 30  # fundamentals older than this count as out of date (outside the screener pool the turn is 21 days)


def blank_records(stocks):
    """Fetched (fts) but nothing came back: no market cap, industry or beta."""
    return [s["s"] for s in stocks if s.get("fts") and all(s.get(k) is None for k in ("mcap", "ind", "beta"))]


# A report covers the fiscal quarter that ended up to ~3 months before it. When the latest quarter in the data ended more
# than QLAG days before the last report, the data is still the quarter before (a 10-K can come 90 days after year end).
QLAG = 105


def fund_stale(s):
    """業績後待更新: the company reported, but the revenue/EPS on the site are still the quarter before.

    Judged by the quarter itself (qend = end of the latest quarter in the data) rather than by dates: a fetch on the
    report day, before Yahoo had the new quarter, used to count as done, and one after it in the same day as late."""
    erep, fts = s.get("erep"), s.get("fts")
    if not erep or not fts:
        return False
    if s.get("qend"):
        return (pd.Timestamp(erep) - pd.Timestamp(s["qend"])).days > QLAG
    return erep >= fts


def fund_late(stocks):
    """Reported, but the fundamentals are still last quarter's (業績後待更新)."""
    return [s["s"] for s in stocks if fund_stale(s)]


def past_due(stocks, asof):
    """Expected report dates before `asof` with no confirmed report (eold). A date on `asof` itself is not counted
    yet: the build runs right after the close, before that evening's reports can be confirmed."""
    return [s["s"] for s in stocks if s.get("eold") and not (s.get("erep") and s["erep"] >= s["eold"])]


def pm_expected(now):
    """The New York date of the 盤前需知 that should exist at `now` (New York time): today from 09:30 on a weekday
    (the brief runs 05:50 with backups until 09:30), else the weekday before."""
    now = pd.Timestamp(now)
    d = now.normalize()
    if not is_trading_day(now) or now.hour * 60 + now.minute < 570:
        return adjacent_session(d, -1)
    return d.strftime("%Y-%m-%d")


def eps_issue(s):
    """Check the EPS period separately from the cached revenue statement."""
    if not s.get("eqv"):
        return "missing"
    periods = s.get("eqd")
    target = (s.get("secQuarter") or {}).get("end") or s.get("qend")
    if not periods or not target or len(periods) != 2 or not all(periods):
        return "undated"
    if periods[0][:7] != target[:7]:
        return "mismatch"
    return None


def run(data, today=None, now=None):
    """[{lv: 0 ok / 1 look / 2 problem, t: what was checked and what was found, k: key, n: count}]
    k/n let the page compare its own numbers (status table, front-page summary) with these."""
    out = []
    add = lambda lv, t, k=None, n=None: out.append({x: y for x, y in dict(lv=lv, t=t, k=k, n=n).items() if y is not None})
    st = data["stocks"]
    n = len(st)

    part, full = coverage(st)
    share = f"{full / part:.1%}" if part else "—"
    add(0 if full >= part * 0.8 else 1,
        f"基本面覆蓋：{part:,} 隻有部分資料，{full:,} 隻齊備預設篩選所需資料（佔有紀錄股票 {share}，提示門檻 80%）")

    # a fetch that came back empty (13 Nov 2026: Yahoo refused every call and 41 records lost market cap, industry and
    # beta, AMAT and CSCO among them, while the status page said 正常)
    blank = blank_records(st)
    add(0 if not blank else 1 if len(blank) <= 5 else 2, f"基本面更新咗但冇資料（市值、行業、Beta 都空）：{len(blank)} 隻"
        + (f"（例如 {'、'.join(blank[:6])}；篩選範圍內會優先重試）" if blank else ""), "blank", len(blank))
    aged = [s["s"] for s in st if s.get("fts") and (pd.Timestamp(data["asof"]) - pd.Timestamp(s["fts"])).days > OLD_DAYS]
    add(0 if len(aged) <= 30 else 1, f"基本面超過 {OLD_DAYS} 日未更新：{len(aged)} 隻"
        + (f"（例如 {'、'.join(aged[:6])}）" if aged else ""), "aged", len(aged))

    ind = sum(1 for s in st if s.get("ind"))
    add(0 if ind >= n * 0.95 else 1, f"細分行業（Industry）：{ind:,} / {n:,} 隻有資料（新股每日補）")
    eqn = sum(1 for s in st if s.get("eqv"))
    eqd = sum(1 for s in st if s.get("eqv") and s.get("eqd"))
    add(0 if eqd >= eqn * 0.9 else 1, f"EPS 增長標明比較邊兩季：{eqd:,} / {eqn:,} 隻")

    mismatch = sum(eps_issue(s) == "mismatch" for s in st)
    add(int(bool(mismatch)), f"EPS 同最新財報季度唔一致：{mismatch} 隻，已排除於 EPS 百分比篩選", "epsMismatch", mismatch)

    if now is None:
        now = pd.Timestamp(today) if today is not None else pd.Timestamp.now(tz=NY)
    now = pd.Timestamp(now)
    if now.tzinfo:
        now = now.tz_convert(NY)
    want_close = close_due(now)
    lag = sum(is_trading_day(d) for d in pd.date_range(pd.Timestamp(data["asof"]) + pd.Timedelta(days=1), want_close))
    settling = lag == 1 and want_close == now.date().isoformat() and now.hour * 60 + now.minute < close_minute(now) + 180
    message = "係最近一個已完成更新時段嘅交易日" if not lag else ("收市更新時段內" if settling else f"落後 {lag} 個交易日")
    add(2 if lag and not settling else 0, f"價格日期：{data['asof']}，{message}", "priceDate", lag)
    late = len(fund_late(st))
    add(0 if late <= 50 else 1, f"出咗業績但基本面未更新：{late} 隻（選股器代號旁邊標「業績後待更新」，每日優先更新）",
        "late", late)
    fill = [s["s"] for s in st if s.get("fill")]
    add(0 if len(fill) <= 30 else 1, f"冇 {data['asof']} 報價、用之前收市補嘅股票：{len(fill)} 隻"
        + (f"（例如 {'、'.join(fill[:6])}；表入面標「補價」，唔計入升跌家數、成交量同新高新低）" if fill else ""), "fill", len(fill))
    gaps = [s["s"] for s in st if s.get("prevMissing")]
    if gaps:
        add(1, f"上個交易日缺收市價，無法計單日升跌：{len(gaps)} 隻（{'、'.join(gaps)}）", "prevgap", len(gaps))
    old = len(past_due(st, data["asof"]))
    add(0 if old <= 30 else 1, f"預計業績日已過但未確認公布：{old} 隻（{data['asof']} 之前嘅日子；等候核實公布）",
        "past", old)
    want, pm = pm_expected(now), data.get("pm_d")
    current = bool(pm and is_trading_day(pm) and pm >= want)
    add(0 if current else 1,
        f"盤前需知：最新報告 {pm or '未有'}，" + ("係應有嘅最新一份" if current else f"應該有 {want} 嘅報告"), "pm")
    for key, name in (("econ", "經濟數據"), ("news", "市場新聞")):
        if key in data:
            rows = data.get(key) or []
            note = ""
            if key == "econ" and data.get("econ_retained"):
                note = f" · 沿用 {data['econ_retained']} 項"
            if key == "news" and rows and data.get("news_checked"):
                if any(r.get("saved") for r in rows):
                    note = " · 部分沿用上次資料"
                elif not any(r.get("via") in {"fed", "bea", "nasdaq"} for r in rows):
                    note = " · 暫時只有 SEC 文件" if any(r.get("form") == "8-K" for r in rows) else " · 暫時只有業績文件"
            add(int(not rows or bool(note)), f"{name}：{len(rows)} 項{note}", key, len(rows))
    if data.get("fng") is not None:
        add(0 if data["fng"].get("live") else 1, "恐懼與貪婪指數：" + ("今日數據" if data["fng"].get("live") else
                                                                f"拎唔到最新，顯示 {data['fng'].get('ts')} 嘅數值"))

    big = sorted((s for s in st if s.get("chg") is not None and abs(s["chg"]) >= 50), key=lambda s: -abs(s["chg"]))
    unresolved = [s for s in big if not s.get("moveVerified")]
    if unresolved or not big:
        add(int(bool(unresolved)), "單日升跌 50% 以上：" + ("冇" if not unresolved else
            "、".join(f"{s['s']} {s['chg']:+.2f}%" for s in unresolved) + "（兩日報價或拆股調整仍待核實）"))
    for s in big:
        proof = s.get("moveVerified")
        if proof:
            add(0, f"{s['s']} 大幅波動 · 收市價已核對 {s['chg']:+.2f}%"
                f"（{proof['previous']} USD {proof['closes'][0]:g} → {proof['day']} USD {proof['closes'][1]:g}）",
                "move:" + s["s"])
    bad = [s["s"] for s in st if not s.get("c") or s["c"] <= 0 or (s.get("rsr") is not None and not 1 <= s["rsr"] <= 99)]
    add(0 if not bad else 2, "價格同 RS 數值：" + ("正常" if not bad else f"{len(bad)} 隻異常，例如 {'、'.join(bad[:6])}"))
    if any(s.get("rsr") is None for s in st):
        add(1, "有股票缺少 RS 計算所需歷史價格")
    flagged = sum(1 for s in st if set(s.get("ew") or []) & {"turn", "base"})
    add(0, f"EPS 增長百分比要小心睇（轉虧為盈或基數接近零）：{flagged} 隻，表入面有 ⚠ 標示")

    h = data["hist"][-1]
    if h.get("score") is None:
        add(1, "大市風險分缺少當日指標，暫停計分")
    if "p" in h:
        records = [h] + ([data["tech"]["hist"][-1]] if data.get("tech") else [])
        ok = all(r["score"] == sum(r["p"].values()) for r in records)
        add(0 if ok else 2, "風險分完整性：" + ("已核對" if ok else "需核對"), "riskIntegrity")
    else:
        out.extend(c for c in data.get("checks", []) if c.get("k") == "riskIntegrity")
    # Compare charts with breadth, then independently recount the flags read by the screener.
    legacy = not any("above50" in s or "above200" in s for s in st)
    problems, rounding = [], []
    groups = (("ndx", "n", "Nasdaq-100", [s for s in st if s.get("ndx")]),
              ("usa", "b", "全美股", st),
              ("all", None, "指數成份股", [s for s in st if s.get("idx")]))
    for key, prefix, name, rows in groups:
        b = data["breadth"][key]
        if b["n"] != len(rows):
            problems.append(f"{name} 股票總數")
        for period in (50, 200):
            label = f"{name} 企 {period} 日線上"
            count = b[f"a{period}"]
            if prefix:
                want = round(count / b["n"] * 100, 1) if b["n"] else None
                got = h.get(f"{prefix}{period}")
                add(0 if got == want else 2, f"{label}：走勢圖 {got}%，市場寬度 {want}%（{count}／{b['n']}）"
                    + ("，一致" if got == want else "，唔一致"), f"b{period}{key}", got)
            if legacy:
                # Old snapshots only have rounded distances. Zero can be on either side.
                distances = [s.get(f"d{period}") for s in rows]
                actual = sum(d is not None and d > 0 for d in distances)
                if actual <= count <= actual + distances.count(0):
                    if count != actual:
                        rounding.append(f"{label} 摘要 {count} 隻、明細 {actual} 隻")
                    continue
            else:
                flags = [s.get(f"above{period}") for s in rows]
                if not all(isinstance(flag, bool) for flag in flags):
                    problems.append(f"{label} 缺少判斷值")
                    continue
                actual = sum(flags)
            if count != actual:
                problems.append(f"{label} 摘要 {count} 隻、明細 {actual} 隻")
    if data["breadth"]["usa"]["adv"] != sum(1 for s in st if (s["chg"] or 0) > 0):
        problems.append("全美股上升家數")
    detail = "，".join(problems) if problems else "一致"
    if rounding and not problems:
        detail = "舊快照只保留四捨五入後嘅距離，" + "，".join(rounding)
    add(2 if problems else int(bool(rounding)), "市場寬度摘要同個股明細：" + detail, "breadthDetail")
    ok = data.get("fcov") == [part, full]
    add(0 if ok else 2, "選股器同數據狀態頁嘅基本面數目：" + ("一致" if ok else "唔一致"))
    return out


def update_summary(data):
    """Aggregate public counts only. A successful job may still have stale feeds."""
    import os
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if not path:
        return
    stocks = data.get("stocks", [])
    complete = coverage(stocks)[1]
    missing = sum(bool(s.get("fill")) for s in stocks)
    pending = len(fund_late(stocks))
    rows = data.get("econ") or []
    saved = data.get("econ_retained", 0)
    lines = ["### KCDT 資料檢查", "", "| 項目 | 結果 |", "|---|---|",
             f"| 美東收市 | {data.get('asof')} · {len(stocks)-missing}/{len(stocks)} |",
             f"| 基本面 | 篩選齊備 {complete} · 待季報 {pending} |",
             f"| 經濟日曆 | 共 {len(rows)} 項 · 沿用 {saved} 項 |",
             f"| 最近核實 / 最後嘗試（UTC） | {data.get('econ_t') or '—'} / {data.get('econ_checked') or '—'} |",
             f"| 官方來源 | BLS {sum(r.get('official') == 'BLS' for r in rows)} 項 · BEA 時間 {sum(r.get('schedule') == 'BEA' for r in rows)} 項 |",
             f"| 消息 | {len(data.get('news') or [])} 條 |"]
    problems = sum(bool(c.get('lv')) for c in data.get('checks', []))
    if problems or saved or missing:
        notice = f"資料檢查有 {problems} 項提示，日曆沿用 {saved} 項，缺收市價 {missing} 隻。"
        lines.append("\n" + notice)
        print("::warning title=KCDT data coverage::" + notice)
    with open(path, "a", encoding="utf-8") as stream:
        print("\n".join(lines), file=stream)
