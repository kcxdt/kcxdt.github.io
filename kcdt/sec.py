"""Prefer dated SEC financials, retaining verified fallbacks for missing periods."""
import json
import math
import os
import time
from collections import Counter
from datetime import date, timedelta
from itertools import zip_longest
from pathlib import Path

import requests

from .compute import eps_yoy

BOH_RELEASE = "https://www.sec.gov/Archives/edgar/data/46195/000004619526000062/ex991earningsrelease093026.htm"
METRICS = {
    "eps": ("USD/shares", ("EarningsPerShareDiluted",)),
    "revenue": ("USD", ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                        "RevenueFromContractWithCustomerIncludingAssessedTax")),
}


# Consolidated GAAP quarterly rows in the issuer releases, in USD millions
# except diluted EPS. The event and both period ends are explicit.
ISSUER_QUARTERS = {
    ("DRI", "2026-12-18"): ("2026-11-29", "2025-11-23", (3287.3, 3102.1), (2.21, 2.03),
        "https://www.sec.gov/Archives/edgar/data/940944/000094094426000079/exhibit991-q2fy27.htm"),
    ("WGO", "2026-12-18"): ("2026-11-28", "2025-11-29", (633.1, 702.7), (-0.22, 0.19),
        "https://www.sec.gov/Archives/edgar/data/107687/000162828026080245/exh991earningsrelease-q120.htm"),
    ("META", "2026-10-21"): ("2026-09-30", "2025-09-30", (64601, 51242), (3.83, 1.05),
        "https://www.sec.gov/Archives/edgar/data/1326801/000162828026066773/meta-20260930.htm"),
    ("BBY", "2026-11-24"): ("2026-10-31", "2025-11-01", (10236, 9672), (1.66, 0.66),
        "https://investors.bestbuy.com/News--Events/news/news-details/2026/Best-Buy-Reports-Third-Quarter-Results/default.aspx"),
    ("SJM", "2026-11-24"): ("2026-10-31", "2025-10-31", (2283.2, 2330.1), (2.32, 2.26),
        "https://investors.jmsmucker.com/news/news-details/2026/The-J-M--Smucker-Co--Announces-Fiscal-Year-2027-Second-Quarter-Results-and-Updates-Full-Year-Fiscal-2027-Outlook/default.aspx"),
    ("A", "2026-11-23"): ("2026-10-31", "2025-10-31", (2040, 1861), (1.59, 1.53),
        "https://www.investor.agilent.com/news-and-events/news/news-details/2026/Agilent-Reports-Fourth-Quarter-Fiscal-Year-2026-Financial-Results/default.aspx"),
    ("DELL", "2026-11-24"): ("2026-10-30", "2025-10-31", (54937, 27005), (8.82, 2.28),
        "https://investors.delltechnologies.com/sec-filings/all-sec-filings/content/0001571996-26-000050/exhibit991earnings8kq3fy27.htm"),
    ("HPQ", "2026-11-24"): ("2026-10-31", "2025-10-31", (16004, 14639), (0.84, 0.84),
        "https://investor.hp.com/news-events/news/news-details/2026/HP-Inc--Reports-Fiscal-2026-Full-Year-and-Fourth-Quarter-Results-Announces-Dividend-Increase/default.aspx"),
}


def issuer_metrics(ticker, report, metrics):
    record = ISSUER_QUARTERS.get((ticker, report))
    if not record:
        return metrics
    end, prior_end, revenue, eps, url = record
    merged = dict(metrics)
    for key, pair, scale in (("eps", eps, 1), ("revenue", revenue, 1_000_000)):
        series = merged.get(key)
        if series and series["end"] >= end:
            # A revised SEC filing takes precedence. Do not mix releases with revised history.
            if series.get("currency", "USD") != "USD" or series["end"] != end or series["values"][4] is not None or series["values"][0] != pair[0]*scale:
                continue
            if series["periods"][4] not in (None, prior_end):
                continue
            series = {**series, "values": list(series["values"]), "periods": list(series["periods"])}
        else:
            series = dict(end=end, values=[None]*7, periods=[None]*7)
        series["values"][0], series["values"][4] = (v*scale for v in pair)
        series["periods"][0], series["periods"][4] = end, prior_end
        merged[key] = dict(series, url=url, source="issuer")
    return merged


