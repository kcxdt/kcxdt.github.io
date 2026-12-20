from datetime import datetime, timezone

import requests

from kcdt import agency, econ, fetch

NOW = datetime(2026, 12, 18, 16, 2, tzinfo=timezone.utc)


def test_calendar_outage_budget_and_attempt_clock(monkeypatch):
    asked, official = [], []
    def offline(url, **kw):
        asked.append(url)
        assert kw['timeout'] == (3, 5)
        raise requests.Timeout()
    monkeypatch.setattr(fetch.requests, "get", offline)
    monkeypatch.setattr(fetch.time, "sleep", lambda _: None)
    monkeypatch.setattr(econ, "forexfactory", lambda: [])
    monkeypatch.setattr(agency, "enhance", lambda *args: official.append(len(args[0])))
    old = dict(e="Current Account", d="2026-12-18", u="2026-12-18T13:30Z", p="-246B", a=None,
               checkedAt="2026-12-16T21:51:19+00:00")
    rows = fetch.economic_calendar(today="2026-12-18", now=NOW, agencies=True, prev=[old])
    assert len(asked) == 2 and asked[0].endswith("2026-12-19")
    assert official == [1] and rows[0]["a"] is None
    data = {}
    agency.save_calendar(data, rows, NOW)
    assert data['econ_checked'] == "2026-12-18T16:02:00Z"
    assert data['econ_t'] == "2026-12-16T21:51:19Z" and data["econ_retained"] == 1
    agency.save_calendar(data, [], NOW)
    assert data['econ_t'] == "2026-12-16T21:51:19Z"


def test_same_day_partial_response_preserves_unique_actual(monkeypatch):
    monkeypatch.setattr(fetch.time, "sleep", lambda _: None)
    monkeypatch.setattr(econ, "forexfactory", lambda: [])
    monkeypatch.setattr(fetch, "_econ_day", lambda day:
                        [{"eventName":"CPI", "gmt":"08:30", "previous":"1%"}] if day=="2026-12-16" else [])
    saved = dict(e="CPI", d="2026-12-15", u="2026-12-15T13:30Z", p="1%", a="2%", c=None,
                 checkedAt="2026-12-15T13:45:00Z")
    rows = fetch.economic_calendar(today="2026-12-18", now=NOW, prev=[saved])
    assert rows[0]["a"] == "2%" and rows[0]["retained"]
    rows = fetch.economic_calendar(today="2026-12-18", now=NOW, prev=[saved, dict(saved, a="3%")])
    assert rows[0]["a"] is None


def test_funds_are_removed_before_ranking_but_stay_searchable():
    import pandas as pd
    from kcdt.verified import separate_products, traded_product
    names = {"IBIT": "iShares Bitcoin Trust ETF Shares", "SLVO": "UBS AG Silver ETNs due 2033",
             "ETHA": "Trust Shares", "NVDA": "NVIDIA Corporation", "ETN": "Eaton Corporation"}
    meta = pd.DataFrame.from_dict({s: {"n": n} for s, n in names.items()}, orient="index")
    stocks, products = separate_products(meta, {"ETHA": "iShares Ethereum Trust ETF"},
                                         {"NVDA": "Reused ETF"}, {"NVDA": "NVIDIA Corporation"})
    assert list(stocks.index) == ["NVDA", "ETN"]
    assert set(products) == {"IBIT", "ETHA", "SLVO"}
    assert traded_product(products["SLVO"]) == "ETN"
    assert traded_product("ETF Managers Inc. Common Stock") is None


def test_intraday_slow_runner_cannot_overwrite_newer_build_or_report():
    from copy import deepcopy
    from kcdt.refresh import merge_feed
    base = dict(asof='2026-12-17', built='2026-12-18T00:00Z', econ_t=None, pm_t=None,
                news_checked=None, econ_checked=None, nq=None, earn_t=None)
    at = '2026-12-18T12:00:00Z'
    feed = dict(econ=[{'e':'GDP'}], econ_t=at, econ_checked=at, econ_retained=0,
                news=[{'title':'release'}], news_checked=at, news_t=at,
                earn_live=dict(t=at, rows=[]), nq=dict(at=at, revision=1))
    batch = dict(base=base.copy(), feed=feed)
    newer = dict(base, built='2026-12-18T13:00Z')
    assert not merge_feed(newer, batch) and 'news' not in newer
    assert merge_feed(base, batch)
    applied = deepcopy(base)
    assert not merge_feed(base, batch) and base == applied
    other = dict(batch['base'], pm_t='2026-12-18T11:59:00Z', econ=[{'e':'CPI'}],
                 nq=dict(at='2026-12-18T15:00:00Z', revision=1))
    assert merge_feed(other, batch)
    assert other['econ'][0]['e'] == 'CPI' and other['nq']['at'].endswith('15:00:00Z')
    assert other['news'] == feed['news']


