"""python -m kcdt.premarket [--if-due] -> 每日盤前需知, ready about 3 hours before the New York open.

Runs on top of the last full build (site/data.json) and writes site/pm/DATE.json plus site/pm/index.json; with
KCDT_HISTORY set, the day's brief is also kept in that folder (the history branch) under pm/.
--if-due: only run on a US weekday between 05:30 and 16:00 New York time when today's brief doesn't exist yet,
so two cron times (one per side of daylight saving) give one brief a day. GitHub has started the scheduled runs
up to 7 hours late (06 Nov 2026: 11:56 New York), so a brief made after the 09:30 open is still published, marked
late=True so the page says it came out after the open."""
import io
import json
import os
import pathlib
import sys
import time

import pandas as pd
import requests

from .__main__ import OUT, ROOT, now_utc, pass_kc, write_page
from .fetch import NASDAQ_UA, EARN_TIME, economic_calendar

from .mkt import NY, adjacent_session, is_trading_day

IDX = [("NDX", "^NDX", "Nasdaq-100 指數"), ("SPX", "^GSPC", "標普 500 指數")]
ETF = [("QQQ", "Nasdaq-100 ETF"), ("SPY", "標普 500 ETF")]
MKT = [("VXN", "^VXN", "Nasdaq-100 波幅指數"), ("VIX", "^VIX", "VIX 恐慌指數"), ("DXY", "DX-Y.NYB", "美元指數"), ("CL", "CL=F", "紐約原油期貨"), ("GC", "GC=F", "黃金期貨")]
WORLD = [("N225", "^N225", "日經 225"), ("HSI", "^HSI", "恒生指數"), ("DAX", "^GDAXI", "德國 DAX")]
QUOTE = "https://finance.yahoo.com/quote/"
TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            "daily-treasury-rate-archives/par-yield-curve-rates-{y}.csv")


def _r(x, d=2):
    return None if x is None or pd.isna(x) else round(float(x), d)


def _iso(ts):
    return pd.Timestamp(ts).tz_convert("UTC").strftime("%Y-%m-%dT%H:%MZ")


# When each daily bar is final: (time zone, minutes after midnight). A bar dated today before then is still trading,
# so the page calls it 最新（日內）, not 收市 (futures, VIX and the dollar index trade before the New York open).
CLOSE = {"^NDX": (NY, 960), "^GSPC": (NY, 960), "^VIX": (NY, 975), "^VXN": (NY, 975), "DX-Y.NYB": (NY, 1020), "CL=F": (NY, 1020),
         "GC=F": (NY, 1020), "^N225": ("Asia/Tokyo", 930), "^HSI": ("Asia/Hong_Kong", 970),
         "^GDAXI": ("Europe/Berlin", 1050)}


def still_open(sym, day, now):
    """True when the bar dated `day` (YYYY-MM-DD) has not closed yet at `now`."""
    tz, m = CLOSE.get(sym, (NY, 960))
    t = pd.Timestamp(now).tz_convert(tz)
    return day > t.strftime("%Y-%m-%d") or (day == t.strftime("%Y-%m-%d") and t.hour * 60 + t.minute < m)


def daily_last(close):
    """Last two daily closes -> value, date and change."""
    c = close.dropna()
    if c.empty:
        return None
    v, d = float(c.iloc[-1]), c.index[-1]
    p = float(c.iloc[-2]) if len(c) > 1 else None
    return dict(v=_r(v), d=pd.Timestamp(d).strftime("%Y-%m-%d"), chg=_r(v - p) if p else None,
                pct=_r((v / p - 1) * 100) if p else None)


