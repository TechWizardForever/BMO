"""A project's own .git can't run anything (2026-12-09): BMO's snapshots run git with no hooks and no fsmonitor, so a
project imported from a USB stick with hooks in it runs nothing, and the brains' file tools don't write in .git."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems.projects import ProjectManager


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class GitSafety(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=self.root, projects_root=self.root / "projects", index_extensions=(".txt",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0.0, auto_git=True,
                                 git_name="Bemo Test", git_email="bemo-test@local")
        self.slug = self.pm.create_project("Garage Shelf")["slug"]
        self.pm.open_project(self.slug)
        self.workspace = self.pm._workspace(self.slug)
        self.pm.ensure_git(self.slug)

    def test_hooks_and_fsmonitor_never_run(self):
        ran = self.root / "ran"
        script = f"#!/bin/sh\ntouch {ran}\n"
        hooks = self.workspace / ".git" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        for name in ("pre-commit", "post-commit", "commit-msg", "fsmonitor"):
            (hooks / name).write_text(script)
            (hooks / name).chmod(0o755)
        self.pm.write_workspace_file("cutlist.py", "print('board')\n")
        result = self.pm.snapshot("BMO: cut list")
        self.assertTrue(result.get("ok"), result)
        self.assertFalse(ran.exists(), "a program in the project's .git ran")
        # A repo whose settings name a program isn't snapshotted at all (test_git_ask_first.py, 2026-12-09).
        with open(self.workspace / ".git" / "config", "a") as config:
            config.write(f"[core]\n\tfsmonitor = {hooks / 'fsmonitor'}\n")
        self.pm.write_workspace_file("cutlist.py", "print('boards')\n")
        self.assertEqual(self.pm.snapshot("BMO: cut list"), {"ok": False, "reason": "git-settings-unsafe"})
        self.assertFalse(ran.exists(), "a program in the project's .git ran")

    def test_tools_dont_write_in_git(self):
        for path in (".git/config", ".git/hooks/pre-commit", "sub/../.git/HEAD"):
            with self.assertRaises(ValueError, msg=path):
                self.pm.write_workspace_file(path, "x")
        with self.assertRaises(ValueError):
            self.pm.replace_workspace_text(".git/HEAD", "ref", "x")
        self.assertIn("wrote notes/.gitignore", self.pm.write_workspace_file("notes/.gitignore", "*.tmp\n"))  # fine


if __name__ == "__main__":
    unittest.main()
