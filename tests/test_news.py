from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json

import pytest
import requests

from kcdt import news


NOW = datetime(2026, 12, 18, 2, tzinfo=timezone.utc)
OLD = "2026-12-17T22:38Z"


def row(cat="Markets", title="Old news"):
    return dict(t="2026-12-17T18:00:00Z", title=title, link="https://www.nasdaq.com/articles/" + cat,
                src="Nasdaq", cat=cat, via="nasdaq")


def response(xml):
    return SimpleNamespace(raise_for_status=lambda: None, content=xml.encode())


def rss(title="New", url="https://www.nasdaq.com/articles/new", when="Thu, 17 Dec 2026 16:00:00 -0500"):
    return f"<item><title>{title}</title><link>{url}</link><pubDate>{when}</pubDate></item>"


def test_channel_validates_deduplicates_and_keeps_newest(monkeypatch):
    items = (rss("Story", when="Thu, 17 Dec 2026 14:00:00 GMT") + rss("Story") +
             rss(" STORY ", "https://www.nasdaq.com/articles/duplicate") + rss("Earnings call transcript") +
             rss("Bad", "javascript:void(0)") + rss("Wrong", "https://badnasdaq.com/abc") +
             rss("Unknown date", when="") + rss("Old", when="Thu, 26 Nov 2026 12:00:00 GMT") +
             rss("Future", when="Sat, 19 Dec 2026 18:00:00 GMT"))
    monkeypatch.setattr(news.requests, "get", lambda *a, **kw: response(f'<rss xmlns="urn:test"><channel>{items}</channel></rss>'))
    rows = news.fetch_feeds({}, ("Markets",), now=NOW)
    assert len(rows) == 1 and rows[0]["t"] == "2026-12-17T21:00:00Z"
    assert set(rows[0]) == {"title", "t", "link", "cat", "via", "src"}


def test_retry_only_failed_channel(monkeypatch):
    calls = Counter()

    def get(url, **kw):
        assert kw["timeout"] == (3, 5)
        assert "www.nasdaq.com" in url
        cat = url.split("=")[-1]
        calls[cat] += 1
        if cat == "Markets" and calls[cat] == 1:
            return response("<html>invalid")
        return response("<rss>" + rss(cat, "https://www.nasdaq.com/articles/" + cat) + "</rss>")

    monkeypatch.setattr(news.requests, "get", get)
    monkeypatch.setattr(news.time, "sleep", lambda _: None)
    result = news.fetch_feeds({}, now=NOW)
    assert calls == {"Markets": 2, "Earnings": 1, "Technology": 1}
    assert len(result) == 3 and all(r["via"] == "nasdaq" for r in result)


def test_all_down_uses_original_official_links_not_synthetic_timestamps(monkeypatch):
    def get(url, **kw):
        if "nasdaq" in url:
            raise requests.Timeout()
        if "speeches" in url or "amd.com" in url:
            return response("<rss />")
        link = "https://www.federalreserve.gov/newsevents/press.htm" if "fed" in url else "https://blogs.nvidia.com/blog/a"
        return response("<rss>" + rss(link, link) + "</rss>")

    monkeypatch.setattr(news.requests, "get", get)
    monkeypatch.setattr(news.time, "sleep", lambda _: None)
    stock = dict(s="AAA", erep="2026-12-15", secQuarter={"end": "2026-10-31", "metrics": {
        "eps": {"url": "https://www.sec.gov/Archives/edgar/data/123/abc-index.htm"}}})
    data = dict(built=OLD, stocks=[stock, dict(stock, s="FUT", erep="2026-12-18"),
                                   dict(stock, s="OLD", erep="2026-12-01"), {"erep": None}])
    result = news.update_news(data, news.fetch_feeds({}, now=NOW), NOW)
    assert Counter(r["via"] for r in result) == {"fed": 1, "edgar": 1, "nvidia": 1}
    filing = next(r for r in result if r["via"] == "edgar")
    assert filing["t"] == "2026-12-15" and filing["title"].startswith("AAA") and filing["at"] == OLD


def test_outage_daily_reads_previous_public_feed_and_keeps_original_time(monkeypatch):
    previous = dict(built="v1", news=[row()], news_t=OLD)
    previous["news"][0].pop("via")
    monkeypatch.setattr(news.requests, "get", lambda *a, **kw: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: previous))
    data = {}
    news.update_news(data, [], NOW, published_url="https://kcxdt.github.io/updates.json")
    assert data["news_t"] == OLD and data["news"][0]["saved"]
    news.update_news(data, [], NOW + timedelta(hours=1))
    assert len(data["news"]) == 1 and data["news"][0]["at"] == OLD
    assert data["news_checked"] == "2026-12-18T03:00:00Z"
    news.update_news(data, [], NOW + timedelta(days=8))
    assert data["news"] == [] and data["news_t"] is None


@pytest.mark.parametrize("invalid", [None, {}, {"news": "bad"}, {"news": [None, {"cat": "Earnings"}]}])
def test_no_usable_copy_does_not_forge_a_success(monkeypatch, invalid):
    monkeypatch.setattr(news, "_published", lambda _: invalid or {})
    data = {}
    news.update_news(data, [], NOW, published_url="https://kcxdt.github.io/updates.json")
    assert data["news"] == [] and data["news_t"] is None


def test_partial_failure_and_recovery_do_not_mix_categories():
    data = {"news": [row(), row("Earnings")], "news_t": OLD}
    news.update_news(data, [row(title="New markets")], NOW)
    assert {x["title"] for x in data["news"]} == {"Old news", "New markets"}
    assert [x["cat"] for x in data["news"] if x.get("saved")] == ["Earnings"]
    fresh = [row(c, "Fresh " + c) for c in news.CATEGORIES]
    news.update_news(data, fresh, NOW + timedelta(minutes=2))
    assert len(data["news"]) == 3 and not any(x.get("saved") for x in data["news"])


def test_refresh_keeps_previous_stamp_and_exports_check_time(tmp_path, monkeypatch):
    from kcdt import __main__ as site, refresh, premarket, nq
    from tests.test_build import _checked_build
    data, _ = _checked_build()
    data.update(news=[row()], news_t=OLD, etfs={"ok": True})
    monkeypatch.setattr(site, "OUT", tmp_path)
    monkeypatch.setattr(refresh, "OUT", tmp_path)
    monkeypatch.setattr(refresh, "economic_calendar", lambda **kwargs: [])
    monkeypatch.setattr(refresh, "headlines", lambda: [])
    monkeypatch.setattr(refresh, "update_news", lambda d, items: news.update_news(d, items, NOW))
    monkeypatch.setattr(premarket, "live_results", lambda *a: None)
    monkeypatch.setattr(nq, "update", lambda *a: None)
    site.write_page(data)
    refresh.main()
    read = lambda path: json.loads((tmp_path / path).read_text(encoding="utf-8"))
    saved, feed, version = read("data.json"), read("updates.json"), read("version.json")
    assert feed["news"] == saved["news"] and feed["news_t"] == version["news_t"] == OLD
    assert feed["news_checked"] == version["news_checked"] == "2026-12-18T02:00:00Z"
    assert next(c for c in saved["checks"] if c.get("k") == "news")["lv"] == 1
