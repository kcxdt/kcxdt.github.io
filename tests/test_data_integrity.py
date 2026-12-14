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
