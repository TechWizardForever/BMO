"""A project file's history from BMO's snapshots (2026-12-12)."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import file_history
from systems.projects import ProjectManager


@unittest.skipUnless(shutil.which("git"), "git isn't installed here")
class History(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        self.slug = self.pm.create_project("Heat Pump")["slug"]
        self.ws = self.pm._workspace(self.slug)
        self.pm.ensure_git(self.slug)
        self.plan = self.ws / "plan.md"
        for when, text in ((datetime(2026, 12, 10, 9), "# Plan\n- size it\n"),
                           (datetime(2026, 12, 11, 9), "# Plan\n- size it\n- pick ducts\n"),
                           (datetime(2026, 12, 12, 9), "# Plan\n- size it 5 ton\n- pick ducts\n- wire it\n")):
            self.plan.write_text(text)
            env = dict(os.environ, GIT_AUTHOR_DATE=when.isoformat(), GIT_COMMITTER_DATE=when.isoformat())
            subprocess.run(["git", "add", "-A"], cwd=self.ws, check=True, env=env)
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", f"Bemo: {when.day}"],
                           cwd=self.ws, check=True, env=env)
        (self.ws / "notes.md").write_text("notes\n")

    def test_finding_the_file_by_what_was_said(self):
        for said in ("plan.md", "plan dot md", "the plan", "plan"):
            self.assertEqual(file_history.find_file(self.pm, self.slug, said), "plan.md", said)
        self.assertIsNone(file_history.find_file(self.pm, self.slug, "spaceship"))

    def test_what_changed_today(self):
        changes = file_history.changes_since(self.pm, self.slug, "plan.md", datetime(2026, 12, 12).date())
        self.assertEqual((changes["added"], changes["removed"]), (2, 1))
        said = file_history.spoken_changes("plan.md", "today", changes)
        self.assertTrue(said.startswith("plan.md today: 2 lines added and 1 removed. added: - size it 5 ton"), said)

    def test_history_and_putting_back(self):
        rows = file_history.versions(self.pm, self.slug, "plan.md")
        self.assertEqual(len(rows), 3)
        self.assertEqual(file_history.spoken_history("plan.md", rows, datetime(2026, 12, 12, 12)),
                         "plan.md has 3 saved versions, from today, yesterday and December 10th.")  # days, not save notes
        today = datetime(2026, 12, 12).date()  # a Saturday
        self.assertEqual(file_history.restore_day("yesterday", today), today)  # as it was at the end of yesterday
        self.assertEqual(file_history.restore_day("this morning", today), today)
        self.assertEqual(file_history.restore_day("last week", today), datetime(2026, 12, 7).date())
        result = file_history.restore(self.pm, self.slug, "plan.md", datetime(2026, 12, 12).date())
        self.assertTrue(result["ok"])
        self.assertEqual(self.plan.read_text(), "# Plan\n- size it\n- pick ducts\n")
        last = self.pm._git(self.slug, "log", "-1", "--pretty=%s").stdout.strip()
        self.assertTrue(last.startswith("Bemo: put back plan.md"))
        self.assertTrue(self.pm.undo_last_bemo_change()["ok"])  # and it can be undone
        self.assertIn("wire it", self.plan.read_text())


if __name__ == "__main__":
    unittest.main()
