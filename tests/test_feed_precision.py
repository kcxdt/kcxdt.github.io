from datetime import date
from types import SimpleNamespace

from lxml import html
import pandas as pd
import pytest

from kcdt import ipo, nq, releases, volume
from kcdt.mkt import NY


def test_matched_daily_volume_requires_symbol_session_and_price():
    s = dict(s="ABC", c=101.23, vol=10000)
    bar = {"close": [101.2301], "volume": [10000]}
    chart = dict(meta=dict(symbol="ABC", dataGranularity="1d"), indicators=dict(quote=[bar]),
                 timestamp=[pd.Timestamp("2026-12-18 09:30", tz=NY).timestamp()])
    def read(*a, **kw):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"chart": {"result": [chart]}})
    assert volume.daily_match(s, "2026-12-18", read)
    assert not volume.daily_match(s, "2026-12-17", read)
    for diff in [dict(s="DEF"), dict(c=101.24), dict(vol=9999)]:
        assert not volume.daily_match({**s, **diff}, "2026-12-18", read)


def test_review_is_bounded_and_does_not_rewrite_volume(monkeypatch):
    monkeypatch.setattr(volume.time, "sleep", lambda _: None)
    stocks = [dict(s=s, vol=100, d50=1, x50=True, c=100, volumeProvisional=True, ndx=s=="B") for s in "ABC"]
    data = dict(asof="2026-12-18", stocks=stocks)
    def same(row, day):
        return row["s"] == "B"
    assert volume.review(data, pd.Timestamp("2026-12-18 16:40", tz=NY), same) is None
    packet = volume.review(data, pd.Timestamp("2026-12-18 17:10", tz=NY), same, 2)
    assert packet == {"checked": ["B","A"], "matched": ["B"]}
    assert volume.merge_review(data, packet)
    assert not volume.merge_review(data, packet)
    assert data["volumeReview"]["matched"] == ["B"]
    assert [r["vol"] for r in stocks] == [100]*3


def test_nq_retry_needs_matching_neighbour_and_does_not_use_future():
    ix = pd.date_range("2026-12-17 18:00", periods=5, freq="5min", tz=NY)
    bars = pd.DataFrame(dict(High=10., Low=8., Close=9., Volume=4.), index=ix)
    now = pd.Timestamp("2026-12-17 18:35", tz=NY)
    partial = bars.drop(ix[2])
    assert "today" in nq.snapshot(partial, now)["gaps"]
    good = nq.snapshot(nq.repair_window(partial, bars), now)
    assert good["today"]["vwap"] == 9 and good["at"].endswith("23:20:00+00:00")
    assert len(nq.repair_window(partial, bars+2)) == 4
    bad = pd.concat([bars,bars.loc[[ix[2]]]])
    assert len(nq.repair_window(partial, bad)) == 4


def test_nq_volume_only_repair():
    ix = pd.date_range("2026-12-17 18:00", periods=5, freq="min", tz=NY)
    minute = pd.DataFrame(dict(High=10., Low=8., Close=9., Volume=4.), index=ix)
    bar = minute.iloc[:1].assign(Volume=float("nan"))
    assert nq.complete_bars(bar, minute).Volume.iloc[0] == 20
    assert pd.isna(nq.complete_bars(bar, minute.iloc[:4]).Volume.iloc[0])
    assert pd.isna(nq.complete_bars(bar, minute.assign(Close=9.5)).Volume.iloc[0])


def test_michigan_distinguishes_release_round_and_prior():
    doc = html.fromstring("""<html><body>Final Results for December 2026
      <table><tr><td>Index of Consumer Sentiment</td><td>70.4</td><td>68.5</td></tr></table>
      Year-ahead inflation expectations eased from 3.8% last month to 3.6%.
      Long-run inflation expectations ranged between 3.0% and 3.5%.</body></html>""")
    calendar = "RELEASE DATES FOR 2026:\nDecember 4 December Prelim\nDecember 18 December Final"
    assert not releases.michigan(doc, date(2026,12,4), calendar)
    assert not releases.michigan(doc, date(2026,12,18), calendar.replace("2026","2025"))
    assert releases.michigan(doc, date(2026,12,18), calendar) == {
        ("Michigan Consumer Sentiment",None):("70.4","2026 年 12 月"),
        ("Michigan 1-Year Inflation Expectations",None):("3.6%","2026 年 12 月")}


@pytest.mark.parametrize("key,body,name", [
    ("NAR","WASHINGTON (January 15, 2027) December 2026 National Pending Home Sales 0.7% decrease month-over-month 9% decrease year-over-year","Pending Home Sales"),
    ("Conference Board","Updated: Friday, January 15, 2027 (LEI) for the US fell by 0.7% in December 2026","US Leading Index")])
def test_exact_month_and_release_date(key,body,name):
    assert releases.monthly_change(key,date(2027,1,15),body) == {(name,"按月"):("-0.7%","2026 年 12 月")}
    assert not releases.monthly_change(key,date(2027,1,22),body)
    assert not releases.monthly_change(key,date(2027,1,15),body.replace("2026","2025"))


