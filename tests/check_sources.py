"""Read-only live probes. No site build or production caches."""
import os
import time
from urllib.parse import urlsplit
import requests

SEC = "https://www.sec.gov/files/"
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


def directory(response):
    doc = response.json()
    rows = doc["data"]
    return [doc["fields"], len(rows), [r for r in rows if r[2] in {"NVDA", "SPY", "QQQ", "NVDL", "BRK-B"}]]


if __name__ == "__main__":
    check("exchange", SEC + "company_tickers_exchange.json", directory)
    check("funds", SEC + "company_tickers_mf.json", lambda r: [r.json()["fields"], len(r.json()["data"]),r.json()["data"][0]])
    check("submissions", "https://data.sec.gov/submissions/CIK0001045810.json", lambda r: r.json()["sicDescription"])
    check("facts", "https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json", lambda r: len(r.json()["facts"]["us-gaap"]))
    check("SEC series", SEC + "investment/data/other/investment-company-series-class-information/investment-company-series-class-2026.csv",
          lambda r: [len(r.content), r.content.splitlines()[0][:310], next((x[:184] for x in r.content.splitlines() if b"NVDL" in x), None)])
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
