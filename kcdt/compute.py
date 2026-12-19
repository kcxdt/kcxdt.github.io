"""Turn daily price history (and cached fundamentals) into the dashboard's data object.

Price inputs are a dict of wide DataFrames {"Open","High","Low","Close","Volume"}
(index = trading dates, columns = tickers), split/dividend-adjusted. Nothing here
touches the network, so it can be tested with any price history.
"""
import math

import numpy as np
import pandas as pd

from .mkt import close_minute
from .verified import apply_issuer_report, security_directory
from .checks import coverage, fund_stale

DOW30 = ["AAPL", "AMGN", "AMZN", "AXP", "BA", "CAT", "CRM", "CSCO", "CVX", "DIS",
         "GS", "HD", "HON", "IBM", "JNJ", "JPM", "KO", "MCD", "MMM", "MRK",
         "MSFT", "NKE", "NVDA", "PG", "SHW", "TRV", "UNH", "V", "VZ", "WMT"]

SECTORS = [("XLK", "科技"), ("SMH", "半導體"), ("XLC", "通訊"), ("XLY", "非必需消費"),
           ("XLF", "金融"), ("XLI", "工業"), ("XLV", "醫療"), ("XLE", "能源"),
           ("XLP", "必需消費"), ("XLU", "公用"), ("XLB", "原材料"), ("XLRE", "房地產")]

INDICES = [("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq 綜合"), ("^DJI", "道指"),
           ("IWM", "羅素 2000 (IWM)"), ("RSP", "等權 S&P (RSP)"), ("^VIX", "VIX")]

# (ticker, name, what the number is): Russell 2000 is shown through the IWM ETF, so its price is in dollars
MINIS = [("^NDX", "Nasdaq-100", "指數 · 點"), ("^GSPC", "S&P 500", "指數 · 點"), ("^IXIC", "Nasdaq 綜合", "指數 · 點"), ("^DJI", "道瓊斯工業", "指數 · 點"),
         ("IWM", "羅素 2000", "IWM ETF · 美元")]

# GICS (Wikipedia) -> Yahoo/finviz sector names, and Chinese labels
GICS_TO_SECTOR = {
    "Information Technology": "Technology", "Communication Services": "Communication Services",
    "Consumer Discretionary": "Consumer Cyclical", "Consumer Staples": "Consumer Defensive",
    "Materials": "Basic Materials", "Financials": "Financial Services", "Health Care": "Healthcare",
    "Real Estate": "Real Estate", "Industrials": "Industrials", "Energy": "Energy", "Utilities": "Utilities",
}
SECTOR_ZH = {
    "Technology": "科技", "Communication Services": "通訊", "Consumer Cyclical": "非必需消費",
    "Consumer Defensive": "必需消費", "Basic Materials": "原材料", "Financial Services": "金融",
    "Healthcare": "醫療", "Real Estate": "房地產", "Industrials": "工業", "Energy": "能源",
    "Utilities": "公用",
}

# key, label, yellow, red, direction ("high" = bigger is worse), unit
RULES = [
    ("vix5", "VIX 5 日均", 20, 25, "high", ""),
    ("vs50", "標普 vs 50 日線", 0, -3, "low", "%"),
    ("pct50", "30 隻龍頭股 % 企 50 日線上", 50, 30, "low", "%"),
    ("dist52", "30 隻龍頭股平均距 52 週高", -10, -20, "low", "%"),
    ("pct200", "30 隻龍頭股 % 企 200 日線上", 60, 40, "low", "%"),
    ("ma50_200", "標普 50 日線 vs 200 日線", 1, 0, "low", "%"),
    ("rv21", "標普 21 日波幅（年化）", 18, 25, "high", "%"),
    ("spx52", "標普距 52 週高", -5, -10, "low", "%"),
]

HIST_DAYS = 60


def points(v, yellow, red, side):
    if side == "high":
        return 2 if v >= red else 1 if v >= yellow else 0
    return 2 if v <= red else 1 if v <= yellow else 0


def indicator_frame(close, high, vix):
    """All 8 temperature indicators as daily series (percent units)."""
    spx, spx_h = close["^GSPC"], high["^GSPC"]
    ma50, ma200 = spx.rolling(50).mean(), spx.rolling(200).mean()
    dow = close[[t for t in DOW30 if t in close]]
    dow_h = high[dow.columns]
    df = pd.DataFrame(index=close.index)
    df["vix5"] = vix.rolling(5).mean()
    df["vs50"] = (spx / ma50 - 1) * 100
    df["pct50"] = (dow > dow.rolling(50).mean()).mean(axis=1) * 100
    df["dist52"] = (dow / dow_h.rolling(252).max() - 1).mean(axis=1) * 100
    df["pct200"] = (dow > dow.rolling(200).mean()).mean(axis=1) * 100
    df["ma50_200"] = (ma50 / ma200 - 1) * 100
    df["rv21"] = np.log(spx).diff().rolling(21).std() * np.sqrt(252) * 100
    df["spx52"] = (spx / spx_h.rolling(252).max() - 1) * 100
    return df