def test_empty_directory_quote_is_retried_without_claiming_ipo(monkeypatch):
    ix=pd.bdate_range("2026-11-02",periods=5)
    empty=pd.DataFrame({"^GSPC":100., "X":float("nan")},index=ix)
    monkeypatch.setattr(ipo,"_download",lambda *a,**kw:{"Close":pd.DataFrame({"X":[10.]},index=ix[-1:])})
    result=ipo.searchable({"Close":empty}, [], {}, ({"X":"Example"}, {"X":"2026-11-06"},{}))
    assert result["X"]["first"]=="2026-11-06" and "listed" not in result["X"]


def test_edge_snapshot_retry_and_same_close_rejection(monkeypatch):
    from kcdt import snapshot_reader as sr
    seen = []
    current = {"built":"v2", "econ_checked":"now", "nq":{"at":"10:00","revision":2}}
    copies = iter([{"built":"v1"}, {**current, "econ_checked":"before"}, current])
    def response(url, **kw):
        seen.append(kw["headers"])
        data = ({"built":"v2","econ_checked":"now","nq_t":"10:00","nq_rev":2}
                if url.endswith("/version.json") else next(copies))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: data)
    monkeypatch.setattr(sr.time,"sleep",lambda n:None)
    monkeypatch.setattr(sr.requests,"get",response)
    assert sr.published("https://site.invalid/data.json")==current
    assert len(seen)==6 and seen[0]!=seen[2]
    copies = iter([current]*3)
    with pytest.raises(ValueError):
        sr.published("https://site.invalid/data.json",expected={"built":"v2"})
    assert not sr.matches({}, {})
    assert not sr.matches({"built":"v2","econ_checked":"now","nq_t":"10:00","nq_rev":3},current)


def test_bad_ipo_close_does_not_manufacture_minus_100_percent():
    ix = pd.bdate_range("2026-11-02", periods=3)
    bars = pd.DataFrame({"^GSPC": 100., "IPO": [None, 20., 0.]}, index=ix)
    listing = ipo.searchable({"Close": bars}, [], {}, ({"IPO": "Example"}, {}, {}))
    assert listing["IPO"]["day"] == "2026-11-03" and "chg" not in listing["IPO"]


def test_optional_volume_outage_does_not_block_news(monkeypatch):
    from kcdt import refresh
    monkeypatch.setattr(refresh, "collect_feeds", lambda _: {"feed": {"news": ["unchanged"]}})
    def outage(*args):
        raise TimeoutError
    monkeypatch.setattr(volume, "review", outage)
    assert refresh.collect({}) == {"feed": {"news": ["unchanged"]}}


def test_late_volume_packet_cannot_modify_new_close():
    from kcdt import refresh
    latest = {"built": "new", "asof": "2026-12-18", "stocks": [{"s": "A", "vol": 60, "volumeProvisional": True}]}
    packet = {"base": {"built": "old", "asof": latest["asof"]}, "feed": {},
              "volume": {"checked": ["A"], "matched": ["A"]}}
    assert not refresh.merge_feed(latest, packet)
    assert "volumeReview" not in latest

def test_intraday_export_matches_saved_rows(tmp_path, monkeypatch):
    import json
    from kcdt import __main__ as site, refresh, snapshot_reader
    from tests.test_build import _checked_build
    data, _ = _checked_build()
    data["built"] = data["asof"] + "T22:00Z"
    row = data["stocks"][0]
    symbol = row["s"]
    row.update(edate=data["asof"], etime="amc", econf=True)
    data["volumeReview"] = {"checked": [symbol], "matched": [symbol]}
    data["earn_live"] = {"d": data["asof"], "t": data["asof"] + "T23:00Z", "rows": [{"s": symbol, "rep": 0}]}
    refresh.apply_live_results(data)
    monkeypatch.setattr(site, "OUT", tmp_path)
    site.write_page(data)
    saved, updates, version = [json.loads((tmp_path / f"{k}.json").read_text(encoding="utf8"))
                               for k in ("data", "updates", "version")]
    assert snapshot_reader.matches(version, saved)
    assert snapshot_reader.matches(version, updates)
    assert not snapshot_reader.matches(version, dict(saved, volumeReview=None))
    assert not snapshot_reader.matches(version, dict(updates, earn_live=None))
    assert updates["reports"][symbol]["erep"] == data["asof"]
    assert updates["reports"][symbol]["edate"] is None
    assert updates["reports"][symbol]["econf"] is None
    assert "stocks" not in updates


