"""Checkbox tasks with due dates in project Markdown (2026-12-12)."""
from datetime import date
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import tasks_md
from systems.projects import ProjectManager

TODAY = date(2026, 12, 12)


def manager():
    root = Path(tempfile.mkdtemp())
    return ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                          exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                          reindex_interval_seconds=0, auto_git=False)


class Reading(unittest.TestCase):
    def test_the_ways_a_due_date_is_written(self):
        for line, text, due in (("- [ ] order filament 📅 2026-12-18", "order filament", date(2026, 12, 18)),
                                ("- [ ] order filament due 2026-12-18", "order filament", date(2026, 12, 18)),
                                ("* [ ] order filament due: 2026-12-18", "order filament", date(2026, 12, 18)),
                                ("- [ ] sand the shelf", "sand the shelf", None)):
            parsed = tasks_md.parse_line(line)
            self.assertEqual(parsed[:2], (text, due), line)
        self.assertTrue(tasks_md.parse_line("- [x] glue the bracket ✅ 2026-12-10")[3])
        self.assertEqual(tasks_md.parse_line("- [ ] water the plants 📅 2026-12-12 🔁 every 2 days")[2], (2, "day"))
        self.assertIsNone(tasks_md.parse_line("1. [ ] a plan step"))
        self.assertIsNone(tasks_md.parse_line("just a line"))

    def test_every_project_but_not_the_plan(self):
        pm = manager()
        a = pm.create_project("Shelf")["slug"]
        (pm._workspace(a) / "notes.md").write_text("- [ ] sand it 📅 2026-12-11\n- [x] cut it 📅 2026-12-01\n")
        (pm._workspace(a) / "PLAN.md").write_text("# Plan\n- [ ] not counted\n")
        b = pm.create_project("Fan")["slug"]
        (pm._workspace(b) / "TASKS.md").write_text("- [ ] test it 📅 2026-12-12\n- [ ] order parts 📅 2026-12-15\n")
        tasks = tasks_md.scan(pm)
        self.assertEqual(sorted(t.text for t in tasks), ["cut it", "order parts", "sand it", "test it"])
        said = tasks_md.due_report(tasks, TODAY, names={a: "Shelf", b: "Fan"})
        self.assertEqual(said, "Overdue: sand it, due yesterday, on Shelf. Due today: test it, on Fan. "
                               "Coming up: order parts, Tuesday, on Fan.")  # no brackets: BMO's voice skips them

    def test_a_long_list_is_counted_not_read_out(self):
        tasks = [tasks_md.Task("p", Path("x"), n, f"task {n}", date(2026, 12, 1), None, False) for n in range(9)]
        said = tasks_md.due_report(tasks, TODAY)
        self.assertTrue(said.startswith("Overdue: "))
        self.assertTrue(said.endswith("and 5 more."))

    def test_nothing_due(self):
        tasks = [tasks_md.Task("p", Path("x"), 0, "someday", None, None, False)]
        self.assertEqual(tasks_md.due_report(tasks, TODAY),
                         "Nothing's due in the next 7 days. You have 1 open task with no due date.")


class Changing(unittest.TestCase):
    def test_add_and_tick_with_a_repeat(self):
        pm = manager()
        slug = pm.create_project("Garden")["slug"]
        ws = pm._workspace(slug)
        tasks_md.add(ws, "water the plants 🔁 every week", date(2026, 12, 12))
        tasks_md.add(ws, "buy seeds")
        self.assertEqual((ws / "TASKS.md").read_text(),
                         "# Tasks\n\n- [ ] water the plants 🔁 every week 📅 2026-12-12\n- [ ] buy seeds\n")
        water = next(t for t in tasks_md.scan(pm) if t.text == "water the plants")
        following = tasks_md.tick(water, TODAY)
        self.assertEqual(following.due, date(2026, 12, 19))
        lines = (ws / "TASKS.md").read_text().splitlines()
        self.assertEqual(lines[2], "- [x] water the plants 🔁 every week 📅 2026-12-12 ✅ 2026-12-12")
        self.assertEqual(lines[3], "- [ ] water the plants 🔁 every week 📅 2026-12-19")

    def test_months_keep_the_day_when_they_can(self):
        self.assertEqual(tasks_md.next_due(date(2026, 1, 31), (1, "month")), date(2026, 2, 28))
        self.assertEqual(tasks_md.next_due(date(2026, 12, 15), (1, "month")), date(2027, 1, 15))
        self.assertEqual(tasks_md.next_due(date(2026, 12, 15), (1, "year")), date(2027, 12, 15))

    def test_a_changed_file_isnt_ticked_blind(self):
        pm = manager()
        slug = pm.create_project("Garden")["slug"]
        path = tasks_md.add(pm._workspace(slug), "buy seeds")
        task = tasks_md.scan(pm)[0]
        path.write_text("# Tasks\n\nsomething else now\n")
        with self.assertRaises(ValueError):
            tasks_md.tick(task, TODAY)


if __name__ == "__main__":
    unittest.main()