def treasury(now, previous=()):
    """Dated daily yields; one unavailable tenor or source cannot cancel the brief."""
    tenors = (("US2Y", "2 Yr", "DGS2", "美國 2 年期國債息率"),
              ("US10Y", "10 Yr", "DGS10", "美國 10 年期國債息率"))
    found = {}
    start = (now - pd.Timedelta(days=14)).date()
    end = (now - pd.Timedelta(days=1)).date()
    sources = [
        ("US Treasury", TREASURY.format(y=now.year), "Date"),
        ("FRED", f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2,DGS10&cosd={start}&coed={end}", "observation_date"),
    ]
    for source, url, date_field in sources:
        try:
            response = requests.get(url, headers={"User-Agent": NASDAQ_UA["User-Agent"]}, timeout=10)
            response.raise_for_status()
            df = pd.read_csv(io.StringIO(response.text))
            df.columns = df.columns.str.strip().str.lstrip("\ufeff")
            if date_field not in df:
                raise ValueError(f"missing {date_field}")
            df.index = pd.to_datetime(df[date_field], errors="coerce")
            df = df[df.index < pd.Timestamp(now.date())].sort_index()
            for key, treasury_col, series, name in tenors:
                col = treasury_col if source == "US Treasury" else series
                if col not in df or key in found:
                    continue
                values = pd.to_numeric(df[col], errors="coerce").replace([float("inf"), -float("inf")], float("nan"))
                latest = daily_last(values)
                if latest:
                    link = url if source == "US Treasury" else f"https://fred.stlouisfed.org/series/{series}"
                    found[key] = dict(k=key, n=name, u="%", src=source, link=link, eod=True, **latest)
        except (requests.RequestException, ValueError, pd.errors.ParserError) as exc:
            print(f"{source} yields unavailable: {exc}")
        if len(found) == len(tenors):
            break
    for item in previous:
        if item.get("v") is not None and (item.get("d") or "9999") < now.date().isoformat():
            key = item.get("k")
            if key in {"US2Y", "US10Y"} and item["d"] > found.get(key, {}).get("d", ""):
                found[key] = dict(item, carried=True)
    return [found.get(key, dict(k=key, n=name, v=None, missing=True)) for key, _, _, name in tenors]


def _earn_day(day):
    from .fetch import _earn_rows  # same request, with retries
    return _earn_rows(day)


def _money(x):
    try:
        return float(str(x).replace("$", "").replace(",", "").replace("(", "-").replace(")", ""))
    except ValueError:
        return None


def reported_eps(t, day):
    """Yahoo's reported EPS for the report dated `day` (usually there within a few hours)."""
    import yfinance as yf
    try:
        e = yf.Ticker(t).get_earnings_dates(limit=4)
    except Exception as x:
        print("earnings dates failed:", t, x)
        return None
    if e is None or e.empty:
        return None
    e = e[[pd.Timestamp(i).tz_convert(NY).strftime("%Y-%m-%d") == day for i in e.index]]
    if e.empty or pd.isna(e["Reported EPS"].iloc[0]):
        return None
    row = e.iloc[0]
    return dict(est=_r(row.get("EPS Estimate")), rep=_r(row["Reported EPS"]), sur=_r(row.get("Surprise(%)"), 1))


def prev_bday(day):
    return adjacent_session(day, -1)


def next_bday(day):
    return adjacent_session(day, 1)


def _calendar_for(day, by, prior=()):
    """Keep a failed calendar distinct from a successful empty one. Never infer actual EPS."""
    feed = _earn_day(day)
    rows = {}
    for item in feed or []:
        t = (item.get("symbol") or "").strip().replace(".", "-")
        if t in by:
            rows[t] = (EARN_TIME.get(item.get("time")), _money(item.get("epsForecast")))
    if not rows:
        for item in prior:
            t = item.get("s")
            s = by.get(t)
            if not s or (s.get("econf") and s.get("edate") != day and s.get("erep") != day):
                continue
            rows[t] = (item.get("tm"), item.get("est"))
        for t, s in by.items():
            if s.get("erep") == day:
                tm = s.get("lastSession")
            elif s.get("econf") and s.get("edate") == day:
                tm = s.get("etime")
            else:
                continue
            old_tm, est = rows.get(t, (None, None))
            rows[t] = (tm or old_tm, est)
        return rows, feed is None or bool(rows)
    return rows, False


def earnings(today, stocks, prior=None, pending=None):
    """Today's reporters in the universe, last night's / this morning's that are already out with EPS, and the
    next trading day's (so the brief the day before already says who reports tomorrow)."""
    by = {s["s"]: s for s in stocks}
    big = lambda s: s.get("ndx") or (s.get("mcap") or 0) >= 10
    y, tomorrow = prev_bday(today), next_bday(today)
    calendars = {}
    for day in (today, tomorrow, y):
        fallback = ()
        if prior and prior.get("d") == y:
            if day == y:
                fallback = prior.get("earn_today") or ()
            elif day == today and prior.get("nd") == today:
                fallback = prior.get("earn_next") or ()
        calendars[day], uncertain = _calendar_for(day, by, fallback)
        if uncertain and pending is not None:
            pending.append(day)

    def listed(day):
        return [dict(s=t, n=by[t].get("n"), tm=tm, est=est, ndx=bool(by[t].get("ndx")),
                     mcap=by[t].get("mcap")) for t, (tm, est) in calendars[day].items()]

    out_today, out_next = listed(today), listed(tomorrow)
    done = []
    for day, tm_want in [(y, "amc"), (today, "bmo")]:
        for t, (tm, _) in calendars[day].items():
            s = by[t]
            if tm != tm_want or not big(s):
                continue
            eps = reported_eps(t, day)
            if eps:
                done.append(dict(s=t, n=s.get("n"), d=day, tm=tm, ndx=bool(s.get("ndx")), mcap=s.get("mcap"), **eps))
            time.sleep(0.3)
    key = lambda x: (not x["ndx"], -(x.get("mcap") or 0))
    return sorted(out_today, key=key), sorted(done, key=key), sorted(out_next, key=key)


def live_results(data, now, prev=None):
    """Same-day results for today's large reporters (Nasdaq-100 or 100 億美元+), so the 盤前需知 page can show
    actual EPS and the extended-hours move that evening instead of the next morning. Pre-market reporters are
    looked up from 07:00 New York, after-close ones from 16:00; results found earlier the same day are kept.
    Returns {d, t, rows}, or None on a weekend or before 07:00."""
    today = now.strftime("%Y-%m-%d")
    m = now.hour * 60 + now.minute
    if now.weekday() >= 5 or m < 420:
        return None
    by = {s["s"]: s for s in data.get("stocks") or []}
    big = lambda s: s.get("ndx") or (s.get("mcap") or 0) >= 10
    old = {r["s"]: r for r in (prev or {}).get("rows", [])} if (prev or {}).get("d") == today else {}
    rows = []
    calendar, _ = _calendar_for(today, by, old.values())
    for t, item in old.items():
        if t in by and item.get("rep") is not None:
            calendar.setdefault(t, (item.get("tm"), item.get("est")))
    for t, (tm, est) in calendar.items():
        if not big(by[t]):
            continue
        row = dict(s=t, tm=tm, est=est)
        if old.get(t, {}).get("rep") is not None:
            row.update({k: old[t][k] for k in ("est", "rep", "sur") if old[t].get(k) is not None})
        elif m >= (420 if tm == "bmo" else 960):
            eps = reported_eps(t, today)
            if eps:
                row.update({k: v for k, v in eps.items() if v is not None})
            time.sleep(0.3)
        rows.append(row)
    if not rows:
        return dict(d=today, t=now_utc(), rows=[])
    mv = movers(_yf_bars(sorted(r["s"] for r in rows), "5d", "5m", True), now)
    for r in rows:
        x = mv.get(r["s"])
        if x and x["t"][:10] >= today:
            r["mv"] = dict(pct=x["pct"], when=x["when"], t=x["t"])
    print(f"live results {today}: {sum(r.get('rep') is not None for r in rows)} of {len(rows)} reported")
    return dict(d=today, t=now_utc(), rows=rows)


def movers(bars, now):
    """Extended-hours move against the last regular-session close, per ticker. bars: {ticker: 5-minute frame}.
    "pre" when the latest quote is from a later day than that close (this morning), else "post" (after the close)."""
    out = {}
    for t, b in bars.items():
        b = b.dropna(subset=["Close"])
        b = b[b.index <= now]
        if b.empty:
            continue
        mins = b.index.hour * 60 + b.index.minute
        reg = b[(mins >= 570) & (mins < 960)]
        if reg.empty:
            continue
        close = float(reg["Close"].iloc[-1])
        after = b[b.index > reg.index[-1]]
        if after.empty:
            continue
        last, ts = float(after["Close"].iloc[-1]), after.index[-1]
        out[t] = dict(c=_r(close), v=_r(last), pct=_r((last / close - 1) * 100), t=_iso(ts),
                      when="pre" if ts.normalize() > reg.index[-1].normalize() else "post")
    return out


def _yf_bars(tickers, period, interval, prepost):
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), 50):
        part = tickers[i:i + 50]
        try:
            df = yf.download(part, period=period, interval=interval, prepost=prepost, auto_adjust=False,
                             progress=False, threads=False, group_by="ticker")
        except Exception as e:
            print("download failed:", e)
            continue
        for t in part:
            try:
                g = df[t] if isinstance(df.columns, pd.MultiIndex) else df
            except KeyError:
                continue
            if g.index.tz is None:
                g.index = g.index.tz_localize("UTC")
            out[t] = g.tz_convert(NY)
        if i + 50 < len(tickers):
            time.sleep(2)
    return out


