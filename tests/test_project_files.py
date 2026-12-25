"""Files into a project (2026-12-09): dropped on BMO's window in project mode, or brought in by voice or typing from
Downloads or another folder. Copied (never moved), checked, never over another file, and sent with the next message."""
import collections
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from systems import library, project_files as pf
from systems.chat import Chat, State
from systems.interface import InterfaceSettings
from systems.persistence import MemoryStore
from systems.projects import ProjectManager
from windows_skips import full_edition  # noqa: E402


def home_with(files):
    """A pretend home folder: {"Downloads/a.txt": "words", ...}, made older to newer in the order given."""
    home = Path(tempfile.mkdtemp())
    for n, (name, words) in enumerate(files.items()):
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(words if isinstance(words, bytes) else words.encode())
        os.utime(path, (1_000_000 + n, 1_000_000 + n))
    return home


class Asking(unittest.TestCase):
    def test_ways_to_ask(self):
        for said, want in (
                ("bring in bracket.stl from downloads", {"name": "bracket stl", "folder": "downloads"}),
                ("Hey BMO, bring in bracket dot STL from my downloads.", {"name": "bracket stl", "folder": "downloads"}),
                ("add the newest download to the project", {"newest": 1, "folder": "downloads"}),
                ("add the newest 2 downloads to the project", {"newest": 2}),
                ("put the last thing I downloaded in the project", {"newest": 1, "folder": "downloads"}),
                ("import my notes from documents", {"name": "notes", "folder": "documents"}),
                ("add everything from my desktop", {"all": True, "folder": "desktop"}),
                ("grab the latest picture from downloads", {"newest": 1, "pictures": True}),
                ("move cutlist.py from downloads into the project", {"name": "cutlist py", "move": True}),
                ("add bracket.stl to the project", {"name": "bracket stl", "folder": None}),
                ("bring in the file called wall photo from pictures", {"name": "wall photo", "folder": "pictures"}),
                # Live 2026-12-10: "Bring in the newest download." went to the brain; download says the folder.
                ("Bring in the newest download.", {"newest": 1, "folder": "downloads", "to_project": False}),
                ("bring in my latest download", {"newest": 1, "folder": "downloads"}),
                ("bring in the newest 2 downloads", {"newest": 2, "folder": "downloads"}),
                ("grab the last thing I downloaded", {"newest": 1, "folder": "downloads"}),
                ("add what I just downloaded", {"newest": 1, "folder": "downloads"}),
                ("get the file I just downloaded", {"newest": 1, "folder": "downloads"}),
                ("bring in the latest picture I downloaded", {"newest": 1, "pictures": True, "folder": "downloads"}),
                ("bring in the newest down load", {"newest": 1, "folder": "downloads"})):
            asked = pf.request(said)
            self.assertIsNotNone(asked, said)
            for key, value in want.items():
                self.assertEqual(asked[key], value, (said, key))

    def test_not_asking(self):
        for said in ("take a picture", "add a step", "add a step to the plan", "add it to the project", "get going",
                     "add milk", "bring in download manager", "get the newest thing", "load the latest picture"):
            self.assertIsNone(pf.request(said), said)


class Finding(unittest.TestCase):
    def setUp(self):
        self.home = home_with({"Downloads/old notes.txt": "a", "Downloads/Bracket.STL": b"solid", "Downloads/wall.jpg": b"jpg",
                               "Downloads/movie.mkv.part": b"x", "Documents/Shelf Plans/cut.txt": "cut",
                               "Downloads/newest thing.pdf": b"%PDF"})
        self.downloads = self.home / "Downloads"

    def names(self, said, folder=None):
        return [p.name for p in pf.find(pf.request(said), folder or self.downloads)]

    def test_by_name_newest_and_all(self):
        self.assertEqual(self.names("bring in bracket.stl from downloads"), ["Bracket.STL"])
        self.assertEqual(self.names("bring in bracket from downloads"), ["Bracket.STL"])
        self.assertEqual(self.names("bring in braket from downloads"), ["Bracket.STL"])  # a near miss still finds it
        self.assertEqual(self.names("add the newest download to the project"), ["newest thing.pdf"])  # not the .part
        self.assertEqual(self.names("add the newest 2 downloads to the project"), ["newest thing.pdf", "wall.jpg"])
        self.assertEqual(self.names("grab the latest picture from downloads"), ["wall.jpg"])
        self.assertEqual(sorted(self.names("add everything from downloads")),
                         ["Bracket.STL", "newest thing.pdf", "old notes.txt", "wall.jpg"])
        self.assertEqual(self.names("bring in the dishwasher from downloads"), [])

    def test_folders(self):
        self.assertEqual(pf.folder_for("downloads", self.home), self.downloads)
        self.assertEqual(pf.folder_for("shelf plans", self.home), self.home / "Documents" / "Shelf Plans")
        self.assertEqual(pf.folder_for(str(self.downloads), self.home), self.downloads)
        self.assertIsNone(pf.folder_for("the morning", self.home))


