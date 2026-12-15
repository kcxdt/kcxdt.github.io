import json
from datetime import date

import pandas as pd

from kcdt import ipo, nq, premarket
from kcdt.__main__ import pack_stocks, render
from kcdt.mkt import NY


def test_incomplete_overnight_does_not_create_a_full_range_or_vwap():
    idx = pd.date_range("2026-12-13 18:10", "2026-12-14 04:05", freq="5min", tz=NY)
    bars = pd.DataFrame(dict(High=102., Low=99., Close=102., Volume=10.), index=idx)
    snap = nq.snapshot(bars, pd.Timestamp("2026-12-14 04:25", tz=NY))
    assert snap["overnight"] is snap["today"] is None
    assert snap["gaps"]["overnight"] == 2
    assert snap["partial"] == {"overnight": dict(start="12-13 18:10", end="12-14 04:10",
                                                  high=102., low=99., bars=len(bars))}
    assert snap["pre"]["vwap"] == 101.


def test_same_time_refresh_does_not_lose_coverage(monkeypatch):
    idx = pd.date_range("2026-12-13 18:00", "2026-12-14 04:05", freq="5min", tz=NY)
    bars = pd.DataFrame(dict(High=102., Low=99., Close=102., Volume=10.), index=idx)
    now = pd.Timestamp("2026-12-14 04:25", tz=NY)
    data = {"nq": nq.snapshot(bars, now)}
    monkeypatch.setattr(premarket, "_yf_bars", lambda t, p, i, x: {"NQ=F": bars.iloc[2:]} if i == "5m" else {})
    nq.update(data, now)
    assert data["nq"]["overnight"]["high"] == 102.


def test_directory_arrives_with_correct_build_and_rows():
    d = dict(asof="2026-12-11", built="2026-12-14T06:05Z", stocks=[{"s": "AAA"}],
             listings={"BBB": {"n": "Example New Issue"}}, etfNames={"ABC": "Example Fund"}, etfs={})
    html = render(d)
    assert "Example New Issue" not in html and "Example Fund" not in html
    assert "stocks.js?v=20261214T0605Z-dir1" in html
    packet = json.loads(pack_stocks(d).split("=", 1)[1].split(";if(")[0])
    assert packet["built"] == d["built"]
    assert packet["directory"] == {k: d[k] for k in ("listings", "etfNames", "etfs")}


def test_ipo_distinguishes_empty_calendar_from_unavailable(monkeypatch, tmp_path):
    class Reply:
        text = ""

        def __init__(self, month):
            self.month = month

        def raise_for_status(self):
            pass

        def json(self):
            if self.month == "2027-01":
                return {"data": None}
            return {"data": {"upcoming": {"rows": []}}}

    def get(url, **kwargs):
        return Reply(kwargs.get("params", {}).get("date"))

    monkeypatch.setattr(ipo.requests, "get", get)
    monkeypatch.setattr(ipo, "directory", lambda text, key: ({"XYZ": "Sample"}, {}))
    (tmp_path / "ipo-directory.json").write_text(json.dumps({"upcoming": {
        "AAA": ["A", "2026-12-22"], "BBB": ["B", "2027-01-15"]}}))
    sources, _ = ipo.load_listings(tmp_path, date(2026, 12, 14))
    assert sources[4] == {"checked": "2026-12-14", "months": ["2026-12"]}
    assert sources[2] == {"BBB": ["B", "2027-01-15"]}
