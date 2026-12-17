"""The 13 bugs found in the fourth hunt, 2026-12-13: code noted as saved when it wasn't, where outside files go, Heavy
Coding's reload, the update's wording, and smaller ones. One test (or a few lines of one) each."""
import os
from pathlib import Path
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
from systems import compaction
from systems.chat import Chat
from systems.projects import ProjectManager
from systems.typing_box import TypingBox

CODE = "x = 1\n" * 12


def manager():
    root = Path(tempfile.mkdtemp())
    pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                        exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000, retrieval_chunks=2,
                        reindex_interval_seconds=0, auto_git=False)
    pm.open_project(pm.create_project("Shop")["slug"])
    return pm


class CodeTheBrainIsTold(unittest.TestCase):
    def test_1_saved_only_when_the_project_holds_it(self):
        pm = manager()
        c = Chat.__new__(Chat)
        c.project_manager = pm
        answer = f"It crashes. Here's the fix:\n\nFile: app.py\n```python\n{CODE}```\nDone.\n"
        kept = compaction.tidy_text(answer, named_only=True, saved=c._code_saved_check())
        self.assertIn(CODE, kept)  # not saved: the brain keeps the code itself
        self.assertNotIn("saved in the project", kept)
        pm.write_workspace_file("app.py", CODE)
        kept = compaction.tidy_text(answer, named_only=True, saved=c._code_saved_check())
        self.assertIn("[the code for app.py was shown here; it's saved in the project]", kept)
        pm.write_workspace_file("app.py", CODE + "y = 2\n")  # changed since: shown, not claimed saved
        self.assertIn("[the code for app.py was shown here]\n", compaction.tidy_text(answer, saved=c._code_saved_check()))

    def test_5_a_bare_example_in_a_readme(self):
        files = lambda text: [(f.path, f.content) for f in cb.extract_files(text, "write it")]
        readme = "File: README.md\n```markdown\n# Tool\n\nRun it:\n\n```\npython tool.py\n```\n\nThat's all.\n```\n"
        self.assertEqual(files(readme), [("README.md", "# Tool\n\nRun it:\n\n```\npython tool.py\n```\n\nThat's all.\n")])
        then = "File: README.md\n```markdown\n# Tool\n```\n\nThen run:\n```\nnpm start\n```\n"
        self.assertEqual(files(then), [("README.md", "# Tool\n")])  # its own closing fence, then a command shown
        two = "File: README.md\n```markdown\n# Tool\n```\nFile: app.py\n```python\nprint(1)\n```\n"
        self.assertEqual(files(two), [("README.md", "# Tool\n"), ("app.py", "print(1)\n")])

    def test_6_a_readme_with_an_example_is_shortened_whole(self):
        readme = ("File: README.md\n```markdown\n# Tool\n" + "line\n" * 10 + "```bash\npython tool.py\n```\n\n"
                  "That's all.\n```\nAfter.\n")
        self.assertEqual(compaction.tidy_text(readme, saved=lambda name, code: True),
                         "[the code for README.md was shown here; it's saved in the project]\nAfter.\n")


class WhereOutsideFilesGo(unittest.TestCase):
    def named(self, request, path):
        c = Chat.__new__(Chat)
        c._agent_request = request
        return c._owner_named_place(Path.home() / path)

    def test_2_a_file_name_or_on_the_desktop(self):
        for request in ("save snake.py to my desktop", "Save it on the desktop", "put a copy on the Desktop",
                        "write snake.py to ~/Desktop", "save it to my desktop"):
            self.assertTrue(self.named(request, "Desktop/snake.py"), request)
        self.assertTrue(self.named("Write a snake game and save snake_game.py in my Documents folder",
                                   "Documents/snake_game.py"))
        for request in ("write a game about the desktop", "Put the button on the left"):
            self.assertFalse(self.named(request, "Desktop/snake.py"), request)

    def test_8_dont_save_it_there(self):
        self.assertFalse(self.named("Don't save it to the desktop, keep it in the project", "Desktop/snake.py"))
        self.assertFalse(self.named("never write it to my desktop", "Desktop/snake.py"))


