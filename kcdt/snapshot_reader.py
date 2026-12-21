"""Read versioned Pages snapshots without mixing edge caches across deployments."""
import json
import os
from pathlib import Path
import time
from urllib.parse import urljoin

import requests


def matches(version, payload):
    if not isinstance(version, dict) or not isinstance(payload, dict) or not version.get("built"):
        return False
    keys = ("built", "econ_t", "econ_checked", "econ_retained", "news_t", "news_checked", "pm_t")
    if any(version.get(k) != payload.get(k) for k in keys):
        return False
    review = payload.get("volumeReview") or {}
    live = payload.get("earn_live") or {}
    if not isinstance(review, dict) or not isinstance(live, dict) or not isinstance(review.get("checked", []), list):
        return False
    if "review_n" in version and version["review_n"] != len(review.get("checked", [])):
        return False
    if "earn_t" in version and version["earn_t"] != live.get("t"):
        return False
    nq = payload.get("nq") or {}
    return (isinstance(nq, dict) and version.get("nq_t") == nq.get("at")
            and version.get("nq_rev", 0) == nq.get("revision", 0))


def published(url, *, timeout=(3, 6), expected=None):
    """On disagreement, retry with fresh cache keys and a different encoding variant."""
    if root := os.environ.get("KCDT_SNAPSHOT"):
        # Private workflows restore the previous release before generating new files.
        # Never fetch a decommissioned public hostname on a cache error.
        filename = url.rsplit("/", 1)[-1]
        if filename not in {"data.json", "updates.json"}:
            raise ValueError("Unexpected snapshot file")
        version = json.loads((Path(root) / "version.json").read_text(encoding="utf-8"))
        data = json.loads((Path(root) / filename).read_text(encoding="utf-8"))
        if not matches(version, data) or (expected is not None and data != expected):
            raise ValueError("Private snapshot did not match the saved release")
        return data
    manifest = urljoin(url, "version.json")
    for attempt in range(3):
        if attempt:
            time.sleep(attempt)
        headers = {"Cache-Control": "no-cache"}
        if attempt != 1:
            headers["Accept-Encoding"] = "identity"
        params = {"snapshot": str(time.time_ns())}

        def read(path):
            response = requests.get(path, headers=headers, timeout=timeout, params=params)
            response.raise_for_status()
            return response.json()

        try:
            version = read(manifest)
            data = read(url)
            if matches(version, data) and (expected is None or data == expected):
                return data
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
    raise ValueError("Published snapshot did not match the deployment after retries")
