import json
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from kcdt import __main__ as site, republish
from kcdt.mkt import NY
from tests.test_build import _checked_build


NOW = pd.Timestamp("2026-12-14 20:18", tz=NY)


def test_saved_site_has_one_inactive_preview_switch_and_no_access_config():
    page = site.render({"asof": "2026-12-18", "built": "2026-12-18T22:00Z", "stocks": []})
    assert page.count("const ACCESS_PREVIEW=false;") == 1
    assert "const ACCESS_PREVIEW=true;" not in page
    assert "kcdt-timer.chovy723.workers.dev" in page
    assert all(key not in page for key in ("ALLOWED_EMAILS", "ACCESS_AUD", "TEAM_DOMAIN"))


def prices(n, day="2026-12-14"):
    close = pd.DataFrame([[1.] * 1000, [2.] * n + [None] * (1000-n)],
                         index=pd.to_datetime(["2026-12-11", day]))
    close.columns = close.columns.astype(str)
    close["^GSPC"] = [1., 2.]
    return {"Close": close}


def test_204_retry_and_exact_threshold(monkeypatch):
    batches = iter([prices(28), prices(900)])
    waits = []
    monkeypatch.setattr(site.time, "sleep", waits.append)
    monkeypatch.setattr(site, "fetch_prices", lambda meta: next(batches))
    px = site.checked_prices(None, NOW)
    assert site.last_day_coverage(px) == (0.9, "2026-12-14")
    assert waits == [30]


def test_published_fundamentals_keep_verified_dates_and_exclude_stale_eps():
    from kcdt import checks, sec
    from kcdt.compute import fundamentals_row

    row = fundamentals_row(dict(ind="Tech", inst=0.25, qend="2026-09-30",
                                neps=[2, 1, 1, 1, 1], nends=["2026-06-30", None, None, None, "2025-06-30"]))
    assert checks.eps_issue(row) == "mismatch"
    metric = dict(end="2026-10-02", periods=["2026-10-02", None, None, None, "2025-10-03", None, None],
                  values=[2, None, None, None, 1, None, None], url="test")
    sec.apply(row, sec._verified_period(row, {"eps": metric, "revenue": metric}))
    packet = json.loads(site.pack_stocks({"stocks": [row], "asof": "2026-12-17"}).split("=", 1)[1].split(";if(")[0])
    saved = dict(zip(packet["k"], packet["r"][0]))
    assert saved["inst"] == 25 and saved["qend"] == "2026-10-02"
    assert saved["epsPeriods"] == ["2026-10-02", "2025-10-03"] and checks.eps_issue(saved) is None


@pytest.mark.parametrize("bad", [None, {"data": None}, {"data": []}, {"data": {"symbol": None}},
                                 {"data": {"symbol": "BAD", "tradesTable": None}},
                                 {"data": {"symbol": "BAD", "tradesTable": {"rows": [None, {"date": []}]}}},
                                 TimeoutError("offline")])
def test_205_optional_gap_failure_after_price_validation(monkeypatch, bad, capsys):
    from kcdt import fetch

    close = prices(998)["Close"].rename(columns={"998": "BAD", "999": "BRK-B"})
    close.loc[pd.Timestamp("2026-12-10")] = 1.
    frames = {k: close.sort_index().copy() for k in ("Open", "High", "Low", "Close", "Volume")}
    monkeypatch.setattr(site, "fetch_prices", lambda meta: frames)
    px = site.checked_prices(None, NOW)
    assert site.last_day_coverage(px) == (0.998, "2026-12-14")
    rows = [dict(date="12/11/2026", close="1"),
            dict(date="12/14/2026", open="1", high="1.3", low="0.9", close="$1.20", volume="1,200")]

    def get(url, **kwargs):
        if "/BAD/" in url:
            if isinstance(bad, Exception):
                raise bad
            body = bad
        else:
            body = {"data": {"symbol": "brk.b", "tradesTable": {"rows": rows}}}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)

    monkeypatch.setattr(fetch.requests, "get", get)
    site.nasdaq_recent_gaps(px, ["BAD", "BRK-B"])
    assert pd.isna(px["Close"]["BAD"].iloc[-1])
    assert "BAD" in capsys.readouterr().out
    assert px["Close"]["BRK-B"].iloc[-1] == 1.2
    assert px["Volume"]["BRK-B"].iloc[-1] == 1200
    assert set(px["Close"].attrs["verified_bars"]) == {"BRK-B"}


def test_download_error_retries_once_and_success_needs_no_retry(monkeypatch):
    events = [RuntimeError("Yahoo unavailable"), prices(1000), prices(1000)]
    waits = []

    def fetch(meta):
        item = events.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(site.time, "sleep", waits.append)
    monkeypatch.setattr(site, "fetch_prices", fetch)
    for _ in range(2):
        assert site.checked_prices(None, NOW) is not None
    assert waits == [30] and not events