class HeavyCoding(unittest.TestCase):
    def test_3_stays_loaded_and_says_why_it_failed(self):
        if "heavy-coding" in config.MODEL_PROFILES:
            self.assertEqual(config.MODEL_PROFILES["heavy-coding"]["keep_alive"], -1)
        self.assertIn('"keep_alive": -1,', (ROOT / "config.py").read_text())
        c = Chat.__new__(Chat)
        line = c._heavy_short_line(RuntimeError("Heavy Coding needs 22.5 GiB available before loading; 18.0 GiB"))
        self.assertEqual(line, "Heavy Coding needs about 22.5 gigabytes free to load, and 18.0 were available "
                               "after unloading the previous brain. That's about 4.5 gigabytes short.")
        self.assertEqual(c._heavy_short_line(RuntimeError("connection refused")), "")
        self.assertIn("announce = (self._heavy_short_line(exc)", (ROOT / "systems" / "chat.py").read_text())

    def test_13_a_reload_never_undoes_a_newer_switch(self):
        c = Chat.__new__(Chat)
        c.supervisor = object()
        loads, gate = [], __import__("threading").Event()

        def switch(model, **kwargs):
            loads.append(model)

        c._supervisor_switch_model = switch
        c._switches_started = 5
        with mock.patch("threading.Thread") as thread:
            c._reload_after_heavy_refused("qwen3-main:30b", config.MAIN_MODEL_PROFILE)
            reload = thread.call_args.kwargs["target"]
        c._switches_started = 6  # "switch to heavy coding" again before it ran
        reload()
        self.assertEqual(loads, [])
        c._switches_started = 5
        reload()
        self.assertEqual(loads, ["qwen3-main:30b"])


class TheUpdate(unittest.TestCase):
    def test_4_the_new_download_is_named(self):
        from systems import downloads, updates
        updater = updates.Updater.__new__(updates.Updater) if hasattr(updates, "Updater") else None
        source = (ROOT / "systems" / "updates.py").read_text()
        self.assertIn('f" My new {what} needs about', source)
        self.assertIn('f" I\'m also downloading my new {what} in the background.', source)
        owner = next(cls for cls in vars(updates).values() if isinstance(cls, type) and hasattr(cls, "new_downloads"))
        fake = owner.__new__(owner)
        with mock.patch.object(downloads, "reopen_for_new_extras", return_value=[downloads.HEAVY_CODING]), \
                mock.patch.object(downloads, "DownloadState", return_value=types.SimpleNamespace()), \
                mock.patch.object(downloads, "space_short_gb", return_value=0.0), \
                mock.patch.object(downloads, "start_in_background") as start:
            self.assertEqual(fake.new_downloads(), {"new": [downloads.HEAVY_CODING], "short_gb": 0.0,
                                                    "what": "heavy coding brain"})
        start.assert_called_once()
        shorts = {frozenset(): 18.0, frozenset({downloads.HEAVY_CODING}): 0.0}
        with mock.patch.object(downloads, "reopen_for_new_extras",
                               return_value=[downloads.HEAVY_CODING, downloads.MEMO_HEARING]), \
                mock.patch.object(downloads, "DownloadState", return_value=types.SimpleNamespace()), \
                mock.patch.object(downloads, "space_short_gb",
                                  side_effect=lambda state, leave_out=(): shorts[frozenset(leave_out)]), \
                mock.patch.object(downloads, "resume_if_unfinished") as resume, \
                mock.patch.object(downloads, "start_in_background") as start:
            result = fake.new_downloads()
        self.assertEqual((result["short_gb"], result["what"]), (18.0, "heavy coding brain"))
        resume.assert_called_once()  # the rest go ahead without it
        start.assert_not_called()