class Copying(unittest.TestCase):
    def test_a_conflicting_folder_is_published_whole_under_a_free_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, workspace = root / "source" / "tool", root / "workspace"
            (source / "assets").mkdir(parents=True)
            (source / "assets" / "icon.txt").write_text("icon")
            (source / "main.py").write_text("main")
            (workspace / "tool").mkdir(parents=True)
            (workspace / "tool" / "assets").write_text("existing asset entry")
            destination, = pf.copy_in([source], workspace)
            self.assertNotEqual(destination, workspace / "tool")
            self.assertEqual((destination / "assets" / "icon.txt").read_text(), "icon")
            self.assertEqual((destination / "main.py").read_text(), "main")
            self.assertFalse((workspace / "tool" / "main.py").exists())

    def test_a_copy_failure_does_not_publish_part_of_a_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, workspace = root / "tool", root / "workspace"
            source.mkdir()
            (source / "a.txt").write_text("a")
            (source / "b.txt").write_text("b")
            copy_file = pf._copy_file

            def fail_second(item, destination):
                if item.name == "b.txt":
                    raise OSError("disk full")
                return copy_file(item, destination)

            with mock.patch.object(pf, "_copy_file", side_effect=fail_second), self.assertRaises(OSError):
                pf.copy_in([source], workspace)
            self.assertEqual(list(workspace.iterdir()), [])

    def test_copied_checked_and_never_over_another(self):
        home = home_with({"Downloads/notes.txt": "new words", "Downloads/plans/a.txt": "a", "Downloads/plans/.hidden": "h"})
        workspace = Path(tempfile.mkdtemp())
        (workspace / "notes.txt").write_text("the project's own notes")
        placed = pf.copy_in([home / "Downloads" / "notes.txt", home / "Downloads" / "plans"], workspace)
        self.assertEqual([p.name for p in placed], ["notes (2).txt", "plans"])
        self.assertEqual((workspace / "notes.txt").read_text(), "the project's own notes")  # never over it
        self.assertTrue((home / "Downloads" / "notes.txt").exists())  # a copy: the original stays
        self.assertEqual(sorted(p.name for p in (workspace / "plans").iterdir()), ["a.txt"])
        again = pf.copy_in([home / "Downloads" / "notes.txt"], workspace)
        self.assertEqual(again[0].name, "notes (2).txt")  # the same file isn't copied twice
        self.assertEqual(sorted(p.name for p in workspace.iterdir()), ["notes (2).txt", "notes.txt", "plans"])

    def test_concurrent_imports_keep_both_versions(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sources = [(base / parent / "notes.txt") for parent in ("a", "b")]
            for path in sources:
                path.parent.mkdir()
                path.write_text(path.parent.name)
            workspace = base / "workspace"
            copy2 = pf.shutil.copy2
            copying = threading.Barrier(2)

            def stage(source, destination):
                copied = copy2(source, destination)
                copying.wait(timeout=5)
                return copied

            with mock.patch.object(pf.shutil, "copy2", side_effect=stage), ThreadPoolExecutor(2) as workers:
                copies = list(workers.map(lambda source: pf.copy_in([source], workspace)[0], sources))
            self.assertEqual({p.read_text() for p in copies}, {"a", "b"})
            self.assertEqual({p.name for p in workspace.iterdir()}, {"notes.txt", "notes (2).txt"})

    def test_empty_folders_are_copied_and_recursive_import_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / "original"
            (source / "empty").mkdir(parents=True)
            workspace = base / "project"
            target, = pf.copy_in([source], workspace)
            self.assertTrue((target / "empty").is_dir())
            with self.assertRaises(ValueError):
                pf.copy_in([base], workspace)

    def test_preview_read_obeys_the_character_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log.txt"
            path.write_text("é" * 50000, encoding="utf-8")
            shown = pf.brief([path], path.parent, sees_pictures=False, room=300)
            self.assertEqual(shown.count("é"), 300)
            self.assertIn("the rest is in the project's copy", shown)

    def test_what_the_brain_is_told(self):
        workspace = Path(tempfile.mkdtemp())
        for name, words in (("cut.py", "print('cut')\n"), ("wall.jpg", b"jpg"), ("bracket.stl", b"\x00solid")):
            (workspace / name).write_bytes(words if isinstance(words, bytes) else words.encode())
        paths = [workspace / n for n in ("cut.py", "wall.jpg", "bracket.stl")]
        told = pf.brief(paths, workspace, sees_pictures=False)
        self.assertEqual(told.splitlines()[0], "The owner attached these files to this message; each is saved in the "
                                               "project:")
        self.assertIn("- cut.py (13 bytes; its words):\n```\nprint('cut')\n\n```", told)
        self.assertIn("- wall.jpg (3 bytes, a picture you can't see; the Vision brain can look at it)", told)
        self.assertIn("- bracket.stl (6 bytes; not text, so not shown here)", told)
        self.assertIn("given to you with this message", pf.brief(paths, workspace, sees_pictures=True))
        # Live 2026-12-12: a text file with no ending, and a PDF, were "not text" and Main couldn't answer.
        (workspace / "Pickles").write_bytes(b"We love pickles.\n")  # bytes: Windows would write \r\n
        (workspace / "spec.pdf").write_bytes(b"%PDF-1.4 \x00 binary")
        page = mock.Mock(extract_text=lambda: "Fan spec: 23.8 V")
        with mock.patch("pypdf.PdfReader", return_value=mock.Mock(pages=[page])):
            told = pf.brief([workspace / "Pickles", workspace / "spec.pdf"], workspace, sees_pictures=False)
        self.assertIn("- Pickles (17 bytes; its words):\n```\nWe love pickles.\n\n```", told)
        self.assertIn("- spec.pdf (17 bytes; its words, already read for you):\n```\nFan spec: 23.8 V\n```", told)
        # A scanned PDF is only a picture (live 2026-12-12, upside down): read off it, the right way up
        # (systems/ocr_cache.py, which has its own tests for turning pages).
        picture = mock.Mock(image=mock.Mock(width=1400, height=800))
        scanned = mock.Mock(extract_text=lambda: "", images=[picture])
        with mock.patch("pypdf.PdfReader", return_value=mock.Mock(pages=[scanned])), \
                mock.patch("shutil.which", return_value="/usr/bin/tesseract"), \
                mock.patch("systems.ocr_cache.upright_words", return_value="SHIP TO: 2 LBS") as read:
            told = pf.brief([workspace / "spec.pdf"], workspace, sees_pictures=False)
        self.assertIs(read.call_args.args[0], picture.image)
        self.assertIn("(read off a picture of the page, so a word may be wrong)\nSHIP TO: 2 LBS", told)
        with mock.patch("pypdf.PdfReader", return_value=mock.Mock(pages=[scanned])), \
                mock.patch("shutil.which", return_value=None):  # no Tesseract: told it isn't text
            self.assertIn("not text, so not shown here", pf.brief([workspace / "spec.pdf"], workspace,
                                                                  sees_pictures=False))
        with mock.patch("pypdf.PdfReader", side_effect=ValueError("broken")):
            self.assertIn("- spec.pdf (17 bytes; not text, so not shown here)",
                          pf.brief([workspace / "spec.pdf"], workspace, sees_pictures=False))
        (workspace / "long.txt").write_text("x" * 9000)
        self.assertIn("[... the rest is in the project's copy]", pf.brief([workspace / "long.txt"], workspace,
                                                                          sees_pictures=False))


def chat(home):
    root = Path(tempfile.mkdtemp())
    c = Chat.__new__(Chat)
    c.project_manager = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                                       exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                                       retrieval_chunks=2, reindex_interval_seconds=0.0, auto_git=False)
    c.memory_store = MemoryStore(root / "memory.db")
    c.session_id = c.memory_store.start_session()
    c.interface_settings = InterfaceSettings(root / "interface.json")
    c.library_view = library.LibraryView()
    c.active_profile_name = "normal"
    c.state = State.READY
    c._visual_lock = threading.RLock()
    c._live_user_text = c._live_assistant_text = ""
    c._typed = collections.deque()
    c.note_user_activity = lambda: None
    c.said = []
    c._say_local = lambda command, text: c.said.append(text) or True
    c.speak = c.said.append
    c._archive_local_exchange = lambda *a, **k: None
    c._music_playing = lambda: False
    c._installed_ollama_models = lambda: []
    c.chat_history, c.chat_history_ids = [], []
    c._files_home = home
    return c


