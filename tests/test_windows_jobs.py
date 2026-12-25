"""His face and brain engine end with his Supervisor on Windows (systems/windows_jobs.py, 2026-12-24). In the Windows
test his Supervisor was ended while they ran: they ran on with nothing managing them, and BMO from the Start menu then
started a second face and engine beside them. A job object of the Supervisor's ends them with him, and what a stopped
one left running is ended before he starts again. Tried for real under Windows Python in Wine too."""
import ctypes
import os
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

import psutil  # noqa: E402

from systems import windows_jobs  # noqa: E402

HOME = r"C:\Users\someone\AppData\Local\BMO"
VENV = HOME + r"\bemo\.venv\Scripts\python.exe"
REAL = HOME + r"\python\cpython-3.12.16-windows-x86_64-none\python.exe"
ENGINE = HOME + r"\engines\llama.cpp-b13681\llama-server.exe"


class FakeKernel32:
    """Windows' job calls, written down."""

    def __init__(self, opens=True):
        self.calls, self.opens = [], opens

    def CreateJobObjectW(self, security, name):
        self.calls.append(("create", security, name))
        return 7

    def SetInformationJobObject(self, job, kind, limits, size):
        self.calls.append(("limits", job, kind, limits._obj.BasicLimitInformation.LimitFlags, size))
        return 1

    def OpenProcess(self, access, inherit, pid):
        self.calls.append(("open", access, inherit, pid))
        return 9 if self.opens else 0

    def AssignProcessToJobObject(self, job, process):
        self.calls.append(("assign", job, process))
        return 1

    def CloseHandle(self, handle):
        self.calls.append(("close", handle))
        return 1


class JobTest(unittest.TestCase):
    def test_one_job_that_ends_what_is_put_in_it_but_not_what_they_start(self):
        kernel32 = FakeKernel32()
        job = windows_jobs.Job(kernel32)
        self.assertTrue(job.add(4242))
        self.assertTrue(job.add(4343))
        flags = windows_jobs.KILL_ON_JOB_CLOSE | windows_jobs.SILENT_BREAKAWAY_OK
        self.assertEqual(kernel32.calls[:2], [("create", None, None),
                                              ("limits", 7, 9, flags, ctypes.sizeof(windows_jobs._Limits))])
        self.assertEqual(kernel32.calls[2:5], [("open", 0x0101, False, 4242), ("assign", 7, 9), ("close", 9)])
        self.assertEqual([call[0] for call in kernel32.calls].count("create"), 1)

    def test_a_program_that_has_ended_already(self):
        kernel32 = FakeKernel32(opens=False)
        self.assertFalse(windows_jobs.Job(kernel32).add(4242))
        self.assertNotIn("assign", [call[0] for call in kernel32.calls])

    def test_its_limits_are_the_size_windows_reads(self):
        if struct.calcsize("P") == 8:   # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on 64-bit Windows
            self.assertEqual(ctypes.sizeof(windows_jobs._Limits), 144)

    def test_nothing_off_windows(self):
        with mock.patch.object(windows_jobs.os, "name", "posix"), \
                mock.patch.object(windows_jobs, "Job", side_effect=AssertionError("no job off Windows")):
            self.assertFalse(windows_jobs.end_with_me(4242))


class FakeProcess:
    def __init__(self, pid, program, words, parents=(), wine=False, private=False):
        self.pid, self.program, self.words, self._parents = pid, program, list(words), list(parents)
        self.wine, self.private, self.ended = wine, private, False

    def exe(self):
        if self.wine:
            raise OSError("Wine doesn't say")
        return self.program

    def cmdline(self):
        if self.private:
            raise psutil.AccessDenied(self.pid)
        return self.words

    def parents(self):
        return self._parents

    def terminate(self):
        self.ended = True


