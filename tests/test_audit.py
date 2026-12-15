"""Offline regression cases for published values and session boundaries."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kcdt import compute, nq
from kcdt.__main__ import pass_kc
from kcdt.mkt import NY, EARLY_CLOSES, HOLIDAYS
from tests.test_build import fake_prices, fake_meta

SYMS = ["AZZZ", "BZZZ", "CZZZ"]
TICKERS = sorted(set(SYMS + compute.DOW30 + ["QQQ", "^NDX", "^VXN"] +
                     [s for s, _ in compute.INDICES + compute.SECTORS]))


def test_worker_calendar():
    text = (Path(__file__).parents[1] / "timer/worker.js").read_text(encoding="utf8")
    for name, want in [("SHORT", EARLY_CLOSES), ("CLOSED", HOLIDAYS)]:
        match = re.search(r"const "+name+r" = new Set\((\[.*?\])\)", text, re.S)
        assert set(json.loads(match.group(1))) == want
    assert compute.ny_session(pd.Timestamp("2026-11-27 13:01", tz=NY).timestamp()) == "amc"
    assert compute.ny_session(pd.Timestamp("2026-11-30 13:01", tz=NY).timestamp()) is None


@pytest.mark.parametrize("day", ["2026-03-09", "2026-11-02", "2026-12-14"])
def test_overnight(day):
    midnight = pd.Timestamp(day, tz=NY)
    start = midnight - pd.Timedelta(hours=6)
    ix = pd.date_range(start, periods=120, freq="5min")
    bars = pd.DataFrame(dict(High=102., Low=99., Close=101., Volume=100.), index=ix)
    bars.loc[ix[0], "High"] = 135.
    n = nq.snapshot(bars, midnight+pd.Timedelta(hours=4, minutes=15))
    assert n["overnight"]["high"] == 135 and n["overnight"]["vwap"] > 100
    assert "overnight" not in n["gaps"]


def test_price_threshold_and_missing_volume():
    p = fake_prices(TICKERS)
    v, c = p["Volume"], p["Close"]
    v.loc[v.index[-30:-15], "AZZZ"] = 0
    v.loc[v.index[-15:], "AZZZ"] = 1000
    v.loc[v.index[-1], "BZZZ"] = np.nan
    v.loc[v.index[-30:-15], "CZZZ"] = 100
    v.loc[v.index[-15:], "CZZZ"] = 120
    c.loc[c.index[-50:], "CZZZ"] = 100.
    c.loc[c.index[-1], "CZZZ"] = 100.04
    c.loc[c.index[-16], "AZZZ"] = 100
    c.loc[c.index[-1], "AZZZ"] = 120
    data = compute.build(p, fake_meta(SYMS))
    a,b,d = sorted(data["stocks"], key=lambda x:x["s"])
    assert a["mvpv"] is None and not a["volumePass"] and a["pricePass"]
    assert b["vol"] is None and b["rvol"] is None and b["av"] is None
    assert d["volumePass"] and d["d50"] == 0 and d["above50"] and not d["pabove50"]
    assert data["breadth"]["usa"]["a50"] == sum(x["above50"] for x in data["stocks"])
    eligible = dict(d, x50=True, vol=90000, beta=2, sq=20, sa=10, inst=11, us=True, mcap=2, sec="Technology")
    assert pass_kc(eligible) and not pass_kc(eligible, y=True)


def test_incomplete_history():
    data = compute.build(fake_prices(TICKERS,253), fake_meta(SYMS))
    assert all(s["rsr"] and s["prsr"] is None for s in data["stocks"])
    p = fake_prices(TICKERS)
    c = p["Close"]
    c.loc[c.index[-256:-252],"AZZZ"] = np.nan
    c["^IXIC"] = np.nan
    c.loc[c.index[-1],["^VIX","XLK"]] = np.nan
    data = compute.build(p, fake_meta(SYMS))
    assert next(s for s in data["stocks"] if s["s"]=="AZZZ")["rsr"] is None
    assert data["hist"][-1]["d"] == data["asof"][5:] and data["hist"][-1]["score"] is None
    assert next(s for s in data["sectors"] if s["n"]=="科技")["d1"] is None
    json.dumps(data, allow_nan=False)


def test_nonfinite_nq_and_correction(monkeypatch):
    from kcdt import premarket
    now = pd.Timestamp("2026-12-14 04:25", tz=NY)
    ix = pd.date_range("2026-12-13 18:00", "2026-12-14 04:05", freq="5min", tz=NY)
    bars = pd.DataFrame(dict(High=103., Low=99., Close=101., Volume=100.), index=ix)
    bars.loc[ix[2],"High"] = np.inf
    missing = nq.snapshot(bars,now)
    assert missing["overnight"] is None and missing["gaps"]["overnight"] == 1
    json.dumps(missing,allow_nan=False)
    bars.loc[ix[2],"High"] = 103.
    bars.loc[ix[3],"Volume"] = np.inf
    data = {"nq":nq.snapshot(bars,now)}
    assert "vwap" not in data["nq"]["overnight"]
    bars.loc[ix[3],"Volume"] = 100.
    monkeypatch.setattr(premarket,"_yf_bars",lambda *a: {"NQ=F":bars})
    nq.update(data,now)
    assert data["nq"]["revision"] == 1 and data["nq"]["overnight"]["vwap"] == 101.
    nq.update(data,now)
    assert data["nq"]["revision"] == 1
    bars.loc[ix[-1],"Close"] = 102.
    nq.update(data,now)
    assert data["nq"]["revision"] == 2 and data["nq"]["last"] == 102.
    json.dumps(data, allow_nan=False)
