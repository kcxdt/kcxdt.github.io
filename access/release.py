"""Check the exact static payload before touching the existing Access Worker."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID

import requests

from kcdt import __main__ as site, republish, snapshot_reader

WORKER = "kcdt-access-preview"
CONFIG = "access/wrangler.private.json"
ROOT = {"data.json", "index.html", "stocks.js", "updates.json", "version.json", "icon-180.png",
        "icon-192.png", "icon-512.png", "og.png", "market-widgets.js", "xlsx.full.min.js", "manifest.webmanifest"}
ASSET = re.compile(r"(?:s/[A-Za-z0-9.^=-]{1,24}|(?:pm|h)/(?:index|20\d\d-\d\d-\d\d))\.json")
REQUIRED = {"PREVIEW_HOST", "TEAM_DOMAIN", "ACCESS_AUD", "ALLOWED_EMAILS"}


def validate(root):
    paths = set()
    if root.is_symlink():
        raise ValueError("Unexpected asset root")
    for p in root.rglob("*"):
        key = p.relative_to(root).as_posix()
        if p.is_symlink() or (p.is_dir() and key not in {"s", "h", "pm"}):
            raise ValueError("Unexpected link or directory")
        if p.is_dir():
            continue
        if (key not in ROOT and not ASSET.fullmatch(key)) or not p.is_file() or not 0 < p.stat().st_size < 25 * 1024**2:
            raise ValueError("Unexpected, empty or oversized private asset")
        paths.add(key)
    if not ROOT <= paths or len(paths) > 20000:
        raise ValueError("Invalid asset inventory")

    def read(name):
        return json.loads((root / name).read_text(encoding="utf-8"))

    data, version, feed = map(read, ["data.json", "version.json", "updates.json"])
    if not all(snapshot_reader.matches(version, part) for part in (data, feed)):
        raise ValueError("Mixed site releases")
    for key in ("news", "econ", "nq", "volumeReview", "earn_live", "checks"):
        if data.get(key) != feed.get(key):
            raise ValueError("Mixed feed content")
    republish.check_files(root, data)
    symbols = {row["s"] for row in data["stocks"]}
    if len(symbols) != len(data["stocks"]) or len(symbols) < 1000:
        raise ValueError("Incomplete stock directory")
    for symbol in symbols:
        if not re.fullmatch(r"[A-Za-z0-9.^=-]{1,24}", symbol) or read(f"s/{symbol}.json").get("s") != symbol:
            raise ValueError("Incorrect stock file")
    for group, last in (("h", data["asof"]), ("pm", data["pm_d"])):
        days = read(f"{group}/index.json")
        if not days or days != sorted(set(days)) or days[-1] != last:
            raise ValueError("Inconsistent archive index")
        for day in days:
            if not re.fullmatch(r"20\d\d-\d\d-\d\d", day) or read(f"{group}/{day}.json").get("d") != day:
                raise ValueError("Missing or mislabeled archive")
    html = (root / "index.html").read_text(encoding="utf-8")
    if (html.count("const ACCESS_PREVIEW=false;") != 1 or html.count("const ACCESS_USER_HASH='';") != 1
            or html.count("const ACCESS_SYNC_HASH='';") != 1
            or html != site.render(data) or (root / "stocks.js").read_text(encoding="utf-8") != site.pack_stocks(data)):
        raise ValueError("Page does not match this version of KCDT")
    print(f"Checked {len(paths)} assets, {len(symbols)} stocks, close {data['asof']}, brief {data['pm_d']}")
    return data


def check_bindings(version, sync):
    bindings = {b["name"]: b for b in version["resources"]["bindings"]}
    if not REQUIRED <= bindings.keys():
        raise ValueError("Access configuration missing from candidate")
    if bindings.get("ASSETS", {}).get("type") != "assets" or bindings.get("KCDT_QUOTES", {}).get("service") != "kcdt-timer":
        raise ValueError("Missing private assets or quotes service")
    if bindings.get("KCDT_SYNC", {}).get("text") != sync or (sync == "test" and "SYNC_TEST_EMAIL" not in bindings):
        raise ValueError("Unexpected cloud write settings")


def cf_get(path):
    account = os.environ["CLOUDFLARE_ACCOUNT_ID"]
    if not re.fullmatch("[0-9a-f]{32}", account) or not os.environ.get("CLOUDFLARE_API_TOKEN"):
        raise ValueError("Missing deployment credentials")
    response = requests.get(f"https://api.cloudflare.com/client/v4/accounts/{account}/workers/scripts/{WORKER}/{path}",
                            headers={"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"]},
                            allow_redirects=False, timeout=20)
    if response.status_code != 200 or not response.json().get("success"):
        raise RuntimeError(f"Could not verify Worker metadata ({response.status_code})")
    return response.json()["result"]


def active():
    latest = max(cf_get("deployments")["deployments"], key=lambda d: d["created_on"])
    versions = latest["versions"]
    if len(versions) != 1 or versions[0]["percentage"] != 100:
        raise RuntimeError("Unexpected traffic split, keep current deployment")
    return str(UUID(versions[0]["version_id"]))


def release(mode):
    data = validate(Path("site"))
    if mode == "check":
        return
    if (os.getenv("GITHUB_REPOSITORY") != "kcxdt/kcxdt.github.io" or os.getenv("GITHUB_REF") != "refs/heads/main"
            or os.getenv("GITHUB_EVENT_NAME") not in {"schedule", "workflow_dispatch", "workflow_run", "push"}
            or mode not in {"shadow", "private"} or mode != os.getenv("KCDT_DELIVERY")
            or os.getenv("PRIVATE_REPO") != ("true" if mode == "private" else "false")):
        raise ValueError("Release not enabled for this branch and visibility")
    sync = os.getenv("KCDT_SYNC") or "readonly"
    if sync not in {"readonly", "test", "enabled"} or (sync == "enabled" and mode != "private"):
        raise ValueError("Cloud writes unavailable in this mode")
    if mode == "shadow":
        snapshot_reader.published(site.SITE + "data.json", expected=data, timeout=(5, 25))
    previous = active()
    print("Current Worker version for rollback:", previous, flush=True)
    manifest = Path(os.environ["RUNNER_TEMP"]) / "kcdt-upload.jsonl"
    if manifest.exists():
        raise ValueError("Reused upload result")
    cli = ["access/node_modules/.bin/wrangler", "versions"]
    subprocess.run([*cli, "upload", "--config", CONFIG, "--keep-vars", "--var", "KCDT_SYNC:" + sync],
                   env={**os.environ, "WRANGLER_OUTPUT_FILE_PATH": str(manifest)}, check=True)
    outputs = [json.loads(line) for line in manifest.read_text().splitlines() if line.strip()]
    candidate, = [r for r in outputs if r.get("type") == "version-upload" and r.get("worker_name") == WORKER]
    version = str(UUID(candidate["version_id"]))
    check_bindings(cf_get("versions/" + version), sync)
    if active() != previous:
        raise RuntimeError("Concurrent Worker edit detected, stopping")
    subprocess.run([*cli, "deploy", version + "@100%", "--config", CONFIG, "--yes"], check=True)
    if active() != version:
        raise RuntimeError("Worker version activation not confirmed")
    print("Activated", version, "on", WORKER, "with sync mode", sync)


if __name__ == "__main__":
    release(sys.argv[1])