def quarter_series(entries, report, asof, forms=None):
    """Match 13/14-week periods; missing quarters retain their slot, including missing Q4."""
    forms = forms or {"10-Q", "10-K", "10-Q/A", "10-K/A", "8-K", "8-K/A"}
    by_end = {}
    for item in entries:
        if item.get("form") not in forms or item.get("filed", "9999") > asof:
            continue
        if not item.get("start") or not item.get("end") or not isinstance(item.get("val"), (float, int)):
            continue
        start, end = map(date.fromisoformat, (item["start"], item["end"]))
        if not 77 <= (end-start).days <= 104 or not math.isfinite(item["val"]) or end > report:
            continue
        if end not in by_end or item["filed"] > by_end[end]["filed"]:
            by_end[end] = item
    if not by_end:
        return
    latest = max(by_end)
    if (report-latest).days > 105 or by_end[latest]["filed"] < report.isoformat():
        return
    values = []
    periods = []
    for i in range(7):
        target = latest - timedelta(days=round(i * 365.25 / 4))
        matches = [d for d in by_end if abs((d-target).days) <= 8]
        hit = by_end[matches[0]] if len(matches) == 1 else None
        values.append(hit["val"] if hit else None)
        periods.append(hit["end"] if hit else None)
    return dict(end=latest.isoformat(), values=values, periods=periods, accession=by_end[latest]["accn"], derived=bool(by_end[latest].get("derived")))


def with_fourth_quarters(entries, asof):
    """Only subtract cumulative revenue within the same concept, unit and fiscal year."""
    periods = {}
    for item in entries:
        if item.get("form") not in ("10-Q", "10-K") or item.get("filed", "9999") > asof:
            continue
        if not item.get("start") or not item.get("end") or not isinstance(item.get("val"), (float, int)):
            continue
        days = (date.fromisoformat(item["end"])-date.fromisoformat(item["start"])).days
        if not (item["form"] == "10-K" and 350 <= days <= 380 or
                item["form"] == "10-Q" and 260 <= days <= 282):
            continue
        group = periods.setdefault(item["start"], {})
        if item["filed"] > group.get(item["form"], {}).get("filed", ""):
            group[item["form"]] = item
    result = list(entries)
    for pair in periods.values():
        annual, ytd = pair.get("10-K"), pair.get("10-Q")
        if not annual or not ytd or annual["filed"] < ytd["filed"] or annual["val"] < ytd["val"]:
            continue
        start = date.fromisoformat(ytd["end"]) + timedelta(days=1)
        if not any(e.get("end") == annual["end"] and e.get("start") == start.isoformat()
                   and e.get("filed", "9999") <= asof for e in entries):
            result.append(dict(annual, start=start.isoformat(), val=annual["val"]-ytd["val"], derived=True))
    return result


def extract(payload, report, asof):
    facts = payload.get("facts", {}).get("us-gaap", {})
    result = {}
    for metric, (unit, tags) in METRICS.items():
        candidates = []
        inputs = [(facts.get(tag, {}), None) for tag in tags]
        ifrs = payload.get("facts", {}).get("ifrs-full", {})
        tag = "Revenue" if metric == "revenue" else "DilutedEarningsLossPerShare"
        inputs.append((ifrs.get(tag, {}), {"6-K", "6-K/A", "20-F", "20-F/A", "40-F", "40-F/A"}))
        for concept, forms in inputs:
            units = concept.get("units", {})
            entries = units.get(unit, [])
            if metric == "revenue" and not forms:
                entries = with_fourth_quarters(entries, asof)
            series = quarter_series(entries, date.fromisoformat(report), asof, forms)
            if series:
                accession = series.pop("accession")
                series["url"] = f"https://www.sec.gov/Archives/edgar/data/{int(payload['cik'])}/{accession.replace('-', '')}/{accession}-index.htm"
                if metric == "eps" and forms:
                    series["ordinary"] = True
                if not series.get("ordinary") or _dated_pair(series):
                    candidates.append(series)
            if metric == "revenue" and forms:
                for currency, local in units.items():
                    if currency == "USD" or len(currency) != 3 or not currency.isalpha():
                        continue
                    foreign = quarter_series(local, date.fromisoformat(report), asof, forms)
                    if foreign and foreign["values"][4] is not None:
                        accession = foreign.pop("accession")
                        foreign["currency"] = currency
                        foreign["url"] = f"https://www.sec.gov/Archives/edgar/data/{int(payload['cik'])}/{accession.replace('-', '')}/{accession}-index.htm"
                        candidates.append(foreign)
        if candidates:
            result[metric] = max(candidates, key=lambda x: (x["end"], x["values"][4] is not None))
    return result


