"""SEC company and fund directories. These identify securities, not IPO/trade dates."""
import csv
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import re
import time

import requests

from .ipo import symbol

FILES = "https://www.sec.gov/files/"
SERIES = FILES + "investment/data/other/investment-company-series-class-information/investment-company-series-class-2026.csv"
EDGAR = "https://data.sec.gov/submissions/CIK"
US = {"NYSE", "Nasdaq", "NYSE American", "NYSE Arca", "Cboe BZX"}
# Only unambiguous activity codes are mapped to existing screener labels.
SECTORS = {"3674": "Technology", "7372": "Technology", "3571": "Technology",
           "2834": "Healthcare", "2836": "Healthcare", "3845": "Healthcare",
           "6021": "Financial Services", "6022": "Financial Services",
           "1311": "Energy", "2911": "Energy", "3711": "Consumer Cyclical"}


def get(url):
    time.sleep(.25)
    agent = os.getenv("SEC_USER_AGENT") or "KCDT research https://github.com/kcxdt/kcxdt.github.io"
    r = requests.get(url, headers={"User-Agent": agent}, timeout=(3, 8), allow_redirects=False)
    r.raise_for_status()
    if r.status_code != 200:
        raise ValueError("unexpected status")
    return r


def table(doc, fields):
    if not set(fields).issubset(doc["fields"]):
        raise ValueError("unexpected SEC schema")
    for row in doc["data"]:
        yield dict(zip(doc["fields"], row, strict=True))


def companies(doc):
    result, ambiguous = {}, set()
    for row in table(doc, ("ticker", "name", "cik", "exchange")):
        t = symbol(row["ticker"])
        name = str(row["name"] or "").strip()
        if not t or not name or row["exchange"] not in US or not str(row["cik"]).isdigit():
            continue
        if t in result and result[t]["cik"] != int(row["cik"]):
            ambiguous.add(t)
        result[t] = dict(n=name, cik=int(row["cik"]))
    return {t: row for t, row in result.items() if t not in ambiguous}


def funds(doc, raw):
    # Most SEC fund classes are NOT ETFs. Require the current symbol and all
    # three SEC identifiers to agree with an explicitly named ETF series.
    active = {(int(r["cik"]), r["seriesId"], r["classId"], r["symbol"])
              for r in table(doc, ("cik", "seriesId", "classId", "symbol")) if r["symbol"]}
    found, ambiguous = {}, set()
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace"))):
        name = row["Series Name"].strip()
        t = symbol(row["Class Ticker"])
        if not t or not re.search(r"\bETF\b", name, re.I) or not row["CIK Number"].isdigit():
            continue
        if (int(row["CIK Number"]), row["Series ID"], row["Class ID"], t) not in active:
            continue
        if t in found and found[t] != name:
            ambiguous.add(t)
        found[t] = name
    return {t: name for t, name in found.items() if t not in ambiguous}


def load(path):
    try:
        value = json.loads(path.read_text(encoding="utf8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf8")
    tmp.replace(path)


ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error, requests.RequestException)


def refresh(folder, day, *, etfs=False):
    path = Path(folder) / ("edgar-funds.json" if etfs else "edgar-companies.json")
    old = load(path)
    previous = old.get("rows", {})
    if not isinstance(previous, dict):
        previous = {}
    if old.get("day") == day and previous:
        return previous
    try:
        if etfs:
            data = funds(get(FILES + "company_tickers_mf.json").json(), get(SERIES).content)
        else:
            data = companies(get(FILES + "company_tickers_exchange.json").json())
        if len(data) < max(500 if etfs else 3000, len(previous) * .8):
            raise ValueError("incomplete directory")
        save(path, dict(day=day, rows=data))
        return data
    except ERRORS as exc:
        print("SEC directory retained:", path.name, type(exc).__name__)
        return previous


def search_records(directory, occupied):
    # Do not turn warrants, rights, funds or a second US symbol for the same
    # issuer into a purported IPO. Search-only rows carry no ranking or date.
    records = {}
    for t, row in directory.items():
        if (t in occupied or not t.isalpha() or len(t) > 5 or
                re.search(r"\b(ETF|fund|warrants?|units?|rights|preferred|notes|debentures?)\b", row["n"], re.I)):
            continue
        if len(t) == 5 and t[-1] in "WRUP" and t[:-1] in directory and directory[t[:-1]]["cik"] == row["cik"]:
            continue
        records[t] = dict(n=row["n"], edgar=row["cik"])
    return records


