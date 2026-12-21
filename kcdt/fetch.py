"""Download data: index member lists from Wikipedia, prices and fundamentals from Yahoo Finance."""
import io
import json
import math
import pathlib
import re
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests
import yfinance as yf

from .verified import supplement_prices
from .checks import QLAG
from .compute import DOW30, INDICES, SECTORS

WIKI = "https://en.wikipedia.org/wiki/"
LISTS = {  # name -> Wikipedia page
    "ndx": "Nasdaq-100",
    "sp500": "List_of_S%26P_500_companies",
    "sp400": "List_of_S%26P_400_companies",
    "sp600": "List_of_S%26P_600_companies",
}
UA = {"User-Agent": "Mozilla/5.0 KCDT"}
NASDAQ_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/124.0 Safari/537.36", "Accept": "application/json"}


def _pick(cols, *keys):
    for k in keys:
        for name, orig in cols.items():
            if name.startswith(k):
                return orig
    return None


def _members(page):
    seen = []
    for url in (WIKI + page, "https://en.wikipedia.org/api/rest_v1/page/html/" + page):
        r = requests.get(url, headers=UA, timeout=30)
        try:
            tables = pd.read_html(io.StringIO(r.text))
        except ValueError:
            tables = []
        seen.append(f"{url} -> HTTP {r.status_code}, {len(r.text)} bytes, table rows {[len(t) for t in tables]}")
        for t in tables:
            if isinstance(t.columns, pd.MultiIndex):
                t.columns = [" ".join(str(x) for x in c if "Unnamed" not in str(x)) for c in t.columns]
            cols = {str(c).strip().lower(): c for c in t.columns}
            sym = _pick(cols, "symbol", "ticker")
            name = _pick(cols, "security", "company", "name")
            sec = _pick(cols, "gics sector", "sector", "icb industry", "industry")
            if sym is not None and name is not None and len(t) >= 80:
                return pd.DataFrame({
                    "s": t[sym].astype(str).str.strip().str.replace(".", "-", regex=False),
                    "n": t[name].astype(str),
                    "gics": t[sec].astype(str) if sec is not None else None,
                })
            if len(t) >= 80:
                seen.append(f"  columns {list(cols)}")
    raise RuntimeError(f"no member table found on {page}: " + " | ".join(seen))


def _nasdaq100():
    """Nasdaq's own list (Wikipedia's Nasdaq-100 page no longer carries the member table)."""
    r = requests.get("https://api.nasdaq.com/api/quote/list-type/nasdaq100", headers=NASDAQ_UA, timeout=30)
    rows = r.json()["data"]["data"]["rows"]
    return pd.DataFrame({"s": [x["symbol"].strip().replace(".", "-") for x in rows],
                         "n": [x["companyName"] for x in rows], "gics": None})


# Nasdaq screener sectors -> the Yahoo/finviz names used everywhere else
NASDAQ_SECTOR = {
    "Technology": "Technology", "Finance": "Financial Services", "Health Care": "Healthcare",
    "Consumer Discretionary": "Consumer Cyclical", "Consumer Staples": "Consumer Defensive",
    "Industrials": "Industrials", "Real Estate": "Real Estate", "Energy": "Energy", "Utilities": "Utilities",
    "Basic Materials": "Basic Materials", "Telecommunications": "Communication Services",
}
SKIP_NAMES = ("Warrant", "Preferred", " Unit", "Rights", "Notes", "Depositary Shares Each")


def _all_us(min_cap=3e8, min_price=12):
    """Every US-listed common stock from Nasdaq's screener, above KC's cap and price floor."""
    r = requests.get("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=10000&download=true",
                     headers=NASDAQ_UA, timeout=60)
    rows = r.json()["data"]["rows"]
    num = lambda x: float(str(x).replace("$", "").replace(",", "") or 0)
    keep = [x for x in rows
            if num(x.get("marketCap")) >= min_cap and num(x.get("lastsale")) >= min_price
            and x["symbol"].isalpha() and not any(w in x["name"] for w in SKIP_NAMES)]
    return pd.DataFrame({"nasdaqCap": [num(x["marketCap"]) for x in keep],
                         "nasdaqIndustry": [(x.get("industry") or "").strip() for x in keep],
                         "s": [x["symbol"].strip() for x in keep], "n": [x["name"].strip() for x in keep],
                         "gics": [NASDAQ_SECTOR.get(x.get("sector")) for x in keep],
                         "us": [x.get("country") == "United States" for x in keep]})


def _list(key, page, cache):
    """Fetch one member list; fall back to the last good copy so one bad source doesn't stop the update."""
    path = cache / f"members-{key}.json"
    tries = ([_nasdaq100, lambda: _members(page)] if key == "ndx" else [_all_us] if key == "usa"
             else [lambda: _members(page)])
    for f in tries:
        try:
            m = f()
            if len(m) >= 80:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(m.to_json(orient="records"))
                return m
        except Exception as e:
            print(f"{key}: source failed: {e}")
    if path.exists():
        print(f"{key}: using cached member list")
        return pd.read_json(path, orient="records")
    raise RuntimeError(f"no member list for {key}")


def universe(cache="cache"):
    """One row per ticker: name, sector, which index lists it belongs to (idx = any of them),
    plus all other US-listed stocks above KC's cap and price floor (usa)."""
    frames = []
    for key, page in {**LISTS, "usa": None}.items():
        try:
            m = _list(key, page, pathlib.Path(cache))
        except RuntimeError:
            if key != "usa":
                raise
            print("usa: no list, using index members only")
            continue
        m[key] = True
        frames.append(m)
        print(f"{key}: {len(m)} members")
    any_ = lambda x: bool(x.fillna(False).any())
    u = pd.concat(frames)
    if "us" not in u:
        u["us"] = None
    # index lists come first, so their names and GICS sectors win over the screener's
    supplemental = {k: "first" for k in ("nasdaqCap", "nasdaqIndustry") if k in u}
    u = u.groupby("s").agg({"n": "first", "gics": "first", "us": "first", **supplemental, **{k: any_ for k in LISTS}})
    for k in LISTS:
        u[k] = u[k].fillna(False).astype(bool)
    u["idx"] = u[list(LISTS)].any(axis=1)
    u["gics"] = u["gics"].fillna("")
    return u


def _download(tickers, period, threads=False):
    df = yf.download(tickers, period=period, auto_adjust=True, progress=False, threads=threads)
    return {f: df[f] for f in ("Open", "High", "Low", "Close", "Volume")}