def test_summary_does_not_include_account_or_tickers(tmp_path, monkeypatch):
    from kcdt.checks import update_summary
    path = tmp_path / 'summary'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(path))
    update_summary(dict(asof='2026-12-17', stocks=[], econ_retained=3, news=[{'title':'sample-secret'}]))
    report = path.read_text(encoding='utf-8')
    assert '沿用 3 項' in report and 'sample-secret' not in report


def test_sec_undated_needs_two_comparable_pairs(tmp_path):
    from kcdt import edgar_directory as ed, sec
    ends = ["2026-09-30", None, None, None, "2025-09-30", None, None]
    series = dict(end=ends[0], values=[20, None, None, None, 10, None, None],
                  periods=ends, url="https://www.sec.gov/")
    path = tmp_path / "quarters.json"
    ed.save(path, {"OK": dict(report="2026-11-03", metrics=dict(eps=series, revenue=series)),
                   "PART": dict(report="2026-11-03", metrics=dict(revenue=series)),
                   "OLD": dict(report=ends[0], metrics=dict(eps=series, revenue=series))})
    ok, part = [dict(s=s, erep="2026-11-03") for s in ("OK", "PART")]
    old = dict(s="OLD", erep="2026-08-05", qend=ends[0])
    sec.supplement([ok, part, old], "2026-12-17", path, max_calls=0)
    assert ok["qend"] == ends[0] and ok["sq"] == 100 and "sq" not in part
    assert old["sq"] == 100 and old["erep"] == "2026-08-05"


def test_filing_rotation_and_tech_window(tmp_path, monkeypatch):
    from kcdt import edgar_directory as ed, news
    asked = []
    def get(url):
        from types import SimpleNamespace
        cik = int(url.split("CIK")[1].split(".")[0])
        asked.append(cik)
        form = "8-K" if cik == 1 else "F-1/A"
        filings = dict(form=[form, form, "8-K", "8-K"],
                       filingDate=["2026-12-19", "2026-12-16", "2026-11-12", "2026-12-17"],
                       accessionNumber=["", "0000000001-26-000123", "0000000001-26-000100", "bad"])
        return SimpleNamespace(json=lambda: dict(cik=cik, tickers=["NVDA" if cik == 1 else "NEW"],
                                                 filings=dict(recent=filings)))
    monkeypatch.setattr(ed, "get", get)
    stocks = [dict(s="NVDA", sec="Technology", ind="Semiconductors")]
    listing = {"NEW": dict(edgar=2)}
    directory = {"NVDA": dict(cik=1), "NEW": dict(cik=2)}
    ed.enrich(directory, stocks, listing, tmp_path, "2026-12-18", limit=1)
    ed.enrich(directory, stocks, listing, tmp_path, "2026-12-18", limit=1)
    assert asked == [1, 2]
    assert listing["NEW"] == dict(edgar=2, form="F-1/A", filed="2026-12-16")
    data = dict(stocks=stocks)
    rows = news.official_update(data, [], now=NOW)
    assert len(rows) == 1 and rows[0]["cat"] == "Technology"
    assert rows[0]["link"].endswith("/000000000126000123/0000000001-26-000123-index.htm")
    assert not news.official_update(data, [], now=NOW.replace(day=26))


def test_calendar_picks_newer_published_actual_over_close_cache(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    old = dict(d="2026-12-18", u="2026-12-18T13:30Z", e="Current Account", p="-246B",
               a=None, checkedAt="2026-12-16T21:51:19+00:00")
    path = tmp_path / "days.json"
    path.write_text(json.dumps({old["d"]:[old]}))
    monkeypatch.setattr(fetch, "_econ_day", lambda day: None)
    monkeypatch.setattr(fetch.time, "sleep", lambda _: None)
    monkeypatch.setattr(econ, "forexfactory", lambda: [])
    monkeypatch.setattr(agency, "enhance", lambda *args: None)
    published = dict(old, a="-222B", checkedAt="2026-12-18T13:33:00Z")
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: dict(built="v1", econ=[published])))
    rows = fetch.economic_calendar(today=old["d"], now=NOW, days_file=path, agencies=True,
                                   published_url="https://preview.invalid/data.json")
    assert rows[0]["a"] == "-222B" and rows[0]["retained"]


def test_invalid_issuer_does_not_block_valid_filing(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from kcdt import edgar_directory as ed
    monkeypatch.setattr(ed, "get", lambda url: SimpleNamespace(json=lambda: dict(
        cik=2, tickers=["BBB"], filings=dict(recent=dict(form=["S-1"], filingDate=["2026-12-08"])))))
    listings = {"AAA": dict(edgar=1), "BBB": dict(edgar=2)}
    ed.enrich({"AAA": dict(cik=1), "BBB": dict(cik=2)}, [], listings, tmp_path, "2026-12-18")
    assert "filed" not in listings["AAA"] and listings["BBB"]["filed"] == "2026-12-08"
