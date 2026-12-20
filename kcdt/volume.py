"""Read-only follow-up on the close, outside the Daily update critical path."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import math
import time
from zoneinfo import ZoneInfo

import requests

from .mkt import NY, close_minute, close_due, is_trading_day

ZONE = ZoneInfo(NY)


def daily_match(row, day, fetch=requests.get):
    """A second daily chart reading confirms stability, not an exchange-certified volume."""
    symbol = row["s"]
    response = fetch("https://query1.finance.yahoo.com/v8/finance/chart/" + requests.utils.quote(symbol, safe=""),
                     params={"range": "5d", "interval": "1d"}, headers={"User-Agent": "Mozilla/5.0"},
                     timeout=(2, 3))
    response.raise_for_status()
    chart = response.json()["chart"]["result"][0]
    if chart["meta"]["symbol"] != symbol or chart["meta"].get("dataGranularity") != "1d":
        return False
    dates = [datetime.fromtimestamp(ts, ZONE).date().isoformat() for ts in chart["timestamp"]]
    if dates.count(day) != 1:
        return False
    i = dates.index(day)
    bar = chart["indicators"]["quote"][0]
    close, volume = bar["close"][i], bar["volume"][i]
    return (type(volume) is int and volume == row["vol"] and volume > 0 and
            math.isfinite(close) and close > 0 and abs(close - row["c"]) < .005)


def review(data, now, check=None, limit=120):
    from .__main__ import pass_kc
    day = data["asof"]
    local = now.astimezone(ZONE)
    today = local.date().isoformat()
    minute = local.hour * 60 + local.minute
    if day != close_due(local) or not is_trading_day(day):
        return None
    if ((day == today and minute < close_minute(day) + 45) or
            (day != today and is_trading_day(today) and minute >= 570)):
        return None
    old = data.get("volumeReview") or {}
    seen = set(old.get("checked", []))

    def priority(r):
        kc = all(k in r for k in ('d50', 'x50', 'c')) and pass_kc(r)
        return not r.get("ndx"), not kc, (r.get("rvol") or 0) < 2, -(r.get("vol") or 0), r["s"]

    todo = sorted((r for r in data["stocks"] if r.get("volumeProvisional") and
                   (r.get("vol") or 0) > 0 and not r.get("fill") and r["s"] not in seen), key=priority)
    if not todo:
        return None
    checked, matched = [], []
    until = time.monotonic() + 24
    # Reuse one HTTP connection per worker. Keep the existing deadline and concurrency.
    from contextlib import ExitStack
    from functools import partial
    with ExitStack() as sessions, ThreadPoolExecutor(3) as pool:
        readers = [check or partial(daily_match, fetch=sessions.enter_context(requests.Session()).get)
                   for _ in range(3)]
        for i in range(0, min(len(todo), limit), 3):
            if time.monotonic() >= until:
                break
            previous = len(checked)
            pending = [(row, pool.submit(read, row, day)) for row, read in zip(todo[i:min(i+3, limit)], readers)]
            for row, job in pending:
                try:
                    same = job.result()
                except (requests.RequestException, LookupError, TypeError, ValueError, OverflowError, OSError):
                    continue
                checked.append(row["s"])
                if same:
                    matched.append(row["s"])
            if len(checked) == previous:
                break
            time.sleep(.35)
    if checked:
        return {"checked": checked, "matched": matched}


def merge_review(data, delta):
    # merge_feed already checks day and close build. Never rewrite a price, signal or history.
    if not delta:
        return False
    old = data.get("volumeReview") or {}
    eligible = {s["s"] for s in data["stocks"] if s.get("volumeProvisional") and (s.get("vol") or 0) > 0}
    added = eligible.intersection(delta["checked"]) - set(old.get("checked", []))
    if not added:
        return False
    data["volumeReview"] = dict(checked=sorted(added.union(old.get("checked", []))),
                                matched=sorted(added.intersection(delta["matched"]).union(old.get("matched", []))))
    return True