def test_reject_incomplete_invalid_or_stale_even_after_retry(monkeypatch):
    monkeypatch.setattr(site.time, "sleep", lambda delay: None)
    invalid = prices(900)
    invalid["Close"].iloc[-1, 0] = 0
    for batch in [prices(899), invalid, prices(1000, "2026-12-12"), prices(1000, "2026-12-15"),
                  {"Close": pd.DataFrame()}]:
        monkeypatch.setattr(site, "fetch_prices", lambda meta: batch)
        assert site.checked_prices(None, NOW) is None


def test_only_daily_can_request_reuse(monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(site, "universe", lambda: {})
    monkeypatch.setattr(site, "fetch_prices", lambda meta: prices(28))
    monkeypatch.setattr(site.time, "sleep", lambda delay: None)
    monkeypatch.setattr(sys, "argv", ["kcdt", "--reuse-same-close"])
    monkeypatch.setenv("KCDT_MODE", "warm")
    with pytest.raises(SystemExit):
        site.main()
    assert not out.exists()
    monkeypatch.setenv("KCDT_MODE", "close")
    site.main()
    assert out.read_text() == "run=reuse\n"


def test_market_clock():
    for t, expected in [("2026-11-27 13:19", "2026-11-25"), ("2026-11-27 13:20", "2026-11-27"),
                        ("2026-12-14 16:19", "2026-12-11"), ("2026-12-14 16:20", "2026-12-14"),
                        ("2026-12-15 05:30", "2026-12-14"), ("2026-12-26 14:00", "2026-12-24")]:
        assert site.price_day(pd.Timestamp(t, tz=NY)) == expected


def cached():
    return dict(asof="2026-12-14", built="2026-12-14T21:48Z",
                stocks=[dict(s=str(i), c=10, fill=i >= 900) for i in range(1000)])


def test_stale_close_cannot_satisfy_daily_but_ui_can_keep_published_date():
    d = cached()
    later = NOW + pd.Timedelta(days=1)
    republish.validate(d, d, NOW, True)
    with pytest.raises(ValueError, match="Refusing snapshot"):
        republish.validate(d, d, later, True)
    republish.validate(d, d, later, False)
    with pytest.raises(ValueError, match="differs"):
        republish.validate(d, dict(d, built="2026-12-14T22:05Z"), NOW, True)


def test_corrupt_cache():
    d = cached()
    d["stocks"][0]["fill"] = True
    with pytest.raises(ValueError, match="valid closes"):
        republish.validate(d, d, NOW, True)
    d = cached()
    d["built"] = "2026-12-14T19:00Z"
    with pytest.raises(ValueError, match="build time"):
        republish.validate(d, d, NOW, True)


@pytest.mark.parametrize("empty_news", [True, False])
def test_render_preserves_close_chart_and_history(tmp_path, monkeypatch, empty_news):
    data, pages = _checked_build()
    data["built"] = "2026-10-27T21:00Z"
    item = dict(t="2026-10-27T19:00:00Z", cat="Markets", via="nasdaq", src="Nasdaq",
                title="Market update", link="https://www.nasdaq.com/articles/example")
    if empty_news:  # new fetches use official releases, existing snapshots retain their original time
        item.update(via="fed", src="Federal Reserve", link="https://www.federalreserve.gov/newsevents/example.htm")
    data.update(news=[] if empty_news else [item], news_t=data["built"])
    calls = []
    monkeypatch.setattr(republish, "headlines", lambda: calls.append(1) or [item])
    monkeypatch.setattr(site, "OUT", tmp_path)
    monkeypatch.setattr(republish, "OUT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["republish"])
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    site.keep_history(data, tmp_path / "archive")
    site.write_page(data)
    site.write_stock_pages(pages)
    before = (tmp_path / "data.json").read_text(encoding="utf-8")
    from kcdt import snapshot_reader
    monkeypatch.setattr(snapshot_reader.requests, "get", lambda url, **kw: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: json.loads((tmp_path / "version.json").read_text())
        if url.endswith("version.json") else json.loads(before)))
    history = tmp_path / "h" / (data["asof"] + ".json")
    chart = next((tmp_path / "s").glob("*.json"))
    original = [history.read_bytes(), chart.read_bytes()]
    republish.main(now=NOW)
    saved = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    assert len(calls) == int(empty_news)
    assert saved["news"][0]["title"] == item["title"]
    assert (saved["news_t"] != data["built"]) == empty_news
    packet = json.loads((tmp_path / "stocks.js").read_text(encoding="utf-8").split("=", 1)[1].split(";if(")[0])
    for period in (50, 200):
        col = packet["k"].index(f"above{period}")
        assert sum(row[col] for row in packet["r"]) == saved["breadth"]["usa"][f"a{period}"]
    assert saved["built"] == data["built"] and saved["asof"] == data["asof"]
    assert saved["stocks"] == json.loads(before)["stocks"]
    assert original == [history.read_bytes(), chart.read_bytes()]
    with pytest.raises(ValueError, match="Missing chart"):
        republish.check_files(tmp_path, dict(saved, stocks=[{"s": "MISSING"}]))
