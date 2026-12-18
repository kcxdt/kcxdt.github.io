from datetime import datetime, timezone

import requests

from kcdt import agency, news

NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)


def test_bea_schedule_utc_dst_and_duplicate():
    def event(name, stamp):
        return f"BEGIN:VEVENT\nSUMMARY:{name}\nDTSTART;VALUE=DATE-TIME:{stamp}\nEND:VEVENT\n"
    raw = (event("GDP (Third Estimate), Industries,\n Corporate Profits", "20261223T133000Z")
           + event("GDP by County", "20261223T143000Z")
           + event("Personal Income and Outlays, May", "20260625T123000Z")
           + event("GDP (Third Estimate)", "20261223"))
    days = {"2026-12-23", "2026-06-25"}
    events = agency.bea_events(raw, days)
    assert events == {("2026-12-23", "GDP"): "2026-12-23T13:30Z",
                      ("2026-06-25", "Personal Income"): "2026-06-25T12:30Z"}
    rows = [dict(d="2026-12-23", u=None, e="GDP", c="1%", a=None)]
    agency.merge_schedule(rows, events, NOW.isoformat())
    agency.merge_schedule(rows, events, NOW.isoformat())
    assert len(rows) == 2 and rows[0]["c"] == "1%" and rows[1]["scheduleOnly"]
    assert rows[0]["u"] == "2026-12-23T13:30Z" and rows[1]["a"] is None


def test_bls_units_dates_missing_zero_and_revision(monkeypatch):
    def series(code, *points):
        return {"seriesID":code, "data":[dict(year=y, period=p, value=v) for y,p,v in points]}
    series_list = [series("CUSR0000SA0", (2026,"M11","100.25"), (2026,"M10","100")),
                   series("CUUR0000SA0", (2026,"M11","103"), (2025,"M11","100")),
                   series("CES0000000001", (2026,"M11","120000"), (2026,"M10","120012")),
                   series("LNS14000000", (2026,"M11","4.1"))]
    class Batch:
        def raise_for_status(self): pass
        def json(self): return dict(status="REQUEST_SUCCEEDED", Results=dict(series=series_list))
    def offline(*a, **kw): raise requests.Timeout()
    monkeypatch.setattr(agency.requests, "get", offline)
    monkeypatch.setattr(agency.requests, "post", lambda *a, **kw: Batch())
    row = dict(e="CPI", d="2026-12-15", u="2026-12-15T13:30Z", ref="2026 年 11 月", per="按月", a=None)
    rows = [row, dict(row, per="按年"), dict(row, e="Nonfarm Payrolls"),
            dict(row, e="Unemployment Rate"), dict(row, unconf=True),
            dict(row, a="1.2%"), dict(row, u="2026-12-21T13:30Z", d="2026-12-21"),
            dict(row, ref="2026 年 10 月"), dict(row, e="ADP Nonfarm Payrolls")]
    agency.enhance(rows, [], NOW)
    assert [r["a"] for r in rows] == ["0.3%", "3.0%", "-12K", "4.1%", None, "1.2%", None, None, None]
    assert "official" not in rows[5]
    series_list[0]["data"][1]["value"] = "0"
    rows = [dict(row, a=None)]
    agency.enhance(rows, [], NOW)
    assert rows[0]["a"] is None
    monkeypatch.setattr(agency.requests, "post", offline)
    agency.enhance(rows, [], NOW)
    assert rows[0]["a"] is None


def test_real_sources_only_no_nasdaq_or_personal_data(monkeypatch):
    def get(url, **kw):
        assert "nasdaq" not in url and "SEC_USER_AGENT" not in str(kw)
        raise requests.Timeout()
    monkeypatch.setattr(news.requests, "get", get)
    assert news.official_feeds(now=NOW) == []
    old = dict(t="2026-12-17T12:00:00Z", at="2026-12-17T13:00:00Z", title="old", cat="Markets")
    d = {"news":[dict(old, via="nasdaq", link="https://www.nasdaq.com/old"),
                 dict(old, via="fed", link="https://www.federalreserve.gov/new")]}
    result = news.official_update(d, [], NOW)
    assert len(result) == 1 and result[0]["via"] == "fed" and result[0]["saved"]
    fresh = dict(old, title="new", via="fed", link="https://www.federalreserve.gov/fresh")
    assert [item["title"] for item in news.official_update(d, [fresh], NOW)] == ["new"]


def test_temporary_outage_does_not_mix_periods_or_drop_verified_rows(monkeypatch):
    def offline(*a, **kw):
        raise requests.Timeout()
    monkeypatch.setattr(agency.requests, "get", offline)
    monkeypatch.setattr(agency.requests, "post", offline)
    row = dict(e="CPI", d="2026-12-15", u="2026-12-15T13:30Z", ref="2026 年 11 月", per="按月", a=None)
    old = dict(row, a="0.3%", series="CUSR0000SA0", official="BLS", checkedAt="2026-12-15T14:30Z")
    gdp = dict(e="GDP", schedule="BEA", d=row["d"], u=row["u"], scheduleOnly=True)
    rows = [row, dict(row, per="按年")]
    agency.enhance(rows, [row["d"]], NOW, [old, gdp])
    assert rows[0] == old and rows[1]["a"] is None and "official" not in rows[1]
    assert rows[2:] == [dict(gdp, retained=True)]
