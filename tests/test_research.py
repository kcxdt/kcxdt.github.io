import pandas as pd
from kcdt import nq, ipo
from kcdt.__main__ import track_membership
from kcdt.mkt import NY


def bars(start, end):
    idx = pd.date_range(start, end, freq="5min", tz=NY, inclusive="left")
    return pd.DataFrame(dict(High=102., Low=99., Close=102., Volume=10.), index=idx)


def test_overnight_weekend_and_delayed_cutoff():
    prev = bars("2026-12-11 09:30", "2026-12-11 16:00")
    today = bars("2026-12-13 18:00", "2026-12-14 10:00")
    today.loc[today.index[-1], "High"] = 900
    today.loc[today.index[1], "High"] = 112
    result = nq.snapshot(pd.concat([prev, today]), pd.Timestamp("2026-12-14 10:00", tz=NY))
    assert result["previous"] == "2026-12-11"
    assert result["overnight"]["high"] == 112
    assert result["pre"]["high"] == 102
    assert result["today"]["high"] == 112
    assert result["prior"]["vwap"] == 101
    assert result["at"] == "2026-12-14T14:45:00+00:00"


def test_missing_bar_and_zero_volume():
    df = bars("2026-12-13 18:05", "2026-12-14 06:30")
    df.Volume = 0
    snap = nq.snapshot(df, pd.Timestamp("2026-12-14 06:45", tz=NY))
    assert snap["prior"] is None and snap["overnight"] is None
    assert snap["pre"]["high"] == 102 and "vwap" not in snap["pre"]


def test_early_close():
    prev = bars("2026-11-27 09:30", "2026-11-27 13:00")
    today = bars("2026-11-29 18:00", "2026-11-30 04:00")
    snap = nq.snapshot(pd.concat([prev, today]), pd.Timestamp("2026-11-30 04:15", tz=NY))
    assert snap["prior"]["last"] == 102 and snap["pre"] is None


def test_ipo_breakout_and_averages():
    days = pd.bdate_range("2026-08-03", periods=23)
    close = pd.DataFrame({"^GSPC": 10, "TEST": [None, None] + [20]*20 + [23]}, index=days)
    px = {"Close": close, "High": close+1, "Low": close-1, "Volume": close*10}
    x = ipo.searchable(px, [], {}, ({"TEST":"Test corp"}, {}, {}, {"TEST":{"price":17, "date":"2026-08-04"}}))["TEST"]
    assert x["offer"] == 17 and x["sinceFirst"] == 15 and x["high"] == 24
    assert x["vol5"] == 206 and x["breakout"] and "listed" not in x


def test_kc_saved_sessions():
    state = {}
    def tick(day, prev, included=True):
        track_membership(state, {"d": day, "kc": [["XYZ"]] if included else []}, prev)
    tick("2026-12-11", None)
    tick("2026-12-14", "2026-12-11")
    assert state["XYZ"]["count"] == 2 and state["XYZ"]["limited"]
    tick("2026-12-16", "2026-12-14")
    assert state["XYZ"]["count"] == 1
    tick("2026-12-17", "2026-12-16", False)
    assert state["XYZ"]["left"] == "2026-12-17"
    tick("2026-12-18", "2026-12-17")
    assert not state["XYZ"]["limited"] and state["XYZ"]["count"] == 1


def test_minute_repair_requires_complete_bucket():
    one = bars("2026-12-13 18:00", "2026-12-13 18:15").resample("1min").ffill()
    main = bars("2026-12-13 18:05", "2026-12-13 18:10")
    main.High = 110
    combined = nq.complete_bars(main, one)
    assert len(combined) == 2 and combined.High.tolist() == [102, 110]
    assert combined.Volume.tolist() == [50, 10]


def test_nq_failure_keeps_the_last_snapshot(monkeypatch):
    import kcdt.premarket
    def fail(*args):
        raise ValueError
    monkeypatch.setattr(kcdt.premarket, "_yf_bars", fail)
    data = {"nq": {"at": "saved"}}
    nq.update(data)
    assert data["nq"]["at"] == "saved"
