"""The December 15 bug hunt: re-reads after a squeeze, keep-going turns judged on BMO's own words, build output in project
history, npm, Rust, Java and Qt apps in the project checks."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.chdir(ROOT)

import config
from systems.chat import Chat
from systems.projects import ProjectManager, _QT_APP
from test_context_budget import chat as small_chat, size
from chat_source import chat_source  # noqa: E402

SOURCE = chat_source()


def manager(auto_git=False):
    root = Path(tempfile.mkdtemp())
    pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                        exclude_dirs=tuple(config.PROJECT_EXCLUDE_DIRS), max_file_bytes=100000,
                        context_char_budget=1000, retrieval_chunks=2, reindex_interval_seconds=0.0, auto_git=auto_git,
                        git_name="t", git_email="t@example.invalid")
    pm.create_project("Hunt")
    return pm


class OneBigCut(unittest.TestCase):
    def test_the_next_rounds_leave_the_start_alone(self):
        c = small_chat()
        room = int(8192 * config.PROMPT_CHAR_PER_TOKEN_BUDGET
                   - config.ANSWER_RESERVE_TOKENS * config.PROMPT_CHAR_PER_TOKEN_BUDGET)
        messages = [{"role": "user", "content": "build it"}]
        for n in range(16):
            messages.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read"}}]})
            messages.append({"role": "tool", "content": f"result {n} " + "x" * 1500, "tool_name": "read"})
        self.assertGreater(c._fit_tool_rounds(messages, tools=[]), 0)
        self.assertLessEqual(size(messages), int(room * config.TOOL_ROUNDS_CUT_TO))
        kept = [dict(m) for m in messages]
        for n in range(2):  # two more ordinary steps fit in what the cut freed: nothing earlier changes
            messages.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read"}}]})
            messages.append({"role": "tool", "content": "y" * 1500, "tool_name": "read"})
            self.assertEqual(c._fit_tool_rounds(messages, tools=[]), 0)
        self.assertEqual(messages[:len(kept)], kept)


class KeepGoingJudgedOnTheRequest(unittest.TestCase):
    def chat(self, request):
        c = Chat.__new__(Chat)
        c.project_manager = manager()
        (c.project_manager.active_workspace / "app.py").write_text("print(1)\n")
        c._job_request = request
        return c

    def test_no_tests_asked_for_none_demanded(self):
        c = self.chat("Make a counter app.")
        keep_going = c.KEEP_GOING_MARK + "Keep going ... run the checks with run_project_check, fix what fails."
        self.assertEqual(c._finish_coding_verification(keep_going), ("", ""))

    def test_tests_asked_for_still_demanded(self):
        c = self.chat("Make a counter app and run the tests.")
        self.assertTrue(c._finish_coding_verification(c.KEEP_GOING_MARK + "Keep going.")[1])

    def test_set_from_the_owners_own_turn(self):
        self.assertIn("self._job_request = self._active_user_text", SOURCE)


@unittest.skipUnless(shutil.which("git"), "needs git")
class BuildsStayOutOfHistory(unittest.TestCase):
    def test_builds_packages_and_caches_are_left_out(self):
        pm = manager(auto_git=True)
        w = pm.active_workspace
        (w / "app.py").write_text("print(1)\n")
        for folder in ("dist", "node_modules/x", "target/debug", ".pytest_cache"):
            (w / folder).mkdir(parents=True)
            (w / folder / "f").write_text("built")
        self.assertTrue(pm.snapshot("Pre-Bemo safety snapshot")["ok"])
        tracked = subprocess.run(["git", "ls-files"], cwd=w, capture_output=True, text=True).stdout.split()
        self.assertEqual(tracked, ["app.py"])
        self.assertEqual(pm.file_count(pm.active_slug), 2)  # app.py and the executable folder's file, not packages

    def test_a_history_that_has_them_lets_go(self):
        pm = manager(auto_git=True)
        w = pm.active_workspace
        (w / "app.py").write_text("print(1)\n")
        (w / "dist").mkdir()
        (w / "dist" / "app").write_text("built")
        pm.ensure_git(pm.active_slug)
        exclude = w / ".git" / "info" / "exclude"
        exclude.write_text("# BMO: Python's caches\n__pycache__/\n*.pyc\n")  # as it was before
        subprocess.run(["git", "add", "-A"], cwd=w, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "old"], cwd=w, check=True)
        pm.snapshot("Pre-Bemo safety snapshot")
        tracked = subprocess.run(["git", "ls-files"], cwd=w, capture_output=True, text=True).stdout.split()
        self.assertEqual(tracked, ["app.py"])
        self.assertTrue((w / "dist" / "app").exists())  # still on disk


class Npm(unittest.TestCase):
    def test_jest_alone_gets_its_flag(self):
        pm = manager()
        w = pm.active_workspace
        ran = []
        real = subprocess.run
        try:
            subprocess.run = lambda command, **kw: ran.append(command) or types.SimpleNamespace(returncode=0, stdout="ok")
            shutil_which = shutil.which
            import systems.projects as projects
            projects.shutil.which = lambda name: "/usr/bin/" + name
            group = projects.ProjectManager._run_in_group  # checks run in their own process group (2026-12-15)
            projects.ProjectManager._run_in_group = staticmethod(lambda command, *a, **k: ran.append(command) or ("ok", 0, False))
            (w / "package.json").write_text('{"scripts": {"test": "node --test"}}')
            pm.run_project_check("npm-test")
            (w / "package.json").write_text('{"scripts": {"test": "jest"}, "devDependencies": {"jest": "^30"}}')
            pm.run_project_check("npm-test")
        finally:
            subprocess.run = real
            projects.shutil.which = shutil_which
            projects.ProjectManager._run_in_group = group
        self.assertEqual(ran[0], ["npm", "test"])
        self.assertEqual(ran[1], ["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"])  # its packages
        self.assertEqual(ran[2], ["npm", "test", "--", "--runInBand"])

    def test_packages_needed_only_when_missing_or_older(self):
        pm = manager()
        w = pm.active_workspace
        (w / "package.json").write_text("{}")
        self.assertFalse(pm._node_packages_needed(w, {}))
        package = {"devDependencies": {"jest": "^30"}}
        self.assertTrue(pm._node_packages_needed(w, package))
        (w / "node_modules").mkdir()
        os.utime(w / "package.json", (1, 1))
        self.assertFalse(pm._node_packages_needed(w, package))


class Rust(unittest.TestCase):
    def test_the_newest_versioned_rust(self):
        root = Path(tempfile.mkdtemp())
        for version in ("rust-1.83", "rust-1.97", "rust-1.9"):
            (root / version / "bin").mkdir(parents=True)
            for tool in ("cargo", "rustc"):
                (root / version / "bin" / tool).write_text("")
        (root / "rust-1.99" / "bin").mkdir(parents=True)  # no cargo: not counted
        self.assertEqual(ProjectManager._newest_rust_bin(root), root / "rust-1.97" / "bin")
        self.assertIsNone(ProjectManager._newest_rust_bin(Path(tempfile.mkdtemp())))

    def test_listed_for_new_installs(self):
        packages = (ROOT / "installer" / "apt-packages-coding.txt").read_text().split()  # optional since 2026-12-16
        self.assertIn("cargo-1.97", packages)
        self.assertIn("rustc-1.97", packages)


@unittest.skipUnless(shutil.which("javac"), "needs a JDK")
class Java(unittest.TestCase):
    def test_compiled_and_its_tests_run(self):
        pm = manager()
        w = pm.active_workspace
        (w / "src").mkdir()
        (w / "src" / "Adder.java").write_text("public class Adder { static int add(int a, int b) { return a + b; } }\n")
        (w / "src" / "AdderTest.java").write_text(
            "public class AdderTest { public static void main(String[] a) {\n"
            "  if (Adder.add(2, 2) != 4) throw new AssertionError(\"2+2\"); System.out.println(\"ok\"); } }\n")
        report = pm.run_project_check("java-test", 120)
        self.assertTrue(report.startswith("exit=0"), report)
        self.assertIn("AdderTest: exit=0", report)
        (w / "src" / "Adder.java").write_text("public class Adder { static int add(int a, int b) { return a - b; } }\n")
        self.assertTrue(pm.run_project_check("java-test", 120).startswith("exit=1"))
        (w / "src" / "Adder.java").write_text("public class Adder { oops }\n")
        self.assertIn("Compiling failed", pm.run_project_check("java-test", 120))

    def test_offered_and_counted(self):
        self.assertIn('"go-test", "java-test"]', SOURCE)
        self.assertIn("java-test", Chat._FUNCTIONAL_CHECKS)


class QtApps(unittest.TestCase):
    def test_found(self):
        app = "from PySide6.QtWidgets import QApplication\napp = QApplication([])\napp.exec()\n"
        self.assertTrue(_QT_APP(app))
        self.assertFalse(_QT_APP("import re\nre.compile('x').exec()\n"))
        self.assertTrue(ProjectManager._window_app(app))

    @unittest.skipUnless(subprocess.run([sys.executable, "-c", "import PySide6"], capture_output=True).returncode == 0,
                         "needs PySide6")
    def test_each_button_pressed_and_a_crash_reported(self):
        pm = manager()
        (pm.active_workspace / "app.py").write_text(
            "import sys\nfrom PySide6.QtWidgets import QApplication, QMainWindow, QPushButton, QWidget, QVBoxLayout, "
            "QMessageBox\n"
            "class W(QMainWindow):\n"
            "    def __init__(self):\n"
            "        super().__init__(); box = QWidget(); lay = QVBoxLayout(box); self.setCentralWidget(box)\n"
            "        for text, fn in [('Add', self.add), ('Broken', lambda: 1 / 0), ('Quit', self.close)]:\n"
            "            b = QPushButton(text); b.clicked.connect(fn); lay.addWidget(b)\n"
            "        self.menuBar().addMenu('&File').addAction('&Save', self.add)\n"
            "    def add(self): QMessageBox.information(self, 'ok', 'added')\n"
            "if __name__ == '__main__':\n"
            "    app = QApplication(sys.argv); w = W(); w.show(); sys.exit(app.exec())\n")
        report = pm.run_project_check("python-gui-smoke", 60)
        self.assertTrue(report.startswith("exit=1"), report)
        self.assertIn("Pressing 'Broken' crashed", report)
        self.assertIn("ZeroDivisionError", report)
        self.assertNotIn("Pressing 'Add' crashed", report)
        self.assertNotIn("does not support", report)


class KeepGoingTurnsSecondRound(unittest.TestCase):
    """The second hunt of December 15: what a job spread over keep-going turns got wrong."""

    def chat(self):
        c = Chat.__new__(Chat)
        c.project_manager = manager()
        return c

    def test_they_stay_on_the_brain_doing_the_job(self):
        from systems.context_policy import direct_specialist_route
        text = Chat.KEEP_GOING_MARK + ("Keep going. Still open: A functional check failed on the current files. "
                                       "The failure still needs to be fixed and retested.")
        self.assertEqual(direct_specialist_route(text, config.MAIN_MODEL_PROFILE, images_selected=False,
                                                 recent_context=""), "ENGINEERING")  # why it's skipped for them
        self.assertIn('and not getattr(self, "_plan_step", None) and not keep_going_turn else None', SOURCE)
        self.assertIn('brains == "auto" and route_hops == 0 and not keep_going_turn', SOURCE)

    def test_the_executable_is_judged_on_the_owners_request(self):
        self.assertIn('getattr(self, "_job_request", "") if keep_going_turn else user_input))', SOURCE)

    def test_the_app_is_found_among_the_whole_jobs_files(self):
        c = self.chat()
        w = c.project_manager.active_workspace
        (w / "tests").mkdir()
        (w / "app.py").write_text("import tkinter as tk\nif __name__ == '__main__':\n    tk.Tk().mainloop()\n")
        (w / "protocol.py").write_text("X = 1\n")
        (w / "tests" / "test_app.py").write_text("import unittest\n")
        built = []
        c._build_project_executable = lambda path, data=(): built.append(path) or "exit=0\nExecutable built at x"
        c._job_files = ["app.py", "protocol.py"]       # earlier turns
        c.project_manager.written = ["protocol.py"]    # the last turn fixed only this
        c._finish_requested_package()
        self.assertEqual(built, ["app.py"])
        built.clear()
        c._job_files, c.project_manager.written = ["tool.py"], ["tests/test_app.py"]
        (w / "tool.py").write_text("print(1)\n")
        c._finish_requested_package()
        self.assertEqual(built, ["tool.py"])  # never the test

    def test_the_build_is_said_in_a_sentence(self):
        c = self.chat()
        self.assertEqual(c._package_spoken("exit=0\nExecutable built at /home/x/.cache/p/dist/app"), Chat.PACKAGE_BUILT)
        failed = c._package_spoken("exit=1\nPyInstaller build failed.\n" + "log line\n" * 400)
        self.assertTrue(failed.startswith(Chat.PACKAGE_FAILED))
        self.assertNotIn("log line", failed)
        self.assertEqual(c._package_spoken("Choose a saved .py file in the open project."),
                         "Choose a saved .py file in the open project.")
        self.assertIn("self.speak(self._package_spoken(packaged), display_text=packaged)", SOURCE)

    def test_they_carry_on_the_jobs_task(self):
        from systems.tasks import TaskLedger
        ledger = TaskLedger(Path(tempfile.mkdtemp()))
        first = ledger.begin_task("Build the drawing app.", project_slug="p", current_role="HEAVY_CODING")
        again = ledger.begin_task(Chat.KEEP_GOING_MARK + "Keep going.", project_slug="p", current_role="HEAVY_CODING",
                                  resume_task_id=first["id"])
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["original_request"], "Build the drawing app.")
        self.assertIn('resume_task_id=resume_task_id or (getattr(self, "_job_task_id", None) if keep_going_turn else None)',
                      SOURCE)

    def test_a_readme_after_the_tests_leaves_them_counting(self):
        c = self.chat()
        pm = c.project_manager
        (pm.active_workspace / "app.py").write_text("print(1)\n")
        pm.written = ["app.py"]
        c._project_check_evidence = [("pytest", True, c._code_revision())]
        pm.written = ["app.py", "README.md"]
        self.assertEqual(c._finish_coding_verification("Write it and run the tests."), ("", ""))
        pm.written = ["app.py", "README.md", "app.py"]  # code changed since: they don't count
        self.assertTrue(c._finish_coding_verification("Write it and run the tests.")[1])


if __name__ == "__main__":
    unittest.main()
