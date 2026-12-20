"""python -m kcdt.refresh -> re-fetch the economic calendar and news into an already built site/.

The full build runs once after the US close; this runs a few times during the US day so releases
(08:30 / 10:00 New York, FOMC at 14:00) show their actual numbers the same evening in Hong Kong.
It also looks up today's earnings results (pre-market reporters in the morning, after-close ones in the
evening: the close build dispatches this run when it finishes), so the 盤前需知 page shows them that night."""
import json
import os
from pathlib import Path
import sys

import pandas as pd

from .__main__ import OUT, now_utc, write_page
from .checks import fund_stale, run as run_checks
from .compute import enrich_earnings
from .fetch import economic_calendar, headlines
from .news import official_update as update_news


def apply_live_results(data):
    live = data.get("earn_live") or {}
    if not live.get("d"):
        return
    reports = {r["s"]: r for r in live.get("rows", []) if r.get("rep") is not None}
    for row in data["stocks"]:
        report = reports.get(row["s"])
        if report and live["d"] >= (row.get("erep") or ""):
            if row.get("issuer", {}).get("date", live["d"]) < live["d"]:
                row.pop("issuer", None)
            row.pop("issuerPending", None)
            enrich_earnings(row, {"reported": live["d"], "report_session": report.get("tm")}, {})
            row["fst"] = fund_stale(row)


def collect(data):
    """The optional check runs alongside the feeds, never in the close workflow."""
    from concurrent.futures import ThreadPoolExecutor
    from .volume import review
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(review, data, pd.Timestamp.now(tz="America/New_York"))
        batch = collect_feeds(data)
        try:
            batch["volume"] = job.result()
        except Exception as exc:
            print("Follow-up volume review deferred:", type(exc).__name__)
        return batch


def collect_feeds(data):
    from .agency import save_calendar
    before = {key: data.get(key) for key in ("built", "asof", "econ_t", "econ_checked", "news_checked", "pm_t")}
    before["earn_t"] = (data.get("earn_live") or {}).get("t")
    before["nq"] = data.get("nq")
    econ = economic_calendar(agencies=True, releases=True, labels_file="cache/econ_labels.json", days_file="cache/econ_days.json",
                             prev=data.get("econ"))
    save_calendar(data, econ)
    update_news(data, headlines())
    try:
        from .premarket import live_results
        live = live_results(data, pd.Timestamp.now(tz="America/New_York"), data.get("earn_live"))
        if live is not None and (live["rows"] or not (data.get("earn_live") or {}).get("rows")):
            data["earn_live"] = live
    except Exception as e:  # results are a bonus; never lose the econ / news refresh over them
        print("live results failed:", e)
    from .nq import update as update_nq
    update_nq(data)
    return {"base": before, "feed": {k: data.get(k) for k in
            ("econ", "econ_t", "econ_checked", "econ_retained", "news", "news_t", "news_checked", "nq", "earn_live")}}


def merge_feed(data, batch):
    """Compare each feed with the base it was collected against, not job finish order."""
    base, feed = batch["base"], batch["feed"]
    if not base.get("built") or any(data.get(k) != base[k] for k in ("built", "asof")):
        return False
    from .volume import merge_review
    changed = merge_review(data, batch.get("volume"))
    for fields in (("econ", "econ_t", "econ_checked", "econ_retained"), ("news", "news_t", "news_checked")):
        check = fields[2]
        if check == "econ_checked" and any(data.get(k) != base[k] for k in ("econ_t", "pm_t")):
            continue
        if data.get(check) == base[check] and feed.get(check) and feed[check] > (data.get(check) or ""):
            data.update({k: feed[k] for k in fields})
            changed = True
    newer, old = feed.get("nq") or {}, data.get("nq") or {}
    if (newer.get("at") and (newer["at"] > old.get("at", "") or
            (old == (base.get("nq") or {}) and newer["at"] == old.get("at")
             and newer.get("revision", 0) > old.get("revision", 0)))):
        data["nq"] = newer
        changed = True
    live = feed.get("earn_live") or {}
    if live.get("t") and (data.get("earn_live") or {}).get("t") == base["earn_t"] and live["t"] > (base["earn_t"] or ""):
        data["earn_live"] = live
        changed = True
    return changed


def main(mode="inline", packet=None):
    data = json.loads((OUT / "data.json").read_text(encoding="utf-8"))
    if mode == "collect":
        packet.write_text(json.dumps(collect(data), ensure_ascii=False, allow_nan=False), encoding="utf-8")
        return
    if mode == "publish":
        ready = merge_feed(data, json.loads(packet.read_text(encoding="utf-8")))
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
                print("publish=" + str(ready).lower(), file=stream)
        if not ready:
            print("Snapshot changed during collection; keeping newer site.")
            return
    else:
        collect(data)
    apply_live_results(data)
    if not data.get("etfs"):  # the close build makes the ETF map; a site built before that feature gets it here
        try:
            from .etfs import etf_map
            data["etfs"] = etf_map([s["s"] for s in data["stocks"]], "cache/etfs.json")
        except Exception as e:
            print("ETF map failed:", e)
    try:
        # the page is rebuilt from today's template, so the stored checks must follow today's rules too: after a
        # rule change (12 Nov 2026, past-due dates) the page counted 6 while the checks from the close build said 15
        data["checks"] = run_checks(data)
    except Exception as e:
        print("checks failed, keeping the close build's:", e)
    write_page(data)
    print(f"refreshed: {len(data.get('econ') or [])} econ rows, {len(data.get('news') or [])} headlines")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    elif len(sys.argv) == 3 and sys.argv[1] in {"collect", "publish"}:
        main(sys.argv[1], Path(sys.argv[2]))
    else:
        raise SystemExit("Use python -m kcdt.refresh [collect|publish FILE]")
