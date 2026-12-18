"""Keep the latest successful news per channel, independently of the close snapshot."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import time
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import requests


CATEGORIES = ("Markets", "Earnings", "Technology")
BACKUPS = {
    "Markets": (("fed", "Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml"),
                ("fed", "Federal Reserve", "https://www.federalreserve.gov/feeds/speeches.xml")),
    "Technology": (("nvidia", "NVIDIA", "https://nvidianews.nvidia.com/releases.xml"),
                   ("amd", "AMD", "https://ir.amd.com/news-events/press-releases/rss")),
}
DOMAINS = {"bea": "bea.gov", "nasdaq": "nasdaq.com", "fed": "federalreserve.gov", "nvidia": "nvidia.com",
           "amd": "amd.com", "edgar": "sec.gov"}
WINDOW = timedelta(days=7)


def _link(url, provider):
    if not isinstance(url, str) or any(c in url for c in '\\<>"\r\n\t'):
        return False
    try:
        parts = urlsplit(url)
        host, domain = parts.hostname or "", DOMAINS.get(provider)
        return bool(domain and parts.scheme == "https" and not parts.username and not parts.password
                    and (host == domain or host.endswith("." + domain)))
    except ValueError:
        return False


def _recent(stamp, now):
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return now - WINDOW <= when <= now
    except (ValueError, AttributeError, TypeError, OverflowError):
        return False


def _unique(rows):
    titles, links, result = set(), set(), []
    for item in sorted(rows, key=lambda x: x["t"], reverse=True):
        key = " ".join(item["title"].casefold().split())
        link = item["link"].split("#")[0]
        if key not in titles and link not in links:
            titles.add(key)
            links.add(link)
            result.append(item)
    return result


def _channel(cat, provider, label, url, headers, now):
    for attempt in range(2 if provider == "nasdaq" else 1):
        try:
            response = requests.get(url, headers=headers, timeout=(3, 5))
            response.raise_for_status()
            root = ET.fromstring(response.content)
            rows = []
            for item in root.findall(".//{*}item"):
                title = (item.findtext("{*}title") or "").strip()
                link = (item.findtext("{*}link") or "").strip()
                if not title or "transcript" in title.lower() or not _link(link, provider):
                    continue
                try:
                    when = parsedate_to_datetime(item.findtext("{*}pubDate") or "")
                    if when.tzinfo is None:
                        continue
                    stamp = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                except (ValueError, TypeError, OverflowError):
                    continue
                if not _recent(stamp, now):
                    continue
                creator = (item.findtext("{http://purl.org/dc/elements/1.1/}creator") or "").strip()
                rows.append(dict(t=stamp, title=title, link=link, cat=cat, via=provider,
                                 src=creator if provider == "nasdaq" and creator else label))
            if rows:
                return rows
            print(f"news {label}/{cat}: no recent usable items")
        except (requests.RequestException, ET.ParseError, ValueError, LookupError) as err:
            print(f"news {label}/{cat}: {err}")
            if isinstance(err, requests.HTTPError) and err.response is not None and 400 <= err.response.status_code < 500:
                break
        if provider == "nasdaq" and not attempt:
            time.sleep(0.5)
    return []


def fetch_feeds(headers, feeds=CATEGORIES, n=60, now=None):
    now = now or datetime.now(timezone.utc)
    with ThreadPoolExecutor(max_workers=4) as pool:
        primary = {c: pool.submit(_channel, c, "nasdaq", "Nasdaq",
                                  f"https://www.nasdaq.com/feed/rssoutbound?category={c}", headers, now)
                   for c in feeds}
        rows = [item for future in primary.values() for item in future.result()]
        missing = set(feeds) - {r["cat"] for r in rows}
        backup_headers = {"User-Agent": "KCDT research https://github.com/kcxdt/kcxdt.github.io"}
        fallback = [pool.submit(_channel, c, key, name, url, backup_headers, now)
                    for c in feeds if c in missing for key, name, url in BACKUPS.get(c, ())]
        for future in fallback:
            rows.extend(future.result())
    return _unique(rows)[:n]


def official_feeds(feeds=CATEGORIES, n=60, now=None):
    """Only official public releases enter the native feed. Widgets stay isolated."""
    now = now or datetime.now(timezone.utc)
    sources = (*BACKUPS["Markets"], ("bea", "BEA", "https://apps.bea.gov/rss/rss.xml"))
    if "Markets" not in feeds:
        return []
    headers = {"User-Agent": "KCDT research https://github.com/kcxdt/kcxdt.github.io"}
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(_channel, "Markets", key, label, url, headers, now)
                for key, label, url in sources]
        return _unique(item for job in jobs for item in job.result())[:n]


def _filings(data, now, *, tag_tech=False):
    # These are dated report links already verified by the quarterly pipeline, not timestamped RSS items.
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    for s in data.get("stocks", []):
        if tag_tech and s.get("sec") == "Technology":
            for item in s.get("secReports", []):
                link = item.get("link")
                try:
                    filed = date.fromisoformat(item.get("day"))
                except (ValueError, TypeError):
                    continue
                if (today - WINDOW < filed <= today and _link(link, "edgar")
                        and urlsplit(link).path.startswith("/Archives/edgar/data/")):
                    yield dict(t=filed.isoformat(), cat="Technology", src="SEC EDGAR", via="edgar", link=link,
                               title=f"{s['s']} · 8-K 公司公告（{filed}）", form="8-K")
        quarter = s.get("secQuarter") or {}
        try:
            day = date.fromisoformat(s.get("erep"))
            end = date.fromisoformat(quarter.get("end"))
        except (TypeError, ValueError):
            continue
        if not today - WINDOW < day <= today or not 0 <= (day - end).days <= 105:
            continue
        for metric in (quarter.get("metrics") or {}).values():
            link = metric.get("url")
            if _link(link, "edgar") and urlsplit(link).path.startswith("/Archives/edgar/data/"):
                item = dict(t=day.isoformat(), cat="Earnings", src="SEC EDGAR", via="edgar", link=link,
                           title=f"{s['s']} · 業績文件（季度截至 {end}）")
                if tag_tech and s.get("sec") == "Technology":
                    item["tech"] = True
                yield item
                break


def _published(url):
    try:
        r = requests.get(url, timeout=(3, 5))
        r.raise_for_status()
        previous = r.json()
        if isinstance(previous, dict):
            return previous
    except (requests.RequestException, ValueError) as err:
        print("news: previous published feed unavailable", err)
    return {}


def official_update(data, rows, now=None, published_url=None):
    return update_news(data, rows, now, published_url, official=True)


def update_news(data, rows, now=None, published_url=None, *, official=False):
    now = now or datetime.now(timezone.utc)
    checked = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if official:
        rows = [r for r in rows if r.get("via") in {"fed", "bea"}]
    primary = {r["cat"] for r in rows if r["via"] == "nasdaq"}
    missing = set(CATEGORIES) - primary
    fresh = {r["via"] for r in rows}
    needs_previous = bool({"fed", "bea"} - fresh) if official else bool(missing)
    previous = _published(published_url) if needs_previous and published_url else data
    merged = [dict(r, at=checked) for r in rows]
    if "Earnings" in missing:
        for filing in _filings(data, now, tag_tech=official):
            merged.append(dict(filing, at=data.get("built") or checked))
    old = previous.get("news")
    for item in old if isinstance(old, list) else []:
        if not isinstance(item, dict) or item.get("cat") not in missing:
            continue
        at = item.get("at") or previous.get("news_t")
        via = item.get("via", "nasdaq")
        if official and (via not in {"fed", "bea"} or via in fresh):
            continue
        title = item.get("title")
        if (via == "edgar" or not isinstance(title, str) or not title.strip() or "transcript" in title.lower()
                or not _link(item.get("link"), via) or not _recent(at, now) or not _recent(item.get("t"), now)):
            continue
        merged.append(dict(item, via=via, at=at, saved=True))
    # Bound each channel so a busy feed cannot fill every slot.
    result = _unique(merged)
    data["news"] = []
    counts = dict.fromkeys(CATEGORIES, 0)
    for row in result:
        if counts[row["cat"]] < 20:
            counts[row["cat"]] += 1
            data["news"].append(row)
    data["news_t"] = max((r["at"] for r in data["news"]), default=None,
                         key=lambda t: datetime.fromisoformat(t.replace("Z", "+00:00")))
    data["news_checked"] = checked
    print("news by channel:", counts, "official" if official else sorted(missing),
          "kept:", sum(bool(r.get("saved")) for r in data["news"]))
    return data["news"]