def _f(x, d=2):
    """float rounded for JSON, or None for missing."""
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, d)


def _growth(new, old):
    if new is None or old is None or old == 0:
        return None
    return (new - old) / abs(old) * 100


def eps_growth(new, old):
    """Only compare earnings percentages when the base is positive and the new EPS non-negative."""
    if old is None or old <= 0 or new is None or new < 0:
        return None
    return _growth(new, old)


def eps_yoy(gaap, adj, qend=None):
    """Latest quarter's EPS against the same quarter a year earlier (lists newest first).

    eq: GAAP EPS growth % (reported accounts); eqa: adjusted EPS growth % (what companies and analysts compare);
    eqv: [latest, year-ago] GAAP EPS; eqd: [latest quarter end, year-ago quarter end];
    ew: reasons the percentage can mislead: turn (loss to profit), loss (still a loss), base (year-ago EPS
    near zero, so the % is huge), gap (GAAP and adjusted EPS far apart: one-off items)."""
    pair = lambda xs: (xs[0], xs[4]) if len(xs) >= 5 and None not in (xs[0], xs[4]) else (None, None)
    new, old = pair(gaap or [])
    anew, aold = pair(adj or [])
    ew = []
    if new is not None:
        if old <= 0 < new:
            ew.append("turn")
        elif new < 0:
            ew.append("loss")
        if old > 0 and (old < 0.05 or new / old > 4):
            ew.append("base")
    a0 = (adj or [None])[0]
    if new is not None and a0 is not None and abs(new - a0) > max(0.05, 0.3 * abs(a0)):
        ew.append("gap")
    out = dict(eq=_f(eps_growth(new, old), 1), eqa=_f(eps_growth(anew, aold), 1),
               eqv=[_f(new), _f(old)] if new is not None else None, ew=ew or None)
    if qend and new is not None:
        q = pd.Timestamp(qend)
        out["eqd"] = [q.strftime("%Y-%m"), (q - pd.DateOffset(years=1)).strftime("%Y-%m")]
    return out


def _same(a, b, rel, tol=0.0):
    return a is not None and b is not None and abs(a - b) <= max(tol, rel * abs(b))


def nasdaq_qend(f):
    """Fallback for older Nasdaq history without explicit dates: Yahoo's latest quarter end when
    both show the same revenue and EPS, or the quarter before it when Nasdaq has not added the newest one yet."""
    q, revq, epsq = f.get("qend"), f.get("revq") or [], f.get("epsq") or []
    nrev, neps = f.get("nrev") or [], f.get("neps") or []
    if not q:
        return None
    # Nasdaq cuts revenue down to whole millions ($51.642M -> 51,000,000)
    rev_ok = lambda a, b: _same(a, b, 0.003) or (a is not None and b is not None and a % 1e6 == 0 and 0 <= b - a < 1e6)
    eps_ok = lambda a, b: _same(a, b, 0.02, 0.011)
    for i in range(2):
        same = [ok(n[0], y[i]) for n, y, ok in ((nrev, revq, rev_ok), (neps, epsq, eps_ok))
                if n and len(y) > i and None not in (n[0], y[i])]
        if same and all(same):
            return (pd.Timestamp(q) - pd.DateOffset(months=3 * i)).strftime("%Y-%m-%d")
    # One of the two never matches for some companies (banks and REITs define revenue differently; basic against
    # diluted EPS). Two quarters in a row of the other that agree place Nasdaq's history just as well.
    for n, y, ok in ((nrev, revq, rev_ok), (neps, epsq, eps_ok)):
        for i in range(2):
            if len(n) >= 2 and len(y) > i + 1 and ok(n[0], y[i]) and ok(n[1], y[i + 1]) and n[0] != n[1]:
                return (pd.Timestamp(q) - pd.DateOffset(months=3 * i)).strftime("%Y-%m-%d")
    return None


def _annual_pair(dates):
    """Keep actual fiscal year ends, including 52/53-week years. Never bridge a missing quarter."""
    if len(dates) < 5 or not dates[0] or not dates[4]:
        return False
    try:
        return 350 <= (pd.Timestamp(dates[0])-pd.Timestamp(dates[4])).days <= 380
    except (ValueError, TypeError, OverflowError):
        return False


