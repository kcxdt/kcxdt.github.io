from types import SimpleNamespace

import pandas as pd
import pytest

from kcdt import checks, fetch, premarket
from kcdt.verified import apply_issuer_report, instrument_type


def test_thanksgiving_brief_and_black_friday():
    holiday = pd.Timestamp("2026-11-26 08:00", tz="America/New_York")
    assert not premarket.due(holiday)
    assert premarket.next_bday("2026-11-25") == "2026-11-27"
    assert premarket.prev_bday("2026-11-27") == "2026-11-25"
    assert checks.pm_expected(holiday + pd.Timedelta(hours=3)) == "2026-11-25"
    assert checks.pm_expected(holiday + pd.Timedelta(days=1, hours=3)) == "2026-11-27"


def test_nasdaq_checked_day_and_no_volume():
    days = pd.bdate_range("2026-11-23", periods=3)
    close = pd.DataFrame({"SNDK": [87.71, None, 73.61]}, index=days)
    px = {key: close.copy() for key in ("Close", "High", "Low", "Open", "Volume")}
    rows = [dict(date="11/24/2026", close="77.95", low="74.83", high="83.82", open="82.715", volume="N/A"),
            dict(date="11/25/2026", close="73.61")]
    fetch.reconcile_rows(px, "SNDK", days, rows)
    assert pd.isna(px["Close"].iloc[1, 0])
    rows[0]["volume"] = "97,538,190"
    px["Close"].iloc[-1, 0] *= 8
    fetch.reconcile_rows(px, "SNDK", days, rows)
    assert pd.isna(px["Close"].iloc[1, 0])
    px["Close"].iloc[-1, 0] = 73.61
    fetch.reconcile_rows(px, "SNDK", days, rows)
    assert px["Close"].iloc[1, 0] == 77.95
    assert round(px["Close"]["SNDK"].pct_change().iloc[-1] * 100, 2) == -5.57


def gap_frames():
    days = pd.to_datetime(["2026-12-10", "2026-12-11", "2026-12-14"])
    close = pd.DataFrame({"^GSPC": [1., 1., 1.], "ABC": [99., 100., None]}, index=days)
    px = {k: close.copy() for k in ("Open", "High", "Low", "Close", "Volume")}
    rows = [dict(date="12/11/2026", close="100"),
            dict(date="12/14/2026", open="100", high="102", low="98", close="101", volume="1,000")]
    return px, days, rows


@pytest.mark.parametrize("symbol", [None, 12, "", "XYZ"])
def test_gap_requires_same_security(monkeypatch, symbol):
    px, _, rows = gap_frames()
    body = {"data": {"symbol": symbol, "tradesTable": {"rows": rows}}}
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **kw: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: body))
    fetch.nasdaq_recent_gaps(px, ["ABC"])
    assert pd.isna(px["Close"]["ABC"].iloc[-1])


@pytest.mark.parametrize("change", [{"high": "inf"}, {"open": "NaN"}, {"low": "-inf"},
                                    {"volume": "Infinity"}, {"volume": 0}, {"close": "103"},
                                    {"volume": "10,0"}, {"volume": "0.5"}, {"close": "10_1"}])
def test_bad_gap_bar_cannot_fill_any_price(change):
    px, days, rows = gap_frames()
    rows[-1].update(change)
    fetch.reconcile_rows(px, "ABC", days, rows)
    assert all(pd.isna(frame["ABC"].iloc[-1]) for frame in px.values())
    assert "verified_bars" not in px["Close"].attrs


@pytest.mark.parametrize("index,change", [(0, {"close": "100.01"}), (1, {"close": "99"}), (1, {"volume": "2,000"})])
def test_conflicting_duplicates_cannot_fill_or_verify(index, change):
    px, days, rows = gap_frames()
    conflict = dict(rows[index], **change)
    fetch.reconcile_rows(px, "ABC", days, [conflict, *rows, rows[index]])
    assert pd.isna(px["Close"]["ABC"].iloc[-1])
    assert px["Close"]["ABC"].iloc[-2] == 100


def test_matching_duplicates_and_malformed_rows():
    px, days, rows = gap_frames()
    fetch.reconcile_rows(px, "ABC", days, [None, {"date": []}, *rows, dict(rows[1], close="$101.00")])
    assert px["Close"]["ABC"].iloc[-1] == 101
    assert px["Volume"]["ABC"].iloc[-1] == 1000