def annual_revenue(payload, asof):
    """A comparable pair of full fiscal years, in the same unit and concept."""
    candidates = []
    facts = payload.get("facts", {}).get("us-gaap", {})
    groups = [(facts.get(tag, {}).get("units", {}).get("USD", []), {"10-K", "10-K/A"})
              for tag in METRICS["revenue"][1]]
    foreign = payload.get("facts", {}).get("ifrs-full", {}).get("Revenue", {}).get("units", {})
    groups.extend((entries, {"20-F", "20-F/A", "40-F", "40-F/A"}) for code, entries in foreign.items()
                  if len(code) == 3 and code.isalpha() and code.isupper())
    for entries, forms in groups:
        years = {}
        for item in entries:
            if item.get("form") not in forms:
                continue
            try:
                end = date.fromisoformat(item["end"])
                span = (end - date.fromisoformat(item["start"])).days
                value = item["val"]
                if not (350 <= span <= 380 and item["end"] <= item["filed"] <= asof
                        and type(value) in (int, float) and math.isfinite(value)):
                    continue
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if end not in years or item["filed"] > years[end]["filed"]:
                years[end] = item
        if len(years) >= 2:
            end, prior = sorted(years, reverse=True)[:2]
            if 350 <= (end - prior).days <= 380 and years[prior]["val"] > 0:
                change = growth(years[end]["val"], years[prior]["val"])
                if math.isfinite(change):
                    candidates.append(dict(end=end.isoformat(), prior=prior.isoformat(), change=change))
    return max(candidates, key=lambda r: r["end"], default=None)


def unmatched_reason(payload, report, asof):
    """Describe only the standard, USD-denominated metrics inspected by this parser."""
    facts = payload.get("facts", {})
    selected = [(facts.get("us-gaap", {}).get(tag, {}), unit)
                for unit, tags in METRICS.values() for tag in tags]
    selected.append((facts.get("ifrs-full", {}).get("Revenue", {}), "USD"))
    selected.append((facts.get("ifrs-full", {}).get("DilutedEarningsLossPerShare", {}), "USD/shares"))
    items = [item for concept, unit in selected for item in concept.get("units", {}).get(unit, [])
             if item.get("filed", "9999") <= asof]
    if not payload.get("facts"):
        return "noQuarter"
    if not items:
        return "noMatchingTag"
    if all(item["filed"] < report for item in items):
        return "noNewTaggedFiling"
    return "noQuarter"


def missing_period(payload, key, report, asof):
    """Explain an unsuccessful US GAAP lookup without treating annual or YTD EPS as quarterly."""
    unit, tags = METRICS[key]
    gaap = payload.get("facts", {}).get("us-gaap", {})
    spans = set()
    for tag in tags:
        for item in gaap.get(tag, {}).get("units", {}).get(unit, []):
            if not (report <= item.get("filed", "") <= asof and item.get("start") and item.get("end")):
                continue
            try:
                start, end = date.fromisoformat(item["start"]), date.fromisoformat(item["end"])
            except (ValueError, TypeError):
                continue
            if 0 <= (date.fromisoformat(report) - end).days <= 105:
                spans.add((end - start).days)
    if not spans:
        return "no recent standard fact"
    if all(350 <= d <= 380 for d in spans):
        return "annual only"
    return "no usable quarter"


def growth(a, b):
    return round(100 * (a-b) / abs(b), 1) if a is not None and b else None


def _dated_pair(m):
    periods, values = m.get("periods") or [], m.get("values") or []
    if len(periods) < 5 or len(values) < 5 or periods[0] != m.get("end"):
        return False
    try:
        days = (date.fromisoformat(periods[0]) - date.fromisoformat(periods[4])).days
        return 350 <= days <= 380 and all(math.isfinite(values[i]) for i in (0, 4))
    except (ValueError, TypeError, OverflowError):
        return False


