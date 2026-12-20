"""Deterministic regressions for the close job and partial refresh path."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from lxml import html

from kcdt import agency, edgar_directory as ed, fetch, nq, premarket, releases, sec, verified
from kcdt.mkt import NY
from tests.test_sec import fact


def candles():
    index = pd.date_range("2026-12-17 09:30", "2026-12-18 23:00", freq="5min", tz=NY)
    return pd.DataFrame(dict(High=102., Low=99., Close=101., Volume=1.), index=index)


def test_weekend_and_next_session():
    bars = candles()
    bars.iloc[-1] = [200, 199, 200, 2]
    for now in ("2026-12-18 21:00", "2026-12-19 04:00", "2026-12-20 16:30"):
        snap = nq.snapshot(bars, pd.Timestamp(now, tz=NY))
        assert snap["day"] == "2026-12-18" and snap["last"] == 101
        assert snap["today"]["high"] == 102 and not snap["gaps"]
    index = pd.date_range("2026-12-20 18:00", periods=2, freq="5min", tz=NY)
    monday = nq.snapshot(pd.concat([bars, candles().iloc[:2].set_axis(index)]),
                         pd.Timestamp("2026-12-20 18:25", tz=NY))
    assert monday["day"] == "2026-12-21" and monday["previous"] == "2026-12-18"


def test_holiday_and_bad_minute():
    bars = candles().shift(6, freq="D")
    snap = nq.snapshot(bars, pd.Timestamp("2026-12-25 08:00", tz=NY))
    assert snap["day"] == "2026-12-24"
    one = bars.iloc[:5].set_axis(pd.date_range("2026-12-24 10:00", periods=5, freq="min", tz=NY))
    one.index = one.index[:-1].append(pd.DatetimeIndex([one.index[0]+pd.Timedelta(milliseconds=1)]))
    assert nq.complete_bars(None, one).empty


def test_daily_reuses_only_dated_snapshot(monkeypatch):
    now = pd.Timestamp("2026-12-19 10:00", tz=NY)
    saved = nq.snapshot(candles(), now)
    monkeypatch.setattr(premarket, "_yf_bars", lambda *args: {})
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **kw: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: {"built":"v1", "nq_t": saved["at"], "nq": saved}))
    data = {}
    nq.update(data, now, previous_url="fixture")
    assert data["nq"] == saved
    data = {}
    nq.update(data, now-pd.Timedelta(days=1), previous_url="fixture")
    assert not data


def test_claims_dates_and_treasury(monkeypatch):
    day = date(2026, 12, 17)
    text = ("Thursday, December 17, 2026 UNEMPLOYMENT INSURANCE WEEKLY CLAIMS "
            "week ending December 12, initial claims was 181,000, 4-week moving average was 187,000, "
            "insured unemployment during the week ending December 5 was 1,683,000,")
    values = releases.claims(text, day)
    assert values["Continuing Jobless Claims", None] == ("1683K", "截至 12/05 嗰星期")
    assert values["Jobless Claims 4-Week Avg.", None][0] == "187K"
    assert not releases.claims(text, date(2026, 12, 10))
    monkeypatch.setattr(releases, "get", lambda url: SimpleNamespace(json=lambda: [
        dict(securityTerm="4-Week", highRate="4.135", competitiveAuctionCloseDate="2026-12-17T00:00:00"),
        dict(securityTerm="4-Week", highRate="4.999", competitiveAuctionCloseDate="2026-12-10T00:00:00")]))
    assert releases.read_release("Treasury", day)[1] == {("4-Week Bill Auction", None): ("4.135%", None)}


def test_cftc_only_matching_contract_and_report_date():
    rows = "Name,0,2026-12-16,209742,x,x,x,100000,77702,55359,0\nName,0,2026-12-08,209742,x,x,x,9,1,9,0"
    assert not releases.positions(rows, date(2026, 12, 16))
    assert releases.positions(rows, date(2026, 12, 18)) == {
        ("CFTC Nasdaq 100 speculative net positions", None): ("22.3K", "截至 12/16 持倉")}


def test_match_release_uses_period_time_and_prior_value(monkeypatch):
    now = datetime(2026, 12, 17, 13, 45, tzinfo=timezone.utc)
    day = now.date()
    doc = html.fromstring("<html><body>RELEASE: December 17, 2026 NOVEMBER 2026 Building Permits "
                          "Privately-owned units at an annual rate of 1,191,000. "
                          "This is 8.2 percent below the revised October rate.</body></html>")
    mock = releases.parse_html("Census", day, doc)
    assert not releases.parse_html("Census", date(2026, 12, 18), doc)
    monkeypatch.setattr(releases, "read_release", lambda key, day: ("source", mock))
    base = dict(d=str(day), u="2026-12-17T13:30Z", e="Building Permits", ref="2026 年 11 月", retained=True)
    rows = [base.copy(), dict(base, per="按月"), dict(base, ref="2026 年 10 月"),
            dict(base, a="1.123M"), dict(base, u="2026-12-17T14:00Z"), dict(base, per="按年")]
    releases.supplement(rows, now)
    assert [r.get("a") for r in rows] == ["1.191M", "-8.2%", None, "1.123M", None, None]
    assert not rows[0].get("retained") and rows[0]["official"] == "Census"
    assert agency.series_request(dict(base, e="Import Price Index", per="按年"), now)[::2] == ("EIUIR", 12)
    monkeypatch.setattr(releases, "read_release", lambda *a: 1/0)
    retry = [base.copy(), dict(base, per="按年")]
    releases.supplement(retry, now, rows)
    assert retry[0]["a"] == "1.191M" and not retry[1].get("a")


def test_8k_identity_and_release_item():
    acc = "0000940944-26-000079"
    day = "2026-12-18"
    filings = dict(form=["8-K"], reportDate=[day], filingDate=[day], items=["2.02,9.01"], accessionNumber=[acc])
    doc = dict(cik="0000940944", tickers=["DRI"], filings=dict(recent=filings))
    assert ed.result_filing(doc, "DRI", 940944, day, day) == acc
    assert not ed.result_filing(doc, "WGO", 940944, day, day)
    assert not ed.result_filing(doc, "DRI", 940944, "2026-12-17", day)
    filings["items"] = ["8.01,9.01"]
    assert not ed.result_filing(doc, "DRI", 940944, day, day)


def test_issuer_release_offline_no_fake_next_date(monkeypatch, tmp_path):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    rows = [dict(s=s, qend="2026-08-31", fts="2026-12-01", edate="2026-12-18", etime="bmo",
                 erep="2026-09-24", edts=123, econf=True) for s in ["DRI", "WGO"]]
    ed.confirm_reports(rows, tmp_path, "2026-12-17")
    assert rows[0]["edate"]
    ed.confirm_reports(rows, tmp_path, "2026-12-18")
    assert all(r["fst"] and not r["edate"] and "edts" not in r for r in rows)
    sec.supplement(rows, "2026-12-18", tmp_path/"q.json", max_calls=0)
    assert [r["eqv"] for r in rows] == [[2.21, 2.03], [-.22, .19]]
    assert not any(r.get("fst") for r in rows)


def test_volume_recheck_and_mktx():
    tickers = list("ABCDEFG")
    session = pd.Timestamp("2026-12-18")
    px = {key: pd.DataFrame({t: [100.] for t in tickers+["^GSPC"]}, index=[session]) for key in ("Close", "Volume")}
    meta = pd.DataFrame(dict(ndx=[False]*len(tickers)), index=tickers)
    stamp = pd.Timestamp("2026-12-18 16:00", tz=NY).timestamp()
    q = {t: dict(symbol=t, regularMarketPrice=100, regularMarketVolume=120, regularMarketTime=stamp) for t in tickers}
    q["B"]["regularMarketTime"] -= 60
    q["C"]["regularMarketPrice"] = 110
    q["D"]["regularMarketVolume"] = 98
    q["E"]["regularMarketVolume"] = float("inf")
    q["F"]["regularMarketTime"] -= 86400
    q["G"]["symbol"] = "A"
    stats, left = fetch.verify_volume(px, meta, quotes=lambda batch: q)
    assert stats["revised"] == stats["checked"] == 1 and left == set("BCDEFG")
    assert px["Volume"].loc[session, tickers].tolist() == [120] + [100]*6
    assert "MKTX" not in verified.security_directory(px["Close"], "2026-12-17")
    assert "MKTX" in verified.security_directory(px["Close"], "2026-12-18")


def test_evidence_for_missing_trade(monkeypatch):
    rows = [{"s": s, "fill": 1} for s in ("AAA","BBB","CCC")]
    v = pd.DataFrame(dict(AAA=1, BBB=0, CCC=None), index=pd.bdate_range("2026-12-10", "2026-12-17"))
    feed = b"<rss><item><HaltDate>12/18/2026</HaltDate><IssueSymbol>AAA</IssueSymbol></item></rss>"
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **kw: SimpleNamespace(content=feed, raise_for_status=lambda: None))
    fetch.close_reasons(rows, {"Volume": v}, "2026-12-18")
    assert "停牌通告" in rows[0]["closeReason"] and "成交量均為 0" in rows[1]["closeReason"]
    assert "待查" in rows[2]["closeReason"] and not any("vol" in s for s in rows)


def test_offerings_ignore_foreign_paths_and_other_forms():
    text = ("CIK|Company Name|Form Type|Date Filed|Filename\n"
            "123|Example|S-1/A|2026-12-18|edgar/data/123/0000000123-26-000001.txt\n"
            "124|Wrong|424B4|2026-12-18|edgar/data/123/0000000123-26-000002.txt\n"
            "125|Other|10-Q|2026-12-18|edgar/data/125/0000000125-26-000003.txt")
    assert not ed.offering_index(text, "2026-12-17")
    assert ed.offering_index(text, "2026-12-18") == [
        dict(cik=123, n="Example", form="S-1/A", filed="2026-12-18", acc="0000000123-26-000001")]
    with pytest.raises(ValueError):
        ed.offering_index("Rate exceeded", "2026-12-18")


def test_ifrs_no_cross_currency_or_basic_eps():
    entries = [dict(fact("2026-07-01", "2026-09-30", 2), form="6-K"),
               dict(fact("2025-07-01", "2025-09-30", 1), form="6-K")]
    concepts = {"Revenue": {"units": {"USD": entries}}, "BasicEarningsLossPerShare": {"units": {"USD/shares": entries}}}
    doc = {"cik": 456, "facts": {"ifrs-full": concepts}}
    get = lambda: sec.extract(doc, "2026-10-26", "2026-12-18")
    assert not get().get("eps")
    concepts["DilutedEarningsLossPerShare"] = {"units": {"USD/shares": entries[:1], "EUR/shares": entries[1:]}}
    assert not get().get("eps")
    concepts["DilutedEarningsLossPerShare"]["units"] = {"units": entries, "USD/shares": entries}
    assert sec._complete(get()) and get()["eps"]["ordinary"]
    concepts["Revenue"] = {"units": {"EUR": entries}}
    assert not sec._complete(get())


def test_coarser_bars_only_verify_closed_ranges():
    now = pd.Timestamp("2026-12-19 10:00", tz=NY)
    bars = candles()
    coarse = bars.resample("15min").last()
    fine = bars.drop(pd.Timestamp("2026-12-18 00:00", tz=NY))
    snap = nq.snapshot(fine, now)
    assert snap["overnight"] is None
    nq.confirm_ranges(snap, fine, coarse.drop(pd.Timestamp("2026-12-18 00:00", tz=NY)))
    assert snap["overnight"] is None
    nq.confirm_ranges(snap, fine, coarse.assign(High=101.))
    assert snap["overnight"] is None
    nq.confirm_ranges(snap, fine, coarse)
    assert snap["overnight"] == {"interval": "15m", "high": 102., "low": 99.}
    assert snap["today"] is None and snap["gaps"]["today"] == 1
    assert "overnight" not in snap["partial"]


def test_kansas_monthly_table_and_date():
    text = ("Dec. 17, 2026 Historical Manufacturing Survey Indexes Nov'26 Dec'26 "
            "Versus a Month Ago (seasonally adjusted) Composite Index" + " 0"*12 + " 14 Production"
            + " 0"*12 + " 20 Volume of shipments")
    assert not releases.kansas(text, date(2026, 11, 17))
    assert releases.kansas(text, date(2026, 12, 17)) == {
        ("KC Fed Composite Index", None): ("14", "2026 年 12 月"),
        ("KC Fed Manufacturing Index", None): ("20", "2026 年 12 月")}


def test_daily_master_index_uses_compact_date():
    rows = ed.offering_index("123| Example |F-1|20261218|edgar/data/123/0000000123-26-000001.txt", "2026-12-18")
    assert rows[0]["filed"] == "2026-12-18" and rows[0]["n"] == "Example"