def prices(tickers, period="2y", chunk=50, pause=3, fast=(100, 1, 4)):
    """Download in batches with pauses; Yahoo rate-limits big bursts from cloud IPs.

    The first pass uses `fast` = (batch size, pause, parallel requests): one request at a time took ~9 minutes for
    2,700 tickers, most of the close update. Whatever that pass misses (or all of it, if Yahoo pushes back) is
    fetched again the slow way, one request at a time in batches of `chunk`."""
    parts = {f: [] for f in ("Open", "High", "Low", "Close", "Volume")}
    todo = list(tickers)
    missing = []
    for attempt in range(4):
        missing = []
        size, wait, threads = fast if attempt == 0 and fast else (chunk, pause, False)
        for i in range(0, len(todo), size):
            part = todo[i:i + size]
            try:
                got_df = _download(part, period, threads)
            except Exception as e:
                print("batch failed:", e)
                missing += part
                time.sleep(pause * 10)
                if attempt == 0 and len(missing) > max(200, len(tickers) // 5):
                    # Yahoo is pushing back on the fast pass: stop it here and do the rest the slow way
                    missing += todo[i + size:]
                    break
                continue
            c = got_df["Close"]
            got = [t for t in part if t in c and not c[t].dropna().empty]
            for f in parts:
                parts[f].append(got_df[f][got])
            missing += [t for t in part if t not in got]
            time.sleep(wait)
        print(f"attempt {attempt + 1}: {len(tickers) - len(missing)}/{len(tickers)} downloaded")
        if len(missing) <= max(3, len(tickers) // 200):  # a few delisted symbols: not worth minutes of retries
            break
        todo = missing
        time.sleep(60 * (attempt + 1) if attempt else 20)
    if len(missing) > len(tickers) * 0.05:
        raise RuntimeError(f"{len(missing)} tickers missing, e.g. {missing[:10]}")
    out = {}
    for f, frames in parts.items():
        df = pd.concat(frames, axis=1)
        out[f] = df.loc[:, ~df.columns.duplicated()]
    return out


# ---- fundamentals (cached; Yahoo allows only a few hundred of these calls per run) ----

INFO_KEYS = {
    "marketCap": "mcap", "beta": "beta", "heldPercentInstitutions": "inst",
    "revenueGrowth": "sq", "earningsQuarterlyGrowth": "eq", "trailingPE": "pe",
    "forwardPE": "fpe", "sector": "ysec", "industry": "ind",
    "firstTradeDateMilliseconds": "ipo", "earningsTimestamp": "edate", "isEarningsDateEstimate": "eest",
}


def _row_values(df, names):
    for n in names:
        if n in df.index:
            return [None if pd.isna(v) else float(v) for v in df.loc[n].tolist()]
    return []


SCHEMA = 2  # bump when _one() starts collecting new fields, so old cache entries refresh first


def _estimate_growth(df):
    """Analyst growth estimates for this and next fiscal year, as fractions."""
    if df is None or df.empty or "growth" not in df:
        return None, None
    g = df["growth"]
    val = lambda k: None if k not in g.index or pd.isna(g[k]) else float(g[k])
    return val("0y"), val("+1y")


def report_history(series):
    """Only rows with reported EPS provide evidence of an actual release."""
    dates = sorted({pd.Timestamp(d).date() for d in series.dropna().index}, reverse=True)
    if not dates:
        return {}
    out = {"reported": dates[0].isoformat()}
    latest = pd.Timestamp(max(series.dropna().index))
    if latest.tzinfo is not None:
        latest = latest.tz_convert("America/New_York")
        minutes = latest.hour * 60 + latest.minute
        if minutes >= 960 or 0 < minutes < 570:
            out["report_session"] = "amc" if minutes >= 960 else "bmo"
    # Use last year's equivalent quarter only for a regular quarterly reporter.
    if len(dates) >= 4 and all(65 <= (a-b).days <= 115 for a, b in zip(dates[:3], dates[1:4])):
        out["expected_month"] = (pd.Timestamp(dates[3]) + pd.DateOffset(years=1)).strftime("%Y-%m")
    return out


def keep_last_fields(old, rec):
    """Keep prior observations outside current inputs, with their original dates."""
    saved = dict(old.get("_lastGood", {}))
    if rec.get("inst") is None and "_instTry" in old:
        rec["_instTry"] = old["_instTry"]
    for key in ("mcap", "sq", "inst", "beta", "pe", "fpe", "reva"):
        if rec.get(key) is not None and rec[key] != []:
            saved.pop(key, None)
        elif old.get(key) is not None and old[key] != [] and old.get("_ts"):
            observed = old.get("_instAt", old["_ts"]) if key == "inst" else old["_ts"]
            saved[key] = dict(value=old[key], at=observed, quarter=old.get("qend"))
    if saved:
        rec["_lastGood"] = saved


def _one(t):
    tk = yf.Ticker(t)
    info = tk.info or {}
    rec = {v: info.get(k) for k, v in INFO_KEYS.items()}
    rec["_v"] = SCHEMA
    q = tk.quarterly_income_stmt
    if q is not None and not q.empty:
        q = q[sorted(q.columns, reverse=True)]  # newest first
        rec["qend"] = pd.Timestamp(q.columns[0]).strftime("%Y-%m-%d")  # end of the latest reported fiscal quarter
        rec["qends"] = [pd.Timestamp(end).date().isoformat() for end in q.columns[:8]]
        rec["revq"] = _row_values(q, ["Total Revenue", "Operating Revenue"])[:8]
        rec["epsq"] = _row_values(q, ["Diluted EPS", "Basic EPS"])[:8]
    a = tk.income_stmt
    if a is not None and not a.empty:
        a = a[sorted(a.columns, reverse=True)]
        rec["reva"] = _row_values(a, ["Total Revenue", "Operating Revenue"])[:4]
        rec["epsa"] = _row_values(a, ["Diluted EPS", "Basic EPS"])[:4]
    # Reported EPS goes back further here than in the income statement (needed for 3 quarters year on year)
    try:
        e = tk.get_earnings_dates(limit=16)
        if e is not None and not e.empty and "Reported EPS" in e:
            e = e["Reported EPS"].dropna().sort_index(ascending=False)
            rec.update(report_history(e))
            rec["epsh"] = [float(x) for x in e.tolist()[:8]]
    except Exception as ex:
        print("earnings dates failed:", t, ex)
    for name, key in (("earnings_estimate", "efc"), ("revenue_estimate", "rfc")):
        try:
            rec[key] = list(_estimate_growth(getattr(tk, name)))
        except Exception as ex:
            print(f"{name} failed:", t, ex)
    return rec


def _blank(rec):
    """True when Yahoo answered with nothing usable (13 Nov 2026: "401 Invalid Crumb" on every call, yfinance still
    returns an empty info dict, and 41 good records were overwritten with blanks: AMAT, CSCO, NBIS lost market cap,
    industry and next earnings date)."""
    return not any(rec.get(k) is not None for k in ("mcap", "ind", "ysec", "beta", "qend")) and not rec.get("revq")


BLANK_STREAK = 10  # this many blank answers in a row: check that Yahoo still answers for a stock it surely knows


def _yahoo_ok():
    try:
        return bool((yf.Ticker("AAPL").info or {}).get("marketCap"))
    except Exception:
        return False


AFTER_REPORT = 20 * 3600  # Yahoo usually has the new quarter by the next day's run


def reported_since(rec, now):
    """True when the company reported after this record was fetched (so its revenue/EPS are a quarter old)."""
    e = rec.get("edate")
    return bool(e) and e + AFTER_REPORT <= now and rec.get("_ts", 0) < e + AFTER_REPORT


def report_times(done):
    """{ticker: "YYYY-MM-DD"} of confirmed reports (Nasdaq's calendar) -> {ticker: unix time of 16:00 New York that
    day}. The time of day isn't known, so take the latest a report can come out (after the close)."""
    return {t: pd.Timestamp(f"{d} 16:00", tz="America/New_York").timestamp() for t, d in (done or {}).items()}


def reported_after_fetch(rec, report, now):
    """True when a confirmed report (unix time from report_times) came after this cached record was fetched."""
    return bool(report) and rec.get("_ts", 0) < report + AFTER_REPORT <= now


RETRY_AFTER = 12 * 3600  # a record still on the quarter before its last report is fetched again after this long
RETRY_DAYS = 45  # ... for up to this many days after the report; then it goes back to the normal 7-day turn


def _reported_time(rec):
    return pd.Timestamp(rec["reported"] + " 16:00", tz="America/New_York").timestamp() if rec.get("reported") else 0


def quarter_behind(rec, report=None):
    """True when the latest quarter in the record ended more than QLAG days before the company's last report
    (Yahoo's own, or Nasdaq's confirmed `report` time): the record is still the quarter before."""
    rep, q = max(rec.get("erep") or 0, report or 0, _reported_time(rec)), rec.get("qend")
    return bool(rep and q) and rep - pd.Timestamp(q).timestamp() > QLAG * 86400


def retry_due(rec, report, now):
    """Fetched after the report, but Yahoo did not have the new quarter yet: try again (at most every RETRY_AFTER)."""
    rep = max(rec.get("erep") or 0, report or 0, _reported_time(rec))
    return (quarter_behind(rec, report) and rep + AFTER_REPORT <= now < rep + RETRY_DAYS * 86400
            and now - max(rec.get("_ts", 0), rec.get("_attempt", 0)) >= RETRY_AFTER)


def recover_ownership(cache, symbols, first, hot, limit, *, seconds=35):
    """Repair just the missing fraction of shares held by institutions. Leave statement timestamps alone."""
    now = time.time()
    deadline = time.monotonic() + seconds
    eligible = [t for t in symbols if t in cache and cache[t].get("inst") is None
                and not cache[t].get("_empty") and cache[t].get("_ts")
                and now - cache[t].get("_instTry", 0) >= RETRY_AFTER]
    # Try each missing symbol before repeatedly checking the same unavailable names.
    eligible.sort(key=lambda t: (cache[t].get("_instTry", 0), t not in hot,
                                 "inst" not in cache[t].get("_lastGood", {}), t not in first, t))
    tried = recovered = failures = 0
    for t in eligible[:limit]:
        if time.monotonic() >= deadline or failures >= 5:
            break
        if tried:
            time.sleep(0.25)
        tried += 1
        rec = cache[t]
        rec["_instTry"] = now
        try:
            table = yf.Ticker(t).get_major_holders()
            # The float-ownership fraction has a different denominator.
            raw = table.at["institutionsPercentHeld", "Value"]
            if isinstance(raw, bool) or not pd.api.types.is_number(raw):
                raise ValueError("missing ownership")
            value = float(raw)
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError("invalid ownership")
        except Exception as exc:
            failures += 1
            print(f"Ownership unavailable: {t} ({type(exc).__name__})")
            continue
        rec.update(inst=value, _instAt=now)
        if rec.get("_lastGood"):
            rec["_lastGood"].pop("inst", None)
            if not rec["_lastGood"]:
                rec.pop("_lastGood")
        recovered += 1
        failures = 0
    print(f"Ownership: {recovered}/{tried} recovered, {len(eligible)-tried} deferred")


def fundamentals(tickers, cache_file, max_age_days=7, max_calls=250, pause=0.6, reports=None, first=None, hot=None,
                 slow_age_days=21, probe=None, ownership_symbols=(), ownership_limit=0):
    """Refresh stale entries for `tickers`: companies that just reported first, then stocks passing KC's technical
    conditions (`hot`) whose record is due, then the ones whose last fetch was still the quarter before (retried),
    then old schema, then oldest.

    reports: {ticker: unix time} from report_times(): Nasdaq's calendar confirms reports that Yahoo's cached
    earnings date missed (it had already moved on, or had none), so those count as just reported too.
    first: among the just-reported, these go first (the screener's pool, ahead of stocks outside it).
    slow_age_days: stocks outside `first` are due after this many days instead of max_age_days, so the whole market
    can have fundamentals within the same daily call budget (they only take the calls the pool leaves over)."""
    path = pathlib.Path(cache_file)
    cache = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    reports = reports or {}
    # a record with quarterly EPS but no quarter end date was saved before that date was collected: it counts as an
    # old-schema record, so it is fetched again ahead of the normal 7-day turn (11 Nov 2026: 59 such, CRM, DELL, HPQ...)
    # a blank record saved while Yahoo was refusing calls (no _empty mark) also counts as old, so it is fetched again first
    blank_due = {t for t in tickers if first and t in first and cache.get(t) and
                 all(cache[t].get(k) is None for k in ("mcap", "ind", "beta")) and
                 now - cache[t].get("_attempt", 0) >= RETRY_AFTER}
    gaps_due = {t for t in (hot or ()) if t in tickers and t in cache
                and (any(cache[t].get(k) is None for k in ("beta", "inst", "sq", "mcap"))
                     or len(cache[t].get("reva") or []) < 2)
                and now - cache[t].get("_attempt", cache[t].get("_ts", 0)) >= 2*86400}
    current = lambda r: r.get("_v", 1) >= SCHEMA and not (r.get("epsq") and not r.get("qend")) and not (r and _blank(r) and not r.get("_empty"))
    age = lambda t: (current(cache.get(t, {})), cache.get(t, {}).get("_ts", 0))
    just = {t for t in tickers if reported_since(cache.get(t, {}), now)
            or (t in cache and reported_after_fetch(cache[t], reports.get(t), now))}
    retry = {t for t in tickers if t in cache and t not in just and retry_due(cache[t], reports.get(t), now)}
    stale = sorted((t for t in tickers if t in just or t in retry or t in blank_due or t in gaps_due or age(t)[0] is False
                    or now - age(t)[1] > (max_age_days if first is None or t in first else slow_age_days) * 86400),
                   key=lambda t: (0 if t in just or t in blank_due else 1 if hot and t in hot else 2 if t in retry else 3,
                                  first is not None and t not in first, age(t)))
    print(f"fundamentals: {len(just)} reported since last fetch, refreshing those first; "
          f"{len(retry)} still on the quarter before their report, trying again")
    done = fails = 0
    streak = []  # (ticker, previous record) of blank answers in a row
    for t in stale[:max_calls]:
        try:
            old = cache.get(t, {})
            rec = _one(t)
            if _blank(rec) and old and not _blank(old):  # keep the good copy and try again next run, not an empty answer
                raise RuntimeError("Yahoo returned no data")
            if _blank(rec):
                rec["_empty"] = True  # Yahoo has nothing for it (closed-end funds, preferreds): normal turn, not every run
                streak.append((t, cache.get(t)))
            else:
                streak = []
            # A partial or older vendor response must not erase a newer quarterly series.
            if old.get("qend") and old["qend"] > (rec.get("qend") or ""):
                for field in ("qend", "qends", "revq", "epsq"):
                    if field in old:
                        rec[field] = old[field]
                    else:
                        rec.pop(field, None)
            keep_last_fields(old, rec)
            rec["_ts"] = now
            # remember the last report date (Yahoo moves earningsTimestamp on to the next report)
            past = old.get("edate") if old.get("edate") and old["edate"] <= now else None
            rec["erep"] = past if past and (not rec.get("edate") or rec["edate"] > now) else old.get("erep")
            if rec.get("edate") and rec["edate"] <= now:
                rec["erep"] = rec["edate"]
            rec["_attempt"] = now
            rep = reports.get(t)
            rec["_fails"] = old.get("_fails", 0) + 1 if _blank(rec) or quarter_behind(rec, rep) else 0
            cache[t] = rec
            done += 1
            if len(streak) >= BLANK_STREAK:
                if not (probe or _yahoo_ok)():
                    # Yahoo is refusing calls, not these stocks: undo the blanks and stop (13 Nov 2026: Invalid Crumb)
                    for u, prev in streak:
                        if prev is None:
                            cache.pop(u, None)
                        else:
                            cache[u] = prev
                    done -= len(streak)
                    print(f"Yahoo answers blank for a known stock too: stopping, {len(streak)} blank answers not saved")
                    break
                streak = []
        except Exception as e:
            fails += 1
            if old:
                old.update(_attempt=now, _fails=old.get("_fails", 0) + 1)
            print("fundamentals failed:", t, e)
            if fails > 25:
                print("too many failures, stopping fundamentals refresh for this run")
                break
            time.sleep(pause * 10)
        time.sleep(pause)
    print(f"fundamentals: {done} refreshed, {len(stale) - done} still stale, {len(cache)} cached")
    if ownership_limit:
        recover_ownership(cache, ownership_symbols, first or set(), hot or set(), ownership_limit)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache))
    return cache