def _comparable_pair(m):
    return _dated_pair(m) and m["values"][4] != 0


def _complete(metrics):
    for k in METRICS:
        if not _comparable_pair(metrics.get(k) or {}):
            return False
    return (metrics["eps"].get("currency", "USD") == metrics["revenue"].get("currency", "USD")
            and metrics["eps"]["end"] == metrics["revenue"]["end"]
            and metrics["eps"]["periods"][4] == metrics["revenue"]["periods"][4])


def _verified_period(row, metrics):
    """A filed quarterly pair may end a few days across a vendor's calendar month boundary."""
    if row.get("fst"):
        return metrics
    expected = row.get("qend")
    if not expected:
        # A confirmed report can anchor an otherwise undated row. A single
        # series cannot establish that EPS and revenue cover the same quarter.
        return metrics if row.get("erep") and _complete(metrics) else {}
    if _complete(metrics):
        actual = metrics["eps"]["end"]
        if abs((date.fromisoformat(actual) - date.fromisoformat(expected)).days) <= 7:
            return metrics
    return {key: series for key, series in metrics.items() if series["end"] == expected}


def apply(row, metrics):
    old_end = row.get("qend") or ""
    newest = max((m["end"] for m in metrics.values()), default="")
    if not newest:
        return
    if newest < old_end and (row.get("fst") or not _complete(metrics)
                             or (date.fromisoformat(old_end)-date.fromisoformat(newest)).days > 7):
        return
    same_period = newest == old_end
    details = {}
    preserved = {k: row[k] for k in ("eqa", "g3r", "rev3", "g3e", "g3eb", "eps3") if k in row}
    for key in METRICS:
        m = metrics.get(key)
        vals = m["values"] if m and m["end"] == newest else [None] * 7
        if vals[4] is not None and not _dated_pair(m):
            vals = list(vals)
            vals[4] = None
        if same_period and (vals[0] is None or vals[4] is None):
            continue
        comparable = growth(vals[0], vals[4])
        yoy = [growth(vals[i], vals[i+4]) for i in range(3)]
        seq = [growth(vals[i], vals[i+1]) for i in range(3)]
        if key == "eps" and any(vals[i] is None or vals[i] < 0 or (vals[i+4] or 0) <= 0 for i in range(3)):
            yoy = [None]
        minimum = min(yoy) if None not in yoy else None
        rising = all(g > 0 for g in seq) if None not in seq else None
        if key == "eps":
            if vals[0] is not None and (vals[0] < 0 or (vals[4] or 0) <= 0):
                preserved.pop("g3e", None)
                preserved.pop("g3eb", None)
            if m and m.get("ordinary"):
                row["epsOrdinary"] = True
                for field in ("eqa", "g3e", "g3eb", "eps3"):
                    preserved.pop(field, None)
            else:
                row.pop("epsOrdinary", None)
            if row.get("eqv") and same_period and not row.get("epsOrdinary") and vals[4] is not None and row["eqv"] != [round(vals[0], 2), round(vals[4], 2)]:
                row["epsDifference"] = row["eqv"]
            row.pop("eqd", None)
            row.pop("epsPeriods", None)
            row["epsSource"] = ("公司公告" if m.get("source") == "issuer" else "SEC") if vals[0] is not None else None
            row.update(eps_yoy(vals, [], newest), g3e=minimum,
                       g3eb="g" if minimum is not None else None, eps3=rising)
            if vals[4] is not None:
                row["eqd"] = [newest[:7], m["periods"][4][:7]]
                row["epsPeriods"] = [newest, m["periods"][4]]
        else:
            row["revenueSource"] = "全年減首九個月" if m and m.get("derived") else "公司公告" if m and m.get("source") == "issuer" else "SEC"
            if vals[0] is None:
                row["revenueSource"] = None
            row.update(sq=comparable, g3r=minimum, rev3=rising)
        if vals[0] is not None:
            details[key] = dict(value=vals[0], url=m["url"], comparable=comparable is not None,
                                prior=vals[4], currency=m.get("currency", "USD"), source=m.get("source", "SEC"))
    if same_period:
        for key, value in preserved.items():
            if row.get(key) is None:
                row[key] = value
    if not details:
        return
    row["secQuarter"] = dict(end=newest, metrics=details)
    if not same_period:
        row["ni"] = None  # cached quarterly net income belongs to the old period
    if _complete(metrics) and all(m["comparable"] for m in details.values()):
        row["qend"] = newest
        row.pop("fst", None)


