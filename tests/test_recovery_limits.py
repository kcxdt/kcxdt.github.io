from datetime import datetime, timezone

import pandas as pd
import requests

from kcdt import nq, releases
from kcdt.mkt import NY


def test_sunday_open_delayed_data_never_becomes_full_vwap():
    now = pd.Timestamp("2026-12-20 19:45", tz=NY)
    ix = pd.date_range("2026-12-20 18:10", "2026-12-20 19:25", freq="5min", tz=NY)
    rows = pd.DataFrame(dict(High=12., Low=8., Close=10., Volume=7.), index=ix)
    snap = nq.snapshot(rows, now)
    assert snap["day"] == "2026-12-21" and snap["gaps"]["today"] == 2
    assert snap["observed"] == dict(vwap=10., bars=16, start=ix[0].isoformat())
    assert snap["today"] is None and "vwap15" not in snap
    for bad in (rows.drop(ix[3]), rows.iloc[:-1], rows.assign(Volume=0), rows.assign(Volume=float("nan"))):
        assert "observed" not in nq.snapshot(bad, now)


def test_contradictory_partial_close_cannot_verify_coarse_vwap():
    ix = pd.date_range("2026-12-17 18:00", periods=9, freq="5min", tz=NY)
    rows = pd.DataFrame(dict(High=12., Low=8., Close=10., Volume=7.), index=ix)
    large = rows.resample("15min").agg(dict(High="max", Low="min", Close="last", Volume="sum"))
    small = rows.drop(ix[3])
    snap = nq.snapshot(small, pd.Timestamp("2026-12-17 19:00", tz=NY))
    large.loc[ix[3], "Close"] = 11.
    nq.fallback_vwap(snap, small, large)
    assert "vwap15" not in snap
    large.loc[ix[3], "Close"] = 10.
    small.loc[ix[4], "Volume"] = float("nan")
    nq.fallback_vwap(snap, small, large)
    assert "vwap15" not in snap


def test_release_provenance_does_not_refresh_actual_on_failure(monkeypatch):
    now = datetime(2026, 12, 18, 23, tzinfo=timezone.utc)
    row = dict(e="U.S. Baker Hughes Oil Rig Count", d="2026-12-18", u="2026-12-18T18:00Z",
               checkedAt="2026-12-18T14:00Z", a=None, p="470")

    def fail(*args):
        raise requests.HTTPError()

    monkeypatch.setattr(releases, "read_release", fail)
    releases.supplement([row], now)
    assert row["a"] is None and row["checkedAt"] == "2026-12-18T14:00Z"
    assert row["releaseCheck"]["reason"] == "unavailable"
    monkeypatch.setattr(releases, "read_release", lambda *a: ("url", {}))
    releases.supplement([row], now)
    assert row["releaseCheck"]["reason"] == "no-match"
    monkeypatch.setattr(releases, "read_release", lambda *a: ("url", {(row["e"], None): ("456", None)}))
    releases.supplement([row], now)
    assert "releaseCheck" not in row and row["a"] == "456" and row["official"] == "Baker Hughes"


def test_partial_calendar_preserves_released_rows_without_duplicating_rescheduled_events(monkeypatch):
    from kcdt import fetch, econ, agency

    day = "2026-12-18"
    row = dict(e="U.S. Baker Hughes Oil Rig Count", d=day, u=day+"T18:00Z", checkedAt=day+"T18:10Z",
               a="470", p="472", official="Baker Hughes")
    source = [dict(gmt="10:00", eventName="Other", actual="0.1", previous="0.2")]
    monkeypatch.setattr(fetch, "_econ_day", lambda d: source if d=="2026-12-19" else [])
    monkeypatch.setattr(fetch.time, "sleep", lambda _: None)
    monkeypatch.setattr(agency, "enhance", lambda *args: None)
    monkeypatch.setattr(econ, "forexfactory", lambda: [])
    monkeypatch.setattr(releases, "read_release", lambda *args: ("url", {}))
    def run():
        rows = fetch.economic_calendar(today=day, now=day+"T21:00Z", agencies=True, releases=True,
            prev=[row, dict(row), dict(row, e="Not due", u=day+"T22:00Z"), dict(row, e="Forecast", a=None)])
        return [r for r in rows if r["d"]==day and r["e"]!="Other"]
    saved = run()
    assert len(saved) == 1 and saved[0]["retained"] and saved[0]["a"]=="470"
    source.append(dict(gmt="14:00", eventName=row["e"], actual="475", previous="472"))
    fresh = run()
    assert len(fresh)==1 and fresh[0]["a"]=="475" and not fresh[0].get("retained")
