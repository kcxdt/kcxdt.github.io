"""python -m kcdt  ->  writes site/index.html and site/data.json"""
import json
import os
import pathlib
import sys
import time

import pandas as pd
from datetime import datetime, timezone

from .sec import supplement
from .news import official_update as update_news
from .checks import coverage, eps_issue
from .ipo import load_listings, searchable
from .verified import instrument_type
from .checks import run as run_checks
from .compute import build, kc_technical, stock_pages, wants_fundamentals
from .snapshot_reader import published as read_snapshot
from .mkt import EARLY_CLOSES, HOLIDAYS, NY, close_minute, close_due, is_trading_day
from .fetch import (earnings_calendar, earnings_dates, economic_calendar, fear_greed, fetch_prices, fundamentals,
                    headlines, nasdaq_recent_gaps, profiles, review_large_moves, reported_after_fetch, report_times, retry_due, universe)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "site"


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


SITE = "https://kcxdt.github.io/"
# Link previews (WhatsApp, Telegram...) and 「加到主畫面」; the images are copied from kcdt/static by write_static()
META = ('<meta property="og:type" content="website"><meta property="og:site_name" content="KCDT">'
        '<meta property="og:title" content="KCDT 美股趨勢溫度計">'
        '<meta property="og:description" content="每日美股趨勢數據：趨勢風險分、市場寬度、熱力圖、選股器、業績日曆。只供教育用途。">'
        f'<meta property="og:url" content="{SITE}"><meta property="og:image" content="{SITE}og.png">'
        '<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
        '<meta name="twitter:card" content="summary_large_image">'
        '<meta name="theme-color" content="#111318"><link rel="manifest" href="manifest.webmanifest">'
        '<link rel="icon" type="image/png" sizes="192x192" href="icon-192.png">'
        '<link rel="apple-touch-icon" href="icon-180.png"><meta name="apple-mobile-web-app-title" content="KCDT">')
