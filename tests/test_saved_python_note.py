"""After a Python file is saved in a project, the brain hears its length and whether it compiles, or the exact syntax
error and line (live 2026-12-14: Heavy rewrote a 25,000-character file whole three times, hearing only "wrote ...")."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

DATA = tempfile.mkdtemp(prefix="bemo-test-")
os.environ.setdefault("BEMO_DATA_DIR", DATA)
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config
from systems.chat import Chat
from systems.projects import ProjectManager
from chat_source import chat_source  # noqa: E402


class SavedPythonNote(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="bemo-projects-"))
        self.pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py", ".md"),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0, auto_git=True)
        self.pm.open_project(self.pm.create_project("Note Test")["slug"])
        self.chat = Chat.__new__(Chat)
        self.chat.project_manager = self.pm
        self.chat.active_profile_name = "heavy-coding" if "heavy-coding" in config.MODEL_PROFILES else "coding"

    def note(self, path, text, name="computer_control"):
        self.pm.write_workspace_file(path, text)
        arguments = {"action": "write_text", "args": {"path": path, "content": text}}
        return self.chat._saved_python_note(name, arguments, f"wrote {path}")

    def test_compiles(self):
        # Short, with nothing that sends him to read the file back (2026-12-16).
        self.assertEqual(self.note("app.py", "x = 1\nprint(x)\n"), "\n[app.py: 2 lines; compiles.]")

    def test_the_error_and_its_line(self):
        note = self.note("pkg/broken.py", "def f(:\n    pass\n")
        self.assertIn("pkg/broken.py: 2 lines. It does NOT compile", note)
        self.assertIn("line 1: def f(:", note)
        self.assertNotIn("rewrite the whole file", note)  # a placeholder file needs rewriting (2026-12-16)

    def test_only_python_and_only_a_coding_brain(self):
        self.assertEqual(self.note("README.md", "# hi\n"), "")
        self.chat.active_profile_name = "normal"
        self.assertEqual(self.note("app.py", "x = 1\n"), "")

    def test_wired_in(self):
        src = chat_source()
        self.assertIn("output_text += self._saved_python_note(name, arguments, output_text)", src)


if __name__ == "__main__":
    unittest.main()
