import pandas as pd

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
