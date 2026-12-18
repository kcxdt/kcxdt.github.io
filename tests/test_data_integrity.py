import json
from types import SimpleNamespace

import pandas as pd
import pytest

from kcdt import fetch, sec
from kcdt.compute import fundamentals_row


def test_partial_response_keeps_original_timestamp_separate_from_filters():
    old = dict(beta=1.4, inst=0.32, sq=0.22, _ts=123)
    new = dict(beta=None, inst=0, _ts=456, ind="Tech")
    fetch.keep_last_fields(old, new)
    assert new["inst"] == 0 and "inst" not in new["_lastGood"]
    assert fundamentals_row(new)["beta"] is None
    later = dict(beta=1.6)
    fetch.keep_last_fields(new, later)
    assert later["_lastGood"]["sq"]["at"] == 123
    assert "beta" not in later["_lastGood"]


def test_nasdaq_dates_and_same_period_reconciliation():
    row = fundamentals_row(dict(ind="Tech", qend="2026-09-30", neps=[3.82, 1, 1, 1, 1.06],
                               nends=["2026-09-30", None, None, None, "2025-09-30"],
                               nrev=[64601, 2, 2, 2, 51243]))
    assert row["eqd"] == ["2026-09", "2025-09"] and row["sq"] == 26.1
    sec.apply(row, sec.issuer_metrics("META", "2026-10-21", {}))
    assert row["eqv"] == [3.83, 1.05] and row["epsDifference"] == [3.82, 1.06]
    assert row["sq"] == 26.1


def test_fourth_quarter_requires_same_start_and_published_year():
    annual = dict(start="2025-01-01", end="2025-12-31", form="10-K", val=100, filed="2026-02-01")
    nine = dict(start="2025-01-01", end="2025-09-30", form="10-Q", val=65, filed="2025-11-01")
    assert len(sec.with_fourth_quarters([annual, nine], "2026-01-31")) == 2
    assert len(sec.with_fourth_quarters([annual, dict(nine, start="2025-01-02")], "2026-02-01")) == 2
    assert sec.with_fourth_quarters([annual, nine], "2026-02-01")[-1]["val"] == 35


def test_holder_recovery_is_field_only_and_rotates(monkeypatch):
    now = 1800000000
    previous = {"value": 0.55, "at": now-90000}
    cache = {s: {"inst": None, "_ts": now-3600, "_lastGood": {"inst": previous}} for s in ("A", "B", "C")}
    cache["A"]["_instTry"] = now-30
    cache["OK"] = {"inst": 0., "_ts": now}
    calls = []

    def holder(t):
        calls.append(t)
        df = pd.DataFrame({"Value": {"institutionsPercentHeld": 0.321, "institutionsFloatPercentHeld": 0.99}})
        return SimpleNamespace(get_major_holders=lambda: df)

    monkeypatch.setattr(fetch.yf, "Ticker", holder)
    monkeypatch.setattr(fetch.time, "time", lambda: now)
    fetch.recover_ownership(cache, cache, set(), {"C"}, 1)
    assert calls == ["C"] and cache["OK"]["inst"] == 0
    assert cache["C"]["_ts"] == now-3600 and cache["C"]["_instAt"] == now
    assert fundamentals_row(cache["C"])["inst"] == 32.1 and "_lastGood" not in cache["C"]
    next_record = {"inst": None}
    fetch.keep_last_fields(cache["C"], next_record)
    assert next_record["_lastGood"]["inst"]["at"] == now
    assert next_record["_instTry"] == now
    fetch.recover_ownership(cache, cache, set(), {"C"}, 1)
    assert calls == ["C", "B"]


@pytest.mark.parametrize("value", [None, True, -1, 67, "67%", float("inf"), float("nan")])
def test_holder_invalid_fraction_does_not_restore_old_value(monkeypatch, value):
    df = pd.DataFrame({"Value": {"institutionsPercentHeld": value}})
    monkeypatch.setattr(fetch.yf, "Ticker", lambda t: SimpleNamespace(get_major_holders=lambda: df))
    cache = {"A": {"_ts": 1000, "_lastGood": {"inst": {"value": 0.55, "at": 900}}}}
    fetch.recover_ownership(cache, cache, set(), set(), 1)
    assert cache["A"].get("inst") is None
    assert cache["A"]["_lastGood"]["inst"]["at"] == 900


def test_statement_dates_require_real_prior_period():
    periods = ["2026-10-03", "2026-07-04", "2026-04-04", "2026-01-03", "2025-09-27"]
    record = dict(qend=periods[0], qends=periods, epsq=[2, 1, 1, 1, 1], revq=[120, 100, 90, 110, 100])
    row = fundamentals_row(record)
    assert row["eqd"] == ["2026-10", "2025-09"] and row["epsPeriods"] == [periods[0], periods[4]]
    assert row["eq"] == 100 and row["sq"] == 20
    periods[4] = "2025-07-05"
    row = fundamentals_row(record)
    assert row["eqv"] is None and row["sq"] is None


def test_three_quarter_growth_requires_three_matching_pairs():
    ends = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30", "2024-12-31"]
    row = fundamentals_row(dict(mcap=10, qend=ends[0], nends=ends, neps=[2]*7, nrev=[50]*7))
    assert row["eq"] == 0 and row["sq"] == 0
    assert row["g3e"] is None and row["g3r"] is None


def test_nasdaq_outage_keeps_cache_and_leaves_unsent_requests_due(tmp_path, monkeypatch):
    path = tmp_path / "quarters.json"
    symbols = [f"T{i:02d}" for i in range(20)]
    path.write_text(json.dumps({t: {"nrev": [100], "nends": ["2026-06-30"], "_ts": 1} for t in symbols}))
    calls = []

    def offline(t):
        calls.append(t)
        raise fetch.requests.Timeout()

    monkeypatch.setattr(fetch, "_nasdaq_quarters", offline)
    data = fetch.nasdaq_quarters(symbols, path, periods={"T19": "2026-09-30"})
    assert len(calls) == 8 and "T19" in calls
    assert all(data[t]["_ts"] == 1 and data[t]["nrev"] == [100] for t in symbols)
    assert {t for t in symbols if "_try" in data[t]} == set(calls)
    monkeypatch.setattr(fetch, "_nasdaq_quarters", lambda t: {"nrev": [10], "nends": ["2026-03-31"]})
    data = fetch.nasdaq_quarters(symbols, path)
    assert all(data[t]["nrev"] == [100] for t in symbols)


def test_calendar_outage_keeps_previous_and_upcoming_days(tmp_path, monkeypatch):
    path = tmp_path / "earnings.json"
    path.write_text(json.dumps({"2026-12-14": ["ABC"]}))
    path.with_suffix(".upcoming.json").write_text(json.dumps(
        {"2026-12-29": {"XYZ": ["2026-12-29", "amc", 10., "2026-12-12"]}}))
    calls = []
    monkeypatch.setattr(fetch, "_earn_rows", lambda day, **kw: calls.append(day))
    upcoming, past = fetch.earnings_calendar(today="2026-12-15", cache_file=path)
    assert len(calls) == 4 and set(calls) == {"2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"}
    assert past == {"ABC": "2026-12-14"}
    assert upcoming["XYZ"] == ["2026-12-29", "amc", 10., "2026-12-12", True]