def _econ_today(econ, today):
    """Releases dated today (New York) and anything released in the last 24 hours."""
    now = pd.Timestamp.now(tz="UTC")
    keep = []
    for e in econ:
        u = pd.Timestamp(e["u"]) if e.get("u") else None
        if e.get("d") == today or (u is not None and now - pd.Timedelta(hours=24) <= u <= now):
            keep.append(e)
    return keep


KEY = ("FOMC", "Fed Interest Rate", "CPI", "PCE", "GDP", "Nonfarm", "Unemployment Rate", "Initial Jobless", "Retail Sales",
       "ISM", "PPI", "JOLTS", "Consumer Confidence", "Michigan Consumer Sentiment", "Durable Goods Orders")


def build_brief(data, now=None):
    import yfinance as yf  # noqa: F401  (imported here so tests can stub the fetchers)
    now = now or pd.Timestamp.now(tz=NY)
    today = now.strftime("%Y-%m-%d")
    stocks = data["stocks"]
    dl = {}
    for k, y, n in IDX + MKT + WORLD:
        try:
            c = yf.download(y, period="10d", interval="1d", auto_adjust=False, progress=False)["Close"]
            c = c[y] if isinstance(c, pd.DataFrame) else c
            x = daily_last(c)
            if x:
                live = still_open(y, x["d"], now)
                dl[k] = dict(k=k, n=n, sym=y, link=QUOTE + y, eod=not live, live=live, **x)
        except Exception as e:
            print("daily failed:", y, e)
    previous, prior = [], {}
    last_brief = data.get("pm_d")
    if last_brief and last_brief <= today:
        try:
            prior = json.loads((OUT / "pm" / f"{last_brief}.json").read_text(encoding="utf-8"))
            previous = prior.get("mkt", [])
        except (OSError, ValueError):
            pass
    mkt = [dl[k] for k, _y, _n in MKT if k in dl] + treasury(now, previous)
    world = [dl[k] for k, _y, _n in WORLD if k in dl]
    idx = [dl[k] for k, _y, _n in IDX if k in dl]
    econ = economic_calendar(agencies=True, releases=True, labels_file=str(ROOT / "cache" / "econ_labels.json"),
                             days_file=str(ROOT / "cache" / "econ_days.json"), prev=data.get("econ")) or data.get("econ") or []
    for e in econ:
        e["key"] = e.get("imp") == 3 or any(k.lower() in (e.get("e") or "").lower() for k in KEY)
    pending = []
    earn_today, earn_done, earn_next = earnings(today, stocks, prior, pending)
    want = {s["s"] for s in stocks if s.get("ndx") or pass_kc(s) or (s.get("mcap") or 0) >= 50}
    want |= {e["s"] for e in earn_today + earn_done} | {t for t, _n in ETF}
    mv = movers(_yf_bars(sorted(want), "5d", "5m", True), now)
    etf = [dict(k=t, n=n, link=QUOTE + t, **mv[t]) for t, n in ETF if t in mv]
    b = dict(d=today, t=now_utc(), asof=data.get("asof"), idx=idx, etf=etf, mkt=mkt, world=world, econ=_econ_today(econ, today),
             earn_pending=pending, earn_today=earn_today, earn_done=earn_done, earn_next=earn_next, nd=next_bday(today), movers=mv)
    if now.hour * 60 + now.minute >= 570:
        b["late"] = True  # made after the 09:30 open: the "pre-market" prices include regular-session trading
    b["score"] = [(round(h["score"] * 100 / 16) if h.get("score") is not None else None) for h in (data.get("hist") or [])[-1:]] + \
        [(round(h["score"] * 100 / 16) if h.get("score") is not None else None) for h in ((data.get("tech") or {}).get("hist") or [])[-1:]]
    print(f"premarket {today}: {len(idx)} indices, {len(etf)} ETFs, {len(mkt)} market items, {len(world)} world, "
          f"{len(b['econ'])} releases, {len(earn_today)} reporting today, {len(earn_next)} next day, {len(earn_done)} reported, {len(mv)} movers")
    return b, econ


