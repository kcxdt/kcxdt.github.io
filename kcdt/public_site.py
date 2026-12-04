"""Build the public Pages artifact solely from allowlisted sources, in a fresh directory."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from shutil import copyfile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
BLS = "https://www.bls.gov/schedule/news_release/bls.ics"
SERIES = {"CUUR0000SA0": "CPI（未季調指數）", "CES0000000001": "非農職位（季調，千個）"}


def get(url):
    agent = "KCDT research https://github.com/kcxdt/kcxdt.github.io"
    if urlsplit(url).hostname in {"www.sec.gov", "data.sec.gov"}:
        agent = os.getenv("SEC_USER_AGENT") or agent
    with urlopen(Request(url, headers={"User-Agent": agent}), timeout=20) as response:
        return response.read()


def releases(raw, now):
    import re
    events = []
    unfolded = re.sub(r"\r?\n[ \t]", "", raw)
    for block in unfolded.split("BEGIN:VEVENT")[1:]:
        fields = {}
        for line in block.split("END:VEVENT")[0].splitlines():
            key, sep, value = line.partition(":")
            if sep:
                fields[key.split(";")[0]] = value.strip()
        name = fields.get("SUMMARY", "")
        if not name.startswith(("Consumer Price Index", "Employment Situation", "The Employment Situation")):
            continue
        stamp = fields.get("DTSTART", "")
        if not stamp:
            continue
        when = datetime.strptime(stamp.rstrip("Z"), "%Y%m%dT%H%M%S").replace(
            tzinfo=timezone.utc if stamp.endswith("Z") else ZoneInfo("America/New_York"))
        if now - timedelta(days=1) <= when <= now + timedelta(days=45):
            events.append({"name": name, "at": when.isoformat()})
    return sorted(events, key=lambda e: e["at"])


def sec_quarters(directory, today):
    """Keep the reported value and fiscal period together. Older frames fill gaps only."""
    by_cik = {}
    for item in directory.values():
        by_cik.setdefault(item["cik"], []).append(item)
    current = today.year * 4 + (today.month - 1) // 3
    for index in range(current, current - 3, -1):
        year, q = divmod(index, 4)
        for key, tag, unit in (("eps", "EarningsPerShareDiluted", "USD-per-shares"),
                               ("revenue", "RevenueFromContractWithCustomerExcludingAssessedTax", "USD")):
            url = f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/{unit}/CY{year}Q{q+1}.json"
            try:
                rows = json.loads(get(url))["data"]
            except (OSError, ValueError, KeyError) as exc:
                print("SEC quarterly frame unavailable:", year, q+1, key, type(exc).__name__)
                continue
            for row in rows:
                if row.get("cik") not in by_cik or not isinstance(row.get("val"), (int, float)):
                    continue
                end = row.get("end", "")
                if not end or end > today.isoformat():
                    continue
                for company in by_cik[row["cik"]]:
                    if company.get(key, {}).get("end", "") < end:
                        company[key] = {"end": end, "value": row["val"]}


def sources():
    data = {"publicSources": True, "directory": {
        "NVDA": {"name": "NVIDIA", "cik": 1045810}, "TSLA": {"name": "Tesla", "cik": 1318605},
        "CRWV": {"name": "CoreWeave", "cik": 1769628}, "AVGO": {"name": "Broadcom", "cik": 1730168}},
        "releases": [], "series": [], "asof": "", "filings": []}
    try:
        tickers = json.loads(get("https://www.sec.gov/files/company_tickers.json"))
        for row in tickers.values():
            data["directory"][row["ticker"]] = {"name": row["title"], "cik": int(row["cik_str"])}
    except (OSError, ValueError, KeyError) as exc:
        print("SEC directory unavailable:", type(exc).__name__)
    sec_quarters(data["directory"], datetime.now(timezone.utc).date())
    for ticker in ("NVDA", "CRWV", "TSLA", "AVGO"):
        cik = data["directory"][ticker]["cik"]
        try:
            recent = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010}.json"))["filings"]["recent"]
            news = []
            for form, day, accession, items in zip(recent["form"], recent["filingDate"],
                                                    recent["accessionNumber"], recent["items"]):
                if form not in {"10-Q", "10-K"} and not (form == "8-K" and "2.02" in items.split(",")):
                    continue
                news.append({"ticker": ticker, "date": day, "form": form,
                             "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"})
                if len(news) == 2:
                    break
            data["filings"].extend(news)
        except (OSError, ValueError, KeyError) as exc:
            print("SEC filings unavailable:", ticker, type(exc).__name__)
    data["filings"].sort(key=lambda f: f["date"], reverse=True)
    try:
        data["releases"] = releases(get(BLS).decode(), datetime.now(timezone.utc))
    except (OSError, ValueError) as exc:
        print("BLS schedule unavailable:", type(exc).__name__)
    if not data["releases"]:
        # Verified entries from the BLS annual calendar when the ICS host is unavailable.
        # The UI filters elapsed entries, including on pages left open across a release.
        data["releases"] = [{"name": label, "at": stamp} for label, stamp in [
            ("Employment Situation", "2026-12-04T08:30:00-05:00"),
            ("Consumer Price Index", "2026-12-10T08:30:00-05:00")]]
    for series, label in SERIES.items():
        try:
            payload = json.loads(get("https://api.bls.gov/publicAPI/v2/timeseries/data/" + series))
            rows = [r for r in payload["Results"]["series"][0]["data"] if r["period"] in
                    {f"M{month:02}" for month in range(1, 13)}][:2]
            data["series"].append({"label": label, "id": series, "values": [
                [r["year"] + "-" + r["period"][1:], float(r["value"])] for r in rows]})
        except (OSError, KeyError, ValueError, IndexError) as exc:
            print("BLS series unavailable:", series, type(exc).__name__)
    print("Public coverage:", len(data["directory"]), "tickers,",
          sum("eps" in item or "revenue" in item for item in data["directory"].values()), "with quarterly facts,",
          len(data["filings"]), "filings,", len(data["series"]), "BLS series.")
    return data


def build(out, data):
    out.mkdir(exist_ok=False)
    required = {"publicSources", "directory", "releases", "series"}
    if data.get("publicSources") is not True or not required <= data.keys() <= required | {"asof", "filings"}:
        raise ValueError("Unexpected public dataset")
    template = (ROOT / "template.html").read_text(encoding="utf8")
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    head = ('<!doctype html><html lang="zh-HK"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>KCDT 美股工作台</title>'
            '<link rel="icon" href="icon-192.png"><style>[hidden]{display:none!important}body{margin:0}</style>'
            '<script src="public-views.js"></script></head><body>')
    (out / "index.html").write_text(head + template.replace("/*DATA*/", encoded) + "</body></html>", encoding="utf8")
    copyfile(ROOT / "public-views.js", out / "public-views.js")
    for name in ("icon-192.png", "xlsx.full.min.js"):
        copyfile(ROOT / "static" / name, out / name)
    copyfile(ROOT / "sheetjs-license.txt", out / "sheetjs-license.txt")


if __name__ == "__main__":
    import sys
    build(Path(sys.argv[1]), sources())
