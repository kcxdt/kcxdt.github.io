"""Supplement stale quarterly screener inputs with directly reported US GAAP quarterly facts."""
import json
import math
import os
import time
from datetime import date, timedelta
from pathlib import Path

import requests

from .compute import eps_yoy

BOH_RELEASE = "https://www.sec.gov/Archives/edgar/data/46195/000004619526000062/ex991earningsrelease093026.htm"
METRICS = {
    "eps": ("USD/shares", ("EarningsPerShareDiluted",)),
    "revenue": ("USD", ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet")),
}


# Consolidated GAAP quarterly rows in the issuer releases, in USD millions
# except diluted EPS. The event and both period ends are explicit.
ISSUER_QUARTERS = {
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
        if metric == "revenue":
            ifrs = payload.get("facts", {}).get("ifrs-full", {})
            inputs.append((ifrs.get("Revenue", {}), {"6-K", "6-K/A", "20-F", "20-F/A", "40-F", "40-F/A"}))
        for concept, forms in inputs:
            units = concept.get("units", {})
            entries = units.get(unit, [])
            if metric == "revenue" and not forms:
                entries = with_fourth_quarters(entries, asof)
            series = quarter_series(entries, date.fromisoformat(report), asof, forms)
            if series:
                accession = series.pop("accession")
                series["url"] = f"https://www.sec.gov/Archives/edgar/data/{int(payload['cik'])}/{accession.replace('-', '')}/{accession}-index.htm"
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


def unmatched_reason(payload, report, asof):
    """Describe only the standard, USD-denominated metrics inspected by this parser."""
    facts = payload.get("facts", {})
    selected = [(facts.get("us-gaap", {}).get(tag, {}), unit)
                for unit, tags in METRICS.values() for tag in tags]
    selected.append((facts.get("ifrs-full", {}).get("Revenue", {}), "USD"))
    items = [item for concept, unit in selected for item in concept.get("units", {}).get(unit, [])
             if item.get("filed", "9999") <= asof]
    if not payload.get("facts"):
        return "noQuarter"
    if not items:
        return "noMatchingTag"
    if all(item["filed"] < report for item in items):
        return "noNewTaggedFiling"
    return "noQuarter"


def growth(a, b):
    return round(100 * (a-b) / abs(b), 1) if a is not None and b else None


def apply(row, metrics):
    old_end = row.get("qend") or ""
    newest = max((m["end"] for m in metrics.values()), default="")
    if not newest or newest < old_end:
        return
    same_period = newest == old_end
    details = {}
    preserved = {k: row[k] for k in ("eqa", "g3r", "rev3", "g3e", "g3eb", "eps3") if k in row}
    for key in METRICS:
        m = metrics.get(key)
        vals = m["values"] if m and m["end"] == newest else [None] * 7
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
            if row.get("eqv") and same_period and vals[4] is not None and row["eqv"] != [round(vals[0], 2), round(vals[4], 2)]:
                row["epsDifference"] = row["eqv"]
            row.pop("eqd", None)
            row["epsSource"] = ("公司公告" if m.get("source") == "issuer" else "SEC") if vals[0] is not None else None
            row.update(eps_yoy(vals, [], newest), g3e=minimum,
                       g3eb="g" if minimum is not None else None, eps3=rising)
            if vals[4] is not None:
                row["eqd"] = [newest[:7], m["periods"][4][:7]]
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
    if len(details) == 2 and all(m["comparable"] for m in details.values()):
        row["qend"] = newest
        row.pop("fst", None)


def supplement(stocks, asof, path, *, max_calls=50, seconds=90):
    path = Path(path)
    cache = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    def queue_order(row):
        prior = cache.get(row["s"], {})
        checked = prior.get("checked", 0) if prior.get("report") == row["erep"] and prior.get("asof", "") <= asof else 0
        # Each new report gets its first lookup before retries. Among retries rotate by last
        # attempt; otherwise an unmatchable old report can monopolize a small daily budget.
        return (bool(checked), checked, row["erep"], row["s"])

    pending = sorted((r for r in stocks if r.get("fst") and r.get("erep") and r["erep"] <= asof),
                     key=queue_order)
    verify = sorted((r for r in stocks if not r.get("fst") and r.get("qend") and r.get("erep")
                     and r["erep"] <= asof and (r.get("ndx") or r.get("sq") is None
                     or not r.get("eqd") or r["eqd"][0] != r["qend"][:7])), key=queue_order)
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
    # Reuse complete cached results without repeatedly consuming the daily budget.
    def priority(row):
        mismatch = row.get("eqd") and row["eqd"][0] != (row.get("qend") or "")[:7]
        return (not bool(mismatch), not row.get("ndx"), row["erep"], row["s"])

    # Pending reports get the budget first, including due retries. Rechecking
    # already populated NDX rows must not crowd out the actual backlog.
    for row in sorted(pending + verify, key=lambda r: (not r.get("fst"), queue_order(r)[:2], priority(r))):
        ticker, report = row["s"], row["erep"]
        entry = cache.get(ticker, {})
        if entry.get("report") != report or entry.get("asof", "") > asof:
            entry = {}
        cached = entry.get("metrics", {})
        complete = all(cached.get(k) and cached[k]["values"][4] is not None
                       and cached[k]["end"] == max(m["end"] for m in cached.values()) for k in METRICS)
        retry = 7*86400 if complete else 43200
        if not unavailable and calls < max_calls and time.monotonic() < deadline and now - entry.get("checked", 0) >= retry:
            try:
                if now-directory.get("checked", 0) >= 7*86400:
                    listing = get("https://www.sec.gov/files/company_tickers.json")
                    directory = dict(checked=now, ids={v["ticker"]: v["cik_str"] for v in listing.values()})
                    cache["_directory"] = directory
                cik = directory["ids"].get(ticker.replace(".", "-"))
                result = {}
                reason = "noCIK"
                if cik:
                    calls += 1
                    payload = get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010}.json")
                    if int(payload["cik"]) == int(cik):
                        result = extract(payload, report, asof)
                        reason = "noQuarter" if result else unmatched_reason(payload, report, asof)
                    else:
                        reason = "identity"
                saved = dict(entry.get("metrics", {}))
                for key, series in result.items():
                    if series["end"] >= saved.get(key, {}).get("end", ""):
                        saved[key] = series
                entry = cache[ticker] = dict(checked=now, asof=asof, report=report, metrics=saved, reason=reason)
            except requests.HTTPError as err:
                if err.response.status_code == 404 and directory.get("ids"):
                    entry = cache[ticker] = dict(entry, checked=now, asof=asof, report=report, reason="noFacts")
                else:
                    unavailable = True
                print("SEC quarterly lookup:", ticker, err)
            except (requests.RequestException, ValueError, KeyError) as err:
                unavailable = True
                print("SEC quarterly lookup:", ticker, err)
        metrics = dict(entry.get("metrics", {}))
        # Filed earnings release: verified fallback for this specific BOH quarter.
        if ticker == "BOH" and report == "2026-10-26" and "eps" not in metrics:
            metrics["eps"] = dict(end="2026-09-30", values=[1.49, 1.47, None, None, 1.20, None, None],
                                  periods=["2026-09-30", "2026-06-30", None, None, "2025-09-30", None, None], url=BOH_RELEASE)
        metrics = issuer_metrics(ticker, report, metrics)
        if row.get("fst") or any(m["end"] == row.get("qend") for m in metrics.values()):
            if not row.get("fst"):
                metrics = {k: m for k, m in metrics.items() if m["end"] == row["qend"]}
            apply(row, metrics)
        if not row.get("fst"):
            row.pop("secReason", None)
        if row.get("fst"):
            row["secReason"] = entry.get("reason") or ("cached" if entry.get("checked") else
                                                       "unavailable" if unavailable else "queued")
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