def publish(brief, folder=None):
    """Write site/pm/DATE.json and the index; keep a copy in the history folder when given."""
    out = OUT / "pm"
    out.mkdir(parents=True, exist_ok=True)
    body = json.dumps(brief, ensure_ascii=False, separators=(",", ":"))
    (out / f"{brief['d']}.json").write_text(body, encoding="utf-8")
    if folder:
        keep = pathlib.Path(folder) / "pm"
        keep.mkdir(parents=True, exist_ok=True)
        (keep / f"{brief['d']}.json").write_text(body, encoding="utf-8")
        for f in keep.glob("20*.json"):
            if not (out / f.name).exists():
                (out / f.name).write_bytes(f.read_bytes())
    days = sorted(f.stem for f in out.glob("20*.json") if is_trading_day(f.stem))
    (out / "index.json").write_text(json.dumps(days), encoding="utf-8")


def due(now, history=None):
    """A weekday between 05:30 and 16:00 New York with no brief for today yet, in the saved site or the history
    branch (the backup runs restore an older site copy when the cache is behind)."""
    m = now.hour * 60 + now.minute
    name = f"{now.strftime('%Y-%m-%d')}.json"
    have = (OUT / "pm" / name).exists() or bool(history and (pathlib.Path(history) / "pm" / name).exists())
    return is_trading_day(now) and 330 <= m < 960 and not have


def main():
    now = pd.Timestamp.now(tz=NY)
    flag = os.environ.get("GITHUB_OUTPUT")
    if not is_trading_day(now) or ("--if-due" in sys.argv and not due(now, os.environ.get("KCDT_HISTORY"))):
        print(f"not due ({now:%Y-%m-%d %H:%M} New York)")
        if flag:
            open(flag, "a").write("run=false\n")
        return
    path = OUT / "data.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    brief, econ = build_brief(data, now)
    publish(brief, os.environ.get("KCDT_HISTORY"))
    from .agency import save_calendar
    save_calendar(data, econ)
    from .nq import update as update_nq
    update_nq(data)
    data["pm_t"], data["pm_d"] = brief["t"], brief["d"]
    from .checks import run as run_checks
    data["checks"] = run_checks(data, now=now)
    write_page(data)
    if flag:
        open(flag, "a").write("run=true\n")


if __name__ == "__main__":
    main()
