from kcdt import checks, compute, sec


def test_turns_and_losses_never_enter_percent_filters():
    for latest, old in [(0.02, -0.04), (-0.03, -1), (-1, 0.02), (2, 0)]:
        series = [latest, 0, 0, 0, old]
        result = compute.eps_yoy(series, series)
        assert result["eq"] is None and result["eqa"] is None and result["eqv"] == [latest, old]
    assert compute.eps_growth(0, 1) == -100
    assert compute.eps_growth(2, 1) == 100


def test_sec_uses_the_same_eps_rules():
    row = dict(qend="2026-09-30", eq=30, g3e=50, g3eb="g")
    sec.apply(row, {"eps": dict(end="2026-09-30", url="https://www.sec.gov/",
                                values=[2, 1, 1, 1, -1, 1, 1],
                                periods=["2026-09-30", None, None, None, "2025-09-30", None, None])})
    assert row["eq"] is None and row["g3e"] is None and "turn" in row["ew"]
    assert checks.eps_issue(row) is None


def test_off_period_eps_is_labelled():
    row = dict(eqv=[2, 1], qend="2026-09-30")
    assert checks.eps_issue(row) == "undated"
    row.update(eqd=["2026-06", "2025-06"])
    assert checks.eps_issue(row) == "mismatch"
    row.update(eqd=["2026-09", "2025-09"])
    assert checks.eps_issue(row) is None


def test_stale_nasdaq_not_used_for_three_quarter_screen():
    row = compute.fundamentals_row(dict(mcap=3e9, qend="2026-09-30", nrev=[3]*7, neps=[2]*7,
                                       nends=["2026-06-30", None, None, None, "2025-06-30"]))
    assert checks.eps_issue(row) == "mismatch"
    assert row["g3r"] is None and row["g3e"] is None