def profiles(tickers, cache_file, have=(), max_calls=450, max_age_days=180, pause=0.4):
    """Yahoo sector and industry for stocks outside the fundamentals list (`have` already has them).
    One cheap call each; these rarely change, so new tickers first and each kept for half a year."""
    path = pathlib.Path(cache_file)
    cache = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    todo = sorted((t for t in tickers if t not in have and now - cache.get(t, {}).get("_ts", 0) > max_age_days * 86400),
                  key=lambda t: cache.get(t, {}).get("_ts", 0))
    done = fails = 0
    for t in todo[:max_calls]:
        try:
            info = yf.Ticker(t).info or {}
            old = cache.get(t, {})
            if (old.get("ysec") or old.get("ind")) and not (info.get("sector") or info.get("industry")):
                # refused or empty answer: keep the copy we have
                raise RuntimeError("Yahoo returned no sector or industry")
            cache[t] = {"ysec": info.get("sector"), "ind": info.get("industry"), "_ts": now}
            done += 1
        except Exception as e:
            fails += 1
            print("profile failed:", t, e)
            if fails > 25:
                print("too many failures, stopping profile refresh for this run")
                break
            time.sleep(pause * 10)
        time.sleep(pause)
    print(f"profiles: {done} fetched, {max(0, len(todo) - done)} still to do, {len(cache)} cached")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache))
    return cache


