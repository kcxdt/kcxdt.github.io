from datetime import date
import json

from kcdt import edgar_directory as ed, sec


def test_company_file_is_search_only():
    doc = {"fields": ["cik", "name", "ticker", "exchange"],
           "data": [[1, "One", "ONE", "NYSE"], [2, "Two", "TWO", "Nasdaq"],
                    [3, "OTC issue", "THREE", "OTC"], [4, "ETF A", "ETF", "NYSE"],
                    [7, "D Inc", "DUPE", "NYSE"], [8, "D Co", "DUPE", "NYSE"]]}
    d = ed.companies(doc)
    assert set(d) == {"ONE", "TWO", "ETF"}
    assert ed.search_records(d, {"ONE"}) == {"TWO": {"n": "Two", "edgar": 2}}


def test_profiles_keep_existing_labels_and_do_not_invent_listing_dates(tmp_path, monkeypatch):
    def response(*a, **kw):
        class Response:
            def json(self):
                return {"cik": "0000000001", "tickers": ["IPO"], "sic": "3674",
                        "sicDescription": "Semiconductors", "filings": {"recent": {
                            "form": ["424B4", "S-1"], "filingDate": ["2026-08-01", "2026-05-01"]}}}
        return Response()
    monkeypatch.setattr(ed, "get", response)
    ed.save(tmp_path / "edgar-profiles.json", {"known": []})
    directory = {"IPO": {"cik": 1}}
    listings = {"IPO": {"edgar": 1}}
    ed.enrich(directory, [], listings, tmp_path, "2026-06-01")
    assert listings == {"IPO": {"edgar": 1, "form": "S-1", "filed": "2026-05-01"}}
    rows = [{"s": "IPO", "sec": "Other"}]
    ed.enrich(directory, rows, {}, tmp_path, "2026-06-02", limit=0)
    assert rows[0]["ind"] == "Semiconductors" and rows[0]["sec"] == "Other"
    rows = [{"s": "IPO"}]
    ed.enrich({"IPO": {"cik": 2}}, rows, {}, tmp_path, "2026-06-02", limit=0)
    assert rows == [{"s": "IPO"}]


def test_funds_match_all_current_identifiers():
    raw = (b"CIK Number,Series ID,Class ID,Class Ticker,Series Name\n"
           b"001,S1,C1,NVDL,2x NVDA ETF\n001,S2,C1,WRNG,Wrong ETF\n001,S3,C3,MUTFX,Mutual Fund\n")
    doc = dict(fields=["cik", "seriesId", "classId", "symbol"],
               data=[[1,"S1","C1","NVDL"],[1,"S2","C2","WRNG"],[1,"S3","C3","MUTFX"]])
    assert ed.funds(doc, raw) == {"NVDL":"2x NVDA ETF"}


def test_incomplete_or_offline_directory_retains_cache(tmp_path, monkeypatch):
    path = tmp_path / "edgar-companies.json"
    previous = {"day":"2026-06-01","rows":{"ACT":{"cik":1,"n":"Actual"}}}
    ed.save(path, previous)
    monkeypatch.setattr(ed, "get", lambda *a: None)
    assert ed.refresh(tmp_path, "2026-06-02") == previous["rows"]
    assert json.loads(path.read_text()) == previous


def test_annual_sec_no_future_periods_or_zero_division():
    def item(year, value):
        return dict(start=f"{year}-01-01", end=f"{year}-12-31", val=value,
                    filed=f"{year+1}-02-01", form="10-K")
    data = [item(2024, 10), item(2025, 12), item(2026, 400)]
    doc = {"facts":{"us-gaap":{"Revenues":{"units":{"USD":data}}}}}
    assert sec.annual_revenue(doc, "2026-11-01")["change"] == 20
    data[0]["val"] = 0
    assert sec.annual_revenue(doc, "2026-11-01") is None


def test_sec_preferred_even_for_complete_vendor_without_report(tmp_path):
    ends = ["2026-09-30", None, None, None, "2025-09-30", None, None]
    series = dict(end=ends[0], values=[20, None, None, None, 10, None, None],
                  periods=ends, url="https://www.sec.gov/")
    cache = {"ONE":dict(report=ends[0], metrics=dict(eps=series, revenue=series))}
    path = tmp_path/"sec.json"
    ed.save(path, cache)
    row = dict(s="ONE", sq=25, qend=ends[0], eqd=["2026-09", "2025-09"])
    sec.supplement([row], "2026-12-17", path, max_calls=0)
    assert row["sq"] == 100 and row["epsSource"] == "SEC"
    assert "erep" not in row