def fundamentals_row(f):
    """Derived fundamental fields from one cached Yahoo record."""
    if not f:
        return {}
    revq, epsq, reva = f.get("revq") or [], f.get("epsq") or [], f.get("reva") or []
    # sequential (quarter over previous quarter) growth for the latest 3 quarters
    rev_seq = [_growth(revq[i], revq[i + 1]) for i in range(min(3, len(revq) - 1))]
    eps_seq = [_growth(epsq[i], epsq[i + 1]) for i in range(min(3, len(epsq) - 1))]
    up3 = lambda xs: len(xs) == 3 and all(x is not None and x > 0 for x in xs)
    # year-on-year growth of each of the latest 3 quarters; the weakest of the 3 is what a filter needs
    def yoy3(xs, growth=_growth, ends=()):
        if len(xs) < 7 or (ends and not all(_annual_pair(ends[i:]) for i in range(3))):
            return None
        gains = [growth(xs[i], xs[i + 4]) for i in range(3)]
        return min(gains) if None not in gains else None
    # Nasdaq's quarterly history goes back ~3 fiscal years; Yahoo's is the fallback
    nrev, neps, epsh = f.get("nrev") or [], f.get("neps") or [], f.get("epsh") or []
    if not (f.get("mcap") or f.get("ind") or revq or epsq):
        # Yahoo knows no company behind the ticker: a preferred share or note (RZC), for which Nasdaq answers
        # with the issuer's accounts. Those are not this security's revenue and EPS.
        nrev, neps = [], []
    dates = f.get("nends") or []
    dated = _annual_pair(dates)
    if dates and not dated:
        neps, nrev = [], []
    statement_dates = f.get("qends") or []
    statement_pair = not statement_dates or (
        statement_dates[0] == f.get("qend") and _annual_pair(statement_dates))
    end_n = dates[0] if dated else nasdaq_qend(f)
    aligned = bool(end_n and f.get("qend") and abs((pd.Timestamp(end_n)-pd.Timestamp(f["qend"])).days) <= 10)
    g3r = yoy3(nrev, ends=dates) if aligned and len(nrev) >= 7 else yoy3(revq, ends=statement_dates)
    # GAAP EPS (company accounts: Nasdaq, then Yahoo's income statement) before Yahoo's adjusted reported EPS
    g3e, g3eb = next(((g, b) for g, b in ((yoy3(neps, eps_growth, dates) if aligned else None, "g"),
                     (yoy3(epsq, eps_growth, statement_dates), "g"), (yoy3(epsh, eps_growth), "a")) if g is not None),
                     (None, None))
    yq = statement_pair and len(epsq) >= 5 and None not in (epsq[0], epsq[4])
    end = f.get("qend") if yq else end_n
    eps = eps_yoy(epsq if yq else neps, epsh, end)
    if eps["eqv"]:
        eps["epsSource"] = "Yahoo Finance" if yq else "Nasdaq"
        periods = statement_dates if yq else dates
        if periods:
            eps["epsPeriods"] = [periods[0], periods[4]]
            eps["eqd"] = [periods[0][:7], periods[4][:7]]
    revenue_growth = f.get("sq")
    if revenue_growth is None:
        values = revq if statement_pair and len(revq) >= 5 and revq[0] is not None and revq[4] else []
        if not values and dated and dates[0] == f.get("qend") and len(nrev) >= 5 and nrev[4]:
            values = nrev
        if values and values[0] is not None:
            revenue_growth = (values[0] - values[4]) / abs(values[4])
            eps["revenueSource"] = "Yahoo Finance" if values is revq else "Nasdaq"
    rising = lambda xs: len(xs) >= 3 and None not in xs[:3] and xs[0] > xs[1] > xs[2]
    efc, rfc = f.get("efc") or [None, None], f.get("rfc") or [None, None]
    pct = lambda x: None if x is None else x * 100
    ipo_years = None
    if f.get("ipo"):
        ipo_years = (pd.Timestamp.now().timestamp() - f["ipo"] / 1000) / (365.25 * 86400)
    day = lambda ts: pd.Timestamp(ts, unit="s").strftime("%Y-%m-%d") if ts else None
    edate = ny_day(f.get("edate"))
    return dict(
        mcap=_f((f.get("mcap") or 0) / 1e9, 2) if f.get("mcap") else None,  # US$ billions
        beta=_f(f.get("beta")), inst=_f((f["inst"] * 100) if f.get("inst") is not None else None, 1),
        sq=_f(pct(revenue_growth), 1),
        ni=_f((f["eq"] * 100) if f.get("eq") is not None else None, 1),  # Yahoo's earningsQuarterlyGrowth is net income
        **eps,
        sa=_f(_growth(reva[0], reva[1]) if len(reva) >= 2 else None, 1),
        pe=_f(f.get("pe"), 1), fpe=_f(f.get("fpe"), 1),
        rev3=up3(rev_seq), eps3=up3(eps_seq),
        g3r=_f(g3r, 1), g3e=_f(g3e, 1), g3eb=g3eb,
        yr=rising(reva) and rising(f.get("epsa") or []) if f.get("epsa") else None,
        e0=_f(pct(efc[0]), 1), e1=_f(pct(efc[1]), 1), r0=_f(pct(rfc[0]), 1), r1=_f(pct(rfc[1]), 1),
        ipo=_f(ipo_years, 1), edate=edate, ind=f.get("ind"), qend=f.get("qend"), erep=ny_day(f.get("erep")),
    )


NY = "America/New_York"
AFTER_REPORT_DAYS = 45  # no company reports twice this close together


def ny_day(ts):
    """Unix time -> New York calendar date (a report at 20:00 New York time is still that day, not the next UTC one)."""
    return pd.Timestamp(ts, unit="s", tz="UTC").tz_convert(NY).strftime("%Y-%m-%d") if ts else None