# ---- quarterly revenue / EPS history from Nasdaq (Yahoo only gives ~5 quarters, too few for 3 quarters YoY) ----

def _money(x):
    """'$44,062(m)' -> 44062e6, '$0.76 (04/27/2025)' -> 0.76, '' -> None."""
    m = re.match(r"\s*(-?)\$?(-?)([\d,]*\.?\d+)\s*(\((m|b|k)\))?", x or "")
    if not m:
        return None
    v = float(m.group(3).replace(",", "")) * {"m": 1e6, "b": 1e9, "k": 1e3}.get(m.group(5), 1)
    return -v if (m.group(1) or m.group(2)) else v


def _nasdaq_quarters(t):
    r = requests.get(f"https://api.nasdaq.com/api/company/{t.replace('-', '.')}/revenue?limit=1", headers=NASDAQ_UA, timeout=8)
    r.raise_for_status()
    rows = ((r.json().get("data") or {}).get("revenueTable") or {}).get("rows") or []
    cols = ["value2", "value3", "value4"]  # fiscal years, newest first
    quarters, cur = [], None
    for row in rows:
        label = row.get("value1", "")
        if label == "Totals":
            break
        if label == "Revenue" and cur is not None:
            cur["rev"] = [_money(row.get(c)) for c in cols]
        elif label == "EPS" and cur is not None:
            cur["eps"] = [_money(row.get(c)) for c in cols]
            cur["ends"] = []
            for c in cols:
                match = re.search(r"\((\d{2}/\d{2}/\d{4})\)", row.get(c) or "")
                end = pd.to_datetime(match[1], format="%m/%d/%Y", errors="coerce") if match else None
                cur["ends"].append(end.date().isoformat() if pd.notna(end) else None)
        elif label not in ("Revenue", "EPS", "Dividends"):
            cur = {"rev": [None] * 3, "eps": [None] * 3}
            quarters.append(cur)
    # newest first: latest fiscal year's quarters in reverse order, then the year before, ...
    seq = [(q["rev"][i], q["eps"][i], q.get("ends", [None]*3)[i]) for i in range(3) for q in reversed(quarters)]
    while seq and seq[0][0] is None:  # quarters of the current year not reported yet
        seq.pop(0)
    out = []
    for rev, eps, end in seq:  # keep only the unbroken run
        if rev is None:
            break
        out.append((rev, eps, end))
    return {"nrev": [x[0] for x in out], "neps": [x[1] for x in out], "nends": [x[2] for x in out]}


def nasdaq_quarters(tickers, cache_file, max_age_days=7, max_calls=400, workers=4, reports=None, pending=(), periods=None):
    """reports: {ticker: last report time}; anything that reported after its cached copy is refreshed first."""
    path = pathlib.Path(cache_file)
    cache = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    reports = reports or {}
    just = {t for t in tickers if reports.get(t) and cache.get(t, {}).get("_ts", 0) < reports[t] + AFTER_REPORT <= now}
    pending = set(pending)
    # A cached EPS series may lag the statement even when the statement itself is current.
    for t, end in (periods or {}).items():
        dates = cache.get(t, {}).get("nends") or []
        if end and dates and dates[0] and dates[0][:7] != end[:7]:
            pending.add(t)
    last_try = lambda t: max(cache.get(t, {}).get("_try", 0), cache.get(t, {}).get("_ts", 0))
    stale = sorted((t for t in set(tickers) | pending if now - last_try(t) >= RETRY_AFTER and
                    (t in just or t in pending or "nends" not in cache.get(t, {}) or now - cache.get(t, {}).get("_ts", 0) > max_age_days * 86400)),
                   key=lambda t: (t not in just, t not in pending, last_try(t), t))[:max_calls]

    def one(t):
        try:
            rec = _nasdaq_quarters(t)
            rec["_ts"] = now
            return t, rec
        except Exception as e:
            print("nasdaq quarters failed:", t, e)
            return t, None

    refreshed = attempted = 0
    batch_size = max(8, 2 * workers)
    with ThreadPoolExecutor(workers) as ex:
        for start in range(0, len(stale), batch_size):
            batch = list(ex.map(one, stale[start:start + batch_size]))
            attempted += len(batch)
            for t, rec in batch:
                old = cache.setdefault(t, {})
                old["_try"] = now
                if not rec or not rec.get("nrev"):
                    continue
                prev = (old.get("nends") or [None])[0]
                end = (rec.get("nends") or [None])[0]
                if prev and (not end or end < prev):
                    continue
                cache[t] = rec
                refreshed += 1
            if all(rec is None for _, rec in batch):
                break
    print(f"nasdaq quarters: {refreshed}/{attempted} refreshed, {len(stale)-attempted} deferred, {len(cache)} cached")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache))
    return cache


# ---- earnings calendar with timing (before the open / after the close) from Nasdaq ----

EARN_TIME = {"time-pre-market": "bmo", "time-after-hours": "amc"}


def _cap_bn(x):
    """'$4,376,559,880,000' -> 4376.56 (US$ bn); blank -> None."""
    try:
        return round(float(str(x).replace("$", "").replace(",", "")) / 1e9, 2)
    except ValueError:
        return None


def _earn_rows(day, tries=2, far=False):
    """One day of Nasdaq's earnings calendar. A failed request is tried again: a day lost here would drop every
    company reporting that day from the calendar (and from 「明日出業績」).
    far: a day many weeks ahead, where an answer with no data just means Nasdaq has nothing listed that far out
    yet, so it isn't asked again (seven such days cost over two minutes of retries per build)."""
    for i in range(tries):
        try:
            r = requests.get(f"https://api.nasdaq.com/api/calendar/earnings?date={day}", headers=NASDAQ_UA, timeout=(3, 5))
            r.raise_for_status()
            data = r.json().get("data")
            if data is None:
                if far:
                    return []
                raise ValueError("no data")
            return data.get("rows") or []
        except Exception as e:
            print(f"earnings calendar failed ({i + 1}/{tries}):", day, e)
            if i + 1 < tries:
                time.sleep(3 * (i + 1))
        finally:
            time.sleep(0.5)
    return None