class LeftBehindTest(unittest.TestCase):
    def setUp(self):
        face_command = ["--", VENV, "__init__.py"]
        supervisor = FakeProcess(10, VENV, [VENV, "supervisor.py", "run", "--standby", *face_command])
        running = FakeProcess(11, REAL, [REAL, "supervisor.py", "run", "--standby", *face_command], [supervisor])
        face = FakeProcess(12, VENV, [VENV, "__init__.py"], [running, supervisor])
        self.owned = [face, FakeProcess(13, REAL, [REAL, "__init__.py"], [face, running, supervisor]),
                      FakeProcess(14, ENGINE, [ENGINE, "--host", "127.0.0.1"], [running, supervisor])]
        launcher = FakeProcess(21, VENV, [VENV, "__init__.py"])   # the Supervisor that started it is gone
        self.orphans = [launcher, FakeProcess(22, REAL, [REAL, "__init__.py"], [launcher]),
                        FakeProcess(23, ENGINE, [ENGINE, "--port", "50123"], wine=True)]
        explorer = FakeProcess(30, r"C:\Windows\explorer.exe", [r"C:\Windows\explorer.exe"])
        self.others = [supervisor, running, explorer,
                       FakeProcess(31, VENV.replace("python.exe", "pythonw.exe"),
                                   [VENV, str(Path("desktop_pet.py"))], [explorer]),   # his pet: theirs to close
                       FakeProcess(32, r"C:\tools\llama.cpp\llama-server.exe", ["llama-server.exe"]),  # not his
                       FakeProcess(33, VENV, [VENV, "__init__.py"], private=True)]
        self.me = FakeProcess(40, REAL, [REAL, "bmo_windows.pyw"], [FakeProcess(41, VENV, [VENV, "bmo_windows.pyw"])])

    def everyone(self):
        return [*self.owned, *self.others, *self.orphans]

    def test_his_faces_and_engines_that_no_running_supervisor_started(self):
        found = windows_jobs.left_behind(HOME, self.everyone(), self.me)
        self.assertEqual([process.pid for process in found], [21, 22, 23])

    def test_they_are_ended_and_waited_for(self):
        waited = []
        ended = windows_jobs.end_left_behind(HOME, self.everyone(), self.me,
                                             wait=lambda found, timeout: waited.append((found, timeout)))
        self.assertEqual(ended, 3)
        self.assertEqual([process.ended for process in self.everyone()], [False] * 9 + [True] * 3)
        self.assertEqual(waited, [(self.orphans, 10)])

    def test_nothing_is_looked_for_off_windows(self):
        with mock.patch.object(windows_jobs.os, "name", "posix"), \
                mock.patch.object(windows_jobs, "left_behind", side_effect=AssertionError("Linux has systemd")):
            self.assertEqual(windows_jobs.end_left_behind(HOME), 0)


class HisFaceAndEngineGoInItTest(unittest.TestCase):
    def test_his_face(self):
        import supervisor
        with mock.patch.object(supervisor.subprocess, "Popen", return_value=SimpleNamespace(pid=4242)), \
                mock.patch.object(windows_jobs, "end_with_me") as kept:
            supervisor._launch_bemo_child(["python", "__init__.py"])
        kept.assert_called_once_with(4242)

    def test_his_engine(self):
        from systems import engine
        brains = engine.Engine.__new__(engine.Engine)
        with tempfile.TemporaryDirectory() as folder:
            brain = Path(folder) / "bolt.gguf"   # made before os.name is Windows' below: pathlib picks by it
            brains.saved_dir = Path(folder) / "saved"
            brains._files = lambda model, spec: {"model": brain, "mmproj": None}
            brains.servers, brains.default_server = {"llama.cpp": Path(folder) / "llama-server.exe"}, "llama.cpp"
            brains.threads, brains.server_flags, brains.start_timeout = 2, [], 5.0
            brains._flags_this_pc_can_use = lambda server, flags, model: []
            ended = SimpleNamespace(pid=4343, poll=lambda: 1, returncode=1)
            for name, kept_calls in (("nt", [mock.call(4343)]), ("posix", [])):
                with mock.patch.object(engine.subprocess, "Popen", return_value=ended), \
                        mock.patch.object(engine.os, "name", name), \
                        mock.patch.object(windows_jobs, "end_with_me") as kept, \
                        self.assertRaises(engine.EngineError):
                    brains._start("bolt", {}, 4096)
                self.assertEqual(kept.call_args_list, kept_calls, name)


MAKER = textwrap.dedent('''
    import subprocess, sys
    sys.path.insert(0, sys.argv[1])
    from systems import windows_jobs
    child = subprocess.Popen([sys.executable, sys.argv[2]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    added = windows_jobs.end_with_me(child.pid)
    child.stdin.write("go\\n")
    child.stdin.flush()
    print(child.pid, added, child.stdout.readline().strip(), flush=True)
    sys.stdin.readline()
''')
CHILD = textwrap.dedent('''
    import subprocess, sys, time
    sys.stdin.readline()
    started = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    print(started.pid, flush=True)
    time.sleep(60)
''')


@unittest.skipUnless(os.name == "nt", "Windows' own job objects")
class RealJobTest(unittest.TestCase):
    def test_ending_the_program_that_made_it_ends_what_is_in_it_and_nothing_that_started(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "maker.py").write_text(MAKER)
        (folder / "child.py").write_text(CHILD)
        maker = subprocess.Popen([sys.executable, str(folder / "maker.py"), str(ROOT), str(folder / "child.py")],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        pids = [maker.pid]
        self.addCleanup(lambda: [process.kill() for process in _alive(pids)])
        said = []
        reader = threading.Thread(target=lambda: said.append(maker.stdout.readline()), daemon=True)
        reader.start()
        reader.join(60)
        self.assertTrue(said and said[0].strip(), "the maker never said")
        child, added, started = said[0].split()
        pids += [int(child), int(started)]
        self.assertEqual(added, "True")
        child, started = psutil.Process(int(child)), psutil.Process(int(started))
        maker.kill()   # as Task Manager's End task does it
        maker.wait(10)
        _gone, left = psutil.wait_procs([child], timeout=10)
        self.assertEqual(left, [], "what was in the job ran on")
        self.assertTrue(started.is_running(), "what that started went too")


def _alive(pids):
    alive = []
    for pid in pids:
        try:
            alive.append(psutil.Process(pid))
        except psutil.Error:
            pass
    return alive


if __name__ == "__main__":
    unittest.main()