def test_breadth_checks_exact_flags_and_legacy_snapshots():
    # Both distances round to 0.0; the two stocks are on opposite sides.
    stocks = [dict(s=s, c=100, chg=0, ndx=first, idx=first, d50=0., d200=0.,
                   above50=first, above200=not first) for s, first in (("ABC", True), ("XYZ", False))]
    index = dict(n=1, a50=1, a200=0)
    data = dict(stocks=stocks, asof="2026-12-14", fcov=[0, 0],
                hist=[dict(score=50, b50=50., b200=50., n50=100., n200=0.)],
                breadth=dict(usa=dict(n=2, adv=0, a50=1, a200=1), ndx=index, all=index.copy()))

    def levels():
        return {row.get("k"): row["lv"] for row in checks.run(data, today=data["asof"])}

    assert levels()["breadthDetail"] == 0
    for key in ("above50", "above200"):
        stocks[0][key] = not stocks[0][key]
        assert levels()["breadthDetail"] == 2
        stocks[0][key] = not stocks[0][key]
    data["breadth"]["all"]["a200"] = 1
    assert levels()["breadthDetail"] == 2
    data["breadth"]["all"]["a200"] = 0
    data["hist"][-1]["b200"] = 51.
    assert levels()["b200usa"] == 2
    data["hist"][-1]["b200"] = 50.
    for row in stocks:
        row.pop("above50")
        row.pop("above200")
    assert levels()["breadthDetail"] == 1
    data["breadth"]["usa"]["a50"] = 3
    assert levels()["breadthDetail"] == 2


def test_pending_estimate_and_security_types():
    row = {"s":"BRC", "eold":"2026-11-16", "erep":"2026-09-03"}
    apply_issuer_report(row,"2026-11-25")
    assert row["edate"] == "2026-12-08" and row["econf"] and not row["etime"]
    assert not checks.past_due([row],"2026-11-25")
    assert instrument_type("AFGB","American Financial Group Subordinated Debentures due 2059")
    assert instrument_type("DFTX","Definium Therapeutics Inc. Common Shares") is None
    assert instrument_type("PBT","Permian Basin Royalty Trust Common Stock") is None

def test_half_day_expected_close():
    from kcdt.mkt import close_due
    for at, expected in [
        ("2026-11-26 18:00", "2026-11-25"),
        ("2026-11-27 05:31", "2026-11-25"),
        ("2026-11-27 13:29", "2026-11-25"),
        ("2026-11-27 13:30", "2026-11-27"),
        ("2026-11-28 12:00", "2026-11-27"),
        ("2026-11-30 16:29", "2026-11-27"),
    ]:
        assert close_due(pd.Timestamp(at, tz="America/New_York")) == expected


def test_wds_report_does_not_replace_newer_results():
    row = dict(s="WDS", erep="2023-02-25", eold="2026-08-24")
    apply_issuer_report(row, "2026-11-25")
    assert row["erep"] == "2026-08-24" and "eold" not in row
    assert "woodside.com" in row["reportSource"]
    row = dict(s="WDS", erep="2027-02-24")
    apply_issuer_report(row, "2027-02-25")
    assert row == dict(s="WDS", erep="2027-02-24")


def test_partial_response_keeps_quarter(tmp_path, monkeypatch):
    import json
    p = tmp_path / "fund.json"
    old = dict(qend="2026-09-30", epsq=[1.49], revq=[200], mcap=20)
    p.write_text(json.dumps({"ABC": old}))
    monkeypatch.setattr(fetch, "_one", lambda t: dict(mcap=25, qend="2026-06-30", epsq=[1.1]))
    rec = fetch.fundamentals(["ABC"], p, pause=0)["ABC"]
    assert (rec["qend"], rec["epsq"], rec["revq"], rec["mcap"]) == ("2026-09-30", [1.49], [200], 25)


def test_large_move_requires_both_prices_volume_and_split_record(monkeypatch):
    from types import SimpleNamespace
    from kcdt import fetch
    days = pd.to_datetime(["2026-12-01","2026-12-02"])
    prices = pd.DataFrame({"JEM":[14.03,31.94]},index=days)
    bars = [dict(date="12/01/2026",close="14.03",volume="55"),
            dict(date="12/02/2026",close="31.94",volume="66")]
    result = dict(data=dict(symbol="JEM",tradesTable=dict(rows=bars)))
    monkeypatch.setattr(fetch.requests,"get",lambda *a,**kw: SimpleNamespace(raise_for_status=lambda:None,json=lambda:result))
    actions = pd.DataFrame({"Stock Splits":[0.,0.]},index=days)
    monkeypatch.setattr(fetch.yf,"Ticker",lambda _:SimpleNamespace(history=lambda **kw:actions))
    def verified():
        row = dict(s="JEM",chg=127.66)
        fetch.review_large_moves([row],prices,days)
        return bool(row.get("moveVerified"))
    assert verified()
    actions.iloc[1,0] = 2
    assert not verified()
    actions.iloc[1,0] = float("nan")
    assert not verified()
    actions.iloc[1,0] = 0
    bars[1]["close"] = "30"
    assert not verified()
    bars[1].update(close="31.94",volume="N/A")
    assert not verified()


def test_public_history_keeps_scores_without_rules_or_components():
    from kcdt.__main__ import public_risk_data
    record = dict(d="2026-12-02",score=6,p={"x":1},v={"x":3},b50=58)
    source = dict(rules=[{"y":20}],hist=[record],tech=dict(hist=[record],rules=[{"y":30}]))
    result = public_risk_data(source)
    assert result["hist"] == result["tech"]["hist"] == [dict(d="2026-12-02",score=6,b50=58)]
    assert "rules" not in result and "rules" not in result["tech"] and "p" in record