def earnings_calendar(days=63, back=100, cache_file=None, today=None, *, status=None):
    """({ticker: [date, "bmo" | "amc" | None, market cap in US$ bn | None]} for the next `days` calendar days
    (about a quarter ahead, so the next date of most companies is a scheduled one rather than Yahoo's guess),
    {ticker: date} of reports in the last `back` days that came with an actual EPS, i.e. confirmed as published).

    Past days don't change once the numbers are in, so they are kept in `cache_file` ({date: [tickers]}) and only
    the last few days are asked for again; the first run fills a whole quarter."""
    out, done = {}, {}
    # Plain dates, no timezone: a tz-aware range breaks on the day the clocks change (AmbiguousTimeError on 1 Nov)
    start = pd.Timestamp(today or pd.Timestamp.now(tz="America/New_York").date())
    path = pathlib.Path(cache_file) if cache_file else None
    seen = {}
    if path and path.exists():
        try:
            seen = json.loads(path.read_text())
        except Exception:
            seen = {}
    future_path = path.with_suffix(".upcoming.json") if path else None
    previous = json.loads(future_path.read_text()) if future_path and future_path.exists() else {}
    updated = {}
    recent = (start - pd.Timedelta(days=4)).strftime("%Y-%m-%d")  # late EPS figures still arriving
    span = [d for d in pd.date_range(start - pd.Timedelta(days=back), periods=back + days) if d.weekday() < 5]
    cached = lambda d: d < start and d.strftime("%Y-%m-%d") in seen and d.strftime("%Y-%m-%d") < recent
    # the days still to ask for, a few at a time (one by one took 5 minutes of a 15-minute build)
    ask = sorted((d for d in span if not cached(d)), key=lambda d: abs(d - start))
    far = start + pd.Timedelta(days=42)
    fetched = dict.fromkeys(ask)
    with ThreadPoolExecutor(4) as ex:
        for start_at in range(0, len(ask), 4):
            batch = ask[start_at:start_at + 4]
            fetched.update(zip(batch, ex.map(lambda d: _earn_rows(d.strftime("%Y-%m-%d"), far=d >= far), batch)))
            if all(fetched[d] is None for d in batch):
                print(f"earnings calendar: source unavailable, {len(ask)-start_at-len(batch)} dates deferred")
                break
    if status is not None:
        missing = sum(rows is None for rows in fetched.values())
        status.update(unavailable=bool(fetched) and missing == len(fetched), missingDays=missing)
    for d in span:
        day = d.strftime("%Y-%m-%d")
        if cached(d):
            for sym in seen[day]:
                done[sym] = max(done.get(sym, day), day)
            continue
        got = set(seen.get(day, []))
        for sym in got:
            done[sym] = max(done.get(sym, day), day)
        if fetched[d] is None:
            for sym, record in (previous.get(day, {}) if d >= start else {}).items():
                out.setdefault(sym, record[:3] + [record[3], True])
                updated.setdefault(day, {})[sym] = record
            continue
        for row in fetched[d]:
            sym = (row.get("symbol") or "").strip().replace(".", "-")
            if not sym:
                continue
            has_result = row.get("eps") is not None and re.search(r"\d", str(row["eps"]))
            if d <= start and has_result:
                done[sym] = max(done.get(sym, day), day)
                got.add(sym)
            elif d >= start and sym not in out:
                out[sym] = [day, EARN_TIME.get(row.get("time")), _cap_bn(row.get("marketCap"))]
                updated.setdefault(day, {})[sym] = out[sym] + [start.strftime("%Y-%m-%d")]
        if d <= start:
            seen[day] = sorted(got)
    if path:
        first = (start - pd.Timedelta(days=back + 10)).strftime("%Y-%m-%d")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({k: v for k, v in sorted(seen.items()) if k >= first}))
        future_path.write_text(json.dumps({k: v for k, v in updated.items() if k >= start.strftime("%Y-%m-%d")}))
    print(f"earnings calendar: {len(out)} companies in the next {days} days, {len(done)} reported in the last {back}")
    return out, done


def earnings_dates(tickers, cache_file, known=(), max_calls=300, recheck_days=3, pause=0.4):
    """Yahoo's next report time for stocks with no upcoming date yet: {ticker: {"ts", "est", "_ts"}}.

    Yahoo keeps the last report's time for a while after it, so a fundamentals copy fetched then never shows the
    next date. `known`: tickers that already have an upcoming date (Nasdaq's calendar, or Yahoo in the future).
    One cheap call each; Nasdaq-100 order first (as given), then whatever was checked longest ago."""
    path = pathlib.Path(cache_file)
    cache = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    known = set(known)
    # a future date counts as known for two weeks; after that it is checked again in case the company moved it
    has_next = lambda t: (cache.get(t, {}).get("ts") or 0) > now and now - cache[t].get("_ts", 0) < 14 * 86400
    todo = [t for t in tickers if t not in known and not has_next(t)
            and now - cache.get(t, {}).get("_ts", 0) > recheck_days * 86400]
    order = {t: i for i, t in enumerate(tickers)}
    todo.sort(key=lambda t: (cache.get(t, {}).get("_ts", 0), order[t]))
    done = fails = 0
    for t in todo[:max_calls]:
        try:
            stock = yf.Ticker(t)
            info = stock.info or {}
            ts = info.get("earningsTimestamp")
            est = info.get("isEarningsDateEstimate")
            end = None
            if (ts or 0) <= now:
                start = info.get("earningsTimestampStart")
                if (start or 0) > now:
                    ts, end, est = start, info.get("earningsTimestampEnd"), True
                else:
                    dates = sorted((stock.calendar or {}).get("Earnings Date") or [])
                    if dates:
                        times = [pd.Timestamp(d).tz_localize("America/New_York").timestamp() for d in dates]
                        if times[0] > now:
                            ts, end, est = times[0], times[-1], True
            history = {}
            if (ts or 0) <= now + 7 * 86400:
                releases = stock.get_earnings_dates(limit=8)
                if releases is not None and "Reported EPS" in releases:
                    history = report_history(releases["Reported EPS"])
            previous = cache.get(t, {})
            if (ts or 0) <= now < (previous.get("ts") or 0):
                raise ValueError("source no longer supplies previous future date")
            cache[t] = {"ts": ts, "end": end, "est": est, "_ts": now, **history}
            done += 1
        except Exception as e:
            fails += 1
            cache.setdefault(t, {})["error_at"] = now
            print("earnings date failed:", t, e)
            if fails > 25:
                print("too many failures, stopping the earnings date refresh for this run")
                break
            time.sleep(pause * 10)
        time.sleep(pause)
    # drop entries nobody asked about for a month (delisted, left the universe)
    keep = set(tickers)
    cache = {t: r for t, r in cache.items() if t in keep or now - r.get("_ts", 0) < 30 * 86400}
    print(f"earnings dates: {done} checked, {max(0, len(todo) - done)} still to check, "
          f"{sum(1 for r in cache.values() if (r.get('ts') or 0) > now)} with a next date")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache))
    return cache


# ---- US economic calendar and market headlines (Nasdaq) ----

def _nasdaq_utc(day, hhmm, now=None):
    """The calendar's "gmt" column is the release time in UTC shown with New York's offset *at the time of asking*,
    for every date alike. Asked in October (summer time), NFP at 08:30 ET on 6 Nov showed as 09:30; asked on
    11 Nov (winter time) the 28 Oct FOMC decision at 14:00 EDT shows as 13:00 and the 10 Nov CPI as 08:30.
    So undo today's offset, not the offset of the release date."""
    if not (hhmm or "").strip():
        return None
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    now = now.tz_localize("UTC") if now.tzinfo is None else now
    off = now.tz_convert("America/New_York").utcoffset()  # -4 h in summer, -5 h in winter
    try:
        return (pd.Timestamp(f"{day} {hhmm.strip()}") - off).strftime("%Y-%m-%dT%H:%MZ")
    except Exception:
        return None


def _econ_day(ask, tries=1):
    """US rows Nasdaq files under date=`ask`, or None when the request failed."""
    for i in range(tries):
        try:
            r = requests.get(f"https://api.nasdaq.com/api/calendar/economicevents?date={ask}", headers=NASDAQ_UA, timeout=(3, 5))
            r.raise_for_status()
            rows = ((r.json().get("data") or {}).get("rows")) or []
            return [x for x in rows if isinstance(x, dict) and x.get("country") == "United States" and x.get("eventName")]
        except Exception as e:
            print(f"economic calendar failed ({i + 1}/{tries}):", ask, e)
            if i + 1 < tries:
                time.sleep(1)
    return None


