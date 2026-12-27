import json
import runpy
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
script = runpy.run_path(str(ROOT / "scripts/update-activity.py"))
fetch = script["fetch_activity"]


class ActivityTests(unittest.TestCase):
    def test_catalog_round_trip(self):
        readme = (ROOT / "README.md").read_text()
        rows = json.loads((ROOT / "data/activity.json").read_text())
        activity = {(r["owner"], r["repo"]): r for r in rows}
        self.assertEqual(script["collect_repos"](readme), sorted(activity))
        self.assertEqual(script["patch_readme"](readme, activity), readme)

    def test_only_tool_links_drive_activity(self):
        readme = """[Guide](https://github.com/docs/guide)
| Tool | Activity |
|---|---|
| [A](https://github.com/org/a) | [old](https://github.com/org/b/tags) |
"""
        self.assertEqual(script["collect_repos"](readme), [("org", "a")])
        with self.assertRaises(ValueError):
            script["collect_repos"](readme + "| malformed |\n")

    def test_tag_and_commit_fallbacks(self):
        for tag, kind in [("pkg/v1\tabc", "tag"), ("", "commit")]:
            api = Mock(side_effect=[
                (1, "", "HTTP 404"), (0, tag, ""), (0, "2026-01-02T00:00:00Z", "")
            ])
            with patch.dict(fetch.__globals__, gh_api=api):
                row = fetch("org", "repo")
            self.assertEqual((row["kind"], row["date"]), (kind, "2026-01-02"))
            if tag:
                self.assertEqual(api.call_args.args[0], "repos/org/repo/commits/abc")

    def test_rate_limit_does_not_trigger_fallback(self):
        api = Mock(return_value=(1, "", "HTTP 403"))
        with patch.dict(fetch.__globals__, gh_api=api), self.assertRaises(RuntimeError):
            fetch("org", "repo")
        api.assert_called_once()
