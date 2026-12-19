"""Read the public snapshot once. Never touch Pages or use a production Actions cache."""
import json
import os
from pathlib import Path
from time import monotonic

import requests

from kcdt import refresh


def check():
    from kcdt import __main__ as site
    start = monotonic()
    response = requests.get("https://kcxdt.github.io/data.json", timeout=(5, 25))
    response.raise_for_status()
    snapshot = response.json()
    stocks = [s["s"] for s in snapshot["stocks"]]
    assert len(stocks) > 1000 and len(stocks) == len(set(stocks))
    scratch = Path(os.environ["RUNNER_TEMP"]) / "independent-feed-check"
    scratch.mkdir()
    os.chdir(scratch)
    Path("cache").mkdir()
    site.OUT = refresh.OUT = scratch / "site"
    site.OUT.mkdir()
    page = site.OUT / "data.json"
    page.write_bytes(response.content)
    packet = scratch / "feed.json"
    refresh.main("collect", packet)
    assert page.read_bytes() == response.content
    delta = json.loads(packet.read_text(encoding="utf-8"))
    assert not refresh.merge_feed(dict(snapshot, built="other build"), delta)
    refresh.main("publish", packet)
    new = json.loads(page.read_text(encoding="utf-8"))
    assert new["built"] == snapshot["built"] and new["asof"] == snapshot["asof"]
    assert [s["s"] for s in new["stocks"]] == stocks
    assert not refresh.merge_feed(new, delta)
    assert new.get("econ_checked") and new.get("news_checked")
    assert (site.OUT / "index.html").is_file() and (site.OUT / "stocks.js").is_file()
    from collections import Counter
    print("Verified NQ", (new.get("nq") or {}).get("day"), (new.get("nq") or {}).get("gaps"))
    print("Verified NQ range", (new.get("nq") or {}).get("overnight"))
    print("Verified actuals", Counter(r.get("official") for r in new["econ"] if r.get("a")))
    print("Verified outstanding", [r["e"] for r in new["econ"] if r.get("d") in
                                   ("2026-12-17", "2026-12-18") and not r.get("a")])
    print("Verified isolated refresh", len(stocks), "symbols,", len(new.get("econ") or []),
          "calendar rows,", len(new.get("news") or []), "news items,", round(monotonic() - start, 1), "seconds")


if __name__ == "__main__":
    check()
