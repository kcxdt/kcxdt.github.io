import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from access import release
from kcdt import snapshot_reader


def test_private_snapshot_mismatch_and_missing_files_never_contact_pages(monkeypatch, tmp_path):
    monkeypatch.setenv("KCDT_SNAPSHOT", str(tmp_path))
    monkeypatch.setattr(snapshot_reader.requests, "get", lambda *a, **k: pytest.fail("public request"))
    version = {"built": "now"}
    (tmp_path / "version.json").write_text(json.dumps(version))
    for name in ("data.json", "updates.json"):
        url = "https://kcxdt.github.io/" + name
        with pytest.raises(FileNotFoundError):
            snapshot_reader.published(url)
        (tmp_path / name).write_text(json.dumps(version))
        assert snapshot_reader.published(url, expected=version) == version
        with pytest.raises(ValueError):
            snapshot_reader.published(url, expected={"built": "other"})
        (tmp_path / name).write_text('{"built":"older"}')
        with pytest.raises(ValueError):
            snapshot_reader.published(url)


def test_private_config_cannot_serve_files_before_access():
    cfg = json.loads(Path(release.CONFIG).read_text())
    assert cfg["name"] == "kcdt-access-preview" and cfg["main"] == "worker.mjs"
    assert cfg["keep_vars"] and not cfg["preview_urls"] and "routes" not in cfg
    assert cfg["assets"] == {"run_worker_first": True, "directory": "../site",
                            "binding": "ASSETS", "html_handling": "none", "not_found_handling": "none"}
    assert cfg["services"] == [{"binding": "KCDT_QUOTES", "service": "kcdt-timer"}]


def test_repository_vars_are_passed_from_workflows_only():
    assert "vars." not in Path(".github/actions/kcdt-access/action.yml").read_text(encoding="utf-8")
    for name in ("access-shadow", "daily", "premarket", "econ", "publish"):
        workflow = Path(f".github/workflows/{name}.yml").read_text(encoding="utf-8")
        for variable in ("KCDT_DELIVERY", "KCDT_SYNC"):
            assert variable + ": ${{ vars." + variable + " }}" in workflow


def test_no_unexpected_files_or_credentials_in_assets(tmp_path):
    (tmp_path / ".env").write_text("no secrets")
    with pytest.raises(ValueError, match="Unexpected"):
        release.validate(tmp_path)


def candidate(sync):
    return {"resources": {"bindings": [{"name": key} for key in release.REQUIRED] + [
        {"name": "ASSETS", "type": "assets"}, {"name": "KCDT_QUOTES", "type": "service", "service": "kcdt-timer"},
        {"name": "KCDT_SYNC", "type": "plain_text", "text": sync}]}}


@pytest.mark.parametrize("missing", [*release.REQUIRED, "ASSETS", "KCDT_QUOTES", "KCDT_SYNC"])
def test_candidate_must_keep_all_bindings(missing):
    info = candidate("readonly")
    bindings = info["resources"]["bindings"]
    bindings[:] = [b for b in bindings if b["name"] != missing]
    with pytest.raises(ValueError):
        release.check_bindings(info, "readonly")


def test_no_implicit_sync_grant():
    with pytest.raises(ValueError):
        release.check_bindings(candidate("enabled"), "readonly")
    with pytest.raises(ValueError):
        release.check_bindings(candidate("test"), "test")


@pytest.fixture
def preview(monkeypatch, tmp_path):
    for k, v in {"GITHUB_REPOSITORY": "kcxdt/kcxdt.github.io", "GITHUB_REF": "refs/heads/main",
                 "GITHUB_EVENT_NAME": "workflow_run", "KCDT_DELIVERY": "shadow", "PRIVATE_REPO": "false",
                 "RUNNER_TEMP": str(tmp_path), "KCDT_SYNC": ""}.items():
        monkeypatch.setenv(k, v)
    calls = []
    uid = "00000000-0000-4000-8000-000000000001"

    def run(args, **kwargs):
        assert args[:2] == ["access/node_modules/.bin/wrangler", "versions"]
        calls.append(args[2])
        if args[2] == "upload":
            manifest = Path(kwargs["env"]["WRANGLER_OUTPUT_FILE_PATH"])
            manifest.write_text(json.dumps({"type": "version-upload", "worker_name": release.WORKER, "version_id": uid}))
        else:
            assert args[3] == uid + "@100%"

    monkeypatch.setattr(release, "validate", lambda p: {"built": "test"})
    monkeypatch.setattr(release, "active", lambda: uid if "deploy" in calls else "previous")
    monkeypatch.setattr(release, "cf_get", lambda path: candidate("readonly"))
    monkeypatch.setattr(release.subprocess, "run", run)
    monkeypatch.setattr(snapshot_reader, "published", lambda *a, **k: calls.append("public comparison"))
    return SimpleNamespace(calls=calls)


@pytest.mark.parametrize("name,value", [("GITHUB_REF", "refs/heads/dev"), ("GITHUB_EVENT_NAME", "pull_request"),
    ("GITHUB_REPOSITORY", "other/fork"), ("KCDT_DELIVERY", ""), ("PRIVATE_REPO", "true"), ("KCDT_SYNC", "enabled")])
def test_unapproved_publish_never_uploads(preview, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        release.release("shadow")
    assert preview.calls == []


def test_shadow_checks_live_data_first(preview):
    release.release("shadow")
    assert preview.calls == ["public comparison", "upload", "deploy"]


def test_private_never_needs_pages(preview, monkeypatch):
    monkeypatch.setenv("KCDT_DELIVERY", "private")
    monkeypatch.setenv("PRIVATE_REPO", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    release.release("private")
    assert preview.calls == ["upload", "deploy"]


def test_concurrent_edit_prevents_activation(preview, monkeypatch):
    actual = iter(["previous", "new"])
    monkeypatch.setattr(release, "active", lambda: next(actual))
    with pytest.raises(RuntimeError, match="Concurrent"):
        release.release("shadow")
    assert "deploy" not in preview.calls