def economic_calendar(today=None, labels_file=None, days_file=None, prev=None, now=None, published_url=None, agencies=False, releases=False):
    """US releases for this week and next: [{d, u (UTC time), e (event), a (actual), c (consensus), p (previous)}].

    Nasdaq files each day's releases under the next day's date (the 2026-10-28 FOMC decision comes back for
    date=2026-10-29, the 2026-11-10 CPI for date=2026-11-11), so query the day after and date the rows one day
    earlier. Now and then it answers with another day's rows: on the evening of 10 Nov, date=2026-11-11 gave
    Wednesday's rows instead of Tuesday's CPI, so the site lost CPI day. A day whose rows are the same as the next
    day's, or that comes back empty or failed where it had rows before, keeps its last good copy: `prev` (the
    rows the site shows now), else `days_file` (kept with the builds' cache)."""
    today = pd.Timestamp(today or pd.Timestamp.now(tz="America/New_York").date())
    monday = today - pd.Timedelta(days=today.weekday())
    clean = lambda x: str(x).replace("&nbsp;", "").strip() or None if x is not None else None
    kept = {}
    dpath = pathlib.Path(days_file) if days_file else None
    if dpath and dpath.exists():
        try:
            kept = json.loads(dpath.read_text())
        except Exception:
            kept = {}
    keep_fields = ("d", "u", "e", "a", "c", "p", "checkedAt", "series", "official", "per", "ref", "schedule",
                   "scheduleAt", "labelCheck", "unconf", "calendarAt", "src")
    previous = list(prev or [])
    shown = {}  # the rows the site shows now
    for r in previous:
        if r.get("d") and not r.get("hol") and not r.get("scheduleOnly"):  # holiday rows are added again below, from the rules
            shown.setdefault(r["d"], []).append({k: r[k] for k in keep_fields if k in r})
    kept = {**kept, **shown}  # the site is never older than the file
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range(monday, periods=10)]
    got = dict.fromkeys(days)
    checked_at = {}
    # Visit today's releases first. Two consecutive network failures trip the
    # breaker for this run only; a valid empty holiday is not a network failure.
    order = sorted(days, key=lambda d: abs((pd.Timestamp(d) - today).days)) if agencies else days
    failures = 0
    for day in order:
        got[day] = _econ_day((pd.Timestamp(day) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
        checked_at[day] = pd.Timestamp(now if now is not None else pd.Timestamp.now(tz="UTC")).isoformat()
        failures = failures + 1 if got[day] is None else 0
        if agencies and failures >= 2:
            print("Calendar timeout budget reached, continuing with official sources and saved days")
            break
        time.sleep(0.3)
    sig = lambda rows: sorted(tuple(str(x.get(k) or "") for k in ("gmt", "eventName", "previous")) for x in rows) if rows else None
    # A fresh runner may have no cache for a day the provider temporarily omits.
    missing = {day for i, day in enumerate(days) if (not kept.get(day) or (agencies and day not in shown)) and
               (not got[day] or (i+1 < len(days) and sig(got[day]) == sig(got[days[i+1]])))}
    if missing and published_url:
        try:
            published = {}
            from .snapshot_reader import published as read_snapshot
            for row in read_snapshot(published_url).get("econ", []):
                if row.get("d") in missing and row.get("scheduleOnly"):
                    previous.append(row)
                elif row.get("d") in missing and row.get("e") and not row.get("hol"):
                    published.setdefault(row["d"], []).append({k: row[k] for k in keep_fields if k in row})
            for day, items in published.items():
                # A newer intraday refresh may have actuals absent in the close cache.
                latest = lambda group: max((r.get("checkedAt") or "" for r in group), default="")
                if latest(items) >= latest(kept.get(day) or []):
                    kept[day] = items
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            print("previous economic calendar unavailable:", exc)
    out = []
    for i, day in enumerate(days):
        rows = got[day]
        nxt = got[days[i + 1]] if i + 1 < len(days) else None
        why = ("failed" if rows is None else "same rows as the next day" if rows and sig(rows) == sig(nxt)
               else "empty" if not rows and kept.get(day) else None)
        if why:
            print(f"economic calendar: {day} {why}, keeping the last good copy ({len(kept.get(day) or [])} rows)")
            out += [dict(r, retained=True) for r in kept.get(day) or []]
            continue
        rows = [dict(d=day, checkedAt=checked_at[day], calendarAt=checked_at[day], u=_nasdaq_utc(day, x.get("gmt"), now), e=clean(x.get("eventName")),
                     a=clean(x.get("actual")), c=clean(x.get("consensus")), p=clean(x.get("previous"))) for x in rows]
        # A temporary partial response must not blank an already released
        # number. Match a unique event, including period clues, never row order.
        def match(r):
            return tuple(r.get(k) for k in ("d", "u", "e", "p", "c"))
        older = kept.get(day) or []
        if agencies and releases:
            # A valid but shortened response used to drop entire dated releases.
            # Preserve only already published actuals, never a forecast or a
            # second copy of a rescheduled event. No new numbers are inferred.
            names = {r["e"] for r in rows}
            present = set()
            for old in older:
                if (not old.get("official") or old.get("a") in (None, "") or not old.get("e")
                        or old.get("d") != day or old["e"] in names or old.get("unconf")):
                    continue
                key = (old["e"], old.get("u"), old.get("per"), old.get("ref"))
                try:
                    release, checked, current = (pd.Timestamp(t) for t in (old["u"], old["checkedAt"], checked_at[day]))
                    if (key not in present and release <= checked <= current
                            and release.tz_convert("America/New_York").date().isoformat() == day):
                        rows.append(dict(old, retained=True))
                        present.add(key)
                except (KeyError, ValueError, TypeError, OverflowError):
                    continue
        for row in rows:
            if row["a"] is not None:
                continue
            pairs = [r for r in older if match(r) == match(row)]
            if len(pairs) == 1 and pairs[0].get("a") and sum(match(r) == match(row) for r in rows) == 1:
                row.update(pairs[0], retained=True)
        kept[day] = rows
        out += [dict(r) for r in rows]
    from .econ import bls_changes, forexfactory, label
    path = pathlib.Path(labels_file) if labels_file else None
    memory = {}
    if path and path.exists():
        try:
            memory = json.loads(path.read_text())
        except Exception:
            memory = {}
    try:
        ff = forexfactory()
        label(out, ff, memory, bls_changes)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, requests.RequestException) as exc:
        print("Calendar labels unavailable:", type(exc).__name__)
        ff = []
    if agencies:
        from .agency import enhance
        stamp = pd.Timestamp(now if now is not None else pd.Timestamp.now(tz="UTC"))
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("UTC")
        enhance(out, days, stamp.to_pydatetime(), previous)
        if releases:
            from .releases import supplement
            try:
                supplement(out, stamp.to_pydatetime(), previous)
            except Exception as exc:
                print("Release supplements deferred:", type(exc).__name__)
        out.sort(key=lambda row: (row["d"], row.get("u") or ""))
    if dpath:
        # Persist publisher supplements as well as calendar rows, so an outage
        # on the next runner cannot roll a verified release back to blank.
        for day in days:
            verified = [r for r in out if r.get("d") == day and not r.get("scheduleOnly") and not r.get("hol")]
            if verified and any(r.get("official") and r.get("a") for r in verified):
                kept[day] = [{k: r[k] for k in keep_fields if k in r} for r in verified]
        first = (monday - pd.Timedelta(days=21)).strftime("%Y-%m-%d")
        dpath.parent.mkdir(parents=True, exist_ok=True)
        dpath.write_text(json.dumps({k: v for k, v in sorted(kept.items()) if k >= first}))
    if path:
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(memory, ensure_ascii=False, indent=1, sort_keys=True))
    if out:  # bank holidays and early closes (★); an empty answer stays empty so the caller keeps its last good copy
        from .holidays import calendar_rows
        hol = calendar_rows(days, ff)
        print(f"economic calendar: {len(hol)} holiday / early-close rows ({', '.join(r['d'] for r in hol) or 'none'})")
        out += hol
    print(f"economic calendar: {len(out)} US releases, {sum(1 for r in out if r.get('ref'))} with a period, "
          f"{sum(1 for r in out if r.get('per'))} with m/m-y/y known, {sum(1 for r in out if r.get('unconf'))} unconfirmed")
    return out


