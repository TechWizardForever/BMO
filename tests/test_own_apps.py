"""BMO's own frame editor and desktop pet (systems/own_apps.py, 2026-12-23, the owner: "Menu entries and voice commands,
it would be nice if someone can do it within BMO"): started on his own Python outside his service, found however they
were started, the pet put away, and an entry each in the desktop's app menu. Nothing here starts or stops a real app."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from systems import own_apps  # noqa: E402


class FakeProcess:
    def __init__(self, pid, cmdline, cwd="/", env=None):
        self.pid, self.info, self._cwd, self._env = pid, {"pid": pid, "cmdline": cmdline}, cwd, dict(env or {})
        self.terminated = self.killed = False

    def cwd(self):
        return self._cwd

    def environ(self):
        return self._env

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class FakePopen:
    def __init__(self, codes):
        self.codes, self.calls = list(codes), []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        code = self.codes.pop(0) if self.codes else None
        return mock.Mock(pid=4242, poll=lambda: code, wait=lambda: code)


def unquote_exec(value):
    """The Exec key read back the way the desktop entry spec says: a string's escapes first, then the quoted
    arguments, then %% for a %."""
    out, i = "", 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value) and value[i + 1] in "sntr\\":
            out += {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}[value[i + 1]]
            i += 2
        else:
            out += value[i]
            i += 1
    args, current, quoted, begun, i = [], "", False, False, 0
    while i < len(out):
        c = out[i]
        if quoted and c == "\\" and i + 1 < len(out) and out[i + 1] in '"`$\\':
            current += out[i + 1]
            i += 2
            continue
        if c == '"':
            quoted, begun = not quoted, True
        elif c == " " and not quoted:
            if begun or current:
                args.append(current)
            current, begun = "", False
        else:
            current += c
        i += 1
    if begun or current:
        args.append(current)
    return [a.replace("%%", "%") for a in args]


class Apps(unittest.TestCase):
    def test_each_runs_its_own_script_on_bmos_python(self):
        self.assertEqual(own_apps.argv(own_apps.EDITOR, ROOT, "/bmo/.venv/bin/python"),
                         ["/bmo/.venv/bin/python", str(ROOT / "frame_editor.py")])
        self.assertEqual(own_apps.argv(own_apps.PET, ROOT, "/bmo/.venv/bin/python")[1], str(ROOT / "desktop_pet.py"))
        folder = Path(tempfile.mkdtemp())
        for name in ("python.exe", "pythonw.exe"):
            (folder / name).write_text("")
        with mock.patch.object(own_apps, "WINDOWS", True):  # no console window beside the app on Windows
            self.assertEqual(own_apps.python(str(folder / "python.exe")), str(folder / "pythonw.exe"))
        self.assertEqual(own_apps.python("/usr/bin/python3"), "/usr/bin/python3")

    def test_found_however_it_was_started_and_only_this_bmos(self):
        here = str(ROOT)
        procs = [FakeProcess(1, ["/bmo/.venv/bin/python", str(ROOT / "frame_editor.py")]),          # by voice, menu
                 FakeProcess(2, [".venv/bin/python", "frame_editor.py"], cwd=here),               # from a terminal
                 FakeProcess(3, ["python3", "-X", "dev", str(ROOT / "frame_editor.py"), "sprites/pet"]),
                 FakeProcess(4, ["xed", str(ROOT / "frame_editor.py")]),                          # the file, open to edit
                 FakeProcess(5, ["python3", "/elsewhere/frame_editor.py"]),                      # another copy of BMO
                 FakeProcess(6, ["python3", "-m", "pytest", "frame_editor.py"], cwd=here),
                 FakeProcess(7, ["python3", str(ROOT / "desktop_pet.py")]),
                 FakeProcess(8, [])]
        self.assertEqual([p.pid for p in own_apps.running(own_apps.EDITOR, ROOT, processes=procs)], [1, 2, 3])
        self.assertEqual([p.pid for p in own_apps.running(own_apps.PET, ROOT, processes=procs)], [7])
        self.assertEqual(own_apps.running(own_apps.EDITOR, ROOT, processes=procs, exclude=1)[0].pid, 2)

    def setUp(self):
        own_apps._SCOPES.clear()  # tried once per run of BMO: each test is a new one

    def test_outside_bmos_service_where_systemd_runs_him(self):
        env = {"INVOCATION_ID": "abc", "XDG_RUNTIME_DIR": "/run/user/1000", "DISPLAY": ":0"}
        popen, tried = FakePopen([None]), []
        ok = lambda argv, **k: tried.append(argv) or mock.Mock(returncode=0)  # noqa: E731
        with mock.patch.object(own_apps, "WINDOWS", False), mock.patch.object(own_apps.shutil, "which",
                                                                                return_value="/usr/bin/systemd-run"):
            own_apps.start(own_apps.EDITOR, ROOT, env=env, popen=popen, executable="/bmo/python", run=ok)
            own_apps.start(own_apps.PET, ROOT, env=env, popen=popen, executable="/bmo/python", run=ok)
        self.assertEqual(tried, [["systemd-run", "--user", "--scope", "--quiet", "--collect", "--", "true"]])  # once
        argv, kwargs = popen.calls[0]
        self.assertEqual(argv[:5], ["systemd-run", "--user", "--scope", "--quiet", "--collect"])
        self.assertTrue(argv[5].startswith("--unit=bemo-frame-editor-"))
        self.assertEqual(argv[6:], ["--", "/bmo/python", str(ROOT / "frame_editor.py")])
        self.assertNotEqual(argv[5], popen.calls[1][0][5])  # each its own unit name
        self.assertTrue(kwargs["start_new_session"])
        self.assertEqual(kwargs["env"]["DISPLAY"], ":0")  # his own desktop, as BMO has it
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_plainly_when_no_scope_can_be_made_or_none_is_needed(self):
        env = {"INVOCATION_ID": "abc", "XDG_RUNTIME_DIR": "/run/user/1000"}
        popen = FakePopen([None])
        refused = lambda argv, **k: mock.Mock(returncode=1)  # noqa: E731  no user manager after all
        with mock.patch.object(own_apps, "WINDOWS", False), mock.patch.object(own_apps.shutil, "which",
                                                                                return_value="/usr/bin/systemd-run"):
            own_apps.start(own_apps.PET, ROOT, env=env, popen=popen, executable="/bmo/python", run=refused)
        self.assertEqual(popen.calls[0][0], ["/bmo/python", str(ROOT / "desktop_pet.py")])
        popen, never = FakePopen([None]), mock.Mock()
        with mock.patch.object(own_apps, "WINDOWS", False):  # started by hand, not by systemd: no scope, nothing tried
            own_apps.start(own_apps.PET, ROOT, env={"DISPLAY": ":0"}, popen=popen, executable="/bmo/python", run=never)
        self.assertEqual(popen.calls[0][0], ["/bmo/python", str(ROOT / "desktop_pet.py")])
        never.assert_not_called()

    def test_apps_opened_by_voice_too(self):
        # 2026-12-23: tried for real, an app started the way BMO opens one by voice closed when his service stopped
        from systems.computer import ComputerController
        controller = ComputerController.__new__(ComputerController)
        controller._resolve_program = lambda argv: argv
        controller._argv = lambda payload: list(payload["argv"])
        controller._command_assessment = lambda argv, cwd=None: {"blocked": False}
        controller._cwd = lambda payload: None
        started = []
        wrapped = lambda argv, name: ["systemd-run", "--scope", "--", *argv]  # noqa: E731
        with mock.patch("systems.own_apps.outside_bmo", side_effect=wrapped) as outside, \
                mock.patch("subprocess.Popen", side_effect=lambda argv, **k: started.append(argv) or mock.Mock(pid=3)):
            result = controller.launch({"argv": ["gtk-launch", "org.gnome.Calculator"]})
        self.assertEqual(started, [["systemd-run", "--scope", "--", "gtk-launch", "org.gnome.Calculator"]])
        self.assertEqual(outside.call_args.args, (["gtk-launch", "org.gnome.Calculator"], "gtk-launch"))
        self.assertEqual(result["argv"], ["gtk-launch", "org.gnome.Calculator"])  # what was asked, as checked
        self.assertEqual(own_apps.outside_bmo(["calc"], "calc", env={}), ["calc"])  # outside systemd: as it is

    def test_its_output_goes_to_its_own_log(self):
        logs = Path(tempfile.mkdtemp())
        popen = FakePopen([None])
        with mock.patch.object(own_apps, "WINDOWS", False):
            own_apps.start(own_apps.EDITOR, ROOT, env={}, popen=popen, log_dir=logs, executable="/bmo/python")
        self.assertTrue((logs / "app-frame-editor.log").exists())
        self.assertEqual(popen.calls[0][1]["stderr"], subprocess.STDOUT)

    def test_the_pet_put_away_every_copy(self):
        procs = [FakeProcess(7, ["python3", str(ROOT / "desktop_pet.py")]),
                 FakeProcess(9, ["python3", str(ROOT / "desktop_pet.py"), "--scale", "4"])]
        with mock.patch("psutil.wait_procs", return_value=(procs[:1], procs[1:])):
            self.assertEqual(own_apps.stop(own_apps.PET, ROOT, processes=procs), 2)
        self.assertTrue(procs[0].terminated and procs[1].terminated)
        self.assertTrue(procs[1].killed and not procs[0].killed)  # the one still there after 3 s
        with mock.patch("psutil.wait_procs", return_value=([], [])):
            self.assertEqual(own_apps.stop(own_apps.PET, ROOT, processes=[]), 0)

    def test_one_at_a_time(self):
        with mock.patch.object(own_apps, "running", return_value=[]):
            self.assertTrue(own_apps.one_copy(own_apps.EDITOR))
        raised = []
        with mock.patch.object(own_apps, "running", return_value=[FakeProcess(1, [])]), \
                mock.patch("systems.adapters.pet_window.bring_up", side_effect=raised.append):
            self.assertFalse(own_apps.one_copy(own_apps.EDITOR))  # the open one comes forward instead
        self.assertEqual(raised, ["BMO Frame Editor"])
        with mock.patch.object(own_apps, "running", side_effect=RuntimeError("no process list")):
            self.assertTrue(own_apps.one_copy(own_apps.PET))  # it starts, as before
        for script, app in (("frame_editor.py", "EDITOR"), ("desktop_pet.py", "PET"),
                            ("drawing_chat_app.py", "DRAWING_CHAT")):
            tail = (ROOT / script).read_text().split('if __name__ == "__main__":')[1]
            self.assertIn(f"own_apps.one_copy(own_apps.{app})", tail)
        self.assertIn('setdefault("SDL_VIDEO_X11_WMCLASS", "frame-editor")', (ROOT / "frame_editor.py").read_text())


F = "0x00000010"  # his face's window in the tests below


class PetFollowsTheFace(unittest.TestCase):
    """2026-12-23, the owner: the pet is out whenever his face is minimized; asleep, shut down or waking, it goes."""

    def keeper(self, out=False):
        state = {"out": out, "starts": 0, "stops": 0}

        def starter():
            state["starts"] += 1
            state["out"] = True

        def stopper():
            state["stops"] += 1
            state["out"] = False
        keeper = own_apps.PetKeeper(Path(tempfile.mkdtemp()), starter=starter, stopper=stopper,
                                    checker=lambda: state["out"])
        return keeper, state

    def test_out_and_away_with_the_newest_wish_winning(self):
        keeper, state = self.keeper()
        keeper.want(True, wait=True)
        self.assertEqual((state["out"], state["starts"]), (True, 1))
        keeper.want(True, wait=True)
        self.assertEqual(state["starts"], 1)  # already out: no second pet
        keeper.want(False, wait=True)
        self.assertEqual((state["out"], state["stops"]), (False, 1))
        keeper.want(False, wait=True)
        self.assertEqual(state["stops"], 1)

    def test_a_quick_minimize_and_restore_leaves_him_away(self):
        import threading
        gate = threading.Event()
        keeper, state = self.keeper()
        slow = keeper._start
        keeper._start = lambda: (gate.wait(5), slow())
        keeper.want(True)
        keeper.want(False)  # while the first is still starting
        gate.set()
        keeper.want(False, wait=True)
        self.assertFalse(state["out"])

    def test_one_that_fails_leaves_bmo_going(self):
        keeper = own_apps.PetKeeper(Path(tempfile.mkdtemp()), starter=mock.Mock(side_effect=OSError("no display")),
                                    checker=lambda: False)
        keeper.want(True, wait=True)  # no error comes out of it
        keeper.want(True, wait=True)

    def test_only_the_pet_of_this_bmos_data_folder(self):
        home = Path.home() / ".bemo"
        mine = FakeProcess(7, ["python3", str(ROOT / "desktop_pet.py")])                       # BMO's own, ~/.bemo
        tests = FakeProcess(8, ["python3", str(ROOT / "desktop_pet.py")], env={"BEMO_DATA_DIR": "/tmp/scratch"})
        found = own_apps.running(own_apps.PET, ROOT, processes=[mine, tests], data_root=home)
        self.assertEqual([p.pid for p in found], [7])
        found = own_apps.running(own_apps.PET, ROOT, processes=[mine, tests], data_root=Path("/tmp/scratch"))
        self.assertEqual([p.pid for p in found], [8])
        self.assertEqual(len(own_apps.running(own_apps.PET, ROOT, processes=[mine, tests])), 2)

    def test_his_window_tells_the_face_watcher(self):
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        c._face_watcher = mock.Mock()
        c.face_minimized(True)
        c.face_minimized(False)
        c.face_focus(False)
        c.face_focus(True)
        self.assertEqual([call.kwargs for call in c._face_watcher.seen.call_args_list],
                         [{"minimized": True}, {"minimized": False}, {"focused": False}, {"focused": True}])
        with mock.patch("config.PET_WHEN_FACE_MINIMIZED", False):
            c.face_focus(False)
        self.assertEqual(c._face_watcher.seen.call_count, 4)
        source = (ROOT / "app.py").read_text()
        handler = source[source.index("    def on_event(self, event):"):]
        self.assertLess(handler.index("pygame.WINDOWMINIMIZED, pygame.WINDOWRESTORED"),
                        handler.index('getattr(self.chat, "update_view", None)'))  # even on the update screen
        self.assertLess(handler.index("pygame.WINDOWFOCUSLOST, pygame.WINDOWFOCUSGAINED"),
                        handler.index('getattr(self.chat, "update_view", None)'))

    def watcher(self, covered):
        keeper = mock.Mock()
        watcher = own_apps.FaceWatcher(keeper, covered=covered, every=0.01)
        watcher.SETTLE = 0.01
        return watcher, keeper

    def settle(self, keeper, wanted, seconds=2.0):
        import time
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if keeper.want.call_args_list and keeper.want.call_args_list[-1].args == (wanted,):
                return True
            time.sleep(0.01)
        return False

    def test_left_for_another_window_on_his_screen_brings_it_out(self):
        # 2026-12-23, the owner: "I want it to show up whenever you leave the full face tab not just exiting to desktop"
        covered = {"now": True}
        watcher, keeper = self.watcher(lambda: covered["now"])
        watcher.seen(focused=False)
        self.assertTrue(self.settle(keeper, True))
        covered["now"] = False  # that window went to another monitor, or closed: his face is in sight again
        self.assertTrue(self.settle(keeper, False))
        covered["now"] = True
        self.assertTrue(self.settle(keeper, True))
        covered["now"] = False  # clicked back on his face: it's raised, nothing on top
        watcher.seen(focused=True)
        self.assertTrue(self.settle(keeper, False, seconds=0.3))  # away at once

    def test_behind_a_game_the_game_library_or_a_movie_it_stays_away(self):
        # The live test (2026-12-24): it came out over the game library, and "hide the desktop pet" wasn't taken there
        busy, logged = {"now": True}, []
        keeper = mock.Mock()
        watcher = own_apps.FaceWatcher(keeper, covered=lambda: True, every=0.01, busy=lambda: busy["now"],
                                       log=logged.append)
        watcher.SETTLE = 0.01
        watcher.seen(focused=False)
        self.assertTrue(self.settle(keeper, False))
        self.assertIn("FACE behind one of his programs: the desktop pet stays away", logged)
        busy["now"] = False   # the game is closed, and another window is in front of his face
        self.assertTrue(self.settle(keeper, True))
        watcher.seen(focused=True)
        import command_router
        chat = command_router.make("movie")
        for said in ("hide the desktop pet", "Hide the desktop pad.", "show the desktop pet"):
            self.assertTrue(chat._watching_command(said), said)

    def test_the_face_asks_the_supervisor_each_time_and_the_movie_player_every_2_seconds(self):
        # Retest 3 (2026-12-24): an answer kept for 2 s let the pet out for 2 s over a game library just opened
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        asked, playing = [], {"now": False}
        c.managed_display_active = lambda: asked.append("supervisor") or False
        c._player = lambda: SimpleNamespace(bmo_player_open=lambda: asked.append("player") or playing["now"])
        c._own_app_window_up = lambda: False
        self.assertFalse(c._pet_stays_away(clock=lambda: 10.0))
        playing["now"] = True
        self.assertFalse(c._pet_stays_away(clock=lambda: 11.0))   # the player's answer is a second old
        self.assertTrue(c._pet_stays_away(clock=lambda: 12.5))
        self.assertEqual(asked, ["supervisor", "player", "supervisor", "supervisor", "player"])
        c.managed_display_active = lambda: True   # the library opened: at once
        self.assertTrue(c._pet_stays_away(clock=lambda: 12.6))
        c.managed_display_active = mock.Mock(side_effect=RuntimeError("no Supervisor"))
        self.assertFalse(c._pet_stays_away(clock=lambda: 15.0))   # not known: as before, it may come out

    def test_never_over_his_programs_even_when_asked(self):
        # The owner (2026-12-24): "the desktop pet should never go over any of BMO's programs he opens"
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        said = []
        c._say_local = lambda command, text: said.append(text) or True
        c._pet_stays_away = lambda: True
        with mock.patch.object(own_apps, "start", side_effect=AssertionError("not over his programs")):
            self.assertTrue(c._open_own_app("show the desktop pet", "pet"))
        self.assertEqual(said, [Chat.PET_NOT_OVER_PROGRAMS])

    def test_his_own_apps_windows_count_while_open_and_not_minimized(self):
        from systems.chat import Chat
        editor = SimpleNamespace(pid=71)
        desktop = SimpleNamespace(available=lambda: (True, ""), window_ids=lambda pid: ["0x1"] if pid == 71 else [],
                                  hidden=lambda window: minimized["now"])
        minimized = {"now": False}
        with mock.patch.object(own_apps, "running", side_effect=lambda app, **kw: [editor] if app is own_apps.EDITOR
                               else []):
            self.assertTrue(Chat._own_app_window_up(desktop))
            minimized["now"] = True
            self.assertFalse(Chat._own_app_window_up(desktop))   # minimized: the pet may come out over the desktop
            blind = SimpleNamespace(available=lambda: (False, "no window list"))
            self.assertTrue(Chat._own_app_window_up(blind))       # can't be told: as on
        with mock.patch.object(own_apps, "running", return_value=[]):
            self.assertFalse(Chat._own_app_window_up(desktop))

    def test_put_away_by_asking_it_stays_away_until_his_face_is_back(self):
        # 2026-12-23, the owner's live check: "I had him hide the desktop pet while on a program and he came back right
        # away" (the watcher saw his face still covered a second later)
        import time
        front = {"app": True}
        watcher, keeper = self.watcher(lambda: front["app"])
        watcher.BACK = 0.05
        watcher.seen(focused=False)
        self.assertTrue(self.settle(keeper, True))
        watcher.stand_down()
        self.assertEqual(keeper.want.call_args_list[-1].args, (False,))
        self.assertEqual(keeper.want.call_args_list[-1].kwargs, {"wait": True})
        calls = keeper.want.call_count
        time.sleep(0.3)  # thirty of the watcher's looks, his face covered all along
        self.assertEqual(keeper.want.call_count, calls)
        front["app"] = False
        watcher.seen(focused=True)  # back on his face
        time.sleep(0.2)
        front["app"] = True
        watcher.seen(focused=False)  # and left again: out as usual
        self.assertTrue(self.settle(keeper, True))
        front["app"] = False
        watcher.seen(focused=True)
        time.sleep(0.2)
        watcher.stand_down()  # asked while his face is in sight: nothing held back for next time
        front["app"] = True
        watcher.seen(focused=False)
        self.assertTrue(self.settle(keeper, True))

    def test_the_focus_passing_through_his_face_isnt_him_back(self):
        # 2026-12-23, live: the pet put away by asking came back 3 and 10 s later, the focus having passed through his
        # face (as the pet's window went) while the program stayed on top of it
        import time
        watcher, keeper = self.watcher(lambda: True)  # the program on top of him all along
        watcher.seen(focused=False)
        self.assertTrue(self.settle(keeper, True))
        watcher.stand_down()
        calls = keeper.want.call_count
        watcher.seen(focused=True)   # the bounce
        watcher.seen(focused=False)
        time.sleep(0.3)
        self.assertEqual(keeper.want.call_count, calls)  # still away
        watcher2, keeper2 = self.watcher(lambda: True)
        watcher2.seen(focused=False)
        self.assertTrue(self.settle(keeper2, True))
        watcher2.seen(focused=True)  # a bounce with the pet out: it stays out, no flicker
        time.sleep(0.2)
        self.assertNotIn(((False,), {}), [(c.args, c.kwargs) for c in keeper2.want.call_args_list])

    def test_minimized_is_out_of_sight_whatever_is_in_front(self):
        watcher, keeper = self.watcher(lambda: False)
        watcher.seen(minimized=True)
        self.assertTrue(self.settle(keeper, True))
        watcher.seen(minimized=False)  # restored, and he has the focus still
        self.assertTrue(self.settle(keeper, False, seconds=0.3))

    def test_a_quick_alt_tab_past_him_doesnt_flash_it(self):
        keeper = mock.Mock()
        front = {"app": True}
        watcher = own_apps.FaceWatcher(keeper, covered=lambda: front["app"])
        watcher.seen(focused=False)
        front["app"] = False
        watcher.seen(focused=True)  # back within the 0.7 s
        import time
        time.sleep(0.9)
        self.assertEqual([call.args for call in keeper.want.call_args_list], [(False,)])

    def desktop(self, order, places, *, shown=0, hidden=(), active=None):
        face = ("0x00000010", (0, 0, 1920, 1080), "bemo-pc Bemo / WIB")  # as wmctrl -lpG has it: the host first
        return mock.Mock(available=lambda: (True, ""), window_regions=lambda pid: [face], stacking=lambda: order,
                         places=lambda: places, current_workspace=lambda: shown, hidden=lambda wid: wid in hidden,
                         active_window=lambda: active,
                         window_rect=lambda wid: places[wid][1:] if wid in places else None)

    def test_covered_by_the_stacking_order(self):
        face = (0, 0, 0, 1920, 1080)
        browser, other_monitor = (0, 100, 50, 1200, 800), (0, 1920, 0, 1920, 1080)
        panel, small = (-1, 0, 1047, 1920, 33), (0, 1500, 800, 300, 200)
        cases = [
            ([F, "0x2"], {F: face, "0x2": browser}, {}, True),                      # a browser in front of him
            (["0x2", F], {F: face, "0x2": browser}, {}, False),                     # behind him
            ([F, "0x2"], {F: face, "0x2": browser}, {"hidden": ("0x2",)}, False),  # in front, but minimized
            ([F, "0x3"], {F: face, "0x3": other_monitor}, {}, False),              # on another monitor
            ([F, "0x4"], {F: face, "0x4": panel}, {}, False),                      # the taskbar
            ([F, "0x5"], {F: face, "0x5": small}, {}, True),                       # a small window over him counts
            ([F], {F: face}, {}, False),                                           # nothing in front
            ([F, "0x2"], {F: face, "0x2": (1,) + browser[1:]}, {}, False),         # in front, on another workspace
            ([F], {F: face}, {"shown": 1}, True),                                  # his workspace isn't shown
        ]
        for order, places, extra, expected in cases:
            desktop = self.desktop(order, places, shown=extra.get("shown", 0), hidden=extra.get("hidden", ()))
            self.assertEqual(own_apps.face_covered(pid=1, desktop=desktop), expected, (order, extra))

    def test_without_the_stacking_order_or_a_window_list(self):
        face, browser, other = (0, 0, 0, 1920, 1080), (0, 100, 50, 1200, 800), "0x00000002"  # ids as wmctrl writes
        no_order = self.desktop([], {F: face, other: browser}, active=0x2)
        self.assertTrue(own_apps.face_covered(pid=1, desktop=no_order))      # the one in use shares his screen
        no_order = self.desktop([], {F: face, other: (0, 1920, 0, 1920, 1080)}, active=0x2)
        self.assertFalse(own_apps.face_covered(pid=1, desktop=no_order))     # it's on another monitor
        no_order = self.desktop([], {F: face}, active=0x10)
        self.assertFalse(own_apps.face_covered(pid=1, desktop=no_order))     # he's the one in use
        wayland = mock.Mock(available=lambda: (False, "no X11 display"))
        self.assertTrue(own_apps.face_covered(pid=1, desktop=wayland))      # can't tell: his window's word for it

    def test_bmo_starting_or_stopping_puts_it_away(self):
        import supervisor
        service = supervisor.SupervisorService.__new__(supervisor.SupervisorService)
        service.lock, service.bemo_pid, service._save_state = __import__("threading").Lock(), None, lambda: None
        service.pet = mock.Mock()
        service.set_bemo_pid(1234)   # awake: always the full face
        service.set_bemo_pid(1234)   # no change
        service.set_bemo_pid(None)   # asleep or shut down
        self.assertEqual([call.args for call in service.pet.want.call_args_list], [(False,), (False,)])
        del service.pet
        service.set_bemo_pid(99)     # tests' Supervisors have none
        body = (ROOT / "supervisor.py").read_text()
        self.assertIn("service.pet = own_apps.PetKeeper(config.DATA_ROOT", body.split("def run_supervised")[1])
        self.assertIn("pet.want(False, wait=True)", body.split("    def stop(self) -> None:")[1].split("\ndef ")[0])


class Routing(unittest.TestCase):
    """What people say, through BMO's real command handling (tests/command_router.py), reaches the own-app handler,
    and what they don't mean by it doesn't."""

    def route(self, said):
        sys.path.insert(0, str(ROOT / "tests"))
        import contextlib
        import io
        import command_router
        from systems.chat import Chat
        with contextlib.redirect_stderr(io.StringIO()):
            return command_router.route(Chat._as_said(said), "idle")[0]

    def test_the_ways_of_saying_them(self):
        ours = ["open the frame editor", "open the framed editor", "edit your face", "make a new character",
                "show the desktop pet", "show the desk top pet", "pet mode", "hide the desktop pet",
                "hide the desktop pad",  # what Whisper made of the owner's "pet", 2026-12-23: it went to the brain
                "show the desktop pad", "put the pet away", "pet mode off",
                "hide at the desktop pet", "Hide at the desktop pad.", "show uh the desktop pet"]  # Whisper, 2026-12-24
        for said in ours:
            self.assertEqual(self.route(said), "_handle_own_app", said)
        for said in ("make a face", "show your face", "open the calculator", "close the frame editor",
                     "what is a desktop pet", "draw me a picture"):
            self.assertNotEqual(self.route(said), "_handle_own_app", said)


@unittest.skipIf(os.name == "nt", "the app menu's entries are Linux's; "
                                   "on Windows the installer makes Start menu shortcuts")
class MenuEntries(unittest.TestCase):
    def test_entries_read_back_to_the_same_command(self):
        odd = Path(tempfile.mkdtemp()) / 'My "BMO" $HOME 100% \\ copy'
        text = own_apps.menu_entry(own_apps.EDITOR, odd, "/opt/BMO python/bin/python")
        fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        self.assertEqual(unquote_exec(fields["Exec"]), ["/opt/BMO python/bin/python", str(odd / "frame_editor.py")])
        self.assertEqual(fields["Name"], "BMO Frame Editor")
        self.assertEqual(fields["Type"], "Application")
        self.assertEqual(fields["Terminal"], "false")
        self.assertEqual(fields["StartupWMClass"], "frame-editor")
        self.assertTrue(fields["Icon"].endswith("assets/icons/bemo-frame-editor.png"))
        pet = own_apps.menu_entry(own_apps.PET, ROOT, "/bmo/python")
        self.assertIn("Name=BMO Desktop Pet\n", pet)
        self.assertNotIn("StartupWMClass", pet)  # his window has none of its own
        chat = own_apps.menu_entry(own_apps.DRAWING_CHAT, ROOT, "/bmo/python")
        self.assertIn("Name=BMO Drawing Chat\n", chat)  # a menu entry, no voice command (the owner, 2026-12-23)
        self.assertIn("Categories=Network;Chat;\n", chat)
        self.assertIn("StartupWMClass=drawing-chat\n", chat)
        self.assertTrue(text.startswith("[Desktop Entry]\n") and text.endswith("\n"))

    def test_written_once_and_again_when_bmo_moves(self):
        folder = Path(tempfile.mkdtemp()) / "applications"
        with mock.patch.object(own_apps, "WINDOWS", False), mock.patch.object(own_apps.sys, "platform", "linux"):
            first = own_apps.write_menu_entries(ROOT, folder=folder, executable="/bmo/python")
            again = own_apps.write_menu_entries(ROOT, folder=folder, executable="/bmo/python")
            moved = own_apps.write_menu_entries(Path("/new/place"), folder=folder, executable="/bmo/python")
        self.assertEqual(sorted(p.name for p in first), ["bemo-desktop-pet.desktop", "bemo-drawing-chat.desktop",
                                                          "bemo-frame-editor.desktop"])
        self.assertEqual(again, [])  # nothing changed, nothing written
        self.assertEqual(len(moved), 3)
        self.assertIn("/new/place/frame_editor.py", (folder / "bemo-frame-editor.desktop").read_text())
        self.assertEqual(oct((folder / "bemo-desktop-pet.desktop").stat().st_mode & 0o777), "0o644")
        with mock.patch.object(own_apps, "WINDOWS", True):
            self.assertEqual(own_apps.write_menu_entries(ROOT, folder=folder), [])  # its installer's shortcuts

    @unittest.skipUnless(shutil.which("desktop-file-validate"), "desktop-file-utils isn't installed")
    def test_the_desktops_own_checker_passes_them(self):
        folder = Path(tempfile.mkdtemp())
        with mock.patch.object(own_apps, "WINDOWS", False), mock.patch.object(own_apps.sys, "platform", "linux"):
            own_apps.write_menu_entries(ROOT, folder=folder)
        for path in folder.glob("*.desktop"):
            done = subprocess.run(["desktop-file-validate", str(path)], capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stdout.strip()), (0, ""), path.name)

    def test_the_icons_are_there_and_square(self):
        from PIL import Image
        for app in own_apps.APPS:
            image = Image.open(ROOT / "assets" / "icons" / app.icon)
            self.assertEqual((image.size, image.mode), ((128, 128), "RGBA"))
            self.assertEqual(image.getpixel((0, 0))[3], 0)  # see-through around him

    def test_the_supervisor_writes_them_as_it_starts(self):
        body = (ROOT / "supervisor.py").read_text().split("def run_supervised")[1]
        self.assertLess(body.index("_hand_over_to_running_supervisor("), body.index("own_apps.write_menu_entries()"))
        self.assertLess(body.index("own_apps.write_menu_entries()"), body.index("service.start()"))


class ByVoice(unittest.TestCase):
    """The replies, with the apps themselves stood in for."""

    def bmo(self):
        import threading
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        c.said = []
        c._say_local = lambda command, text: c.said.append(text) or True
        c.state = None
        c._visual_lock = threading.RLock()
        return c

    def test_the_editor_opens_and_comes_to_the_front_when_open(self):
        c = self.bmo()
        process = mock.Mock(pid=5, poll=lambda: None)
        with mock.patch.object(own_apps, "running", return_value=[]), \
                mock.patch.object(own_apps, "start", return_value=process) as started, \
                mock.patch.object(type(c), "_own_app_window", staticmethod(lambda app, proc: True)):
            c._handle_own_app("open the frame editor", "open the frame editor")
        self.assertEqual(c.said, ["The frame editor is open."])
        self.assertEqual(started.call_args[0][0], own_apps.EDITOR)
        with mock.patch.object(own_apps, "running", return_value=[object()]), \
                mock.patch("systems.adapters.pet_window.bring_up", return_value=True):
            c._handle_own_app("edit your face", "edit your face")
        self.assertEqual(c.said[-1], "The frame editor is already open, so I brought it to the front.")

    def test_an_editor_that_closes_at_once_or_shows_no_window(self):
        c = self.bmo()
        for code, seen, reply in ((1, False, "I couldn't open the frame editor."),
                                  (None, False, "I started the frame editor, but I didn't see its window within 20 "
                                                "seconds."),
                                  (None, None, "The frame editor is open.")):  # no window list here: it stayed open
            process = mock.Mock(pid=5, poll=lambda code=code: code)
            with mock.patch.object(own_apps, "running", return_value=[]), \
                    mock.patch.object(own_apps, "start", return_value=process), \
                    mock.patch.object(type(c), "_own_app_window", staticmethod(lambda app, proc, seen=seen: seen)):
                c._handle_own_app("open the frame editor", "open the frame editor")
            self.assertEqual(c.said[-1], reply)
        with mock.patch.object(own_apps, "running", return_value=[]), \
                mock.patch.object(own_apps, "start", side_effect=OSError("no python")):
            c._handle_own_app("open the pixel editor", "open the pixel editor")
        self.assertEqual(c.said[-1], "I couldn't open the frame editor.")

    def test_the_pet_out_and_away(self):
        c = self.bmo()
        process = mock.Mock(pid=6, poll=lambda: None)
        with mock.patch.object(own_apps, "running", return_value=[]), \
                mock.patch.object(own_apps, "start", return_value=process) as started:
            c._handle_own_app("show the desktop pet", "show the desktop pet")
        self.assertEqual((c.said[-1], started.call_args[0][0]), ("The desktop pet is out.", own_apps.PET))
        with mock.patch.object(own_apps, "running", return_value=[object()]):
            c._handle_own_app("pet mode", "pet mode")
        self.assertEqual(c.said[-1], "The desktop pet is already out.")
        for closed, reply in ((1, "I put the desktop pet away."), (0, "The desktop pet isn't out.")):
            with mock.patch.object(own_apps, "stop", return_value=closed), \
                    mock.patch.object(own_apps, "running", return_value=[]):
                c._handle_own_app("hide the desktop pet", "hide the desktop pet")
            self.assertEqual(c.said[-1], reply)
        c._face_watcher = mock.Mock()
        with mock.patch.object(own_apps, "stop", return_value=0), \
                mock.patch.object(own_apps, "running", return_value=[object()]):  # the watcher's pet, just put away
            c._handle_own_app("hide the desktop pet", "hide the desktop pet")
        c._face_watcher.stand_down.assert_called_once_with()  # so it doesn't bring him straight back
        self.assertEqual(c.said[-1], "I put the desktop pet away.")

    def test_the_window_waited_for_then_brought_forward(self):
        from systems.chat import Chat  # its parts load through it
        from systems.adapters import Window
        found, activated = [{}, {"0x1": Window("0x1", 7, "x", "BMO Frame Editor")}], []
        desktop = mock.Mock(available=lambda: (True, ""), windows=lambda: found.pop(0) if len(found) > 1 else found[0],
                            activate=activated.append)
        process = mock.Mock(poll=lambda: None)
        with mock.patch("systems.adapters.desktop", return_value=desktop):
            self.assertTrue(Chat._own_app_window(own_apps.EDITOR, process, sleep=lambda s: None))
        self.assertEqual(activated, ["0x1"])
        gone = mock.Mock(poll=lambda: 1)
        with mock.patch("systems.adapters.desktop", return_value=desktop):
            self.assertFalse(Chat._own_app_window(own_apps.EDITOR, gone, sleep=lambda s: None))


if __name__ == "__main__":
    unittest.main()