def ny_session(ts):
    """Unix time of a report -> "bmo" (before 09:30 New York time) / "amc" (at or after the equity close) / None (during the
    session, or exactly midnight, which Yahoo uses when it has a date but no time)."""
    if not ts:
        return None
    t = pd.Timestamp(ts, unit="s", tz="UTC").tz_convert(NY)
    m = t.hour * 60 + t.minute
    return None if m == 0 else "bmo" if m < 570 else "amc" if m >= close_minute(t) else None


def yahoo_next(f, y):
    """Yahoo's report time for one stock from whichever copy is newer: the fundamentals record `f` or the
    earnings-date check `y`. Returns (date, "bmo"/"amc"/None, scheduled, seen); the time only when Yahoo says the
    date is the company's own (not a guess). seen: the New York day that copy was fetched; a date already behind
    it is Yahoo still showing the last report, not an expected one."""
    f, y = f or {}, y or {}
    fresh = y.get("ts") and (not f.get("edate") or f["edate"] <= y.get("_ts", 0) or y.get("_ts", 0) >= f.get("_ts", 0))
    src = y if fresh else {"ts": f.get("edate"), "est": f.get("eest")}
    ts = src.get("ts")
    seen = ny_day(y.get("_ts") if fresh else f.get("_ts"))
    return ny_day(ts), (ny_session(ts) if src.get("est") is False else None), src.get("est") is False, seen


def enrich_earnings(row, fund, lookup):
    for source in (fund, lookup):
        reported = source.get("reported")
        if reported and reported >= (row.get("erep") or ""):
            if reported > (row.get("erep") or ""):
                row.pop("lastSession", None)
                row.pop("emonth", None)
            row["erep"] = reported
            if source.get("report_session"):
                row["lastSession"] = source["report_session"]
            if source.get("expected_month"):
                row["emonth"] = source["expected_month"]
            if reported == row.get("edate") and row.get("etime"):
                row["lastSession"] = row.get("etime")
            if row.get("edate") and reported <= row["edate"] and (
                    reported == row["edate"] or not row.get("econf") and
                    (pd.Timestamp(row["edate"]) - pd.Timestamp(reported)).days <= AFTER_REPORT_DAYS):
                row["edate"], row["etime"] = None, None
                row.pop("econf", None)
    if lookup.get("error_at"):
        row["ederr"] = ny_day(lookup["error_at"])
    if lookup.get("_ts"):
        row["edchecked"] = ny_day(lookup["_ts"])
    if lookup.get("ts") and ny_day(lookup["ts"]) == row.get("edate"):
        end = ny_day(lookup.get("end"))
        if end and end > row["edate"] and not row.get("econf"):
            row["edend"] = end
    for ts, confirmed in ((lookup.get("ts"), lookup.get("est") is False),
                          (fund.get("edate"), fund.get("eest") is False)):
        if ts and confirmed and row.get("econf") and ny_day(ts) == row.get("edate") and ny_session(ts) == row.get("etime") and ny_session(ts):
            row["edts"] = int(ts)
            break
    if fund.get("_attempt"):
        row["fattempt"] = int(fund["_attempt"])
        row["ffails"] = fund.get("_fails", 0)