def headlines(feeds=("Markets", "Earnings", "Technology"), n=60):
    from .news import official_feeds
    return official_feeds(feeds, n)


# ---- CNN Fear & Greed (no official API; keep the last good copy if it fails) ----

def fear_greed(cache_file):
    path = pathlib.Path(cache_file)
    try:
        r = requests.get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                                  "Referer": "https://edition.cnn.com/", "Accept": "application/json"},
                         timeout=30)
        r.raise_for_status()
        j = r.json()
        now = j["fear_and_greed"]
        hist = j.get("fear_and_greed_historical", {}).get("data", [])
        out = dict(score=round(float(now["score"]), 1), rating=now.get("rating"),
                   prev=now.get("previous_close"), w1=now.get("previous_1_week"),
                   m1=now.get("previous_1_month"), y1=now.get("previous_1_year"),
                   ts=str(now.get("timestamp", ""))[:10],
                   hist=[[time.strftime("%Y-%m-%d", time.gmtime(x["x"] / 1000)), round(float(x["y"]), 1)]
                         for x in hist][-260:],
                   live=True)
        for k in ("prev", "w1", "m1", "y1"):
            out[k] = None if out[k] is None else round(float(out[k]), 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out))
        print(f"fear & greed: {out['score']} {out['rating']}")
        return out
    except Exception as e:
        print("fear & greed failed:", e)
        if path.exists():
            out = json.loads(path.read_text())
            out["live"] = False
            return out
        return None


def _quotes(symbols, size=400, *, timeout=30):
    """Yahoo's batch quote (the numbers on a quote page): {symbol: {regularMarketPrice, ...Open, ...DayHigh,
    ...DayLow, ...Volume, regularMarketTime}}. 500 symbols come back in one request."""
    from yfinance.data import YfData
    yd, out = YfData(), {}
    for i in range(0, len(symbols), size):
        try:
            r = yd.get_raw_json("https://query1.finance.yahoo.com/v7/finance/quote",
                                params={"symbols": ",".join(symbols[i:i + size])}, timeout=timeout)
            out.update({q["symbol"]: q for q in r["quoteResponse"]["result"]})
        except Exception as e:
            print("quotes failed:", symbols[i], e)
        time.sleep(0.5)
    return out


def verify_volume(px, meta, *, quotes=None, seconds=16):
    """Second read after the fundamentals fetch, before any volume signals are computed."""
    from .mkt import NY, close_minute
    session = px["Close"]["^GSPC"].dropna().index[-1]
    day = session.date().isoformat()
    close, volume = px["Close"].loc[session], px["Volume"].loc[session]
    pool = meta.index.intersection(close.dropna().index).intersection(volume.index)
    previous = volume.reindex(pool).fillna(0)
    pool = sorted(pool, key=lambda t: (not bool(meta.at[t, "ndx"]), -float(previous[t])))
    checked, revised = set(), set()
    deadline = time.monotonic() + seconds
    # Finish other batches after a single timeout. Give omitted symbols one
    # smaller retry within the same budget, never retry conflicting quotes.
    from collections import deque
    batches = deque((pool[i:i+400], False) for i in range(0, len(pool), 400))
    failures = 0
    while batches:
        batch, retry = batches.popleft()
        remaining = deadline - time.monotonic()
        if remaining <= 0 or failures >= 2:
            break
        got = quotes(batch) if quotes else _quotes(batch, timeout=min(5, remaining))
        failures = 0 if got else failures + 1
        if not retry:
            missing = [t for t in batch if t not in got]
            batches.extend((missing[i:i+150], True) for i in range(0, len(missing), 150))
        for t in batch:
            q = got.get(t) or {}
            try:
                ts = pd.Timestamp(q["regularMarketTime"], unit="s", tz="UTC").tz_convert(NY)
                c, v = float(q["regularMarketPrice"]), float(q["regularMarketVolume"])
                old = volume[t]
                if (q.get("symbol") != t or ts.date() != session.date() or
                        ts.hour*60 + ts.minute < close_minute(day) or
                        not math.isfinite(c) or c <= 0 or abs(close[t]-c) >= .005 or
                        not 0 < v < 2**53 or not v.is_integer() or (pd.notna(old) and v < old)):
                    continue
                checked.add(t)
                if pd.isna(old) or old != v:
                    px["Volume"].at[session, t] = int(v)
                    revised.add(t)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
    return {"day": day, "checked": len(checked), "revised": len(revised), "total": len(pool)}, set(pool)-checked


def close_reasons(rows, px, asof):
    """Missing prices alone cannot establish a halt, a delisting or zero trades."""
    missing = [s for s in rows if s.get("fill")]
    if not missing:
        return
    halts = {}
    try:
        from xml.etree import ElementTree
        r = requests.get("https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts", timeout=(2, 4))
        r.raise_for_status()
        for item in ElementTree.fromstring(r.content).iter("item"):
            tags = {v.tag.split("}")[-1].lower(): (v.text or "").strip() for v in item}
            if (tags.get("haltdate") == pd.Timestamp(asof).strftime("%m/%d/%Y")
                    and not tags.get("resumptiontradetime")):
                halts[tags.get("issuesymbol")] = tags.get("reasoncode")
    except Exception as exc:
        print("Halt check deferred:", type(exc).__name__)
    for s in missing:
        t = s["s"]
        recent = px["Volume"].loc[px["Volume"].index.strftime("%Y-%m-%d") < asof, t].tail(5)
        if t in halts:
            s["closeReason"] = "交易所當日有停牌通告，未核實恢復交易時間"
        elif s.get("listingReview"):
            s["closeReason"] = "交易所名冊未見代號，待核對停牌或轉碼"
        elif len(recent) == 5 and (recent == 0).all():
            s["closeReason"] = "前 5 日來源成交量均為 0，當日成交待查"
        elif s.get("volumeUnconfirmed"):
            s["closeReason"] = "未核實正成交量，保留上次報價"
        else:
            s["closeReason"] = "未取得當日有效報價，交易狀態待查"


def fill_last_day(px, quotes=None):
    """Fill the newest session's bar from Yahoo's quotes where the daily history left it empty.

    For hours after the close Yahoo's daily candle can be blank for most stocks while the index has one
    (10 Nov 2026, 5 hours after the close: 80 of 2,711 had Monday's bar, yet every quote showed Monday's close).
    Only quotes whose last regular trade is on that same New York day are used, so a halted or delisted stock
    stays empty. Returns how many bars were filled."""
    close = px["Close"]
    if "^GSPC" not in close:
        return 0
    last = close["^GSPC"].dropna().index[-1]
    row = close.loc[last]
    todo = [t for t in close.columns if pd.isna(row[t])]
    if not todo:
        return 0
    got = (quotes or _quotes)(todo)
    day, n = last.strftime("%Y-%m-%d"), 0
    fields = (("Close", "regularMarketPrice"), ("Open", "regularMarketOpen"), ("High", "regularMarketDayHigh"),
              ("Low", "regularMarketDayLow"), ("Volume", "regularMarketVolume"))
    for t in todo:
        q = got.get(t) or {}
        ts, c = q.get("regularMarketTime"), q.get("regularMarketPrice")
        if not ts or not c or pd.Timestamp(ts, unit="s", tz="UTC").tz_convert("America/New_York").strftime("%Y-%m-%d") != day:
            continue
        for f, k in fields:
            if q.get(k) is not None:
                px[f].loc[last, t] = float(q[k])
        n += 1
    print(f"last day {day}: {len(todo)} stocks had no daily bar, {n} filled from Yahoo quotes")
    return n


