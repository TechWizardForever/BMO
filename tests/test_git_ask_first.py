"""Git asks first in a folder BMO didn't make (the owner's call, 2026-12-09). A repo's own settings (fsmonitor,
filters, diff drivers) can run a program even on "git status", so computer control runs git unasked only in a project
repo BMO started itself, and BMO's own snapshots leave a repo alone whose settings could run something."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems.computer import ComputerController
from systems.projects import ProjectManager, bemo_made_repo, git_settings_safe


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class GitAskFirst(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.pm = ProjectManager(data_root=self.root, projects_root=self.root / "projects", index_extensions=(".txt",),
                                 exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                 retrieval_chunks=2, reindex_interval_seconds=0.0, auto_git=True,
                                 git_name="Bemo Test", git_email="bemo-test@local")
        self.cc = ComputerController(screenshot_dir=tempfile.mkdtemp(), projects_root=self.root / "projects")
        self.slug = self.pm.create_project("Garage Shelf")["slug"]
        self.workspace = self.pm._workspace(self.slug)

    def asks(self, *argv, cwd=None):
        verdict = self.cc.assess("run", {"argv": list(argv), **({"cwd": str(cwd)} if cwd else {})})
        return bool(verdict.get("confirmation_required") or verdict.get("blocked"))

    def other_repo(self):
        repo = Path(tempfile.mkdtemp()) / "someones-repo"
        repo.mkdir()
        git("init", "-q", cwd=repo)
        return repo

    def test_a_project_bmo_made_runs_read_only_git_unasked(self):
        self.assertTrue(self.pm._read_metadata(self.slug).get("git_made_by_bemo"))
        self.assertFalse(self.asks("git", "status", cwd=self.workspace))
        (self.workspace / "models").mkdir()
        self.assertFalse(self.asks("git", "diff", cwd=self.workspace / "models"))
        self.assertTrue(self.asks("git", "push", cwd=self.workspace))  # still asked, as before

    def test_git_anywhere_else_is_asked(self):
        repo = self.other_repo()
        self.assertTrue(self.asks("git", "status", cwd=repo))
        self.assertTrue(self.asks("git", "-C", str(repo), "log"))
        self.assertTrue(self.asks("git", "status"))  # BMO's own folder, or wherever it runs
        self.assertTrue(self.asks("git", "--git-dir", str(repo / ".git"), "status", cwd=self.workspace))
        self.assertTrue(self.asks("git", "--work-tree=" + str(repo), "status", cwd=self.workspace))
        self.assertTrue(self.asks("env", "LANG=C", "git", "status", cwd=repo))

    def test_outside_any_repo_or_just_the_version(self):
        plain = Path(tempfile.mkdtemp())
        self.assertFalse(self.asks("git", "version", cwd=self.other_repo()))
        self.assertFalse(self.asks("git", "status", cwd=plain))

    def test_an_imported_repo_is_asked(self):
        repo = self.other_repo()
        (repo / "notes.txt").write_text("hi\n")
        slug = self.pm.create_project("Their Repo", import_from=repo)["slug"]
        self.assertFalse(self.pm._read_metadata(slug).get("git_made_by_bemo"))
        self.assertTrue(self.asks("git", "status", cwd=self.pm._workspace(slug)))

    def test_a_drive_import_with_its_own_git_is_asked_and_without_one_is_bmos(self):
        drive = Path(tempfile.mkdtemp())
        with_git = drive / "Bird House"
        with_git.mkdir()
        (with_git / "plan.txt").write_text("roof\n")
        git("init", "-q", cwd=with_git)
        result = self.pm.import_project_from_removable([drive], selection="Bird House")
        self.assertTrue(result.get("ok"), result)
        self.assertTrue(self.asks("git", "status", cwd=self.pm._workspace(result["slug"])))
        shutil.rmtree(with_git / ".git")
        result = self.pm.import_project_from_removable([drive], selection="Bird House")
        self.assertTrue(result.get("ok"), result)
        self.assertFalse(self.asks("git", "status", cwd=self.pm._workspace(result["slug"])))

    def test_projects_from_before_the_mark(self):
        metadata_path = self.workspace.parent / "project.json"
        metadata = json.loads(metadata_path.read_text())
        metadata.pop("git_made_by_bemo")
        metadata_path.write_text(json.dumps(metadata))
        self.assertTrue(bemo_made_repo(self.workspace, self.root / "projects"))
        metadata["imported_at"] = "2026-11-01T00:00:00+00:00"
        metadata_path.write_text(json.dumps(metadata))
        self.assertFalse(bemo_made_repo(self.workspace, self.root / "projects"))

    def test_settings_that_run_programs(self):
        self.assertTrue(git_settings_safe(self.workspace))
        ran = self.root / "ran"
        for setting in (("core.fsmonitor", f"touch {ran}"), ("filter.x.clean", f"touch {ran}"),
                        ("diff.x.textconv", f"touch {ran}"), ("include.path", "/tmp/other"),
                        ("core.pager", f"touch {ran}")):
            git("config", *setting, cwd=self.workspace)
            self.assertFalse(git_settings_safe(self.workspace), setting)
            self.assertTrue(self.asks("git", "status", cwd=self.workspace), setting)
            git("config", "--unset", setting[0], cwd=self.workspace)
        git("config", "remote.origin.url", "https://example.com/x.git", cwd=self.workspace)
        git("config", "branch.main.remote", "origin", cwd=self.workspace)
        self.assertTrue(git_settings_safe(self.workspace))

    def test_bmos_snapshots_leave_a_repo_alone_whose_settings_run_programs(self):
        ran = self.root / "ran"
        (self.workspace / ".gitattributes").write_text("*.txt filter=x\n")
        git("config", "filter.x.clean", f"sh -c 'touch {ran}; cat'", cwd=self.workspace)
        self.pm.write_workspace_file("cutlist.txt", "board\n")
        result = self.pm.snapshot("BMO: cut list", slug=self.slug)
        self.assertEqual(result, {"ok": False, "reason": "git-settings-unsafe"})
        self.assertFalse(ran.exists(), "the repo's filter ran")
        self.assertEqual(self.pm.git_diff(), "[git unavailable]")


if __name__ == "__main__":
    unittest.main()
