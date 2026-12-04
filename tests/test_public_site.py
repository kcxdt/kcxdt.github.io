import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from kcdt.public_site import build, releases


class PublicPages(unittest.TestCase):
    def test_artifact_contains_only_allowed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data.json").write_text("old snapshot")
            out = root / "pages"
            build(out, {"publicSources": True, "directory": {}, "releases": [], "series": []})
            self.assertEqual({p.name for p in out.iterdir()}, {
                "index.html", "icon-192.png", "public-views.js", "xlsx.full.min.js", "sheetjs-license.txt"})
            with self.assertRaises(FileExistsError):
                build(out, {})

    def test_disallow_legacy_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                build(Path(tmp) / "pages", {"publicSources": True, "directory": {},
                      "series": [], "releases": [], "stocks": [{"c": 123}]})

    def test_schedule_uses_exchange_timezone(self):
        sample = "BEGIN:VEVENT\nSUMMARY:Consumer Price Index\nDTSTART;TZID=America/New_York:20261210T083000\nEND:VEVENT"
        events = releases(sample, datetime(2026, 12, 4, tzinfo=timezone.utc))
        self.assertEqual(events[0]["at"], "2026-12-10T08:30:00-05:00")
