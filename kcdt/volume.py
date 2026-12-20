"""Read-only follow-up on the close, outside the Daily update critical path."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import math
import time
from zoneinfo import ZoneInfo

import requests

from .mkt import NY, close_minute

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


def review(data, now, check=daily_match, limit=60):
    from .__main__ import pass_kc
    day = data["asof"]
    local = now.astimezone(ZONE)
    if day != local.date().isoformat() or local.hour * 60 + local.minute < close_minute(day) + 45:
        return None
    old = data.get("volumeReview") or {}
    seen = set(old.get("checked", []))

    def priority(r):
        return not r.get("ndx"), not pass_kc(r), (r.get("rvol") or 0) < 2, -(r.get("vol") or 0), r["s"]

    todo = sorted((r for r in data["stocks"] if r.get("volumeProvisional") and
                   (r.get("vol") or 0) > 0 and not r.get("fill") and r["s"] not in seen), key=priority)
    checked, matched = [], []
    until = time.monotonic() + 24
    with ThreadPoolExecutor(3) as pool:
        for i in range(0, min(len(todo), limit), 3):
            if time.monotonic() >= until:
                break
            pending = [(row, pool.submit(check, row, day)) for row in todo[i:min(i+3, limit)]]
            for row, job in pending:
                try:
                    same = job.result()
                except (requests.RequestException, LookupError, TypeError, ValueError, OverflowError, OSError):
                    continue
                checked.append(row["s"])
                if same:
                    matched.append(row["s"])
            if not checked:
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
