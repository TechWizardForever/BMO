"""Projects that start from a template (2026-12-12)."""
from datetime import date
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import inline_fields, project_templates as templates
from systems.projects import ProjectManager


class Templates(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.mine = self.folder / "templates"

    def test_the_names_said_for_each(self):
        for said, name in (("firmware", "firmware"), ("ESP32", "firmware"), ("arduino", "firmware"),
                           ("3D print", "3d print"), ("three d print", "3d print"), ("electronics", "electronics")):
            self.assertEqual(templates.which(said, self.mine), name, said)
        self.assertIsNone(templates.which("spaceship", self.mine))

    def test_a_firmware_project_starts_with_its_files(self):
        workspace = self.folder / "ws"
        written = templates.apply("firmware", workspace, "Kiln Timer", self.mine, date(2026, 12, 12))
        self.assertEqual(sorted(written), ["TASKS.md", "notes.md", "src/main.ino"])
        self.assertIn("# Kiln Timer\n\nStarted 2026-12-12.", (workspace / "notes.md").read_text())
        self.assertIn("// Kiln Timer: started 2026-12-12", (workspace / "src/main.ino").read_text())
        (workspace / "notes.md").write_text("mine\n")
        self.assertNotIn("notes.md", templates.apply("firmware", workspace, "Kiln Timer", self.mine))  # never over

    def test_blank_fields_arent_facts_until_filled(self):
        root = self.folder / "pm"
        pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".md",),
                            exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                            retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
        slug = pm.create_project("Bracket")["slug"]
        templates.apply("3d print", pm._workspace(slug), "Bracket", self.mine)
        self.assertEqual(inline_fields.sync(pm, slug), [])
        notes = pm._workspace(slug) / "notes.md"
        notes.write_text(notes.read_text().replace("Material:: ", "Material:: PETG"))
        self.assertEqual(inline_fields.sync(pm, slug), ["Material: PETG"])

    def test_the_owners_own_template(self):
        (self.mine / "kiln job" / "docs").mkdir(parents=True)
        (self.mine / "kiln job" / "docs" / "firing.md").write_text("# {{name}} firing log\nCone:: \n")
        self.assertEqual(templates.which("kiln job", self.mine), "kiln job")
        workspace = self.folder / "ws2"
        self.assertEqual(templates.apply("kiln job", workspace, "Mugs", self.mine), ["docs/firing.md"])
        self.assertEqual((workspace / "docs" / "firing.md").read_text(), "# Mugs firing log\nCone:: \n")


if __name__ == "__main__":
    unittest.main()
