"""Regression tests for derived views and upstream outages. No live requests."""
import pandas as pd

from kcdt import premarket as pm


def test_calendar_failure_uses_only_matching_days(monkeypatch):
    today, yesterday, monday = "2026-12-18", "2026-12-17", "2026-12-21"
    prior = dict(d=yesterday, nd=today, earn_next=[dict(s=t, tm="bmo", est=0.25) for t in ("DRI", "CCL", "NEW")])
    stocks = [dict(s="DRI", econf=True, edate=today, etime="bmo"), dict(s="CCL"),
              dict(s="NEW", econf=True, edate=monday, etime="amc"),
              dict(s="WGO", erep=today, lastSession="bmo"), dict(s="EST", edate=today)]
    pending, calls = [], []
    monkeypatch.setattr(pm, "_earn_day", lambda day: calls.append(day))
    current, done, nxt = pm.earnings(today, stocks, prior, pending)
    assert sorted(calls) == sorted(pending) == [yesterday, today, monday]
    assert {r["s"] for r in current} == {"DRI", "CCL", "WGO"} and len(current) == 3
    assert next(r["est"] for r in current if r["s"] == "DRI") == 0.25
    assert [r["s"] for r in nxt] == ["NEW"] and not done
    assert not pm.earnings(today, stocks[1:2], dict(prior, nd=monday))[0]
    monkeypatch.setattr(pm, "_earn_day", lambda day: [])
    pending.clear()
    pm.earnings(today, [], prior, pending)
    assert not pending


def test_failed_refresh_preserves_same_day_zero_eps(monkeypatch):
    now = pd.Timestamp("2026-12-18 10:00", tz=pm.NY)
    data = {"stocks": [{"s": "ABC", "ndx": True}]}
    prev = dict(d="2026-12-18", rows=[dict(s="ABC", tm="bmo", rep=0, est=0.1)])
    monkeypatch.setattr(pm, "_earn_day", lambda day: None)
    monkeypatch.setattr(pm, "_yf_bars", lambda *args: {})
    assert pm.live_results(data, now, prev)["rows"] == prev["rows"]
    assert not pm.live_results(data, now, dict(prev, d="2026-12-17"))["rows"]


def test_volume_one_missing_batch_does_not_block_next():
    from kcdt.fetch import verify_volume
    symbols = [f"S{i:03}" for i in range(401)]
    session = pd.Timestamp("2026-12-18")
    px = {k: pd.DataFrame(100., index=[session], columns=symbols + ["^GSPC"]) for k in ("Close", "Volume")}
    meta = pd.DataFrame(dict(ndx=False), index=symbols)
    stamp = pd.Timestamp("2026-12-18 16:00", tz=pm.NY).timestamp()
    calls = []

    def quotes(batch):
        calls.append(len(batch))
        if len(calls) == 1:
            return {}
        return {t: dict(symbol=t, regularMarketPrice=100, regularMarketVolume=125,
                        regularMarketTime=stamp) for t in batch if t != "S000"}

    stats, provisional = verify_volume(px, meta, quotes=quotes)
    assert calls == [400, 1, 150, 150, 100]
    assert stats["checked"] == stats["revised"] == 400 and provisional == {"S000"}
    assert px["Volume"].at[session, "S000"] == 100
    calls.clear()
    _, left = verify_volume(px, meta, quotes=lambda b: calls.append(len(b)) or {})
    assert calls == [400, 1] and len(left) == 401


def test_stock_page_carries_close_build(monkeypatch, tmp_path):
    import json
    from kcdt import __main__ as site
    monkeypatch.setattr(site, "OUT", tmp_path)
    site.write_stock_pages({"ABC": {"s": "ABC"}}, "2026-12-19T14:14Z")
    assert json.loads((tmp_path / "s/ABC.json").read_text())["built"] == "2026-12-19T14:14Z"


def test_ipo_supplement_only_restores_recently_checked_missing_months():
    from datetime import date
    from kcdt.ipo import recover_upcoming
    today = date(2026, 12, 19)
    prior = dict(ipoStatus=dict(checked="2026-12-16", months=["2026-12", "2027-01"]),
                 listings={"AAA": dict(n="Example", expected="2027-01-03"),
                           "BBB": dict(n="Updated", expected="2026-12-29"),
                           "CCC": dict(n="Expired", expected="2026-12-11"),
                           "DDD": dict(n="Wrong", expected="2027-01-32"),
                           "EEE": dict(n="Form only", filed="2026-12-18")})
    fresh = dict(months=["2026-12"])
    result = {}
    recover_upcoming(today, fresh, result, prior)
    assert result == {"AAA": ["Example", "2027-01-03"]}
    assert fresh == dict(months=["2026-12"], lastVerified={"2027-01": "2026-12-16"})
    for stamp in ("2026-12-11", "2026-12-20"):
        prior["ipoStatus"]["checked"] = stamp
        restored = {}
        recover_upcoming(today, dict(months=[]), restored, prior)
        assert not restored


def test_rig_count_requires_matching_week_country_and_metric():
    from datetime import date
    from lxml import html
    from kcdt.releases import parse_html
    day = date(2026, 12, 18)
    row = "<tr><td>U.S.</td><td>18 Dec<br/>2026</td><td>612</td><td>+4</td></tr>"
    doc = html.fromstring("<table>" + row.replace("U.S.", "Canada") + row + "</table>")
    assert parse_html("Baker Hughes", day, doc) == {("U.S. Baker Hughes Total Rig Count", None): ("612", None)}
    assert not parse_html("Baker Hughes", date(2026, 12, 11), doc)
    assert not parse_html("Baker Hughes", day, html.fromstring("<table>" + row + row + "</table>"))


def test_economic_fallback_survives_cache_only_runner(tmp_path, monkeypatch):
    from kcdt import fetch, agency, econ, releases
    day = "2026-12-18"
    when = pd.Timestamp(day+" 19:00", tz="UTC")
    row = dict(e="U.S. Baker Hughes Total Rig Count", d=day, u=day+"T18:00Z", a=None, p="608")
    monkeypatch.setattr(fetch, "_econ_day", lambda d: None)
    monkeypatch.setattr(fetch.time, "sleep", lambda _: None)
    monkeypatch.setattr(agency, "enhance", lambda *a: None)
    monkeypatch.setattr(econ, "forexfactory", lambda: [])
    monkeypatch.setattr(releases, "read_release", lambda *a: ("source", {(row["e"], None): ("612", None)}))
    args = dict(today=day, now=when, days_file=tmp_path / "calendar.json", agencies=True, releases=True)
    assert fetch.economic_calendar(prev=[row], **args)[0]["a"] == "612"
    monkeypatch.setattr(releases, "read_release", lambda *a: None)
    result = fetch.economic_calendar(**args)[0]
    assert (result["a"], result["official"], result["retained"]) == ("612", "Baker Hughes", True)


def test_calendar_failure_is_distinct_from_verified_empty(monkeypatch):
    from kcdt import fetch
    for rows, down in [(None, True), ([], False)]:
        state = {}
        monkeypatch.setattr(fetch, "_earn_rows", lambda *args, **kw: rows)
        assert fetch.earnings_calendar(days=1, back=0, today="2026-12-18", status=state) == ({}, {})
        assert state == {"unavailable": down, "missingDays": int(down)}