def test_overnight_volume_stops_before_the_next_open(monkeypatch):
    monkeypatch.setattr(volume.time, "sleep", lambda _: None)
    day = "2026-12-18"
    data = dict(asof=day, stocks=[dict(s="NVDA", c=50, vol=10, ndx=True, volumeProvisional=True)])
    calls = []

    def matching(row, date):
        calls.append(date)
        return True

    for at in ("2026-12-18 16:44", "2026-12-21 09:30", "2026-12-21 16:33", "2026-12-22 08:00"):
        assert volume.review(data, pd.Timestamp(at, tz=NY), matching) is None
    assert not calls
    for at in ("2026-12-18 16:45", "2026-12-19 14:00", "2026-12-21 09:29"):
        delta = volume.review(data, pd.Timestamp(at, tz=NY), matching)
        assert delta["matched"] == ["NVDA"]
    assert calls == [day] * 3
    assert volume.merge_review(data, delta)
    assert volume.review(data, pd.Timestamp("2026-12-21 09:29", tz=NY), matching) is None


def test_coarse_vwap_is_separate_and_requires_complete_matching_bars():
    times = pd.date_range("2026-12-17 18:00", freq="5min", periods=9, tz=NY)
    bars = pd.DataFrame(dict(High=10., Low=8., Close=9., Volume=4.), index=times)
    coarse = bars.resample("15min").agg(dict(High="max", Low="min", Close="last", Volume="sum"))
    fine = bars.drop(times[4])
    snap = nq.snapshot(fine, pd.Timestamp("2026-12-17 19:00", tz=NY))
    assert snap["gaps"]["today"] == 1
    for bad in (coarse.iloc[:-1], coarse.assign(Volume=11), coarse.assign(High=11),
                coarse.assign(Close=9.5), coarse.assign(Volume=float("nan")), pd.concat([coarse, coarse])):
        nq.fallback_vwap(snap, fine, bad)
        assert "vwap15" not in snap
    nq.fallback_vwap(snap, fine, coarse)
    assert snap["vwap15"] == 9 and snap["today"] is None and snap["gaps"]["today"] == 1


def test_confirmed_schedule_does_not_invent_or_refresh_consensus():
    from kcdt import agency
    day = "2026-12-21"
    now = pd.Timestamp("2026-12-20 08:00", tz=NY)
    announcement = dict(securityType="Bill", securityTerm="13-Week", competitiveAuctionCloseDate=day,
                        competitiveAuctionCloseTime="11:30 AM")
    old = dict(d=day, e="3-Month Bill Auction", a=None, p="4.25%", retained=True, checkedAt="old")
    rows = [old.copy()]
    agency.bill_schedule(rows, [day], [announcement], now)
    assert rows == [{**old, "schedule": "Treasury", "scheduleAt": now.tz_convert("UTC").isoformat(),
                     "u": day + "T16:30Z"}]
    conflict = dict(announcement, competitiveAuctionCloseTime="01:00 PM")
    empty = []
    agency.bill_schedule(empty, [day], [announcement, conflict], now)
    assert empty == []
    agency.bill_schedule(empty, [day], [dict(announcement, securityType="Note")], now)
    assert empty == []
    agency.bill_schedule(empty, [day], [announcement], now)
    assert len(empty) == 1 and empty[0]["scheduleOnly"] and not empty[0]["a"]
    summer = "2027-06-07"
    agency.bill_schedule(empty, [summer], [dict(announcement, competitiveAuctionCloseDate=summer)], now)
    assert empty[-1]["u"] == summer + "T15:30Z"
    rows = [dict(d=day, e="Core PCE Price Index", u=day+"T13:30Z", retained=True, a=None),
            dict(d=day, e="Core PCE Prices", u=day+"T13:30Z", a=None)]
    agency.merge_schedule(rows, {(day, "Personal Income"): day+"T13:30Z"}, "now")
    assert rows[0]["schedule"] == "BEA" and rows[0]["retained"] and "schedule" not in rows[1]


def test_rig_report_oil_requires_explicit_us_column_and_release_date():
    day = date(2026, 12, 18)
    table = """<table><tr><th>Country</th><th>Date</th><th>Total</th><th>Oil</th></tr>
        <tr><td>U.S.</td><td>18 Dec 2026</td><td>500</td><td>400</td></tr></table>"""
    key = ("U.S. Baker Hughes Oil Rig Count", None)
    def parse(text):
        return releases.parse_html("Baker Hughes", day, html.fromstring(text))
    assert parse(table)[key] == ("400", None)
    for text in [table.replace("Oil", "Change"), table.replace("400", "600"), table.replace("U.S.", "Canada"),
                 table.replace("18 Dec", "11 Dec")]:
        assert key not in parse(text)


def test_pending_sales_level_is_not_a_percent_change():
    text = ("WASHINGTON (December 17, 2026) November 2026 National Pending Home Sales "
            "0.6% decrease month-over-month Pending Home Sales Index stood at 77.5 in November 2026")
    key = ("Pending Home Sales Index", None)
    day = date(2026, 12, 17)
    assert releases.monthly_change("NAR", day, text)[key][0] == "77.5"
    assert key not in releases.monthly_change("NAR", day, text.replace("77.5", "77.5%"))