def supplement(stocks, asof, path, *, max_calls=50, seconds=90):
    path = Path(path)
    cache = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    # qend can anchor a verification when no announcement date exists. It must
    # never be published as an earnings date or clear an undated pending report.
    def anchor(row):
        if row.get("fst"):
            return row.get("erep")
        return max(row.get("erep") or "", row.get("qend") or "")

    def queue_order(row):
        prior = cache.get(row["s"], {})
        checked = prior.get("checked", 0) if prior.get("report") == anchor(row) and prior.get("asof", "") <= asof else 0
        # Each new report gets its first lookup before retries. Among retries rotate by last
        # attempt; otherwise an unmatchable old report can monopolize a small daily budget.
        return (bool(checked), checked, anchor(row), row["s"])

    pending = sorted((r for r in stocks if r.get("fst") and r.get("erep") and r["erep"] <= asof),
                     key=queue_order)
    verify = sorted((r for r in stocks if not r.get("fst") and anchor(r) and anchor(r) <= asof
                     and (r.get("qend") or not r.get("eqv"))), key=queue_order)
    headers = {"User-Agent": os.getenv("SEC_USER_AGENT") or "KCDT research https://github.com/kcxdt/kcxdt.github.io"}
    def get(url):
        time.sleep(0.2)
        response = requests.get(url, headers=headers, timeout=8)
        response.raise_for_status()
        return response.json()
    deadline = time.monotonic() + seconds
    calls = 0
    unavailable = False
    directory = cache.get("_directory", {})
    # Keep first lookups first. Reserve part of the retry budget for conflicted
    # EPS rows so repeated missing filings cannot starve them indefinitely.
    fresh, need_eps, need_revenue, other, complete_rows = [], [], [], [], []
    for r in pending:
        if not queue_order(r)[0]:
            fresh.append(r)
            continue
        metrics = cache[r["s"]].get("metrics", {})
        if _complete(metrics):
            complete_rows.append(r)
        elif _comparable_pair(metrics.get("revenue", {})) and not _comparable_pair(metrics.get("eps", {})):
            need_eps.append(r)
        elif _comparable_pair(metrics.get("eps", {})) and not _comparable_pair(metrics.get("revenue", {})):
            need_revenue.append(r)
        else:
            other.append(r)
    retries = [r for group in zip_longest(need_eps, need_revenue, other) for r in group if r]
    def conflict(row):
        return row.get("eqd") and row.get("qend") and (row["eqd"][0] or "")[:7] != row["qend"][:7]
    conflicts = [r for r in verify if conflict(r)]
    regular = [r for r in verify if not conflict(r)]
    conflict_slots = max_calls // 4
    order = fresh + conflicts[:conflict_slots] + retries + conflicts[conflict_slots:]
    # Never take slots from newly reported firms. Rotate the remaining budget
    # across the rest of the universe; cached results apply even at zero budget.
    def verification_order(r):
        seen, last, *_ = queue_order(r)
        # Reserve priority for missing annual or quarterly inputs, but rotate
        # older attempts ahead of equally incomplete names.
        missing = not r.get("eqv") or r.get("sq") is None or r.get("sa") is None
        liquid = (r.get("vol") or 0) > 50000 and (r.get("c") or 0) > 20
        focus = r.get("ndx") or (liquid and r.get("above50") and r.get("x50"))
        # Give priority within a rotation, never ahead of newly reported companies.
        return seen, not missing, int(last // 86400), not focus, not liquid, last, r["s"]
    regular.sort(key=verification_order)
    regular_symbols = {r["s"] for r in regular}
    order += complete_rows + regular
    failures = 0
    gaps = Counter()
    for row in order:
        ticker, report = row["s"], anchor(row)
        entry = cache.get(ticker, {})
        if entry.get("report") != report or entry.get("asof", "") > asof:
            entry = {}
        cached = entry.get("metrics", {})
        complete = _complete(cached)
        retry = 7*86400 if complete or ticker in regular_symbols else 43200
        if ticker in regular_symbols and not complete and not row.get("eqv"):
            retry = 3*86400
        if not unavailable and calls < max_calls and time.monotonic() < deadline and now - entry.get("checked", 0) >= retry:
            try:
                if now-directory.get("checked", 0) >= 7*86400:
                    listing = get("https://www.sec.gov/files/company_tickers.json")
                    directory = dict(checked=now, ids={v["ticker"]: v["cik_str"] for v in listing.values()})
                    cache["_directory"] = directory
                cik = directory["ids"].get(ticker.replace(".", "-"))
                annual = entry.get("annual")
                result = {}
                reason = "noCIK"
                if cik:
                    calls += 1
                    payload = get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010}.json")
                    if int(payload["cik"]) == int(cik):
                        result = extract(payload, report, asof)
                        # The vendor sometimes posts an earnings *estimate* after
                        # the SEC filing. Only accept an exact, independently dated
                        # statement pair for a known non-stale quarter in this case.
                        end = row.get("qend")
                        if not row.get("fst") and end and end < report and not _complete(result):
                            same = extract(payload, end, asof)
                            if _complete(same) and same["eps"]["end"] == end and not any(
                                    m["end"] > end for m in result.values()):
                                result = same
                        annual = annual_revenue(payload, asof) or annual
                        reason = "noQuarter" if result else unmatched_reason(payload, report, asof)
                        if row.get("fst"):
                            for key in METRICS:
                                if key not in result and key not in cached:
                                    gaps[key + ": " + missing_period(payload, key, report, asof)] += 1
                    else:
                        reason = "identity"
                saved = dict(entry.get("metrics", {}))
                for key, series in result.items():
                    prior = saved.get(key, {})
                    if series["end"] == prior.get("end") and _dated_pair(prior) and not _dated_pair(series):
                        continue
                    if series["end"] >= prior.get("end", ""):
                        saved[key] = series
                entry = cache[ticker] = dict(checked=now, asof=asof, report=report, metrics=saved, reason=reason, annual=annual)
                failures = 0
            except requests.HTTPError as err:
                if err.response is not None and err.response.status_code == 404 and directory.get("ids"):
                    entry = cache[ticker] = dict(entry, checked=now, asof=asof, report=report, reason="noFacts")
                else:
                    unavailable = True
                print("SEC quarterly lookup:", ticker, err)
            except (requests.RequestException, ValueError, KeyError, TypeError) as err:
                failures += 1
                unavailable = failures >= 3 or not directory.get("ids")
                print("SEC quarterly lookup:", ticker, err)
        metrics = dict(entry.get("metrics", {}))
        # Filed earnings release: verified fallback for this specific BOH quarter.
        if ticker == "BOH" and report == "2026-10-26" and "eps" not in metrics:
            metrics["eps"] = dict(end="2026-09-30", values=[1.49, 1.47, None, None, 1.20, None, None],
                                  periods=["2026-09-30", "2026-06-30", None, None, "2025-09-30", None, None], url=BOH_RELEASE)
        metrics = issuer_metrics(ticker, report, metrics)
        apply(row, _verified_period(row, metrics))
        annual = entry.get("annual")
        if (annual and row.get("sa") is None and annual["end"] <= asof and
                (date.fromisoformat(asof) - date.fromisoformat(annual["end"])).days <= 490):
            row.update(sa=annual["change"], secAnnual=annual["end"])
        if not row.get("fst"):
            row.pop("secReason", None)
        if row.get("fst"):
            row["secReason"] = entry.get("reason") or ("cached" if entry.get("checked") else
                                                       "unavailable" if unavailable else "queued")
    if gaps:
        print("SEC lookup gaps before issuer fallback (US GAAP):", dict(gaps))
    if pending or verify:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache))
        tmp.replace(path)
    remaining = sum(bool(r.get("fst")) for r in pending)
    partial = sum(bool(r.get("fst") and r.get("secQuarter")) for r in pending)
    return dict(pending=len(pending), checked=calls, unavailable=unavailable,
                complete=len(pending)-remaining, partial=partial, remaining=remaining,
                supplemented=sum(bool(r.get("secQuarter")) for r in pending))