def build(px, meta, fund=None, fng=None, earn=None, done=None, prof=None, ydates=None):
    """px: dict of OHLCV DataFrames. meta: DataFrame indexed by ticker with n, gics, ndx, sp500...
    fund: {ticker: cached Yahoo record}."""
    fund = fund or {}
    # Keep only completed S&P sessions; Yahoo can add a partial row for today
    # (e.g. VIX trades before the cash open), which would leave every stock NaN.
    P = _clean(px)
    days = P["Close"].index
    asof = days[-1].strftime("%Y-%m-%d")
    close, high, low, vol = P["Close"], P["High"], P["Low"], P["Volume"]
    # _clean() fills a missing day from the close before (up to 3 days). Those stocks have no price for the last
    # session at all: they are marked (fill = days filled) and left out of the day's advance/decline, volume and
    # new high/low counts, which would otherwise count them as unchanged.
    raw = px["Close"].sort_index().reindex(days)

    # ---- temperature (unchanged method) ----
    vix = raw.get("^VIX", pd.Series(np.nan, index=days))
    risk = indicator_frame(close, high, vix).replace([np.inf, -np.inf], np.nan)
    ind = risk.tail(HIST_DAYS)

    # ---- per-stock technicals over the whole universe ----
    directory = security_directory(px["Close"].reindex(days), asof, meta["n"])
    tick = [t for t in meta.index if t not in directory and t in close and close[t].dropna().shape[0] >= 253]
    c, h, l, v = close[tick], high[tick], low[tick], vol[tick]
    # Paired, unfilled daily returns. A missing session also invalidates the following return.
    returns = raw[tick].tail(253).pct_change(fill_method=None)
    benchmark = raw["^GSPC"].tail(253).pct_change(fill_method=None)
    ma50, ma200 = c.rolling(50).mean(), c.rolling(200).mean()
    hi252, lo252 = h.rolling(252).max(), l.rolling(252).min()
    last, prev = c.iloc[-1], c.iloc[-2]
    chg = (last / prev.where(prev > 0) - 1) * 100
    ret = {}
    for k in (5, 15, 21, 63, 126, 252):
        base = raw[tick].iloc[-1 - k] if len(raw) > k else pd.Series(np.nan, index=tick)
        ret[k] = (last / base.where(base > 0) - 1) * 100
    rs_rank = _rs_rank(c, -1, raw[tick])
    rs_prev = _rs_rank(c, -2, raw[tick])  # yesterday's rank, for 今日有咩變咗
    ma50p, ma200p = ma50.iloc[-2], ma200.iloc[-2]
    avgv50 = v.rolling(50).mean().iloc[-1]
    rvol = v.iloc[-1] / avgv50.where(avgv50 > 0)
    new_high = h.iloc[-1] >= hi252.iloc[-2]
    new_low = l.iloc[-1] <= lo252.iloc[-2]

    # MVP ("ants"): last 15 sessions — 10+ up days, volume +20% vs the 15 before, price +20%
    up = (c.diff() > 0).tail(15).sum()
    v15, v15p = v.tail(15).sum(min_count=15), v.iloc[-30:-15].sum(min_count=15)
    growth = (v15 / v15p.where(v15p > 0) - 1) * 100
    mvp_m = up >= 10
    mvp_v = (v15p > 0) & (5 * v15 >= 6 * v15p)
    mvp_p = (ret[15] >= 20) | np.isclose(ret[15], 20, rtol=0, atol=1e-10)
    mvp = mvp_m.astype(int) + mvp_v.astype(int) + mvp_p.astype(int)

    stocks = []
    up50, up200 = {}, {}  # above the line before rounding: d50 = 0.0 can still be above, and the % series counts it
    for t in tick:
        lc, m50, m200 = last[t], ma50[t].iloc[-1], ma200[t].iloc[-1]
        if pd.isna(lc) or pd.isna(m200):
            continue
        m200b = ma200[t].iloc[-21]
        tt = [lc > m50, m50 > m200, lc > m200, m200 > m200b, lc >= hi252[t].iloc[-1] * 0.75]
        gics = meta.at[t, "gics"]
        p = (prof or {}).get(t, {})  # Yahoo sector/industry for stocks without a fundamentals lookup
        sec = fund.get(t, {}).get("ysec") or p.get("ysec") or GICS_TO_SECTOR.get(gics, gics or "")
        row = dict(
            s=t, n=meta.at[t, "n"], sec=sec, ndx=bool(meta.at[t, "ndx"]), idx=bool(meta.at[t, "idx"]),
            us=None if pd.isna(meta.at[t, "us"]) else bool(meta.at[t, "us"]),
            c=_f(lc), chg=_f(chg[t]), r5=_f(ret[5][t], 1), r21=_f(ret[21][t], 1), r63=_f(ret[63][t], 1),
            r126=_f(ret[126][t], 1), r252=_f(ret[252][t], 1),
            d50=_f((lc / m50 - 1) * 100, 1), d200=_f((lc / m200 - 1) * 100, 1),
            x50=bool(m50 > m200), dh=_f((lc / hi252[t].iloc[-1] - 1) * 100, 1),
            av=int(avgv50[t]) if pd.notna(avgv50[t]) else None, vol=int(v[t].iloc[-1]) if pd.notna(v[t].iloc[-1]) else None,
            rvol=_f(rvol[t]), nh=bool(new_high[t]), nl=bool(new_low[t]),
            tt=int(sum(bool(x) for x in tt)), ttFlags=[bool(x) for x in tt], rsr=int(rs_rank[t]) if pd.notna(rs_rank[t]) else None,
            above50=bool(lc > m50), above200=bool(lc > m200),
            mvp=int(mvp[t]), mvpm=int(up[t]), mvpv=_f(growth[t], 0),
            volumePass=bool(mvp_v[t]), pricePass=bool(mvp_p[t]), mvpp=_f(ret[15][t], 1),
        )
        r = raw[t] if t in raw else None
        if r is not None and pd.isna(r.iloc[-1]):
            real = r.dropna()
            row.update(fill=int(r.iloc[::-1].notna().cumsum().eq(0).sum()),
                       pxd=real.index[-1].strftime("%Y-%m-%d") if len(real) else None,
                       chg=None, vol=None, rvol=None, nh=False, nl=False)
        elif r is not None and pd.isna(r.iloc[-2]):
            row.update(chg=None, prevMissing=True)
        # yesterday's technical state: the page works out what changed today
        if not pd.isna(prev[t]) and not pd.isna(ma200p[t]):
            row.update(pabove50=bool(prev[t] > ma50p[t]), pabove200=bool(prev[t] > ma200p[t]),
                       pc=_f(r.iloc[-2], 6), pd50=_f((prev[t] / ma50p[t] - 1) * 100, 1), pd200=_f((prev[t] / ma200p[t] - 1) * 100, 1),
                       px50=bool(ma50p[t] > ma200p[t]), pvol=int(v[t].iloc[-2]) if pd.notna(v[t].iloc[-2]) else None,
                       prsr=None if pd.isna(rs_prev[t]) else int(rs_prev[t]))
        record = fund.get(t, {})
        row.update(fundamentals_row(record))
        if record.get("_lastGood"):
            row["lastGood"] = record["_lastGood"]
        if record.get("_instAt"):
            row["instFetched"] = ny_day(record["_instAt"])
        if record.get("_nq_ts"):
            row["nasdaqFetched"] = ny_day(record["_nq_ts"])
        if row.get("beta") is None:
            stock = returns[t].dropna()
            market = benchmark.reindex(stock.index).dropna()
            if len(market) >= 200 and market.var() > 0 and not row.get("fill"):
                row["beta"] = _f(stock.cov(market) / market.var(), 2)
                row["betaDays"] = len(market)
        if not row.get("ind") and p.get("ind"):
            row["ind"] = p["ind"]
        if t == "SNDK" and asof == "2026-11-19" and abs(lc * 8 - 755.16) < .08:
            row["sessionClose"] = 755.16  # Nasdaq regular close before the Nov 20 split
        secondary = meta.loc[t]
        if row.get("mcap") is None and pd.notna(secondary.get("nasdaqCap")) and secondary.nasdaqCap > 0:
            row["mcap"] = _f(secondary.nasdaqCap / 1e9, 2)
        industry = secondary.get("nasdaqIndustry")
        if not row.get("ind") and isinstance(industry, str) and industry not in ("", "N/A"):
            row["ind"] = industry
        if fund.get(t, {}).get("_ts"):
            row["fts"] = pd.Timestamp(fund[t]["_ts"], unit="s").strftime("%Y-%m-%d")
        yd, yt, ysure, yseen = yahoo_next(fund.get(t), (ydates or {}).get(t))
        # A date the company itself set that is now behind us is its last report (IMOS, set for 10 Nov, stayed
        # 預計日已過 because Nasdaq's calendar never confirmed it; closed-end funds and half-yearly ADRs showed set dates
        # from 2020-2025). Yahoo also keeps showing the last date until the next one is known, so a guess that was
        # already past when it was fetched was never an expected report (BEPC, BIPC, SIFY).
        if yd and ysure and yd < asof:
            row["erep"] = max(row.get("erep") or "", yd)
            yd = None
        elif yd and yseen and yd < yseen and (ny_day(((ydates or {}).get(t) or {}).get("end")) or yd) < yseen:
            yd = None
        if yd:
            row["edate"], row["etime"] = yd, yt
            if ysure:
                row["econf"] = True  # Yahoo says the company set this date
        if earn and t in earn:
            e = list(earn[t]) + [None] * 5
            if e[4]:
                row.update(ederr=asof, edchecked=e[3])
            if e[2] and row.get("mcap") is None:
                row["ecap"] = e[2]  # market cap from the calendar, for sorting stocks without fundamentals
            # Nasdaq's entries with a before/after-the-market time are the company's date. Without a time they can be
            # a projection (BABA on 24 Nov while Alibaba had set 19 Nov), so a date Yahoo marks as set wins over them.
            if e[1]:
                row["edate"], row["etime"], row["econf"] = e[0], e[1], True
            elif ysure and yd and yd != e[0] and yd >= asof:
                pass  # keep Yahoo's set date
            else:
                row["edate"], row["etime"] = e[0], (yt if yd == e[0] else None)
                if ysure and yd == e[0]:
                    row["econf"] = True  # both agree
                else:
                    row.pop("econf", None)  # date only, nobody confirms it: shown as 預計
        if done and t in done and done[t] > (row.get("erep") or ""):  # on Nasdaq's calendar with an actual EPS
            row["erep"] = done[t]
        if row.get("edate") and not row.get("econf") and row.get("erep") \
                and 1 <= (pd.Timestamp(row["edate"]) - pd.Timestamp(row["erep"])).days <= AFTER_REPORT_DAYS:
            # a guessed date a few weeks after a report: the quarter it was guessing is the one already reported
            # (TECH reported 4 Nov while the calendar still projected 11 Nov)
            row["edate"], row["etime"] = None, None
        enrich_earnings(row, fund.get(t) or {}, (ydates or {}).get(t) or {})
        if row.get("fill") and px["Close"].attrs.get("unconfirmed_trade", {}).get(t) == asof:
            row["volumeUnconfirmed"] = True
        bar_source = px["Close"].attrs.get("verified_bars", {}).get(t)
        if bar_source and bar_source["day"] in {asof, days[-2].strftime("%Y-%m-%d")}:
            row["barSource"] = bar_source
        apply_issuer_report(row, asof)
        if fund_stale(row):
            row["fst"] = True  # 業績後待更新: the page shows this flag, the checks count the same rule
        if row.get("edate") and (row.get("edend") or row["edate"]) < asof:
            # an expected date that has passed: the next one is unknown; keep the old date only while no report
            # on or after it (within a few days' slip) is confirmed
            was = row["edate"]
            row["edate"], row["etime"] = None, None
            row.pop("econf", None)
            if not row.get("erep") or row["erep"] < (pd.Timestamp(was) - pd.Timedelta(days=3)).strftime("%Y-%m-%d"):
                row["eold"] = was
        up50[t], up200[t] = row["above50"], row["above200"]
        stocks.append(row)

    # ---- breadth: all stocks and Nasdaq-100 only ----
    def breadth(rows):
        n = len(rows) or 1
        cnt = lambda k: sum(1 for r in rows if k(r))
        return dict(
            n=len(rows), adv=cnt(lambda r: (r["chg"] or 0) > 0), dec=cnt(lambda r: (r["chg"] or 0) < 0),
            nh=cnt(lambda r: r["nh"]), nl=cnt(lambda r: r["nl"]),
            a50=cnt(lambda r: up50[r["s"]]), a200=cnt(lambda r: up200[r["s"]]))

    # The daily % series use the same stocks as the breadth counts above (today's pool), so the last point equals
    # a50 / n: a missing close or average is left out, never counted as "below".
    pool = [r["s"] for r in stocks]

    def share(cols, ma):
        ok = c[cols].notna() & ma[cols].notna()
        return (c[cols] > ma[cols]).where(ok).mean(axis=1) * 100

    nd = [r["s"] for r in stocks if r["ndx"]]
    above50, above200 = share(pool, ma50), share(pool, ma200)
    nd50, nd200 = share(nd, ma50), share(nd, ma200)

    hist = []
    for d, row in ind.iterrows():
        if row.isna().any():
            if d in days[-2:]:
                hist.append(dict(d=d.strftime("%m-%d"), score=None, b50=_f(above50[d], 1),
                                 b200=_f(above200[d], 1), n50=_f(nd50[d], 1), n200=_f(nd200[d], 1)))
            continue
        val = {k: round(float(row[k]), 2) for k, *_ in RULES}
        pts = {k: points(val[k], y, r, s) for k, _n, y, r, s, _u in RULES}
        hist.append(dict(d=d.strftime("%m-%d"), score=sum(pts.values()), v=val, p=pts,
                         b50=_f(above50[d], 1), b200=_f(above200[d], 1),
                         n50=_f(nd50[d], 1), n200=_f(nd200[d], 1)))

    def pct(t, k, back=0):
        s = raw[t]
        if len(s) < k + back + 1 or not s.iloc[-1-k-back] > 0:
            return None
        return _f((s.iloc[-1 - back] / s.iloc[-1 - k - back] - 1) * 100)

    def ytd(t):
        s = raw[t]
        base = s[s.index.year < s.index[-1].year]
        return _f((s.iloc[-1] / base.iloc[-1] - 1) * 100) if len(base) and base.iloc[-1] > 0 else None

    # m1 = one month (21 sessions); pv = the same periods ending the session before, for 較昨日排名
    sectors = [dict(t=t, n=n, d1=pct(t, 1), d5=pct(t, 5), d10=pct(t, 10), m1=pct(t, 21), h6=pct(t, 126), ytd=ytd(t),
                    pv=dict(d1=pct(t, 1, 1), d5=pct(t, 5, 1), m1=pct(t, 21, 1)))
               for t, n in SECTORS if t in close]
    idx = [dict(n=n, l=_f(raw[t].iloc[-1]), p=_f(raw[t].iloc[-2]))
           for t, n in INDICES if t in raw and len(raw) >= 2 and raw[t].tail(2).gt(0).all()]
    minis = []
    for t, n, u in MINIS:
        if t not in close:
            continue
        o = P["Open"][t].tail(60)
        minis.append(dict(n=n, u=u, d=[x.strftime("%m-%d") for x in o.index],
                          o=[_f(x) for x in o], h=[_f(x) for x in high[t].tail(60)],
                          l=[_f(x) for x in low[t].tail(60)], c=[_f(x) for x in close[t].tail(60)]))

    return dict(
        asof=asof, special=directory,
        hist=hist, tech=tech(close, high, nd), panic=_panic(risk.dropna()) if hist and hist[-1]["score"] is not None else None,
        rebound=_rebound(close["QQQ"].dropna()) if "QQQ" in raw and raw["QQQ"].tail(25).notna().all() else None,
        stocks=stocks, idx=idx, sectors=sectors, minis=minis,
        breadth=dict(usa=breadth(stocks), all=breadth([s for s in stocks if s["idx"]]),
                     ndx=breadth([s for s in stocks if s["ndx"]])),
        spx=dict(close=[round(float(x)) for x in close["^GSPC"].dropna().tail(252)]),
        rules=[dict(k=k, n=n, y=y, r=r, side=s, u=u) for k, n, y, r, s, u in RULES],
        sector_zh=SECTOR_ZH, nuniv=len(stocks), fng=fng, leaders=[t for t in DOW30 if t in close],
        nfund=sum(1 for s in stocks if s.get("mcap") is not None), fcov=list(coverage(stocks)))


