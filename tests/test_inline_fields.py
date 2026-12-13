"""Facts written in the owner's own Markdown (2026-12-12)."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import inline_fields
from systems.projects import ProjectManager

SPEC = """---
title: Fan spec
tags: [fan]
Supply voltage: 24 V
---
# Spec
Blade gap:: 20.5 mm
- Fan speed:: 1200 rpm
The motor runs at [Motor current:: 1.8 A] under load, and the [Shroud:: ABS plastic].
```
Not a field:: inside code
```
Note: plain colon lines are not fields.
"""


class Reading(unittest.TestCase):
    def test_the_ways_a_field_is_written(self):
        self.assertEqual([(k, v) for k, v, _ in inline_fields.fields(SPEC)],
                         [("Supply voltage", "24 V"), ("Blade gap", "20.5 mm"), ("Fan speed", "1200 rpm"),
                          ("Motor current", "1.8 A"), ("Shroud", "ABS plastic")])

    def test_value_and_units(self):
        self.assertEqual(inline_fields.split_value("20.5 mm"), ("20.5", "mm"))
        self.assertEqual(inline_fields.split_value("1,200 rpm"), ("1,200", "rpm"))
        self.assertEqual(inline_fields.split_value("ABS plastic"), ("ABS plastic", ""))
        self.assertEqual(inline_fields.split_value("12"), ("12", ""))

    def test_a_blank_field_is_no_fact(self):
        # A template's "Material:: " left blank stopped the whole read with an empty value (2026-12-12).
        self.assertEqual(inline_fields.fields("Material:: \nNozzle::\n[Infill:: ]\n---\n"), [])


class Syncing(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
        self.slug = self.pm.create_project("Bench Fan")["slug"]
        self.spec = self.pm._workspace(self.slug) / "spec.md"
        self.spec.write_text(SPEC)

    def gap(self):
        return self.pm.project_facts(self.slug, query="blade gap")[0]

    def test_fields_become_facts_with_their_file(self):
        changed = inline_fields.sync(self.pm, self.slug)
        self.assertEqual(len(changed), 5)
        gap = self.gap()
        self.assertEqual((gap["value"], gap["units"], gap["evidence"], gap["source"]),
                         ("20.5", "mm", {"path": "spec.md"}, "file"))
        self.assertEqual(inline_fields.sync(self.pm, self.slug), [])  # nothing new: nothing changes

    def test_a_value_said_later_isnt_put_back_by_an_old_file(self):
        inline_fields.sync(self.pm, self.slug)
        self.pm.set_project_fact("Blade gap", "21", slug=self.slug, units="mm", source="owner")
        inline_fields.sync(self.pm, self.slug)
        self.assertEqual(self.gap()["value"], "21")
        self.spec.write_text(SPEC.replace("20.5 mm", "22 mm"))  # the file changes: it takes over
        self.assertEqual(inline_fields.sync(self.pm, self.slug), ["Blade gap: 22 mm"])
        self.assertEqual(self.gap()["value"], "22")
        history = sorted(f["value"] for f in self.pm.project_facts(self.slug, include_superseded=True, query="blade gap"))
        self.assertEqual(history, ["20.5", "21", "22"])

    def test_a_field_taken_out_leaves_its_fact(self):
        inline_fields.sync(self.pm, self.slug)
        self.spec.write_text("# Spec\n")
        inline_fields.sync(self.pm, self.slug)
        self.assertEqual(self.gap()["value"], "20.5")


if __name__ == "__main__":
    unittest.main()