@full_edition('project mode')
class InProjectMode(unittest.TestCase):
    def setUp(self):
        self.home = home_with({"Downloads/notes.txt": "shelf notes", "Downloads/wall.jpg": b"jpg"})
        self.c = chat(self.home)
        self.c.project_manager.create_project("Garage Shelf")
        self.c._open_project_list("project mode")
        self.workspace = self.c.project_manager.active_workspace

    def attached(self):
        return [p.name for p in self.c._attachments()]

    def test_bringing_one_in(self):
        c = self.c
        self.assertTrue(c._handle_bring_files("bring in notes.txt from downloads"))
        self.assertEqual(c.said[-1], "Got notes.txt from Downloads. It goes with your next message.")
        self.assertEqual((self.workspace / "notes.txt").read_text(), "shelf notes")
        self.assertEqual(self.attached(), ["notes.txt"])
        self.assertTrue(c._handle_bring_files("move the newest download into the project"))
        self.assertEqual(c.said[-1], "Got wall.jpg from Downloads. It goes with your next message. I copied it, so "
                                     "the original is still in Downloads.")
        self.assertTrue((self.home / "Downloads" / "wall.jpg").exists())
        self.assertEqual(self.attached(), ["notes.txt", "wall.jpg"])

    def test_not_found_and_not_for_us(self):
        c = self.c
        self.assertTrue(c._handle_bring_files("bring in the dishwasher from downloads"))
        self.assertEqual(c.said[-1], "I couldn't find anything called dishwasher in Downloads.")
        self.assertFalse(c._handle_bring_files("get the latest news from reddit"))  # no such folder: not about files
        self.assertFalse(c._handle_bring_files("add milk in the morning"))
        c.project_manager.close_project()
        self.assertTrue(c._handle_bring_files("bring in notes.txt from downloads"))
        self.assertEqual(c.said[-1], "Open a project first, and then I'll bring it in.")

    def test_pending_attachments_do_not_cross_projects(self):
        c = self.c
        c._visual_lock = threading.Lock()
        c._selected_image_paths = []
        self.assertTrue(c._handle_bring_files("bring in notes.txt from downloads"))
        self.assertEqual(self.attached(), ["notes.txt"])
        self.assertIn("notes.txt", c._take_attachments("review this"))
        self.assertIn("shelf notes", c._files_brief())
        self.assertTrue(c._handle_bring_files("bring in notes.txt from downloads"))
        first_project = c.project_manager.active_slug
        c.project_manager.create_project("Other project")
        c._switch_project(None, "other-project")
        self.assertNotEqual(c.project_manager.active_slug, first_project)
        self.assertEqual(self.attached(), [])
        self.assertEqual(c._files_brief(), "")
        self.assertEqual(c._take_attachments("review this"), "review this")

    def test_dropped_on_the_window(self):
        c = self.c
        c.submit_drop(str(self.home / "Downloads" / "notes.txt"))
        deadline = time.monotonic() + 5
        while not self.attached() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.attached(), ["notes.txt"])
        self.assertEqual(c._project_mode_status({"model_switch_active": False, "indicator": "ready"}, 1.0)["attached"],
                         ["notes.txt"])
        c.unattach("notes.txt")
        self.assertEqual(self.attached(), [])
        self.assertTrue((self.workspace / "notes.txt").exists())  # taken off the message, still in the project

    def test_open_file_button_copies_selected_files_to_the_next_message(self):
        from systems.typing_box import ProjectAction
        c = self.c
        picks = [self.home / "Downloads" / name for name in ("notes.txt", "wall.jpg")]
        c._project_dialog = mock.Mock(return_value="\x1f".join(map(str, picks)))
        c._desktop_gtk = False  # Zenity's chooser (no desktop GTK); never a real window in a test
        c._run_project_action(ProjectAction("open_file", c.project_manager.active_slug))
        deadline = time.monotonic() + 5
        while len(self.attached()) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.attached(), ["notes.txt", "wall.jpg"])
        self.assertEqual([(self.workspace / path.name).read_bytes() for path in picks],
                         [path.read_bytes() for path in picks])
        self.assertIn("--multiple", c._project_dialog.call_args.args)

    def test_open_file_uses_bmos_own_chooser_when_the_desktop_has_gtk(self):
        # Live 2026-12-12: Zenity's opened with a folder picked; with two files Ctrl-clicked too, OK did nothing.
        c = self.c
        c._run_dialog = mock.Mock(return_value=str(self.home / "Downloads" / "notes.txt"))
        c._project_dialog = mock.Mock()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as probe:
            c._desktop_gtk = None
            self.assertEqual(c._pick_files(self.home / "Downloads", "Attach files"),
                             str(self.home / "Downloads" / "notes.txt"))
            c._pick_files(self.home / "Downloads", "Attach files")
        probe.assert_called_once()  # checked once
        command = c._run_dialog.call_args.args[0]
        self.assertEqual(command[0], "/usr/bin/python3")
        self.assertTrue(Path(command[2]).as_posix().endswith("tools/pick_files.py"))
        self.assertEqual(command[3:], [str(self.home / "Downloads"), "Attach files"])
        c._project_dialog.assert_not_called()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=1)):
            c._desktop_gtk = None
            c._pick_files(self.home / "Downloads", "Attach files")
        self.assertIn("--multiple", c._project_dialog.call_args.args)  # no desktop GTK: Zenity's
        self.assertTrue((ROOT / "tools" / "pick_files.py").is_file())

    def test_dropped_outside_project_mode(self):
        c = self.c
        c.library_view.close()
        c.submit_drop(str(self.home / "Downloads" / "notes.txt"))
        self.assertEqual(self.attached(), [])
        self.assertFalse((self.workspace / "notes.txt").exists())
        self.assertEqual(len(c._typed), 1)  # BMO says how, when he's listening

    def test_they_go_with_the_next_message(self):
        c = self.c
        c._handle_bring_files("bring in notes.txt from downloads")
        c._handle_bring_files("bring in wall.jpg from downloads")
        c._selected_image_paths, c._active_task_id = [], None
        said = c._take_attachments("what do you think")
        self.assertEqual(said, "what do you think\n[Attached: notes.txt, wall.jpg]")
        self.assertEqual(c._selected_image_paths, [str(self.workspace / "wall.jpg")])
        self.assertEqual(self.attached(), [])
        self.assertIn("- notes.txt (11 bytes; its words):\n```\nshelf notes\n```", c._files_brief())
        (self.workspace / "notes.txt").write_text("words " * 3000)
        squeezed = c._files_brief(room=1200)
        self.assertIn("[... the rest is in the project's copy]", squeezed)  # marked, not cut off silently
        self.assertLess(len(squeezed), 1200)
        self.assertEqual(c._take_attachments("thanks"), "thanks")  # nothing left to send