def _rs_rank(c, i, raw=None):
    """RS on session i: 3-month return x40% + 1-, 6- and 12-month x20% each, ranked 1-99 across the pool."""
    if len(c) < 252 - i:
        return pd.Series(np.nan, index=c.columns)
    bases = c if raw is None else raw
    ret = lambda k: (c.iloc[i] / bases.iloc[i - k].where(lambda x: x > 0) - 1) * 100
    rs = 0.4 * ret(63) + 0.2 * ret(126) + 0.2 * ret(252) + 0.2 * ret(21)
    return (rs.where(np.isfinite(rs)).rank(pct=True) * 98 + 1).round()


def _panic(ind):
    from .tech import panic
    return panic(ind)


def _rebound(qqq):
    from .tech import rebound
    return rebound(qqq) if len(qqq) >= 25 else None


def tech(close, high, members):
    """Nasdaq-100 temperature history in the same shape as the S&P one, or None without ^NDX/^VXN.
    members: the Nasdaq-100 stocks in today's pool, the same list as the breadth counts (breadth.ndx and n50/n200),
    so the % above the 50/200-day line agrees everywhere (11-12: home 55.6% = 55/99, snapshot said 55.45% = 56/101)."""
    from .tech import TECH_RULES, tech_indicator_frame, tech_score
    if "^NDX" not in close or "^VXN" not in close:
        return None
    ind = tech_indicator_frame(close, high, members).dropna().tail(HIST_DAYS)
    if ind.empty or ind.index[-1] != close.index[-1]:
        return None
    hist = []
    for d, row in ind.iterrows():
        score, pts = tech_score(row)
        hist.append(dict(d=d.strftime("%m-%d"), score=score, v={k: round(float(row[k]), 2) for k, *_ in TECH_RULES}, p=pts))
    return dict(hist=hist, rules=[dict(k=k, n=n, y=y, r=r, side=sd, u=u) for k, n, y, r, sd, u in TECH_RULES]) if hist else None


