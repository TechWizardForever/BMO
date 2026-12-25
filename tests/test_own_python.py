"""BMO's own Python 3.12 (2026-12-22, the owner's OK): his folder moves off the system's Python only when the new one
has every package and passes the self-test; the old one is kept a week to go back to. Made-up commands stand in for
pip, venv and the download, so nothing is downloaded here."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from systems import own_python as op  # noqa: E402
from windows_skips import every_test_in, linux_only  # noqa: E402


class Runner:
    """venv makes a folder, pip and the checks answer as told."""

    def __init__(self, own: Path, pip_ok=True, test_ok=True):
        self.own, self.pip_ok, self.test_ok, self.calls = own, pip_ok, test_ok, []

    def __call__(self, argv, **kwargs):
        self.calls.append([str(a) for a in argv])
        if argv[0] == "bash":
            return SimpleNamespace(returncode=0, stdout=f"{self.own}\n", stderr="")
        if argv[1:3] == ["-m", "venv"]:
            built = Path(argv[3])
            (built / "bin").mkdir(parents=True)
            (built / "pyvenv.cfg").write_text(f"home = {self.own.parent}\nversion = 3.12.16\n"
                                              f"command = {self.own} -m venv {built}\n")
            (built / "bin" / "pip").write_text(f"#!{built}/bin/python\nimport pip\n")
            (built / "bin" / "python").write_text("")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[1:3] == ["-m", "pip"]:
            return SimpleNamespace(returncode=0 if self.pip_ok else 1, stdout="", stderr="no")
        return SimpleNamespace(returncode=0 if self.test_ok else 1, stdout="", stderr="")


class Moving(unittest.TestCase):
    def setUp(self):
        self.app, self.data = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        (self.app / ".venv" / "bin").mkdir(parents=True)
        (self.app / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\nversion = 3.12.3\n")
        self.own = self.data / "python" / "versions" / "cpython-3.12-linux-x86_64-gnu" / "bin" / "python3.12"
        self.own.parent.mkdir(parents=True)
        self.own.write_text("")

    def test_it_moves_when_the_new_folder_passes(self):
        run = Runner(self.own)
        self.assertFalse(op.on_own_python(self.app, self.data))
        result = op.migrate(self.app, self.data, run=run, free_gb=50)
        self.assertTrue(result["ok"], result)
        self.assertTrue(op.on_own_python(self.app, self.data))
        self.assertEqual(op.venv_home(self.app / ".venv.system"), "/usr/bin")   # the old one, kept
        self.assertFalse((self.app / ".venv.next").exists())
        pip = (self.app / ".venv" / "bin" / "pip").read_text()
        self.assertIn(f"#!{self.app / '.venv'}/bin/python", pip)               # its scripts follow it
        self.assertNotIn(".venv.next", (self.app / ".venv" / "pyvenv.cfg").read_text())
        self.assertTrue((self.data / "install" / "own-python.json").exists())
        self.assertTrue(any(call[-1] == "self_test.py" for call in run.calls))

    def test_nothing_changes_when_a_package_or_the_self_test_fails(self):
        for run in (Runner(self.own, pip_ok=False), Runner(self.own, test_ok=False)):
            result = op.migrate(self.app, self.data, run=run, free_gb=50)
            self.assertFalse(result["ok"])
            self.assertEqual(op.venv_home(self.app / ".venv"), "/usr/bin")
            self.assertFalse((self.app / ".venv.next").exists())
            self.assertFalse((self.app / ".venv.system").exists())

    def test_not_without_the_room(self):
        self.assertEqual(op.migrate(self.app, self.data, run=Runner(self.own), free_gb=2)["reason"], "disk")

    def test_once_moved_the_old_folder_goes_after_a_week(self):
        op.migrate(self.app, self.data, run=Runner(self.own), free_gb=50)
        old = self.app / ".venv.system"
        self.assertTrue(op.migrate(self.app, self.data, run=Runner(self.own), free_gb=50)["already"])
        self.assertTrue(old.exists())
        week_ago = time.time() - 8 * 86400
        os.utime(old, (week_ago, week_ago))
        op.migrate(self.app, self.data, run=Runner(self.own), free_gb=50)
        self.assertFalse(old.exists())

    def test_one_move_at_a_time(self):
        lock = self.data / "install" / "own-python.lock"
        lock.parent.mkdir(parents=True)
        lock.write_text("")
        self.assertEqual(op.migrate(self.app, self.data, run=Runner(self.own), free_gb=50)["reason"], "busy")
        stale = time.time() - op.STALE_LOCK_SECONDS - 60
        os.utime(lock, (stale, stale))
        self.assertTrue(op.migrate(self.app, self.data, run=Runner(self.own), free_gb=50)["ok"])

    def test_undo_goes_back(self):
        op.migrate(self.app, self.data, run=Runner(self.own), free_gb=50)
        self.assertTrue(op.undo(self.app, self.data)["ok"])
        self.assertEqual(op.venv_home(self.app / ".venv"), "/usr/bin")
        self.assertFalse(op.undo(self.app, self.data)["ok"])   # nothing left to go back to


class WhereItsUsed(unittest.TestCase):
    def test_install_update_and_precheck(self):
        install = (ROOT / "install.sh").read_text()
        self.assertIn("installer/own_python.sh", install)
        self.assertIn("python3 -m systems.own_python migrate", install)
        self.assertNotIn("\npython3 -m venv .venv", install)
        self.assertIn("own_python.start_in_background(self.app, self.data)", (ROOT / "systems" / "updates.py").read_text())
        script = (ROOT / "installer" / "own_python.sh").read_text()
        self.assertRegex(script, r'UV_SHA256="\$\{BEMO_UV_SHA256:-[0-9a-f]{64}\}"')
        self.assertIn("only-managed", script)

    def test_start_stops_on_another_python_version(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "start.sh").write_text((ROOT / "start.sh").read_text())
        (folder / ".venv" / "bin").mkdir(parents=True)
        (folder / ".venv" / "pyvenv.cfg").write_text("version = 3.12.3\n")
        (folder / ".venv" / "bin" / "python").write_text("#!/bin/sh\necho 3.14\n")
        (folder / ".venv" / "bin" / "python").chmod(0o755)
        done = subprocess.run(["bash", str(folder / "start.sh")], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 1)
        self.assertIn("probably by a system upgrade", done.stderr)


every_test_in(globals(), linux_only("BMO's own Python on Linux"))


if __name__ == "__main__":
    unittest.main()