def filing_profile(doc, ticker, cik, day):
    if int(doc["cik"]) != cik or ticker not in {symbol(x) for x in doc["tickers"]}:
        raise ValueError("CIK or symbol changed")
    profile = dict(cik=cik, sic=str(doc.get("sic") or ""), industry=doc.get("sicDescription") or "")
    filings = doc["filings"]["recent"]
    accessions = filings.get("accessionNumber", [])
    cutoff = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
    for i, (form, filed) in enumerate(zip(filings["form"], filings["filingDate"], strict=True)):
        if date.fromisoformat(filed).isoformat() != filed or filed > day:
            continue
        if form in {"S-1", "F-1", "S-1/A", "F-1/A", "424B4"} and filed > profile.get("filed", ""):
            profile.update(form=form, filed=filed)
        if form == "8-K" and cutoff < filed and i < len(accessions):
            acc = accessions[i]
            if isinstance(acc, str) and re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", acc):
                link = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{acc}-index.htm"
                profile.setdefault("reports", []).append(dict(day=filed, link=link))
    return profile


def enrich(directory, rows, listings, folder, day, limit=15, seconds=15):
    """Rotate missing classifications and newly observed symbols within a fixed budget."""
    path = Path(folder) / "edgar-profiles.json"
    cache = load(path)
    by_symbol = {r["s"]: r for r in rows}
    extra = (set(listings) & directory.keys()) - by_symbol.keys()
    recent = extra - set(cache.get("known", extra))
    candidates = {s for s, r in by_symbol.items() if not r.get("ind") or not r.get("sec")}
    # Fill the cold-start gap gradually. Prioritise additions and dated candidates;
    # a registration statement by itself is never a listing date.
    cutoff = (date.fromisoformat(day) - timedelta(days=90)).isoformat()
    dated = {t for t in extra if any((listings[t].get(k) or "") >= cutoff
                                    for k in ("first", "expected", "listed", "priced"))}
    tech = {t for t in ("NVDA", "AMD", "MSFT", "AAPL", "AVGO")
            if t in by_symbol and by_symbol[t].get("sec") == "Technology"}
    priority = recent | set(cache.get("pending", []))
    queue = sorted((candidates | extra | tech) & directory.keys(),
                   key=lambda s: (s not in priority, s not in tech, s not in dated, s not in candidates,
                                  cache.get(s, {}).get("checked", 0), s))
    now, deadline = time.time(), time.monotonic() + seconds
    pending = (recent | set(cache.get("pending", []))) & extra
    for t in queue:
        cik = directory[t]["cik"]
        old = cache.get(t, {})
        lifetime = 12 * 3600 if t in tech else (7 if t in dated else 90) * 86400
        if old.get("cik") == cik and now - old.get("checked", 0) < lifetime:
            pending.discard(t)
            continue
        if limit <= 0 or time.monotonic() >= deadline:
            break
        limit -= 1
        try:
            doc = get(f"{EDGAR}{cik:010d}.json").json()
            cache[t] = dict(filing_profile(doc, t, cik, day), checked=now)
            pending.discard(t)
        except ERRORS as exc:
            print("SEC issuer lookup deferred:", t, type(exc).__name__)
            # A malformed or delisted issuer must not starve the rest. Stop
            # network requests on a service-wide error, including rate limits.
            if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code == 404:
                continue
            if isinstance(exc, (OSError, requests.RequestException)):
                break
    for t in (by_symbol.keys() | extra) & directory.keys():
        info = cache.get(t, {})
        if info.get("cik") != directory[t]["cik"]:
            continue
        if t in extra:
            if info.get("filed") and info["filed"] <= day:
                listings[t].update(form=info["form"], filed=info["filed"])
                if not listings[t].get("edgar"):
                    listings[t]["issuerCik"] = info["cik"]
        else:
            row = by_symbol[t]
            if t in tech and info.get("reports"):
                row["secReports"] = info["reports"]
            if not row.get("ind") and info["industry"]:
                row.update(ind=info["industry"], sic=info["sic"])
            if not row.get("sec") and info["sic"] in SECTORS:
                row.update(sec=SECTORS[info["sic"]], sic=info["sic"])
    if directory:
        cache.update(known=sorted(extra), pending=sorted(pending))
        save(path, cache)


def add_directory(data, folder, day, *, fund_names=None):
    """Extend search without putting unpriced listings into the ranked universe."""
    companies_by_symbol = refresh(folder, day)
    if fund_names is None:
        fund_names = refresh(folder, day, etfs=True)
    stocks = data["stocks"]
    ranked = {r["s"] for r in stocks} | set(data.get("special", {}))
    names = data.setdefault("etfNames", {})
    listings = data.setdefault("listings", {})
    names.update({t: n for t, n in fund_names.items() if t not in ranked and t not in listings})
    new_records = search_records(companies_by_symbol, ranked | names.keys() | listings.keys())
    listings.update(new_records)
    try:
        enrich(companies_by_symbol, stocks, listings, folder, day)
    except ERRORS as exc:
        print("SEC profiles deferred:", type(exc).__name__)
    data["edgarDirectory"] = dict(search=len(new_records), funds=len(fund_names),
                                  industries=sum(bool(r.get("sic")) for r in stocks))
    return bool(fund_names)