def wants_fundamentals(px, meta):
    """Tickers worth a fundamentals lookup: all Nasdaq-100 plus anything near KC's technical filter."""
    days = px["Close"]["^GSPC"].dropna().index
    c = px["Close"].loc[days]
    v = px["Volume"].loc[days]
    tick = [t for t in meta.index if t in c]
    c, v = c[tick], v[tick]
    last = c.iloc[-1]
    ma50, ma200 = c.rolling(50).mean().iloc[-1], c.rolling(200).mean().iloc[-1]
    ok = (last > 20) & (last > ma50 * 0.97) & (ma50 > ma200 * 0.97) & (v.rolling(50).mean().iloc[-1] > 50_000)
    picked = set(ok[ok].index) | {t for t in tick if meta.at[t, "ndx"]}
    return sorted(picked)


def kc_technical(px, meta):
    """Tickers passing the technical half of KC's default screener on the last close (above the 50-day line, 50 above
    200, volume over 50k, price over 20): if their fundamentals are due, they are fetched ahead of the rest, so a
    stock that newly qualifies is judged on current numbers."""
    days = px["Close"]["^GSPC"].dropna().index
    c = px["Close"].loc[days]
    tick = [t for t in meta.index if t in c]
    c, v = c[tick], px["Volume"].loc[days][tick]
    last = c.iloc[-1]
    ma50, ma200 = c.rolling(50).mean().iloc[-1], c.rolling(200).mean().iloc[-1]
    ok = (last > 20) & (last > ma50) & (ma50 > ma200) & (v.iloc[-1] > 50_000)
    return set(ok[ok].index)


