"""Re-render the existing Pages site without downloading or rewriting price history."""
import json
import math
import os
from pathlib import Path
import sys

import pandas as pd
import requests

from .__main__ import MIN_COVERAGE, OUT, SITE, price_day, write_page
from .checks import run as run_checks
from .fetch import headlines
from .news import official_update as update_news
from .mkt import NY, close_minute, is_trading_day


def validate(data, live, now, require_current):
    day = data["asof"]
    expected = price_day(now)
    if not is_trading_day(day) or day > expected or (require_current and day != expected):
        raise ValueError(f"Refusing snapshot for {day}, expected {expected}")
    built = pd.Timestamp(data["built"])
    earliest = pd.Timestamp(day, tz=NY) + pd.Timedelta(minutes=close_minute(day) + 20)
    if pd.isna(built) or built.tz is None or not earliest <= built <= now:
        raise ValueError("Invalid close build time")
    # Cache keys can refer to a job which saved its files but never deployed.
    # Only the exact publicly deployed data may be rendered here.
    if data != live:
        raise ValueError("Cached data differs from the published site. Keep the existing deployment.")
    rows = data["stocks"]
    if len(rows) < 1000 or len({s["s"] for s in rows}) != len(rows):
        raise ValueError("Incomplete or duplicate stock directory")
    valid = sum(not s.get("fill") and isinstance(s.get("c"), (int, float))
                and 0 < s["c"] < math.inf for s in rows)
    if valid / len(rows) < MIN_COVERAGE:
        raise ValueError(f"Only {valid}/{len(rows)} valid closes in snapshot")


def check_files(root, data):
    def read(name):
        return json.loads((root / name).read_text(encoding="utf-8"))

    day = data["asof"]
    archive = read(f"h/{day}.json")
    if day not in read("h/index.json") or archive.get("d") != day or archive.get("built") != data["built"]:
        raise ValueError("Close history does not match the snapshot")
    pm = data.get("pm_d")
    if pm and (pm not in read("pm/index.json") or read(f"pm/{pm}.json").get("t") != data["pm_t"]):
        raise ValueError("Premarket report does not match the snapshot")
    charts = {p.stem for p in (root / "s").glob("*.json") if p.stat().st_size}
    if not all(s["s"] in charts for s in data["stocks"]):
        raise ValueError("Missing chart files in site cache")


def main(now=None):
    data = json.loads((OUT / "data.json").read_text(encoding="utf-8"))
    response = requests.get(SITE + "data.json", headers={"Cache-Control": "no-cache"}, timeout=30)
    response.raise_for_status()
    if now is None:
        now = pd.Timestamp.now(tz=NY)
    fallback = "--same-close" in sys.argv
    validate(data, response.json(), now, fallback)
    check_files(OUT, data)
    # A saved zero-item feed cannot recover by re-rendering alone. Never refresh
    # a same-close price fallback or change the original market timestamps.
    if not fallback and data.get("news") == []:
        update_news(data, headlines())
    data["checks"] = run_checks(data, now=now)
    write_page(data)
    label = "Daily update · 沿用同日已發布快照" if fallback else "只發布網站程式"
    message = f"{label}。收市日 {data['asof']}（美東），原有更新時間 {data['built']}。未重新取得收市價。"
    print(message)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as f:
            print(message, file=f)


if __name__ == "__main__":
    main()
