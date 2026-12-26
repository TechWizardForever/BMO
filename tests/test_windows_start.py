"""Starting BMO on Windows (2026-12-23): the programs he starts open no console window there (systems/no_console.py),
and bmo_windows.pyw, what his Start menu entry and his start at sign-in run: his Supervisor on python.exe with no
console window and a log, asleep until "Hey BMO" unless --awake, and never a second Supervisor.
Tried for real under Windows Python in Wine too."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

import config  # noqa: E402
from systems import file_lock, no_console  # noqa: E402
from systems import supervisor as supervisor_client  # noqa: E402

_loader = SourceFileLoader("bmo_windows", str(ROOT / "bmo_windows.pyw"))
bmo_windows = importlib.util.module_from_spec(importlib.util.spec_from_loader("bmo_windows", _loader))
_loader.exec_module(bmo_windows)


class FakePopen:
    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs


class NoConsoleTest(unittest.TestCase):
    def test_programs_get_no_console_window_unless_their_caller_chose(self):
        class Popen(FakePopen):
            pass

        self.assertTrue(no_console.install(Popen))
        self.assertEqual(Popen(["llama-server"]).kwargs["creationflags"], no_console.CREATE_NO_WINDOW)
        self.assertEqual(Popen(["ffplay"], creationflags=0).kwargs["creationflags"], no_console.CREATE_NO_WINDOW)
        self.assertEqual(Popen(["x"], creationflags=0x200).kwargs["creationflags"], 0x200)
        self.assertEqual(Popen(["git", "fetch"], cwd="here").kwargs["cwd"], "here")

    def test_put_in_once_and_kinds_of_popen_get_it_too(self):
        class Popen(FakePopen):
            pass

        class AsyncPopen(Popen):   # asyncio's Windows Popen is a kind of subprocess.Popen
            pass

        self.assertTrue(no_console.install(Popen))
        wrapped = Popen.__init__
        self.assertFalse(no_console.install(Popen))
        self.assertIs(Popen.__init__, wrapped)
        self.assertEqual(AsyncPopen(["x"]).kwargs["creationflags"], no_console.CREATE_NO_WINDOW)

    @unittest.skipIf(os.name == "nt", "what Linux keeps")
    def test_linux_is_left_alone(self):
        self.assertFalse(config.ON_WINDOWS)
        self.assertFalse(getattr(subprocess.Popen.__init__, "_bmo_no_console", False))


class Child:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


class FakeClient:
    answers: list = []
    woke: list = []

    def __init__(self, path):
        self.path = Path(path)

    def available(self):
        return self.answers.pop(0) if self.answers else True

    def start_bemo(self, reason="api"):
        FakeClient.woke.append(reason)
        return {"ok": True}


class LauncherTest(unittest.TestCase):
    def setUp(self):
        FakeClient.answers, FakeClient.woke = [], []
        self.started, self.slept, self.prepared = [], [], []
        patches = [mock.patch.object(supervisor_client, "SupervisorClient", FakeClient),
                   mock.patch.dict(os.environ)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("PYTHONUTF8", None)

    def popen(self, child):
        def start(command, **kwargs):
            self.started.append((command, kwargs))
            return child
        return start

    def run_it(self, *argv, child=None, prepare=None):
        return bmo_windows.main(list(argv), popen=self.popen(child or Child()), sleep=self.slept.append,
                                clock=lambda: len(self.slept), prepare=prepare or self.prepared.append)

    def test_python_exe_beside_pythonw(self):
        with tempfile.TemporaryDirectory() as tmp:
            pythonw = Path(tmp, "pythonw.exe")
            pythonw.touch()
            self.assertEqual(bmo_windows.console_python(str(pythonw)), str(pythonw))   # no python.exe there
            Path(tmp, "python.exe").touch()
            self.assertEqual(bmo_windows.console_python(str(pythonw)), str(Path(tmp, "python.exe")))
            self.assertEqual(bmo_windows.console_python(str(Path(tmp, "python.exe"))), str(Path(tmp, "python.exe")))

    def test_a_full_log_starts_over_with_the_last_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp)
            with mock.patch.object(bmo_windows, "LOG_LIMIT", 10):
                with bmo_windows.open_log(logs) as log:
                    log.write(b"first start, a long line\n")
                with bmo_windows.open_log(logs) as log:
                    log.write(b"second\n")
            self.assertEqual((logs / "windows-start.log").read_bytes(), b"second\n")
            self.assertEqual((logs / "windows-start.old.log").read_bytes(), b"first start, a long line\n")

    def test_starts_his_supervisor_asleep_with_no_console_and_a_log(self):
        FakeClient.answers = [False, False, False, True]
        self.assertEqual(self.run_it(), 0)
        (command, kwargs), = self.started
        python = bmo_windows.console_python()
        self.assertEqual(command, [python, "supervisor.py", "run", "--standby", "--", python, "__init__.py"])
        self.assertEqual(kwargs["cwd"], str(ROOT))
        self.assertEqual(kwargs["creationflags"], bmo_windows.CREATE_NO_WINDOW)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
        self.assertEqual(Path(kwargs["stdout"].name), Path(config.SUPERVISOR_LOG_DIR) / "windows-start.log")
        self.assertTrue(kwargs["stdout"].closed)   # his copy is the Supervisor's
        self.assertEqual(len(self.slept), 2)       # until he answered
        self.assertEqual(FakeClient.woke, [])
        self.assertEqual(os.environ["PYTHONUTF8"], "1")   # his Supervisor and everything he starts get it

    def test_awake_starts_him_with_his_face_up(self):
        FakeClient.answers = [False]
        self.assertEqual(self.run_it("--awake"), 0)
        # with his "Hey BMO" listener too (the Windows test, 2026-12-25: closed, he couldn't be woken till sign-in)
        self.assertEqual(self.started[0][0][1:5], ["supervisor.py", "run", "--standby", "--awake"])

    def test_clicked_in_the_start_menu_it_lets_his_face_come_to_the_front(self):
        # The Windows test (2026-12-24): his face came up behind File Explorer. A plain start at sign-in opens none.
        with mock.patch("systems.adapters.windows_desktop.let_the_next_one_forward") as allowed:
            self.run_it()
            self.assertEqual(allowed.call_count, 0)
            self.run_it("--awake")
            FakeClient.answers = [False]
            self.run_it("--awake")
        self.assertEqual(allowed.call_count, 2)

    def test_running_already_awake_wakes_him_and_a_plain_start_does_nothing(self):
        self.assertEqual(self.run_it(), 0)
        self.assertEqual((self.started, FakeClient.woke), ([], []))
        self.assertEqual(self.run_it("--awake"), 0)
        self.assertEqual((self.started, FakeClient.woke), ([], ["the Start menu"]))

    def test_a_supervisor_that_stops_at_once_fails_the_start(self):
        FakeClient.answers = [False] * 5
        self.assertEqual(self.run_it(child=Child(code=1)), 1)
        self.assertEqual(self.slept, [])

    def test_one_that_never_answers_is_left_to_run(self):
        FakeClient.answers = [False] * 1000
        with mock.patch.object(bmo_windows, "ANSWER_SECONDS", 3):
            self.assertEqual(self.run_it(), 0)
        self.assertEqual(len(self.slept), 3)

    def test_a_second_start_waits_for_the_first_then_finds_him(self):
        held = iter([False, False, True])
        with mock.patch.object(file_lock, "try_lock", lambda handle: next(held)), \
                mock.patch.object(file_lock, "unlock", lambda handle: None):
            self.assertEqual(self.run_it("--awake"), 0)
        self.assertEqual(len(self.slept), 2)
        self.assertEqual((self.started, FakeClient.woke), ([], ["the Start menu"]))

    def test_before_his_supervisor_with_nothing_of_his_running_it_gets_ready(self):
        FakeClient.answers = [False, True]
        self.run_it()
        self.assertEqual(len(self.prepared), 1)   # an update to finish, or downloads missing
        self.prepared.clear()
        self.run_it()   # running already: his files are in use, nothing is touched
        self.assertEqual(self.prepared, [])

    def test_whatever_goes_wrong_getting_ready_he_still_starts(self):
        FakeClient.answers = [False, True]

        def broken(log):
            raise RuntimeError("no internet, say")

        self.assertEqual(self.run_it(prepare=broken), 0)
        self.assertEqual(len(self.started), 1)

    def test_after_the_supervisor_that_asked_has_gone(self):
        waited = []
        FakeClient.answers = [False, True]
        with mock.patch.object(bmo_windows, "wait_gone", waited.append):
            self.run_it("--awake", "--after", "4242")
        self.assertEqual(waited, [4242])
        self.assertEqual(self.started[0][0][1:5], ["supervisor.py", "run", "--standby", "--awake"])

    def test_an_update_that_is_due_is_finished_else_missing_downloads_come(self):
        due = {"now": True}
        finished, fetched, said = [], [], []
        fake = SimpleNamespace()
        with mock.patch("systems.windows_update.due", lambda updater: due["now"]):
            bmo_windows.before_start(said.append, updater=fake, finish=lambda u, log: finished.append(u),
                                     install_missing=lambda log: fetched.append(True), left_behind=lambda home: 0)
            due["now"] = False
            bmo_windows.before_start(said.append, updater=fake, finish=lambda u, log: finished.append(u),
                                     install_missing=lambda log: fetched.append(True), left_behind=lambda home: 0)
        self.assertEqual((finished, fetched, said), ([fake], [True], []))

    def test_a_face_and_engine_a_stopped_supervisor_left_are_ended_first(self):
        # Before an update replaces their files, and before another face opens the microphone (the Windows test,
        # 2026-12-24); systems/windows_jobs.py finds them
        order, said = [], []
        with mock.patch("systems.windows_update.due", lambda updater: False):
            bmo_windows.before_start(said.append, updater=SimpleNamespace(),
                                     install_missing=lambda log: order.append("downloads"),
                                     left_behind=lambda home: (order.append(("ended", str(home))), 3)[1])
        from systems import windows_install
        self.assertEqual(order, [("ended", str(windows_install.HOME)), "downloads"])
        self.assertEqual(said, ["ended 3 of his programs that a Supervisor before had left running"])

    def test_its_lines_go_in_the_start_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            bmo_windows.log_line(Path(tmp))("Finishing the update: packages")
            text = (Path(tmp) / "windows-start.log").read_text(encoding="utf-8")
        self.assertRegex(text, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d launcher: Finishing the update: packages\n$")


class RestartForUpdateTest(unittest.TestCase):
    def test_the_supervisor_starts_the_launcher_to_wait_for_it_then_stops(self):
        import supervisor
        started = []
        supervisor._start_launcher_after(77, popen=lambda argv, **kw: started.append((argv, kw)))
        argv, kw = started[0]
        self.assertTrue(argv[1].endswith("bmo_windows.pyw"))
        self.assertEqual(argv[2:], ["--awake", "--after", "77"])
        self.assertTrue(kw["creationflags"] & 0x01000000)   # out of the Supervisor's job

        def no_breakaway(argv, **kw):
            if kw["creationflags"] & 0x01000000:
                raise PermissionError("not allowed in this job")
            started.append((argv, kw))

        started.clear()
        supervisor._start_launcher_after(77, popen=no_breakaway)
        self.assertFalse(started[0][1]["creationflags"] & 0x01000000)

    def test_only_on_windows_and_it_stops_everything(self):
        import supervisor
        service = supervisor.SupervisorService.__new__(supervisor.SupervisorService)
        service.exit_requested = __import__("threading").Event()
        with mock.patch.object(supervisor.os, "name", "posix"):
            self.assertFalse(service.handle({"action": "restart_for_update"})["ok"])
        self.assertFalse(service.exit_requested.is_set())
        with mock.patch.object(supervisor.os, "name", "nt"), \
                mock.patch.object(supervisor, "_start_launcher_after") as launcher:
            self.assertTrue(service.handle({"action": "restart_for_update"})["ok"])
        launcher.assert_called_once_with(os.getpid())
        self.assertTrue(service.exit_requested.is_set())


class UpdateRestartOnWindowsTest(unittest.TestCase):
    def test_he_says_it_finishes_as_he_restarts_and_asks_for_the_full_restart(self):
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        said, rows = [], []
        c.speak = said.append
        c.update_view = SimpleNamespace(row=lambda *a: rows.append(a), active=True)
        c._archive_local_exchange = lambda command, text: None
        c._update_restart_requested = False
        c.supervisor = mock.Mock(restart_for_update=mock.Mock(return_value={"ok": True}),
                                 restart_bemo=mock.Mock(side_effect=AssertionError("not the face alone")))
        updater = SimpleNamespace(install=lambda update, progress: {"ok": True, "tag": "v1.46.0",
                                                                    "finish_at_start": True})
        self.assertTrue(c._install_approved_update("yes", updater, SimpleNamespace(tag="v1.46.0")))
        self.assertEqual(said[-1], "I'll finish the update while I restart. It can take a few minutes.")
        c.supervisor.restart_for_update.assert_called_once_with()
        self.assertTrue(c._update_restart_requested)
        self.assertIn(("restart", "running", "Restarting BMO"), rows)


class MovieCheckTest(unittest.TestCase):
    def test_a_movie_in_mpv_is_seen_on_windows_without_pgrep(self):
        import supervisor
        playing = [SimpleNamespace(info={"name": "explorer.exe"}), SimpleNamespace(info={"name": "MPV.EXE"})]
        self.assertTrue(supervisor._running_on_windows("mpv.exe", playing))
        self.assertFalse(supervisor._running_on_windows("mpv.exe", playing[:1] + [SimpleNamespace(info={})]))
        service = SimpleNamespace(apps={})
        with mock.patch.object(supervisor.os, "name", "nt"), \
                mock.patch.object(supervisor, "_running_on_windows", return_value=True) as looked:
            self.assertTrue(supervisor._watching_something(service))
        looked.assert_called_once_with("mpv.exe")

    def test_his_face_prints_into_the_supervisors_log_on_windows(self):
        import supervisor
        self.assertEqual(supervisor._child_output("posix"), {})
        with tempfile.TemporaryFile("w") as log, mock.patch.object(sys, "stdout", log), \
                mock.patch.object(sys, "stderr", log):
            self.assertEqual(supervisor._child_output("nt"), {"stdout": log.fileno(), "stderr": log.fileno()})
        with mock.patch.object(sys, "stdout", None):
            self.assertEqual(supervisor._child_output("nt"), {})


if __name__ == "__main__":
    unittest.main()
