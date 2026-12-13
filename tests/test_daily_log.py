"""A day's work, from the work log, the facts and the files (2026-12-12)."""
from datetime import date, datetime
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import daily_log, worklog
from systems.projects import ProjectManager

TODAY = date(2026, 12, 12)  # a Saturday


def manager():
    root = Path(tempfile.mkdtemp())
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0, auto_git=False)


def old(path):
    stamp = datetime(2026, 12, 1).timestamp()
    os.utime(path, (stamp, stamp))


class Days(unittest.TestCase):
    def test_the_days_asked_for(self):
        for said, want in (("what did we do today", (TODAY, TODAY, "today")),
                           ("what did I work on yesterday", (date(2026, 12, 11), date(2026, 12, 11), "yesterday")),
                           ("what did we do this week", (date(2026, 12, 7), TODAY, "this week")),
                           ("what did we do last week", (date(2026, 11, 30), date(2026, 12, 6), "last week")),
                           ("what did we do on friday", (date(2026, 12, 11), date(2026, 12, 11), "on Friday")),
                           ("what did we do on saturday", (date(2026, 12, 5), date(2026, 12, 5), "on Saturday")),
                           ("what did we do in the last 3 days", (date(2026, 12, 10), TODAY, "in the last 3 days"))):
            self.assertEqual(daily_log.days_asked(said, TODAY), want, said)
        self.assertIsNone(daily_log.days_asked("what did we do", TODAY))


class OneDay(unittest.TestCase):
    def setUp(self):
        self.pm = pm = manager()
        self.fan = pm.create_project("Bench Fan")["slug"]
        self.shelf = pm.create_project("Garage Shelf")["slug"]
        for slug in (self.fan, self.shelf):
            for path in pm._workspace(slug).rglob("*"):
                if path.is_file():
                    old(path)
        log = worklog.WorkLog(pm.project_dir(self.fan))
        log.add(worklog.entry(at=datetime(2026, 12, 11, 10), brains=["normal", "coding"], asked="Size the blade gap.",
                              answer="20.5 mm.", tools=[], files=["gap.py"], checks=[{"kind": "tests", "passed": True}],
                              outcome="done"))
        log.add(worklog.entry(at=datetime(2026, 12, 9, 10), brains=["normal"], asked="Earlier question.", answer="ok",
                              tools=[], files=[], checks=[], outcome="done"))

    def test_yesterday_across_projects(self):
        said = daily_log.answer(self.pm, "what did I work on yesterday", TODAY)
        self.assertEqual(said, "Yesterday on Bench Fan, you talked with Main and Coding once, about \"Size the blade "
                               "gap\". You changed gap.py. 1 of 1 checks passed.")
        self.assertNotIn("Garage Shelf", said)  # nothing happened there
        self.assertNotIn("Earlier question", said)

    def test_a_quiet_day(self):
        self.assertEqual(daily_log.answer(self.pm, "what did we do on monday", TODAY, slug=self.shelf),
                         "Nothing on Garage Shelf on Monday.")

    def test_the_markdown_note(self):
        path = daily_log.write(self.pm, self.fan, date(2026, 12, 11))
        text = path.read_text()
        self.assertEqual(path.relative_to(self.pm.project_dir(self.fan)).as_posix(), "daily/2026-12-11.md")
        self.assertIn("# Bench Fan: 2026-12-11", text)
        self.assertIn("- Size the blade gap\n", text)
        self.assertIn("- gap.py", text)
        self.assertIn("- tests: passed", text)


if __name__ == "__main__":
    unittest.main()
