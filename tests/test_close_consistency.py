"""Regression tests for derived views and upstream outages. No live requests."""
import pandas as pd

from kcdt import premarket as pm


def test_calendar_failure_uses_only_matching_days(monkeypatch):
    today, yesterday, monday = "2026-12-18", "2026-12-17", "2026-12-21"
    prior = dict(d=yesterday, nd=today, earn_next=[dict(s=t, tm="bmo", est=0.25) for t in ("DRI", "CCL", "NEW")])
    stocks = [dict(s="DRI", econf=True, edate=today, etime="bmo"), dict(s="CCL"),
              dict(s="NEW", econf=True, edate=monday, etime="amc"),
              dict(s="WGO", erep=today, lastSession="bmo"), dict(s="EST", edate=today)]
    pending, calls = [], []
    monkeypatch.setattr(pm, "_earn_day", lambda day: calls.append(day))
    current, done, nxt = pm.earnings(today, stocks, prior, pending)
    assert sorted(calls) == sorted(pending) == [yesterday, today, monday]
    assert {r["s"] for r in current} == {"DRI", "CCL", "WGO"} and len(current) == 3
    assert next(r["est"] for r in current if r["s"] == "DRI") == 0.25
    assert [r["s"] for r in nxt] == ["NEW"] and not done
    assert not pm.earnings(today, stocks[1:2], dict(prior, nd=monday))[0]
    monkeypatch.setattr(pm, "_earn_day", lambda day: [])
    pending.clear()
    pm.earnings(today, [], prior, pending)
    assert not pending


def test_failed_refresh_preserves_same_day_zero_eps(monkeypatch):
    now = pd.Timestamp("2026-12-18 10:00", tz=pm.NY)
    data = {"stocks": [{"s": "ABC", "ndx": True}]}
    prev = dict(d="2026-12-18", rows=[dict(s="ABC", tm="bmo", rep=0, est=0.1)])
    monkeypatch.setattr(pm, "_earn_day", lambda day: None)
    monkeypatch.setattr(pm, "_yf_bars", lambda *args: {})
    assert pm.live_results(data, now, prev)["rows"] == prev["rows"]
    assert not pm.live_results(data, now, dict(prev, d="2026-12-17"))["rows"]


def test_volume_one_missing_batch_does_not_block_next():
    from kcdt.fetch import verify_volume
    symbols = [f"S{i:03}" for i in range(401)]
    session = pd.Timestamp("2026-12-18")
    px = {k: pd.DataFrame(100., index=[session], columns=symbols + ["^GSPC"]) for k in ("Close", "Volume")}
    meta = pd.DataFrame(dict(ndx=False), index=symbols)
    stamp = pd.Timestamp("2026-12-18 16:00", tz=pm.NY).timestamp()
    calls = []

    def quotes(batch):
        calls.append(len(batch))
        if len(calls) == 1:
            return {}
        return {t: dict(symbol=t, regularMarketPrice=100, regularMarketVolume=125,
                        regularMarketTime=stamp) for t in batch if t != "S000"}

    stats, provisional = verify_volume(px, meta, quotes=quotes)
    assert calls == [400, 1, 150, 150, 100]
    assert stats["checked"] == stats["revised"] == 400 and provisional == {"S000"}
    assert px["Volume"].at[session, "S000"] == 100
    calls.clear()
    _, left = verify_volume(px, meta, quotes=lambda b: calls.append(len(b)) or {})
    assert calls == [400, 1] and len(left) == 401


def test_stock_page_carries_close_build(monkeypatch, tmp_path):
    import json
    from kcdt import __main__ as site
    monkeypatch.setattr(site, "OUT", tmp_path)
    site.write_stock_pages({"ABC": {"s": "ABC"}}, "2026-12-19T14:14Z")
    assert json.loads((tmp_path / "s/ABC.json").read_text())["built"] == "2026-12-19T14:14Z"
