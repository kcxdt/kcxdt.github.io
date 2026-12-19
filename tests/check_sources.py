"""Read-only live probes. No site build or production caches."""
import requests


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

    from pathlib import Path
    import os
    from kcdt import fetch
    import pandas as pd
    for symbol, cik in [("DRI", 940944), ("WGO", 107687)]:
        doc = ed.get(f"{ed.EDGAR}{cik:010d}.json").json()
        acc = ed.result_filing(doc, symbol, cik, "2026-12-18", today)
        print("Verified results filing", symbol, acc)
        assert acc
    folder = Path(os.environ["RUNNER_TEMP"]) / "sec-index-check"
    forms = ed.offerings(folder, date.fromisoformat(today), seconds=18)
    print("Verified offering index", len(forms), sorted({r["form"] for r in forms}))
    assert all(r["filed"] <= today and "expected" not in r for r in forms)
    if not forms:
        index = ed.get("https://www.sec.gov/Archives/edgar/daily-index/2026/QTR4/master.20261217.idx")
        data = index.content.decode("latin1")
        print("Index validation", [s[:160] for s in data.splitlines() if "|" in s][:2])
        assert ed.offering_index(data, "2026-12-17")
    # Exercise real missing pairs without reading or writing production caches.
    from kcdt.checks import eps_issue, coverage
    published = requests.get("https://kcxdt.github.io/data.json", timeout=(4, 20))
    published.raise_for_status()
    snapshot = published.json()
    missing = [r for r in snapshot["stocks"] if r.get("qend") and not r.get("eqv") and not r.get("fst")]
    sample = [r for r in missing if r.get("ndx")][:12] + [r for r in missing if not r.get("ndx")][:18]
    before = coverage(sample)[1]
    if sample:
        status = sec.supplement(sample, snapshot["asof"], folder/"sample.json", max_calls=len(sample), seconds=50)
        recovered = [r for r in sample if r.get("eqv")]
        assert status["checked"] and all(not eps_issue(r) and r.get("epsPeriods") and
                                         r["epsPeriods"][0] <= snapshot["asof"] for r in recovered)
        print("Verified missing EPS sample", len(sample), "queried", status["checked"],
              "recovered", len(recovered), "screen coverage", before, coverage(sample)[1],
              "symbols", [r["s"] for r in recovered])
    quotes = fetch._quotes(["NVDA", "AAPL"], timeout=7)
    if quotes.get("NVDA", {}).get("regularMarketTime"):
        q = quotes["NVDA"]
        session = pd.Timestamp(q["regularMarketTime"],unit="s",tz="UTC").tz_convert("America/New_York").date()
        px = {field: pd.DataFrame({"NVDA": [num], "^GSPC": [1]}, index=[pd.Timestamp(session)])
              for field, num in (("Close", q["regularMarketPrice"]), ("Volume", 1))}
        status, _ = fetch.verify_volume(px, pd.DataFrame({"ndx": [True]}, index=["NVDA"]), quotes=lambda _: quotes)
        print("Verified volume", session, status, px["Volume"].iloc[0, 0])
    else:
        print("Volume quote deferred")
