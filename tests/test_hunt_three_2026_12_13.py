"""The 20 bugs found in the third hunt, 2026-12-13: brain switches, saving code, the typing box, Heavy Coding's memory,
the app check, downloads and backups. One test (or a few lines of one) each."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import pygame

import config
from systems import code_blocks as cb
from systems import coding_memory as cm
from systems.chat import Chat
from systems.projects import ProjectManager
from systems.typing_box import MAX_CHARS, TypingBox
from chat_source import chat_source  # noqa: E402


def manager():
    root = Path(tempfile.mkdtemp())
    pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                        exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                        reindex_interval_seconds=0, auto_git=False)
    pm.open_project(pm.create_project("Shop")["slug"])
    return pm


class BrainSwitches(unittest.TestCase):
    def test_1_everyday_sentences_are_not_switches(self):
        c = Chat.__new__(Chat)
        for said in ("use the main breaker for the shop", "Change to engineering units please", "go back to main menu",
                     "Use the heavy coating on the deck boards.", "Use the coding standard from PEP 8",
                     "use the hammer for this", "use coating spray on the circuit board"):
            self.assertIsNone(c._extract_switch_target(said), said)
        for said, brain in (("use coding", "coding"), ("use the coding brain", "coding"), ("change to engineering",
                            "engineering"), ("go back to main", "normal"), ("use the main brain please", "normal"),
                            ("switch to coding and write a snake game", "coding"), ("use model coding", "coding")):
            self.assertEqual(c._match_profile_name(c._extract_switch_target(said)), brain, said)


class SavingCode(unittest.TestCase):
    def files(self, text, request="write it"):
        return [(f.path, f.content) for f in cb.extract_files(text, request)]

    def test_2_a_request_after_a_question_still_asks_for_files(self):
        for said in ("Why does the Add button crash? Fix it.", "Is the save broken? Please fix it.",
                     "Do the fix you suggested.", "Give it a reset button", "Put a score counter in the game",
                     "Where's the file? Also add a quit button.", "Go ahead"):
            self.assertTrue(cb.wants_files(said), said)
        for said in ("Why does it crash?", "Do you have a backup?", "Where's the file?", "Is it saved?"):
            self.assertFalse(cb.wants_files(said), said)

    def test_3_heres_the_fixed_file(self):
        self.assertEqual(self.files("Here's the fixed `app.py`:\n\n```python\nprint(1)\n```\n", "fix the crash"),
                         [("app.py", "print(1)\n")])
        # A run command naming it isn't the file: the block's language has to fit the name.
        self.assertEqual(self.files("Run it with `python app.py`:\n```bash\npython app.py\n```\n", "fix the crash"), [])

    def test_3_unsaved_code_is_said(self):
        c = Chat.__new__(Chat)
        c.project_manager = types.SimpleNamespace(written=[], active_slug=None)
        c._offer_just_accepted = lambda request: ""
        c._details_hint = lambda: " Say Hey BMO, text mode, to read the details."
        answer = "The fix:\n```python\nimport tkinter as tk\nroot = tk.Tk()\nroot.title('x')\nroot.mainloop()\n```\n"
        self.assertEqual(c._save_code_blocks("Why does it crash? Fix it.", answer),
                         "I couldn't save the code as a file. Say Hey BMO, text mode, to read the details.")
        c.project_manager.written = ["app.py"]  # a tool wrote it: nothing to say
        self.assertEqual(c._save_code_blocks("Fix it.", answer), "")
        self.assertEqual(c._save_code_blocks("Why does it crash?", answer), "")  # only a question

    def test_4_a_file_with_examples_inside_is_whole(self):
        readme = "File: README.md\n```markdown\n# Tool\n\nRun it:\n\n```bash\npython tool.py\n```\n\nThat's all.\n```\n"
        self.assertEqual(self.files(readme), [("README.md", "# Tool\n\nRun it:\n\n```bash\npython tool.py\n```\n\n"
                                                            "That's all.\n")])
        four = "File: README.md\n````markdown\n# Tool\n\n```\npython tool.py\n```\n````\n"
        self.assertEqual(self.files(four), [("README.md", "# Tool\n\n```\npython tool.py\n```\n")])
        two = "File: a.py\n```python\nx = 1\n```<tool_call>\nFile: b.py\n```python\ny = 2\n```\n"
        self.assertEqual(self.files(two), [("a.py", "x = 1\n"), ("b.py", "y = 2\n")])
        self.assertEqual(self.files("File: cut.py\n```python\nprint(1)\n"), [])  # never closed: cut off

    def test_17_a_path_line_isnt_a_name(self):
        self.assertEqual(self.files("Here's a config:\n```yaml\npath: data.csv\nrate: 5\n```\n", "make a config"), [])
        self.assertEqual(self.files("```python\n# File: tool.py\nprint(1)\n```\n"), [("tool.py", "# File: tool.py\nprint(1)\n")])

    def test_18_a_name_with_a_space(self):
        self.assertEqual(self.files("File: my game.py\n```python\nprint(1)\n```\n"), [("my game.py", "print(1)\n")])
        self.assertEqual(cb.safe_relative("my game.py"), "my game.py")
        self.assertIsNone(cb.safe_relative("dir/ lead.py"))


class TheTypingBox(unittest.TestCase):
    def box(self, clip=""):
        held = {"text": clip}
        box = TypingBox(lambda text: None, paste=lambda: held["text"])
        box.show()
        return box, held

    def test_5_up_and_down_move_through_a_pasted_program(self):
        box, held = self.box()
        box._history = ["first message"]
        held["text"] = "def add(a, b):\n    return a + b\n\nprint(add(1, 2))"
        box.key(pygame.K_v, pygame.KMOD_CTRL)
        box.key(pygame.K_UP)
        self.assertEqual(box.text, held["text"])  # never swapped for the last message
        self.assertEqual(box.cursor, held["text"].index("\n\nprint") + 1)  # the empty line above
        box.key(pygame.K_UP)
        self.assertEqual(box.cursor, held["text"].index("    return"))  # column 0 kept
        box.key(pygame.K_UP)
        box.key(pygame.K_UP)
        self.assertEqual(box.text[:box.cursor].count("\n"), 0)  # on the first line, and Up there stays put
        box.key(pygame.K_DOWN)
        self.assertEqual(box.text[:box.cursor].count("\n"), 1)
        box.key(pygame.K_x, 0, "x")
        self.assertIn("return a + b", box.text)
        one, _ = self.box()
        one._history = ["first message"]
        one.key(pygame.K_UP)
        self.assertEqual(one.text, "first message")  # one line: Up still brings back what was sent

    def test_13_a_paste_too_long_is_refused_and_said(self):
        box, held = self.box("x = 1\n" * 12000)
        box.key(pygame.K_v, pygame.KMOD_CTRL)
        self.assertEqual(box.text, "")
        self.assertEqual(box.notice, f"That's too long to paste: 72,000 characters, and the box takes {MAX_CHARS:,}.")
        box.key(pygame.K_a, 0, "a")
        self.assertEqual(box.notice, "")

    def test_19_tabs_are_drawn_as_spaces(self):
        from systems.render import FaceRenderer
        pygame.init()
        font = pygame.font.SysFont("DejaVu Sans", 20)
        self.assertEqual(FaceRenderer._tabs("\treturn 1"), "    return 1")
        rows = FaceRenderer._typing_rows(font, "\t" * 3 + "word " * 40, 300)
        for start, end in rows:
            self.assertLessEqual(font.size(FaceRenderer._tabs(("\t" * 3 + "word " * 40)[start:end]))[0], 300)

    def test_20_non_breaking_spaces_stay_spaces(self):
        box, _ = self.box("Set it to 10 mm and 5 V\tok")
        box.key(pygame.K_v, pygame.KMOD_CTRL)
        self.assertEqual(box.text, "Set it to 10 mm and 5 V\tok")


class Adapter:
    def __init__(self, windows):
        self.w, self.closed = dict(windows), []

    def available(self):
        return True, ""

    def windows(self):
        return dict(self.w)

    def close(self, wid):
        self.closed.append(wid)
        self.w.pop(wid, None)


def sleeper():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


class HeavyCodingMemory(unittest.TestCase):
    def setUp(self):
        self.old = cm.GENTLE_SECONDS, cm.EXIT_SECONDS, cm.FORCE_SECONDS
        cm.GENTLE_SECONDS, cm.EXIT_SECONDS, cm.FORCE_SECONDS = 0.3, 0.5, 1.0

    def tearDown(self):
        cm.GENTLE_SECONDS, cm.EXIT_SECONDS, cm.FORCE_SECONDS = self.old

    def test_6_an_app_left_running_without_windows_is_ended(self):
        proc = sleeper()
        self.addCleanup(proc.kill)
        adapter = Adapter({"w1": types.SimpleNamespace(pid=proc.pid, wm_class="google-chrome.Google-chrome")})
        self.assertTrue(cm.close_app(("Google Chrome", 1, proc.pid, ["w1"]), adapter))
        proc.wait(timeout=5)
        self.assertEqual(adapter.closed, ["w1"])

    def test_6_a_save_question_is_left_to_the_owner(self):
        proc = sleeper()
        self.addCleanup(proc.kill)

        class Asks(Adapter):
            def close(self, wid):
                self.closed.append(wid)  # "Save changes?" in the window itself: it stays open

        adapter = Asks({"w1": types.SimpleNamespace(pid=proc.pid, wm_class="paint.Paint")})
        self.assertFalse(cm.close_app(("Paint", 1, proc.pid, ["w1"]), adapter))
        self.assertIsNone(proc.poll())  # never forced

    def test_8_the_apps_windows_now_are_closed(self):
        proc = sleeper()
        self.addCleanup(proc.kill)
        adapter = Adapter({"w2": types.SimpleNamespace(pid=proc.pid, wm_class="google-chrome.Google-chrome")})
        cm.close_app(("Google Chrome", 1, proc.pid, ["w1"]), adapter)  # w1 was there when BMO asked
        self.assertEqual(adapter.closed, ["w2"])

    def test_7_and_9_a_refusal_reloads_the_last_brain_and_a_plan_step_offers(self):
        source = chat_source()
        self.assertIn("self._finish_heavy_switch(target, supervised, pin or plan_approved)", source)
        self.assertIn("self._reload_after_heavy_refused(old_model, old_profile)", source)
        c = Chat.__new__(Chat)
        c.supervisor = object()
        loads = []
        c._supervisor_switch_model = lambda model, **k: loads.append((model, k["preload"]))
        c._reload_after_heavy_refused("qwen3-main:30b", config.MAIN_MODEL_PROFILE)
        deadline = time.monotonic() + 5
        while not loads and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(loads, [("qwen3-main:30b", True)])


class TheAppCheck(unittest.TestCase):
    def test_10_only_tkinter_apps_are_tried(self):
        pm = manager()
        ws = pm.active_workspace
        (ws / "game.py").write_text("def mainloop():\n    print('hi')\n\nmainloop()\n", encoding="utf-8")
        (ws / "app.py").write_text("import tkinter as tk\nroot = tk.Tk()\nroot.mainloop()\n", encoding="utf-8")
        (ws / "star.py").write_text("from tkinter import *\nroot = Tk()\nroot.mainloop()\n", encoding="utf-8")
        self.assertEqual(sorted(pm.gui_smoke_apps(pm.active_slug)), ["app.py", "star.py"])

    def test_15_environments_arent_copied(self):
        pm = manager()
        ws = pm.active_workspace
        (ws / "app.py").write_text("import tkinter as tk\nroot = tk.Tk()\nroot.mainloop()\n", encoding="utf-8")
        for folder in (".venv", "node_modules", "data"):
            (ws / folder).mkdir()
            (ws / folder / "big.bin").write_bytes(b"x")
        copied = []

        def run(command, cwd, env, timeout, **kw):  # the copy, as the app check sees it
            copied.extend(p.relative_to(cwd).as_posix() for p in Path(cwd).rglob("*"))
            return "Started.", 0

        with mock.patch.object(ProjectManager, "_run_gui_smoke_program", staticmethod(run)), \
                mock.patch("systems.projects.shutil.which", return_value="/usr/bin/xvfb-run"):
            pm.run_project_check("python-gui-smoke", 30)
        self.assertIn("data/big.bin", copied)
        self.assertFalse(any(name.startswith((".venv", "node_modules")) for name in copied))

    def test_16_the_install_command_isnt_read_aloud(self):
        pm = manager()
        pm.take_written()
        pm.write_workspace_file("app.py", "import tkinter as tk\nroot = tk.Tk()\nroot.mainloop()\n")
        c = Chat.__new__(Chat)
        c.project_manager, c._project_mode, c._gui_checked, said = pm, (lambda: True), {}, []
        c.speak = lambda text, **k: said.append(text)
        c._project_check_approved = lambda kind: True
        report = ("Not run: the hidden screen needs xvfb and Python's Tkinter. "
                  "Install them with: sudo apt install xvfb python3-tk")
        with mock.patch.object(pm, "run_project_check", return_value=report):
            kept = c._try_new_app()
        self.assertEqual(said, ["Not run: the hidden screen needs xvfb and Python's Tkinter."])
        self.assertIn("sudo apt install", kept)  # still in the chat, for the screen


class DownloadsAndBackups(unittest.TestCase):
    def test_11_heavy_codings_size_doesnt_hold_back_the_rest(self):
        from systems import downloads as d
        state = d.DownloadState(Path(tempfile.mkdtemp()) / "downloads.json")
        state.data.update(started_at=1, announced=True, benchmark={"ok": True})
        with mock.patch.dict(d.EXTRA_WANTED, {d.HEAVY_CODING: lambda: True}):
            for spec in d.queue(state):
                state.set(spec.alias, status=d.DONE)
            for alias in d.EXTRA_GB:
                state.set(alias, status=d.DONE)
        state.set(d.VISION_BRAIN, status=d.WAITING)
        state.set(d.HEAVY_CODING, status=d.WAITING)
        started = []
        with mock.patch.object(d, "free_gb", return_value=30.0), \
                mock.patch.object(d, "DownloadState", return_value=state), \
                mock.patch.object(d, "reopen_for_new_extras", return_value=[]), \
                mock.patch.dict(d.EXTRA_INSTALLED, {a: (lambda: False) for a in d.EXTRA_INSTALLED}), \
                mock.patch.dict(d.EXTRA_WANTED, {d.HEAVY_CODING: lambda: True}), \
                mock.patch.object(d, "start_in_background", side_effect=lambda popen: started.append(1) or True):
            self.assertTrue(d.resume_if_unfinished())
            self.assertEqual(started, [1])
            self.assertNotIn(d.HEAVY_CODING, state.models())  # left out this time, listed again next start
            with mock.patch.object(d, "free_gb", return_value=5.0):
                state.set(d.HEAVY_CODING, status=d.WAITING)
                self.assertFalse(d.resume_if_unfinished())  # nothing fits: nothing starts, as before

    def test_12_a_backup_leaves_out_saved_readings(self):
        from systems.backup import FullBackupManager
        backup = FullBackupManager.__new__(FullBackupManager)
        backup.data_root = Path("/data")
        self.assertIn("saved-chats", backup._data_copy_ignore("/data/engine", ["saved-chats", "brain-files.json"]))
        self.assertNotIn("brain-files.json", backup._data_copy_ignore("/data/engine", ["saved-chats", "brain-files.json"]))


class LongPastes(unittest.TestCase):
    def test_14_a_pasted_program_stays_whole_for_the_next_turns(self):
        c = Chat.__new__(Chat)
        c.memory_store = mock.Mock(add_message=mock.Mock(return_value=7))
        c.session_id, c.active_profile_name, c.chat_history, c.chat_history_ids = "s", "coding", [], []
        c._project_mode = lambda: True
        c._project_for_message = lambda role, content: "shop"
        c.project_manager = mock.Mock()
        c.project_manager._read_metadata.return_value = {"project_id": "shop-id"}
        c._history_guard = lambda: __import__("contextlib").nullcontext()
        program = "START\n" + "x = 1\n" * 7000 + "THE END"
        try:
            c._record_message("user", program)
        except Exception:
            pass  # what comes after the append needs more of BMO
        self.assertEqual(c.chat_history[0]["content"], program)


if __name__ == "__main__":
    unittest.main()