class OnTheScreen(unittest.TestCase):
    def test_the_files_show_above_the_typing_box_and_come_off_with_a_click(self):
        import pygame
        from systems import project_screen
        from systems.render import FaceRenderer
        from systems.typing_box import TypingBox
        pygame.init()
        try:
            view = library.LibraryView()
            page = project_screen.page("Garage Shelf", "active", None, None, [], [], [])
            view.open("projects", library.project_items([{"name": "Garage Shelf", "slug": "g", "active": True}]),
                      grid=False, extra={"slug": "g", "mode": "talk", "page": page})
            mode = {"line": "Ready", "since": None, "busy": False, "talking": False, "indicator": "ready",
                    "brains": "auto", "brain": "normal", "brain_name": "Main", "choices": [],
                    "attached": ["notes.txt", "a very long picture name from the phone.jpg"], "copying": 1,
                    "live_user": "", "live_assistant": ""}
            status = {"idle_seconds": 0.0, "model_switch_generation": 0, "model_switch_active": False,
                      "indicator": "ready", "display_mode": "face", "library": view.snapshot(), "project_mode": mode}
            chat_ = types.SimpleNamespace(state=State.READY, count=0.0, xf_list=[], yf_list=[], rms_list=[],
                                          typed_waiting=lambda: 0, visual_status=lambda: dict(status),
                                          managed_display_active=lambda: False)
            for size in ((640, 480), (1024, 768)):
                app = types.SimpleNamespace(SCREEN_WIDTH=size[0], SCREEN_HEIGHT=size[1], chat=chat_, present=lambda: None,
                                            _screen=pygame.display.set_mode(size), typing_box=TypingBox(len))
                r = FaceRenderer(app)
                r.render()
                chips = {a[1]: rect for rect, a in r._click_targets if a[0] == "unattach"}
                self.assertIn("notes.txt", chips, size)
                for rect in chips.values():
                    self.assertTrue(app._screen.get_rect().contains(rect), size)
                self.assertEqual(r.click_target(chips["notes.txt"].center), ("unattach", "notes.txt"))
        finally:
            pygame.quit()

    def test_a_drop_on_the_window(self):
        import pygame
        import app as app_module
        from systems.typing_box import TypingBox
        pygame.init()
        try:
            a = app_module.App.__new__(app_module.App)
            a._pointer, a._running, a._key_repeat_on, a.fullscreen = None, True, False, False
            dropped, off = [], []
            a.face_renderer = types.SimpleNamespace(click_target=lambda pos: ("unattach", "notes.txt"),
                                                    game_keys=lambda: (), handle_event=lambda e: None)
            a.chat = types.SimpleNamespace(state=State.READY, note_user_activity=lambda: None, setup_view=None,
                                           typing_locked=lambda: False,
                                           library_view=None, submit_drop=lambda path: dropped.append(path) or True,
                                           unattach=off.append)
            a.typing_box = TypingBox(len)
            a.viewport_rect = None
            pygame.display.set_mode((64, 48))
            a.on_event(pygame.event.Event(pygame.DROPFILE, file="/tmp/notes.txt"))
            self.assertEqual(dropped, ["/tmp/notes.txt"])
            self.assertTrue(a.typing_box.visible)  # open for what to do with it
            a.on_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(5, 5)))
            self.assertEqual(off, ["notes.txt"])
        finally:
            pygame.quit()


