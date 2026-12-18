"""Read-only live probes. No site build or production caches."""
import os
import time
from urllib.parse import urlsplit
import requests

UA = "KCDT research https://github.com/kcxdt/kcxdt.github.io"


def check(label, url, inspect):
    agent = (os.getenv("SEC_USER_AGENT") or UA) if urlsplit(url).hostname in ("www.sec.gov", "data.sec.gov") else UA
    try:
        time.sleep(.35)
        r = requests.get(url, headers={"User-Agent": agent}, timeout=(4, 14))
        r.raise_for_status()
        result = inspect(r)
        if not result:
            raise ValueError("empty")
        print(label, r.status_code, result, flush=True)
        return True
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as e:
        print(label, type(e).__name__, getattr(getattr(e, "response", None), "status_code", "-"), flush=True)
        return False


if __name__ == "__main__":
    from datetime import datetime, timezone
    from kcdt import edgar_directory as ed, sec
    today = datetime.now(timezone.utc).date().isoformat()
    directory_rows = ed.companies(ed.get(ed.FILES + "company_tickers_exchange.json").json())
    assert len(directory_rows) > 3000 and directory_rows["NVDA"]["cik"] == 1045810
    fund_rows = ed.funds(ed.get(ed.FILES + "company_tickers_mf.json").json(), ed.get(ed.SERIES).content)
    assert len(fund_rows) > 500 and "NVDA" in fund_rows.get("NVDL", "")
    profile = ed.filing_profile(ed.get(ed.EDGAR + "0001045810.json").json(), "NVDA", 1045810, today)
    assert profile["sic"] == "3674" and profile["industry"]
    facts = ed.get("https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json").json()
    annual = sec.annual_revenue(facts, today)
    assert annual and annual["end"] <= today
    latest = max(x["end"] for x in facts["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]
                 if x["filed"] <= today and x["form"] == "10-Q")
    quarter = sec.extract(facts, latest, today)
    assert sec._complete(quarter)
    print("Verified SEC", len(directory_rows), "symbols", len(fund_rows), "ETFs", latest, annual["end"])
    check("BLS", "https://www.bls.gov/schedule/news_release/bls.ics",
          lambda r: [r.text.count("BEGIN:VEVENT"), next(x for x in r.text.splitlines() if x.startswith("DTSTART"))])
    check("BLS API", "https://api.bls.gov/publicAPI/v2/timeseries/data/CUSR0000SA0",
          lambda r: r.json()["Results"]["series"][0]["data"][0]["period"])
    try:
        r = requests.post("https://api.bls.gov/publicAPI/v2/timeseries/data/",
                          json={"seriesid": ["CUSR0000SA0", "CUUR0000SA0", "CES0000000001", "LNS14000000"]}, timeout=12)
        print("BLS batch", r.status_code, [(s["seriesID"], s["data"][0]["period"]) for s in r.json()["Results"]["series"]])
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        print("BLS batch", type(exc).__name__)
    check("BEA", "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics", lambda r: r.text.count("BEGIN:VEVENT"))
    check("Fed", "https://www.federalreserve.gov/feeds/press_all.xml", lambda r: r.text.count("<item>"))
    check("ATLAS", "https://www.atlas-stocks.com/embed/earnings/week?market=US&lang=en&theme=dark&rows=6",
          lambda r: "ATLAS" in r.text and r.headers.get("X-Frame-Options","embeddable"))
    check("TradingView", "https://s3.tradingview.com/external-embedding/embed-widget-timeline.js",lambda r: len(r.content))
    from kcdt import agency, news
    from datetime import date, timedelta
    rows = news.official_feeds()
    print("Verified releases", len(rows), sorted({r["via"] for r in rows}))
    assert rows and all(item["via"] in {"fed", "bea"} for item in rows)
    days = [(date.fromisoformat(today) + timedelta(days=i)).isoformat() for i in range(80)]
    dates = agency.bea_events(requests.get(agency.BEA, timeout=12).text, days)
    print("Verified BEA events", len(dates))
    assert dates
    r = requests.post(agency.BLS, json={"seriesid": ["CUSR0000SA0","CUUR0000SA0","CES0000000001","LNS14000000"]}, timeout=12)
    series = agency.observations(r.json())
    for code, lag in (("CUSR0000SA0",1), ("CUUR0000SA0",12), ("CES0000000001",1), ("LNS14000000",0)):
        assert agency.actual((code, max(series[code]), lag), series)
    print("Verified BLS calculations", len(series))