def repair_split_gaps(px, history=None):
    """Use recorded corporate actions to validate jumps across missing sessions throughout the input."""
    close = px["Close"]
    for t in close:
        observations = close[t].dropna()
        positions = pd.Series(close.index.get_indexer(observations.index), index=observations.index)
        ratios = observations.shift() / observations.where(observations > 0)
        jumps = ratios[(positions.diff() > 1) & ((ratios >= 1.9) | (ratios <= 0.53))]
        if jumps.empty:
            continue
        try:
            bars = (history or (lambda symbol: yf.Ticker(symbol).history(period="2y", actions=True)))(t)
            splits = bars["Stock Splits"]
            for after, ratio in jumps.items():
                before = observations.index[observations.index.get_loc(after) - 1]
                factors = [float(v) for d, v in splits.items()
                           if before.date() < d.date() <= after.date() and v > 0 and v != 1]
                if len(factors) != 1 or abs(ratio / factors[0] - 1) > 0.10:
                    continue
                for field in ("Open", "High", "Low", "Close"):
                    px[field].loc[:before, t] /= factors[0]
                px["Volume"].loc[:before, t] *= factors[0]
        except Exception as exc:
            print("split check failed:", t, exc)


def review_large_moves(stocks, close, sessions):
    """Confirm the two unfilled closes and the effective session's split flag independently."""
    previous, current = sessions[-2:]
    for stock in stocks:
        if stock.get("chg") is None or abs(stock["chg"]) < 50:
            continue
        ticker = stock["s"]
        try:
            response = requests.get(f"https://api.nasdaq.com/api/quote/{ticker}/historical",
                                    params={"assetclass": "stocks", "fromdate": str(previous.date()),
                                            "todate": str(current.date()), "limit": 5}, headers=NASDAQ_UA, timeout=5)
            response.raise_for_status()
            data = response.json()["data"]
            if data["symbol"].upper() != ticker.upper():
                continue
            bars = {r["date"]: r for r in data["tradesTable"]["rows"]}
            prices = []
            for day in (previous, current):
                bar = bars[day.strftime("%m/%d/%Y")]
                price = float(str(bar["close"]).replace("$", "").replace(",", ""))
                volume = float(str(bar["volume"]).replace(",", ""))
                if not (price > 0 and volume > 0 and abs(price - close.at[day, ticker]) <= 0.0001):
                    break
                prices.append(price)
            if len(prices) != 2 or abs((prices[1]/prices[0]-1)*100 - stock["chg"]) > 0.011:
                continue
            actions = yf.Ticker(ticker).history(start=str(previous.date()), end=str((current+pd.Timedelta(days=1)).date()),
                                                actions=True, auto_adjust=False)
            splits = actions["Stock Splits"]
            effective = splits[splits.index.date == current.date()]
            if len(effective) == 1 and effective.iloc[0] == 0:
                stock["moveVerified"] = dict(previous=str(previous.date()), day=str(current.date()),
                                             closes=prices, url=f"https://www.nasdaq.com/market-activity/stocks/{ticker.lower()}/historical")
        except Exception as exc:
            # A missing quote or corporate-action record keeps this stock in the warning list.
            print("large move unverified:", ticker, exc)


def nasdaq_recent_gaps(px, candidates):
    """Check recent missing sessions against Nasdaq, keeping unconfirmed trades missing."""
    close = px["Close"]
    sessions = close["^GSPC"].dropna().index[-5:]
    if len(sessions) < 3:
        return
    recent = close.reindex(sessions)
    targets = [t for t in candidates if t in recent and recent[t].notna().any()
               and recent[t].iloc[-2:].isna().any()]

    def get_rows(ticker):
        response = requests.get(f"https://api.nasdaq.com/api/quote/{ticker}/historical",
                                params={"assetclass": "stocks", "fromdate": sessions[0].date().isoformat(),
                                        "todate": sessions[-1].date().isoformat(), "limit": 10},
                                headers=NASDAQ_UA, timeout=5)
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return [], "missing data"
        symbol = data.get("symbol")
        if not isinstance(symbol, str) or symbol.strip().replace(".", "-").upper() != ticker.replace(".", "-").upper():
            return [], "missing or mismatched symbol"
        table = data.get("tradesTable")
        rows = table.get("rows") if isinstance(table, dict) else None
        if not isinstance(rows, list) or not rows:
            return [], "missing rows"
        return rows, None

    # Limit upstream load; apply the results to the shared frames on the main thread.
    targets = targets[:40]
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = {t: pool.submit(get_rows, t) for t in targets}
        for ticker, future in pending.items():
            # A failed optional request must not terminate iteration over the other symbols.
            try:
                rows, error = future.result()
            except Exception as exc:
                rows, error = [], type(exc).__name__
            if error:
                print(f"Nasdaq gap {ticker}: {error}")
                continue
            reconcile_rows(px, ticker, sessions, rows)


def reconcile_rows(px, ticker, sessions, rows):
    def number(value):
        if not isinstance(value, (str, int, float)):
            return None
        try:
            text = str(value).strip().removeprefix("$")
            if "_" in text or ("," in text and not re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text)):
                return None
            n = float(text.replace(",", ""))
        except (ValueError, OverflowError):
            return None
        return n if math.isfinite(n) else None

    close = px["Close"]
    dates = {day.strftime("%m/%d/%Y"): day for day in sessions}
    bars = {}
    for row in rows:
        date = row.get("date") if isinstance(row, dict) else None
        if not isinstance(date, str) or date not in dates:
            continue
        day = dates[date]
        bar = tuple(number(row.get(k)) for k in ("open", "high", "low", "close", "volume"))
        if day in bars and bars[day] != bar:
            # Once disputed, a session cannot supply a price or validate an adjacent day.
            bars[day] = None
        else:
            bars[day] = bar
    for day in sessions[-2:]:
        if pd.notna(close.at[day, ticker]):
            continue
        if not bars.get(day):
            print(f"Nasdaq gap {ticker} {day.date()}: missing or conflicting rows")
            continue
        op, hi, lo, last, volume = bars[day]
        if volume is None or volume <= 0 or not volume.is_integer():
            close.attrs.setdefault("unconfirmed_trade", {})[ticker] = day.date().isoformat()
            print(f"Nasdaq gap {ticker} {day.date()}: unconfirmed volume")
            continue
        if None in (op, hi, lo, last) or not (0 < lo <= min(op, last) <= max(op, last) <= hi):
            print(f"Nasdaq gap {ticker} {day.date()}: invalid prices")
            continue
        # Match the same security and price basis on a neighbouring trading session.
        factors = []
        position = sessions.get_loc(day)
        for pos in (position - 1, position + 1):
            if 0 <= pos < len(sessions):
                other = sessions[pos]
                anchor = bars[other][3] if bars.get(other) else None
                if anchor is not None and anchor > 0 and pd.notna(close.at[other, ticker]):
                    if not .67 < last/anchor < 1.5:
                        break
                    factors.append(close.at[other, ticker] / anchor)
        else:
            if factors and all(abs(factor-1) < .001 for factor in factors) and math.isfinite(hi * factors[0]):
                for field, value in zip(("Open", "High", "Low", "Close", "Volume"), (op, hi, lo, last, volume)):
                    px[field].at[day, ticker] = value if field == "Volume" else value * factors[0]
                close.attrs.setdefault("verified_bars", {})[ticker] = {
                    "day": day.date().isoformat(), "url": f"https://www.nasdaq.com/market-activity/stocks/{ticker.lower()}/historical"}
                continue
        print(f"Nasdaq gap {ticker} {day.date()}: neighbouring close did not verify price")


def fetch_prices(u):
    extra = [t for t, _ in INDICES] + [t for t, _ in SECTORS] + DOW30 + ["QQQ", "^NDX", "^VXN"]
    px = prices(sorted(set(list(u.index) + extra)))
    fill_last_day(px)
    repair_split_gaps(px)
    supplement_prices(px)
    return px