MANIFEST = {"name": "KCDT 美股趨勢溫度計", "short_name": "KCDT", "start_url": "./", "scope": "./", "display": "standalone",
            "background_color": "#111318", "theme_color": "#111318", "lang": "zh-HK",
            "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "icon-512.png", "sizes": "512x512", "type": "image/png"}]}


def write_static():
    # *.js: SheetJS (xlsx.full.min.js, Apache-2.0, v0.18.5) for the journal's Excel import, loaded only when it's used
    for f in [*(pathlib.Path(__file__).parent / "static").glob("*.png"), *(pathlib.Path(__file__).parent / "static").glob("*.js")]:
        (OUT / f.name).write_bytes(f.read_bytes())
    (OUT / "manifest.webmanifest").write_text(json.dumps(MANIFEST, ensure_ascii=False), encoding="utf-8")


DIRECTORY = ("listings", "etfNames", "etfs")


def pack_stocks(data):
    """stocks.js: the stock rows as one key list plus value rows (a third smaller than repeating every key), set on
    window.KCDT_STOCKS for the page's stocksReady(). `asof` lets the page spot a copy from another build."""
    keys = []
    for s in data["stocks"]:
        keys += [k for k in s if k not in keys]
    rows = [[s.get(k) for k in keys] for s in data["stocks"]]
    for r in rows:
        while r and r[-1] is None:
            r.pop()
    directory = {k: data[k] for k in DIRECTORY if k in data}
    body = json.dumps({"asof": data["asof"], "built": data.get("built"), "directory": directory,
                       "earn_t": (data.get("earn_live") or {}).get("t"),
                       "k": keys, "r": rows}, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return f"window.KCDT_STOCKS={body};if(window.stocksReady)stocksReady();"


def public_risk_data(data):
    """Drop component scores and thresholds from published data, including older snapshots."""
    result = dict(data)
    result.pop("rules", None)
    if "hist" in result:
        result["hist"] = [{k: v for k, v in day.items() if k not in {"p", "v"}} for day in result["hist"]]
    if result.get("tech"):
        result["tech"] = public_risk_data(result["tech"])
    return result


def write_page(data):
    """site/index.html (everything but the stock rows) and site/stocks.js, plus the static files the page loads."""
    from .checks import update_summary
    update_summary(data)
    write_static()  # also from the econ / pre-market refreshes, so a page that needs a new static file never ships without it
    data = public_risk_data(data)
    # Intraday builds can start from a snapshot generated before the EPS fix.
    for row in data["stocks"]:
        pair = row.get("eqv")
        if pair and (pair[0] < 0 or pair[1] <= 0):
            row["eq"] = None
            if row.get("g3eb") == "g":
                row["g3e"] = row["g3eb"] = None
    (OUT / "data.json").write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    (OUT / "index.html").write_text(render(data), encoding="utf-8")
    (OUT / "stocks.js").write_text(pack_stocks(data), encoding="utf-8")
    version = {k: data.get(k) for k in ("built", "econ_t", "econ_checked", "econ_retained", "news_t", "news_checked", "pm_t")}
    version["nq_t"] = (data.get("nq") or {}).get("at")
    version["nq_rev"] = (data.get("nq") or {}).get("revision", 0)
    version["review_n"] = len((data.get("volumeReview") or {}).get("checked", []))
    live = data.get("earn_live") or {}
    version["earn_t"] = live.get("t")
    # A tab can miss multiple releases. Send the final fields, including cleared dates,
    # for every reporter since this close, without sending all of stocks.js again.
    fields = ("erep", "lastSession", "emonth", "etime", "edate", "econf", "fst", "issuer", "issuerPending")
    reports = {r["s"]: {k: r.get(k) for k in fields} for r in data["stocks"]
               if live and r.get("erep") and r["erep"] >= data["asof"]}
    feed = {**version, "nq": data.get("nq"), "econ": data.get("econ"), "news": data.get("news"),
            "volumeReview": data.get("volumeReview"), "earn_live": data.get("earn_live"),
            "reports": reports, "checks": data.get("checks")}
    (OUT / "updates.json").write_text(json.dumps(feed, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    (OUT / "version.json").write_text(json.dumps(version, allow_nan=False), encoding="utf-8")


def render(data):
    tpl = (pathlib.Path(__file__).parent / "template.html").read_text(encoding="utf-8")
    light = {k: v for k, v in data.items() if k != "stocks" and k not in DIRECTORY}
    body = tpl.replace("/*DATA*/", json.dumps(light, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c"))
    # fetched while the page itself is still arriving; ?v= so a new build never pairs with yesterday's cached rows
    ver = "".join(c for c in str(data.get("built") or data.get("asof") or "") if c.isalnum())
    if any(k in data for k in DIRECTORY):
        ver += "-dir1"
    if (data.get("earn_live") or {}).get("t"):
        ver += "-e" + "".join(c for c in data["earn_live"]["t"] if c.isalnum())
    stocks = (f'<script async src="stocks.js?v={ver}" onerror="window.KCDT_STOCKS_ERR=1;'
              'if(window.stocksFailed)stocksFailed()"></script>')
    head = ('<!doctype html><html lang="zh-HK"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">' + META +
            "<style>:root{padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}"
            "body{margin:0}img{max-width:100%}[hidden]{display:none!important}</style>" + stocks + "</head><body>")
    return head + body + "</body></html>"


# KC's default screener (same as FA in template.html), for the daily snapshot
EXCL = {"Consumer Cyclical", "Consumer Defensive", "Basic Materials", "Financial Services", "Healthcare", "Real Estate",
        "Industrials"}


def pass_kc(s, y=False):
    """KC's default conditions on today's numbers, or yesterday's technicals when y is True."""
    if y:
        d50, x50, vol = s.get("pd50"), s.get("px50"), s.get("pvol")
        c = s.get("pc")
        if "pc" not in s and s.get("chg") is not None and s["chg"] > -100:
            c = s["c"] / (1 + s["chg"] / 100)
    else:
        d50, x50, vol, c = s["d50"], s["x50"], s["vol"], s["c"]
    above = s.get("pabove50" if y else "above50", d50 is not None and d50 > 0)
    ok = lambda k, f: s.get(k) is not None and f(s[k])
    return (s.get("us") is not False and ok("mcap", lambda v: v >= 0.3) and ok("sq", lambda v: v > 5)
            and ok("sa", lambda v: v > 0) and ok("inst", lambda v: v > 10) and above and bool(x50)
            and ok("beta", lambda v: v > 1) and (vol or 0) > 50000 and c is not None and c > 20 and s.get("sec") not in EXCL)


def snapshot(data):
    """What the page showed today, kept for 歷史日期檢視 (never rebuilt later from newer data)."""
    st = data["stocks"]
    kc = [s for s in st if pass_kc(s)]
    comparable = {s["s"] for s in st if not s.get("fill") and not s.get("prevMissing")
                  and s.get("vol") is not None and s.get("pvol") is not None and s.get("pd50") is not None}
    was = {s["s"] for s in st if s["s"] in comparable and pass_kc(s, y=True)}
    row = lambda s: [s["s"], s.get("n"), s["c"], s["chg"], s["rsr"], s["d50"], s["tt"], s["mvp"], s.get("sec"), s.get("edate")]
    return dict(d=data["asof"], built=data.get("built"), hist=data["hist"][-2:], rules=data["rules"],
                tech=dict(hist=data["tech"]["hist"][-2:], rules=data["tech"]["rules"]) if data.get("tech") else None,
                breadth=data["breadth"], sectors=data["sectors"], rebound=data.get("rebound"), panic=data.get("panic"),
                fng={k: (data.get("fng") or {}).get(k) for k in ("score", "rating")},
                kc=[row(s) for s in sorted(kc, key=lambda s: -(s["rsr"] or 0))], kc_in=sorted(({s["s"] for s in kc} & comparable) - was),
                kc_out=sorted(was - {s["s"] for s in kc}))


def track_membership(state, snapshot, previous):
    """Track consecutive saved sessions only. Missing history breaks a streak."""
    day = snapshot["d"]
    members = {row[0] for row in snapshot["kc"]}
    from .mkt import adjacent_session
    contiguous = previous and adjacent_session(previous, 1) == day
    for ticker, item in state.items():
        if ticker not in members and item["count"]:
            item.update(count=0, left=day if contiguous else None)
    for ticker in members:
        item = state.setdefault(ticker, {"count": 0})
        if not contiguous or not item["count"]:
            item.update(since=day, count=0, limited=not contiguous)
        item["count"] += 1


def keep_history(data, folder):
    """Save today's snapshot into `folder` (a checkout of the history branch) and publish all of them under site/h/.
    Returns (when the latest 盤前需知 was made, its New York date), or (None, None) if there is none yet."""
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{data['asof']}.json").write_text(json.dumps(public_risk_data(snapshot(data)), ensure_ascii=False, separators=(",", ":")),
                                                 encoding="utf-8")
    out = OUT / "h"
    out.mkdir(parents=True, exist_ok=True)
    days = sorted(f.stem for f in folder.glob("20*.json"))
    membership, previous = {}, None
    for d in days:
        old = json.loads((folder / f"{d}.json").read_text(encoding="utf-8"))
        if d <= data["asof"] and "kc" in old and old.get("d") == d:
            track_membership(membership, old, previous)
            previous = d
        (out / f"{d}.json").write_text(json.dumps(public_risk_data(old), ensure_ascii=False), encoding="utf-8")
    data["kcHistory"] = membership
    (out / "index.json").write_text(json.dumps(days), encoding="utf-8")
    # 盤前需知 briefs (written by kcdt.premarket) are kept in the same folder under pm/
    pm, pm_out = folder / "pm", OUT / "pm"
    if pm.is_dir():
        pm_out.mkdir(parents=True, exist_ok=True)
        for f in pm.glob("20*.json"):
            (pm_out / f.name).write_bytes(f.read_bytes())
        days = sorted(f.stem for f in pm_out.glob("20*.json") if is_trading_day(f.stem))
        (pm_out / "index.json").write_text(json.dumps(days), encoding="utf-8")
        if days:
            return json.loads((pm_out / f"{days[-1]}.json").read_text(encoding="utf-8")).get("t"), days[-1]
    return None, None


def write_stock_pages(pages, built=None):
    folder = OUT / "s"
    folder.mkdir(parents=True, exist_ok=True)
    for t, page in pages.items():
        (folder / f"{t}.json").write_text(json.dumps(dict(page, built=built), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


# How many slow one-by-one Yahoo calls a run may make. The close build ("close") only takes the
# companies that just reported plus a few others, so the new close is on the site within ~10 minutes; the midday
# run ("warm", refresh.yml) works through the rest of the cache without publishing anything.
BUDGET = {
    "close": dict(fund=60, prof=30, edates=80),
    "warm": dict(fund=300, prof=450, edates=400),
}


def snapshot_done(day, folder):
    """True when the history branch already has `day`'s snapshot, built after that day's close."""
    f = pathlib.Path(folder) / f"{day}.json"
    if not f.exists():
        return False
    try:
        built = json.loads(f.read_text(encoding="utf-8")).get("built")
    except ValueError:
        return False
    after = pd.Timestamp(day, tz=NY) + pd.Timedelta(minutes=close_minute(day) + 20)
    return bool(built) and pd.Timestamp(built.replace("Z", "+00:00")) >= after


def drop_open_session(px, now=None):
    """Remove today's row while New York is still trading: it holds intraday prices, not a close."""
    now = now or pd.Timestamp.now(tz=NY)
    last = px["Close"].index[-1]
    if last.strftime("%Y-%m-%d") == now.strftime("%Y-%m-%d") and now.hour * 60 + now.minute < close_minute(last) + 20:
        print(f"dropping {last:%Y-%m-%d}: the session is still open ({now:%H:%M} New York)")
        return {f: df.iloc[:-1] for f, df in px.items()}
    return px


def last_day_coverage(px):
    """(share of stocks with a close on the last S&P session, among those that had one the session before, date).

    Yahoo sometimes returns the newest daily bar for the index but not for most stocks (10 Nov 2026 01:10 UTC:
    80 of 2,711 had Monday's bar). build() fills gaps from the day before, so publishing then would label
    Friday's prices as Monday's close, every change 0%."""
    c = px["Close"]
    days = c["^GSPC"].dropna().index.sort_values()
    if len(days) < 2:
        raise ValueError("Missing S&P 500 sessions")
    c = c.sort_index().loc[days[-2:], [t for t in c.columns if not t.startswith("^")]]
    valid = (c > 0) & (c < float("inf"))
    had = valid.iloc[0]
    return float(valid.iloc[1][had].mean()) if had.any() else 0.0, days[-1].strftime("%Y-%m-%d")


def say(msg, t0=time.time()):
    print(f"[{(time.time() - t0) / 60:4.1f} min] {msg}", flush=True)


MIN_COVERAGE = 0.90


def price_day(now):
    # Match drop_open_session's 20-minute buffer, including shortened sessions.
    if is_trading_day(now) and now.hour * 60 + now.minute >= close_minute(now) + 20:
        return now.date().isoformat()
    return close_due(now)


def checked_prices(meta, now=None):
    """Retry the entire adjusted series once. Never splice bars from different downloads."""
    for attempt in range(2):
        try:
            raw = fetch_prices(meta)
            at = now if now is not None else pd.Timestamp.now(tz=NY)
            px = drop_open_session(raw, at)
            cover, last = last_day_coverage(px)
            expected = price_day(at)
            say(f"prices to {last}: {cover:.1%} of stocks have that day's close (expected {expected})")
            if last == expected and cover >= MIN_COVERAGE:
                return px
        except (RuntimeError, ValueError, KeyError, IndexError, OSError) as exc:
            say(f"Price download or validation failed: {type(exc).__name__}")
        if attempt == 0:
            say("Retrying prices in 30 seconds")
            time.sleep(30)
    return None


def main():
    if os.name == "nt" and not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    mode = os.environ.get("KCDT_MODE", "close")
    budget = BUDGET[mode]
    hist = os.environ.get("KCDT_HISTORY", ROOT / "hist")
    out = os.environ.get("GITHUB_OUTPUT")
    if "--if-due" in sys.argv:
        # a scheduled backup run: stop when the day's close is already published
        now = pd.Timestamp.now(tz=NY)
        day = close_due(now)
        if day != now.strftime("%Y-%m-%d") or snapshot_done(day, hist):
            print(f"not due ({now:%Y-%m-%d %H:%M} New York; last close {day} "
                  f"{'already published' if snapshot_done(day, hist) else 'is not today'})")
            if out:
                open(out, "a").write("run=false\n")
            return
    meta = universe()
    px = checked_prices(meta)
    if px is None:
        if mode == "close" and out and "--reuse-same-close" in sys.argv:
            print("::warning::New prices failed validation. Checking for an already published same-session close.")
            with open(out, "a") as outputs:
                outputs.write("run=reuse\n")
            return
        sys.exit("No valid current close after retry. No fresh data published.")
    # Nasdaq's calendar first: its confirmed reports decide which cached fundamentals are a quarter behind
    earn_status = {}
    earn, done = earnings_calendar(cache_file=ROOT / "cache" / "earnings_done.json", status=earn_status)
    reports = report_times(done)
    say("earnings calendar")
    all_meta = meta
    meta = meta.loc[[not instrument_type(t, name) for t, name in meta["n"].items()]]
    if mode != "warm":
        nasdaq_recent_gaps(px, meta.index)
    want = wants_fundamentals(px, meta)
    # Stocks outside the screener's pool keep the fundamentals fetched while they were in it; when such a company
    # reports, refresh it too, so it doesn't sit under 「業績後待更新」 for weeks (10 Nov 2026: 156 stocks, 78 of them
    # last fetched 28 Oct, while the midday run had nothing to do).
    fpath = ROOT / "cache" / "fundamentals.json"
    cached = json.loads(fpath.read_text()) if fpath.exists() else {}
    now = time.time()
    extra = {t for t in meta.index if t in cached and (reported_after_fetch(cached[t], reports.get(t), now)
                                                         or retry_due(cached[t], reports.get(t), now))} - set(want)
    print(f"fundamentals: {len(extra)} stocks outside the screener pool reported since their last fetch")
    pool, want = set(want), sorted(set(want) | extra)
    if mode == "warm":
        # KC, 15 Nov 2026: every stock page should have revenue / EPS, not only the screener's pool (ORCL, HD, BAC had
        # none). The midday run fills the rest of the market with the calls the pool leaves over (same 300-call cap,
        # pool first), on a 21-day turn; a stock that left the pool keeps being refreshed (CRM, DELL sat at 28 Oct).
        want = sorted(set(want) | set(meta.index))
    del cached
    fund = fundamentals(want, fpath, max_calls=budget["fund"], reports=reports, first=pool, hot=kc_technical(px, meta),
                        ownership_symbols=meta.index, ownership_limit=100 if mode == "warm" else 40)
    say("fundamentals")
    # Quarterly GAAP data is verified against EDGAR after building the vendor
    # rows. No additional per-stock Nasdaq revenue requests on either path.
    prof = profiles(list(meta.index), ROOT / "cache" / "profiles.json", have={t for t, r in fund.items() if r.get("ind")},
                    max_calls=budget["prof"])
    say("profiles")
    # Yahoo's next date for everything without a set one yet (Nasdaq's dates without a time can be projections)
    soon = {t for t, e in earn.items() if e[1]} | {t for t, r in fund.items() if (r.get("edate") or 0) > time.time()}
    # Nasdaq-100 first, then Nasdaq dates without a time (they can be projections: BABA, DELL, ORCL), then by size
    cap = lambda t: (fund.get(t, {}).get("mcap") or 0) / 1e9 or (earn.get(t) or [None] * 3)[2] or 0
    order = sorted(meta.index, key=lambda t: (not meta.at[t, "ndx"], not (t in earn and not earn[t][1]), -cap(t), t))
    ydates = earnings_dates(order, ROOT / "cache" / "earnings_dates.json", known=soon, max_calls=budget["edates"])
    say("earnings dates")
    if mode == "warm":
        # Warm only the SEC cache, using a published session so partial intraday bars cannot enter it.
        try:
            published = read_snapshot(SITE + "data.json")
            status = supplement(published["stocks"], published["asof"], ROOT / "cache" / "sec_quarters.json",
                                max_calls=200, seconds=180)
            say(f"Midday SEC review: {status}")
        except (OSError, ValueError, KeyError) as exc:
            print("SEC cache warm-up deferred:", exc)
        print("warm run: caches refreshed, nothing published")
        return
    from .edgar_directory import add_directory, refresh
    from .verified import separate_products
    today = pd.Timestamp.now(tz=NY).date()
    try:
        listings, products = load_listings(ROOT / "cache", today, published_url=SITE + "data.json")
    except (RuntimeError, OSError, ValueError, TypeError, AttributeError) as exc:
        say(f"IPO directory deferred: {exc}")
        listings, products = None, {}
    sec_funds = refresh(ROOT / "cache", today.isoformat(), etfs=True)
    all_meta, products = separate_products(all_meta, products, sec_funds, listings[0] if listings else {})
    from .fetch import verify_volume, close_reasons
    volume_status, provisional = None, set()
    try:
        volume_status, provisional = verify_volume(px, meta)
        say(f"Closing volume: {volume_status}")
    except Exception as exc:
        say(f"Volume check deferred: {type(exc).__name__}")
        provisional = set(meta.index)
    data = build(px, all_meta, fund, fear_greed(ROOT / "cache" / "fear_greed.json"), earn, done, prof, ydates)
    data["earnStatus"] = earn_status
    if volume_status:
        data["volumeStatus"] = volume_status
    for row in data["stocks"]:
        if row["s"] in provisional and not row.get("fill"):
            row["volumeProvisional"] = True
    review_large_moves(data["stocks"], px["Close"], px["Close"]["^GSPC"].dropna().index)
    from .edgar_directory import confirm_reports
    try:
        confirm_reports(data["stocks"], ROOT / "cache", data["asof"], directory_day=today.isoformat())
    except Exception as exc:
        say(f"SEC results deferred: {type(exc).__name__}")
    def quarter_status():
        rows = data["stocks"]
        return dict(full=coverage(rows)[1], total=len(rows), mismatch=sum(eps_issue(s) == "mismatch" for s in rows),
                    missing=sum(not s.get("eqv") for s in rows), noHolders=sum(s.get("inst") is None for s in rows))
    say(f"Before SEC: {quarter_status()}")
    data["secStatus"] = supplement(data["stocks"], data["asof"], ROOT / "cache" / "sec_quarters.json", max_calls=150)
    data["fcov"] = list(coverage(data["stocks"]))
    say(f"SEC quarters: {data['secStatus']}")
    say(f"After SEC: {quarter_status()}")
    data["etfNames"] = products
    if listings is not None:
        data["ipoStatus"] = listings[4]
        data["listings"] = searchable(px, data["stocks"], data["special"], listings)
        for row in data["stocks"]:
            if row.get("fill") and row["s"] not in listings[0]:
                row["listingReview"] = True
    else:
        say("Using last published IPO directory")
        try:
            published = read_snapshot(SITE + "data.json")
            prior = published.get("listings", {})
            ranked = {s["s"] for s in data["stocks"]}
            data["etfNames"].update({t: n for t, n in published.get("etfNames", {}).items()
                                     if t not in ranked and t not in products})
            occupied = {s["s"] for s in data["stocks"]} | set(data["special"])
            data["listings"] = {t: {k: v for k, v in row.items() if k not in ("chg", "d50", "ma50")}
                                for t, row in prior.items() if t not in occupied and
                                not row.get("expected")}
            from .ipo import recover_upcoming
            upcoming = {}
            data["ipoStatus"] = dict(checked=today.isoformat(), months=[])
            recover_upcoming(today, data["ipoStatus"], upcoming, published)
            for t, (name, when) in upcoming.items():
                if t not in occupied:
                    data["listings"].setdefault(t, dict(n=name, expected=when))
        except (OSError, ValueError, TypeError, AttributeError) as fallback_error:
            say(f"Last published IPO names unavailable: {fallback_error}")
    official_etfs = add_directory(data, ROOT / "cache", today.isoformat(), fund_names=sec_funds)
    from .edgar_directory import offerings
    try:
        data["ipoFilings"] = offerings(ROOT / "cache", today)
        say(f"SEC recent registrations and prospectuses: {len(data['ipoFilings'])}")
    except Exception as exc:
        say(f"SEC offering index deferred: {type(exc).__name__}")
    try:
        close_reasons(data["stocks"], px, data["asof"])
    except Exception as exc:
        say(f"Price issue classification deferred: {type(exc).__name__}")
    for ticker in data["etfNames"].keys() & data.get("listings", {}).keys():
        data["listings"].pop(ticker)
    from .agency import save_calendar
    econ = economic_calendar(agencies=True, releases=True, labels_file="cache/econ_labels.json",
                                                         days_file="cache/econ_days.json", published_url=SITE + "data.json")
    save_calendar(data, econ)
    update_news(data, headlines(), published_url=SITE + "updates.json")
    if len(data["stocks"]) < 1000:
        sys.exit(f"only {len(data['stocks'])} stocks computed, refusing to publish")
    data["built"] = now_utc()
    data["stockBuilt"] = data["built"]
    # single-stock ETFs for the search box and the stock page's 相關 ETF (never stops the build)
    try:
        from .etfs import etf_map, single_stock
        pool = {s["s"] for s in data["stocks"]}
        if official_etfs:
            data["etfs"] = single_stock(list(data["etfNames"].items()), pool)
        else:
            data["etfs"] = etf_map(sorted(pool), ROOT / "cache" / "etfs.json")
    except Exception as e:  # noqa: BLE001
        print(f"ETF map skipped: {e}")
        data["etfs"] = {}
    data["mhol"] = sorted(HOLIDAYS)
    data["earlyCloses"] = sorted(EARLY_CLOSES)
    OUT.mkdir(exist_ok=True)
    data["pm_t"], data["pm_d"] = keep_history(data, hist)
    from .nq import update as update_nq
    update_nq(data, previous_url=SITE + "updates.json")
    data["checks"] = run_checks(data)
    for c in data["checks"]:
        print("check:", "ok" if c["lv"] == 0 else "LOOK" if c["lv"] == 1 else "PROBLEM", c["t"])
    write_page(data)
    write_stock_pages(stock_pages(px, data["stocks"]), data["built"])
    if out:
        open(out, "a").write("run=true\n")
    say("site written")
    print(f"built {data['asof']}: score {data['hist'][-1]['score']}, "
          f"{len(data['stocks'])} stocks, {data['nfund']} with fundamentals")
    have = lambda k: sum(1 for x in data["stocks"] if x.get(k) is not None)
    tech = data["tech"]["hist"][-1]["score"] if data["tech"] else None
    print(f"coverage: 3q revenue {have('g3r')}, 3q eps {have('g3e')}, 2y {have('yr')}, eps forecast {have('e0')}; "
          f"tech score {tech}, panic {data['panic']}, fear & greed {(data['fng'] or {}).get('score')}")


if __name__ == "__main__":
    main()