class Smaller(unittest.TestCase):
    def test_7_a_paste_on_his_face_stays_whole(self):
        c = Chat.__new__(Chat)
        c.memory_store = mock.Mock(add_message=mock.Mock(return_value=7))
        c.session_id, c.active_profile_name, c.chat_history, c.chat_history_ids = "s", "normal", [], []
        c._project_mode = lambda: False
        c._project_for_message = lambda role, content: None
        c._history_guard = lambda: __import__("contextlib").nullcontext()
        program = "START\n" + "x = 1\n" * 2000 + "THE END"
        try:
            c._record_message("user", program)
        except Exception:
            pass  # what comes after the append needs more of BMO
        self.assertEqual(c.chat_history[0]["content"], program)

    def test_9_the_crash_is_said_without_a_path(self):
        pm = manager()
        pm.take_written()
        for name in ("a.py", "b.py"):
            pm.write_workspace_file(name, "import tkinter as tk\nroot = tk.Tk()\nroot.mainloop()\n")
        c = Chat.__new__(Chat)
        c.project_manager, c._project_mode, c._gui_checked, said = pm, (lambda: True), {}, []
        c.speak = lambda text, **k: said.append(text)
        c._project_check_approved = lambda kind: True
        report = ("exit=1\na.py:\nStarted.\nPressed 2 button(s) and menu command(s); 0 crash(es).\n\n"
                  "b.py:\nStarted.\nPressing 'Add' crashed:\nTypeError: x\nPressed 1 button(s); 1 crash(es).")
        with mock.patch.object(pm, "run_project_check", return_value=report):
            kept = c._try_new_app()
        self.assertEqual(said, [Chat.TRIED_APP_CRASHED])  # no path read aloud (2026-12-16); the report says which
        self.assertIn("b.py:\nStarted.\nPressing 'Add' crashed", kept)

    def test_10_home_and_end_go_by_lines(self):
        box = TypingBox(lambda text: None, paste=lambda: "first line\nsecond line\nthird")
        box.show()
        box.key(pygame.K_v, pygame.KMOD_CTRL)
        box.key(pygame.K_UP)
        box.key(pygame.K_HOME)
        self.assertEqual(box.cursor, box.text.index("second"))
        box.key(pygame.K_END)
        self.assertEqual(box.cursor, box.text.index("\nthird"))
        box.key(pygame.K_HOME, pygame.KMOD_CTRL)
        self.assertEqual(box.cursor, 0)
        box.key(pygame.K_END, pygame.KMOD_CTRL)
        self.assertEqual(box.cursor, len(box.text))

    def test_11_the_delete_box_counts_the_owners_files(self):
        pm = manager()
        ws = pm.active_workspace
        (ws / "app.py").write_text("print(1)\n", encoding="utf-8")
        (ws / "__pycache__").mkdir()
        (ws / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"x")
        self.assertEqual(pm.file_count(pm.active_slug), 1)

    def test_12_the_installer_brings_zenity(self):
        packages = (ROOT / "installer" / "apt-packages.txt").read_text().split()
        self.assertIn("zenity", packages)


class ProjectNamedFolder(unittest.TestCase):
    def test_a_folder_named_after_the_project_is_the_project(self):
        # Simulated voice test 2026-12-13: Heavy Coding wrote voice_sim/counter_app.py in the Voice Sim project.
        root = Path(tempfile.mkdtemp())
        pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".py",),
                            exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                            retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
        pm.open_project(pm.create_project("Voice Sim")["slug"])
        ws = pm.active_workspace
        for name in ("voice_sim/counter_app.py", "Voice Sim/counter_app.py", "voice-sim/counter_app.py"):
            self.assertEqual(pm._safe_workspace_path(name, writing=True), (ws / "counter_app.py").resolve(), name)
        self.assertEqual(pm.write_workspace_file("voice_sim/counter_app.py", "print(1)\n"), "wrote counter_app.py")
        self.assertEqual(pm.read_workspace_file("voice_sim/counter_app.py"), "1: print(1)")
        # Kept: a package of that name, a folder that's there, deeper paths, other folders.
        self.assertEqual(pm._safe_workspace_path("voice_sim/__init__.py", writing=True),
                         (ws / "voice_sim" / "__init__.py").resolve())
        self.assertEqual(pm._safe_workspace_path("src/app.py", writing=True), (ws / "src" / "app.py").resolve())
        self.assertEqual(pm._safe_workspace_path("voice_sim/a/b.py", writing=True),
                         (ws / "voice_sim" / "a" / "b.py").resolve())
        (ws / "voice_sim").mkdir()
        self.assertEqual(pm._safe_workspace_path("voice_sim/x.py", writing=True), (ws / "voice_sim" / "x.py").resolve())


if __name__ == "__main__":
    unittest.main()