def _clean(px):
    days = px["Close"]["^GSPC"].dropna().index
    cleaned = {}
    for key, frame in px.items():
        v = frame.reindex(days).replace([np.inf, -np.inf], np.nan)
        if key == "Volume":
            cleaned[key] = v.where(v >= 0)
        else:
            filled = v.ffill(limit=3)
            # Never manufacture current index observations from a prior session.
            for symbol in ("^VIX", "^VXN", "^NDX"):
                if symbol in v:
                    filled[symbol] = v[symbol]
            cleaned[key] = filled
    return cleaned


def stock_pages(px, stocks, days=260):
    """Per-stock chart data for the stock page: last `days` sessions of OHLCV plus 50/200-day lines."""
    P = _clean(px)
    close = P["Close"]
    ma50, ma200 = close.rolling(50).mean(), close.rolling(200).mean()
    idx = close.index[-days:]
    # Daily quotes used on the stock page must belong to that actual session.
    bars = {k: px[k].reindex(idx) for k in ("Open", "High", "Low", "Close", "Volume")}
    o, h, l, c = (bars[k] for k in ("Open", "High", "Low", "Close"))
    valid_range = (l > 0) & (h >= l) & (o >= l) & (o <= h) & (c >= l) & (c <= h)
    for k in ("Open", "High", "Low"):
        bars[k] = bars[k].where(valid_range)
    dates = [d.strftime("%Y-%m-%d") for d in idx]
    out = {}
    for row in stocks:
        t = row["s"]
        col = lambda df, d=2: [_f(x, d) for x in df[t].loc[idx]]
        out[t] = dict(row, d=dates, o=col(bars["Open"]), h=col(bars["High"]), l=col(bars["Low"]), cl=col(bars["Close"]),
                      v=[None if not np.isfinite(x) or x < 0 else int(x) for x in bars["Volume"][t].loc[idx]],
                      m50=col(ma50), m200=col(ma200))
    return out