class TheReadTool(unittest.TestCase):
    """read_project_file, the brains' own way to read a project file."""

    def test_a_pdf_and_a_path_from_the_project_folder(self):
        # Live 2026-12-12: Main called it on an attached PDF ("not UTF-8 text"), then as "workspace/DoraLabel.pdf".
        root = Path(tempfile.mkdtemp())
        pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                            exclude_dirs=(".git",), max_file_bytes=100000, context_char_budget=1000,
                            retrieval_chunks=2, reindex_interval_seconds=0, auto_git=False)
        pm.create_project("Pickle King")
        (pm.active_workspace / "label.pdf").write_bytes(b"%PDF-1.4 \xa1\x00 binary")
        (pm.active_workspace / "notes.txt").write_text("first line\n")
        with mock.patch("systems.project_files._attached_words", return_value="SHIP TO: 2 LBS\nUPS STANDARD"):
            self.assertEqual(pm.read_workspace_file("label.pdf"), "1: SHIP TO: 2 LBS\n2: UPS STANDARD")
            self.assertEqual(pm.read_workspace_file("workspace/label.pdf", 2, 2), "2: UPS STANDARD")
        self.assertEqual(pm.read_workspace_file("workspace/notes.txt"), "1: first line")
        (pm.active_workspace / "blob.bin").write_bytes(b"\xa1\x00")
        with self.assertRaisesRegex(ValueError, "not UTF-8 text"):
            pm.read_workspace_file("blob.bin")
        with self.assertRaises(ValueError):
            pm.read_workspace_file("workspace/../../outside.txt")


if __name__ == "__main__":
    unittest.main()
