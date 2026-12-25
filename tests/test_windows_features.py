"""BMO's features on Windows (2026-12-23): sound settings (systems/adapters/windows_sound.py: volume, mute and the
output, the same calls as pactl's on Linux, here on a made-up Core Audio; reading Windows' real one was tried under
Wine), opening apps by name from Windows' own Start menu list, USB drives by drive letter, and the frame editor's
save and open boxes as Windows' own."""
import ctypes
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from systems import sound  # noqa: E402
from systems.adapters import windows_sound as ws  # noqa: E402


class FakeAudio:
    def __init__(self):
        self.level, self.muted, self.default, self.mic = 0.4, False, "{speakers}", "{mic}"

    def devices(self, flow):
        if flow == ws.CAPTURE:
            return [{"id": "{mic}", "name": "Microphone (USB Audio Device)", "volume": 0.8, "muted": False,
                     "default": self.mic == "{mic}"}]
        return [{"id": "{speakers}", "name": "Speakers (Realtek(R) Audio)", "volume": self.level,
                 "muted": self.muted, "default": self.default == "{speakers}"},
                {"id": "{headphones}", "name": "Headphones (USB Audio Device)", "volume": 0.25, "muted": False,
                 "default": self.default == "{headphones}"}]

    def set_level(self, level=None, muted=None):
        if level is not None:
            self.level = level
        if muted is not None:
            self.muted = muted

    def set_default(self, device_id):
        if device_id == "{broken}":
            raise OSError(-2147023728, "Element not found")
        if device_id.startswith("{mic"):
            self.mic = device_id
        else:
            self.default = device_id


class WindowsSoundTest(unittest.TestCase):
    def setUp(self):
        self.audio = FakeAudio()
        self.sound = ws.WindowsSound(self.audio)

    def test_the_output_playing_and_its_volume(self):
        now = self.sound.current()
        self.assertEqual((now.name, now.volume, now.muted, now.default), ("{speakers}", 40, False, True))
        self.assertEqual(now.spoken, "Speakers")
        self.assertEqual([o.name for o in self.sound.outputs()], ["{speakers}", "{headphones}"])
        self.assertEqual([(i.description, i.volume) for i in self.sound.inputs()],
                         [("Microphone (USB Audio Device)", 0)])

    def test_volume_stops_at_100_on_windows_and_mute(self):
        self.assertEqual(self.sound.set_volume(130).volume, 100)
        self.assertEqual(self.sound.set_volume(-5).volume, 0)
        self.assertTrue(self.sound.set_mute(True).muted)
        self.assertFalse(self.sound.set_mute(False).muted)

    def test_picking_the_headphones_by_what_windows_calls_them(self):
        headphones = max(self.sound.outputs(), key=lambda o: o.matches("my headphones"))
        self.assertEqual(self.sound.use_output(headphones).name, "{headphones}")
        self.sound.use_input("{mic2}")
        self.assertEqual(self.audio.mic, "{mic2}")

    def test_a_refusal_is_reported_as_pactls_are(self):
        broken = sound.Output("{broken}", "Gone", 0, False, False)
        with self.assertRaises(RuntimeError):
            self.sound.use_output(broken)

        class Silent(FakeAudio):
            def devices(self, flow):
                raise OSError(-2147023728, "Element not found")

        with self.assertRaises(RuntimeError):
            ws.WindowsSound(Silent()).current()

    @unittest.skipIf(os.name == "nt", "what Linux keeps")
    def test_linux_keeps_pactl(self):
        self.assertFalse(os.name == "nt")
        self.assertNotIsInstance(sound.host_sound(), ws.WindowsSound)


class StartMenuAppsTest(unittest.TestCase):
    """Opening apps by name on Windows (2026-12-23, systems/apps.py StartMenuCatalog): Windows' own Start menu list."""

    APPS = ('[{"Name":"Calculator","AppID":"Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"},'
            '{"Name":"Notepad","AppID":"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\\\notepad.exe"},'
            '{"Name":"Uninstall Game Maker","AppID":"{7C5A40EF}\\\\uninstall.exe"},'
            '{"Name":"Caf\u00e9 Radio","AppID":"Cafe.Radio"}]')

    def catalog(self, stdout, error=None):
        from systems import apps

        def run(argv, **kwargs):
            if error:
                raise error
            self.asked = argv
            return SimpleNamespace(stdout=stdout, returncode=0)

        return apps.StartMenuCatalog(run=run)

    def test_apps_are_found_by_name_and_started_as_the_start_menu_does(self):
        catalog = self.catalog(self.APPS)
        match = catalog.find("calculator")
        self.assertEqual(match.entry.name, "Calculator")
        self.assertEqual(match.entry.exec_argv,
                         ("explorer.exe", "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"))
        self.assertEqual(catalog.find("notepad").entry.name, "Notepad")
        self.assertIn("Get-StartApps", self.asked[-1])
        self.assertIn("UTF8", self.asked[-1])

    def test_never_an_uninstaller(self):
        names = [entry.name for entry in self.catalog(self.APPS).entries()]
        self.assertEqual(names, ["Calculator", "Notepad", "Caf\u00e9 Radio"])
        found = self.catalog(self.APPS).find("game maker").entry
        self.assertTrue(found is None or "Uninstall" not in found.name)

    def test_one_app_or_no_powershell(self):
        one = self.catalog('{"Name":"Paint","AppID":"Microsoft.Paint_8wekyb3d8bbwe!App"}')
        self.assertEqual([entry.name for entry in one.entries()], ["Paint"])
        self.assertEqual(self.catalog("", error=FileNotFoundError("powershell.exe")).entries(), [])
        self.assertEqual(self.catalog("not json").entries(), [])


class UsbDrivesTest(unittest.TestCase):
    def test_a_usb_stick_is_a_drive_letter_windows_calls_removable(self):
        from systems.games import removable_mount
        stick = SimpleNamespace(mountpoint="E:\\", opts="rw,removable")
        disk = SimpleNamespace(mountpoint="C:\\", opts="rw,fixed")
        self.assertTrue(removable_mount(stick, windows=True))
        self.assertFalse(removable_mount(disk, windows=True))
        self.assertTrue(removable_mount(SimpleNamespace(mountpoint="/media/me/STICK", opts="rw"), windows=False))
        self.assertFalse(removable_mount(SimpleNamespace(mountpoint="/", opts="rw"), windows=False))


class FileBoxesTest(unittest.TestCase):
    """The frame editor's and character app's zenity boxes, as Windows' own through tkinter."""

    def fakes(self, answer):
        asked = {}

        class Root:
            def withdraw(self):
                asked["hidden"] = True

            def attributes(self, *args):
                asked["attributes"] = args

            def destroy(self):
                asked["destroyed"] = True

        def box(kind):
            def show(**options):
                asked[kind] = options
                return answer
            return show

        tk = SimpleNamespace(Tk=Root)
        boxes = SimpleNamespace(asksaveasfilename=box("save"), askopenfilename=box("open"))
        return tk, boxes, asked

    def test_a_save_box_starts_at_the_suggested_file_and_asks_before_overwriting(self):
        from systems.sprite_studio.editor import windows_box
        tk, boxes, asked = self.fakes("C:/Users/me/Pictures/strip.png")
        default = Path("C:/Users/me/Pictures/frames-strip.png")
        chosen = windows_box(("--file-selection", "--save", "--confirm-overwrite", f"--filename={default}",
                              "--title=Save the frames side by side"), tk, boxes)
        self.assertEqual(chosen, "C:/Users/me/Pictures/strip.png")
        save = asked["save"]
        self.assertEqual((save["initialfile"], save["initialdir"], save["confirmoverwrite"], save["title"]),
                         ("frames-strip.png", str(default.parent), True, "Save the frames side by side"))
        self.assertTrue(asked["hidden"] and asked["destroyed"])
        self.assertEqual(asked["attributes"], ("-topmost", True))

    def test_an_open_box_with_its_filter_and_a_cancel(self):
        from systems.sprite_studio.editor import windows_box
        tk, boxes, asked = self.fakes("")
        self.assertIsNone(windows_box(("--file-selection", "--title=A character's .zip", "--file-filter=*.zip"),
                                      tk, boxes))
        self.assertEqual(asked["open"]["filetypes"][0], ("*.zip", "*.zip"))
        self.assertIsNone(windows_box(("--entry",), tk, boxes))   # only file boxes


class SaverWaitsOnWindowsTest(unittest.TestCase):
    """BMO's screensaver waits for a full-screen window, a game or one of his movies on Windows too (2026-12-23):
    the Linux checks (xprop, D-Bus, pgrep) aren't there."""

    def user32(self, rect, *, pid=4321, kind="Chrome_WidgetWin_1", screen=(0, 0, 1920, 1080), front=77):
        class User32:
            def GetForegroundWindow(self):
                return front

            def GetClassNameW(self, window, buffer, size):
                buffer.value = kind
                return len(kind)

            def GetWindowThreadProcessId(self, window, out):
                out._obj.value = pid
                return 1

            def GetWindowRect(self, window, out):
                out._obj.left, out._obj.top, out._obj.right, out._obj.bottom = rect
                return 1

            def MonitorFromWindow(self, window, flags):
                return 1

            def GetMonitorInfoW(self, monitor, out):
                found = out._obj.rcMonitor
                found.left, found.top, found.right, found.bottom = screen
                return 1

        return User32()

    def test_a_window_covering_its_screen_but_not_his_face_or_the_desktop(self):
        from systems.saver_guard import windows_fullscreen
        named = lambda pid: "mpv.exe"  # noqa: E731
        self.assertEqual(windows_fullscreen(self.user32((0, 0, 1920, 1080)), own_pid=1, name_of=named), "mpv.exe")
        self.assertEqual(windows_fullscreen(self.user32((-8, -8, 1928, 1088)), own_pid=1, name_of=named), "mpv.exe")
        self.assertIsNone(windows_fullscreen(self.user32((0, 0, 1280, 720)), own_pid=1, name_of=named))
        self.assertIsNone(windows_fullscreen(self.user32((0, 0, 1920, 1080), pid=1), own_pid=1, name_of=named))
        self.assertIsNone(windows_fullscreen(self.user32((0, 0, 1920, 1080), kind="WorkerW"), own_pid=1))
        self.assertIsNone(windows_fullscreen(self.user32((0, 0, 1920, 1080), front=0), own_pid=1))

    def test_his_games_and_his_movie_player(self):
        from systems.saver_guard import windows_program_running
        running = [SimpleNamespace(info={"name": "explorer.exe"}), SimpleNamespace(info={"name": "Dolphin.exe"})]
        self.assertEqual(windows_program_running(running), "dolphin.exe")
        self.assertEqual(windows_program_running([SimpleNamespace(info={"name": "mpv.exe"})]), "mpv.exe")
        self.assertIsNone(windows_program_running([SimpleNamespace(info={"name": "chrome.exe"})]))


class EjectOnWindowsTest(unittest.TestCase):
    """'Hey BMO, eject the USB' on Windows (2026-12-23, systems/usb_eject.py): locked, dismounted, ejected."""

    def kernel(self, lock_after=0, dismount=True, handle=40):
        calls = []

        class Kernel32:
            def CreateFileW(self, path, *rest):
                calls.append(("open", path))
                return handle

            def DeviceIoControl(self, opened, code, *rest):
                from systems import usb_eject as u
                calls.append(("control", code))
                if code == u.FSCTL_LOCK_VOLUME:
                    return 1 if sum(1 for c in calls if c == ("control", code)) > lock_after else 0
                if code == u.FSCTL_DISMOUNT_VOLUME:
                    return 1 if dismount else 0
                return 1

            def CloseHandle(self, opened):
                calls.append(("close", opened))
                return 1

        return Kernel32(), calls

    def test_locked_dismounted_and_ejected(self):
        from systems import usb_eject as u
        kernel, calls = self.kernel()
        self.assertEqual(u.eject_windows("E:\\", kernel, sleep=lambda s: None), {"ok": True})
        self.assertEqual(calls[0], ("open", "\\\\.\\E:"))
        codes = [code for what, code in calls if what == "control"]
        self.assertEqual(codes, [u.FSCTL_LOCK_VOLUME, u.FSCTL_DISMOUNT_VOLUME, u.IOCTL_STORAGE_MEDIA_REMOVAL,
                                 u.IOCTL_STORAGE_EJECT_MEDIA])
        self.assertEqual(calls[-1], ("close", 40))

    def test_a_file_still_open_on_it_is_busy_and_nothing_else_is_tried(self):
        from systems import usb_eject as u
        kernel, calls = self.kernel(lock_after=99)
        naps = []
        self.assertEqual(u.eject_windows("e:", kernel, sleep=naps.append), {"ok": False, "why": "busy"})
        self.assertEqual(len(naps), 20)
        self.assertNotIn(("control", u.FSCTL_DISMOUNT_VOLUME), calls)
        self.assertEqual(calls[-1], ("close", 40))
        kernel, _ = self.kernel(lock_after=2)   # a program let go within the two seconds
        self.assertEqual(u.eject_windows("E:\\", kernel, sleep=lambda s: None), {"ok": True})

    def test_not_a_drive_or_one_that_wont_open(self):
        from systems import usb_eject as u
        kernel, calls = self.kernel()
        self.assertEqual(u.eject_windows("/media/me/STICK", kernel)["why"], "failed")
        self.assertEqual(calls, [])
        kernel, _ = self.kernel(handle=0)
        self.assertEqual(u.eject_windows("E:\\", kernel)["why"], "failed")
        kernel, _ = self.kernel(dismount=False)
        self.assertEqual(u.eject_windows("E:\\", kernel, sleep=lambda s: None)["why"], "failed")


class SortDownloadsTrashTest(unittest.TestCase):
    def test_into_the_recycle_bin_on_windows(self):
        from systems import sort_downloads
        from systems.adapters import windows_system
        ran = []
        bmo_system = windows_system.WindowsSystem("C:/BMO/python.exe")
        recycled = lambda argv, **kw: ran.append(argv) or SimpleNamespace(returncode=0)  # noqa: E731
        with unittest.mock.patch("systems.adapters.system", lambda: bmo_system):
            self.assertTrue(sort_downloads._trash(Path("C:/Users/me/Downloads/old.zip"), run=recycled, windows=True))
        self.assertEqual(ran[0][:3], ["C:/BMO/python.exe", windows_system.HERE, "recycle"])
        self.assertEqual(Path(ran[0][3]), Path("C:/Users/me/Downloads/old.zip"))


class SevenZipOnWindowsTest(unittest.TestCase):
    def test_his_own_7zr_reads_7z_game_archives_there(self):
        from systems import sort_downloads, windows_install
        with tempfile.TemporaryDirectory() as tmp:
            sevenzr = Path(tmp, "7zr.exe")
            with unittest.mock.patch.object(sort_downloads.shutil, "which", return_value=None), \
                    unittest.mock.patch.object(windows_install, "SEVEN_ZIP", sevenzr):
                self.assertIsNone(sort_downloads.seven_zip(windows=True))   # not installed yet
                sevenzr.touch()
                self.assertEqual(sort_downloads.seven_zip(windows=True), str(sevenzr))
                self.assertIsNone(sort_downloads.seven_zip(windows=False))   # Linux: only an installed 7z
        with unittest.mock.patch.object(sort_downloads.shutil, "which", return_value="/usr/bin/7z"):
            self.assertEqual(sort_downloads.seven_zip(windows=True), "/usr/bin/7z")


class GameLibraryOnWindowsTest(unittest.TestCase):
    """"Open the game library" on Windows (2026-12-23): the portable ES-DE in BMO's tools, the whole screen, and games
    started through BMO's own pythonw with game_launcher.py (no shell scripts there)."""

    def test_es_de_from_his_tools_and_games_through_python(self):
        from systems import games, windows_install
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp, "tools")
            (tools / "es-de").mkdir(parents=True)
            (tools / "es-de" / "ES-DE.exe").touch()
            library = games.GameLibrary(Path(tmp, "games"), ROOT)
            library.windows = True
            with unittest.mock.patch.object(windows_install, "TOOLS", tools):
                self.assertEqual(library.frontend_binary(), tools / "es-de" / "ES-DE.exe")
                command = library.frontend_command(640, 480)
            self.assertEqual(command, [str(tools / "es-de" / "ES-DE.exe"), "--home", str(library.esde_home),
                                       "--no-splash"])
            systems = (library.esde_custom_systems / "es_systems.xml").read_text(encoding="utf-8")
            self.assertIn(f'"{ROOT / "game_launcher.py"}" launch-file --system gamecube --rom %ROM%', systems)
            self.assertNotIn("game_launcher.sh", systems)
        self.assertTrue(any(p.name == "esde" and p.place.name == "es-de" for p in windows_install.pieces().values()))

    def test_linux_keeps_its_script_and_a_size_given_it(self):
        from systems import games
        with tempfile.TemporaryDirectory() as tmp:
            library = games.GameLibrary(Path(tmp, "games"), ROOT)
            library.windows = False
            library.esde_appimage.parent.mkdir(parents=True, exist_ok=True)
            library.esde_appimage.touch()
            self.assertEqual(library.frontend_command(640, 480)[-5:], ["--resolution", "640", "480",
                                                                       "--fullscreen-padding", "1"])
            self.assertEqual(library._launcher_text(), str(ROOT / "game_launcher.sh"))

    def test_the_whole_screen_at_its_own_size_unless_told(self):
        # The live test (2026-12-24): always 640x480, made for the CRT, was a small box on a 1920x1080 screen
        import config
        from systems import games
        self.assertEqual((config.GAME_FRONTEND_WIDTH, config.GAME_FRONTEND_HEIGHT), (None, None))
        with tempfile.TemporaryDirectory() as tmp:
            library = games.GameLibrary(Path(tmp, "games"), ROOT)
            library.windows = False
            library.esde_appimage.parent.mkdir(parents=True, exist_ok=True)
            library.esde_appimage.touch()
            self.assertEqual(library.frontend_command(), [str(library.esde_appimage), "--home", str(library.esde_home),
                                                          "--no-splash"])


class FirstBootOnWindowsTest(unittest.TestCase):
    """First boot's microphone and "learn my voice" steps on Windows (2026-12-23): the default microphone, recorded
    through PortAudio as BMO listens (no parec there), and opened by the installer on a brand-new BMO only."""

    def test_the_default_microphone_recorded_through_portaudio(self):
        from systems import first_boot as fb
        opened = {}

        class Stream:
            def __init__(self):
                self.reads = 0

            def read(self, frames, exception_on_overflow=True):
                self.reads += 1
                opened["overflow"] = exception_on_overflow
                return b"\x01\x00" * frames

            def stop_stream(self):
                opened["stopped"] = True

            def close(self):
                opened["closed"] = True

        class Audio:
            def open(self, **options):
                opened.update(options)
                return Stream()

        pcm = fb.record_default(0.5, audio=Audio())
        self.assertEqual(len(pcm), int(fb.RATE * 0.5) * 2)
        self.assertEqual((opened["rate"], opened["channels"], opened["format"], opened["input"]),
                         (fb.RATE, 1, fb.PA_INT16, True))
        self.assertFalse(opened["overflow"])
        self.assertTrue(opened["stopped"] and opened["closed"])

    def test_only_the_default_microphone_is_tried_there(self):
        from systems import first_boot as fb
        from systems.sound import Output
        sound = SimpleNamespace(available=lambda: True, inputs=lambda: [
            Output("{usb}", "Microphone (USB Audio Device)", 0, False, False),
            Output("{array}", "Microphone Array (Realtek(R) Audio)", 0, False, True)])
        chat = SimpleNamespace(state=None)
        io = fb.ChatIO(chat, sound=sound, wifi=object(), windows=True)
        self.assertEqual([i.name for i in io.list_inputs()], ["{array}"])
        with unittest.mock.patch.object(fb, "record_default", return_value=b"pcm") as recorded, \
                unittest.mock.patch.object(fb, "record_sources", side_effect=AssertionError("no parec on Windows")):
            self.assertEqual(io.record_inputs(["{array}"], 5.0), {"{array}": b"pcm"})
            self.assertEqual(io.record_voice(5.0), b"pcm")
        self.assertEqual(recorded.call_count, 2)
        linux = fb.ChatIO(chat, sound=sound, wifi=object(), windows=False)
        self.assertEqual(len(linux.list_inputs()), 2)   # Linux tries every microphone at once

    def test_the_installer_opens_it_on_a_new_bmo_only(self):
        from installer import windows_setup as ws
        from systems.first_boot import FirstBootState
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            self.assertTrue(ws.open_first_boot(data))
            steps = [step["name"] for step in FirstBootState(data / "install" / "first-boot.json").steps()]
            self.assertEqual(steps, ["microphone", "voice"])
            self.assertFalse(ws.open_first_boot(data))   # opened already: a repair doesn't start it again
        with tempfile.TemporaryDirectory() as tmp:
            used = Path(tmp)
            (used / "memory").mkdir()
            (used / "memory" / "conversation.sqlite3").write_bytes(b"talk")
            self.assertFalse(ws.open_first_boot(used))   # a BMO already in use is never asked again


class OwnAppsOnWindowsTest(unittest.TestCase):
    """2026-12-24, on a real Windows PC: a venv's pythonw.exe starts the real Python with the same command line, so each
    of BMO's apps took its own launcher for another copy and quit; and the pet, quitting at once, was started again
    every second or two."""

    def test_the_launcher_that_started_an_app_isnt_another_copy(self):
        from systems import own_apps
        script = str(ROOT / own_apps.PET.script)
        launcher = SimpleNamespace(pid=100, info={"cmdline": ["pythonw.exe", script]}, cwd=lambda: str(ROOT),
                                   environ=lambda: {})
        real = SimpleNamespace(pid=200, info={"cmdline": ["pythonw.exe", script]}, cwd=lambda: str(ROOT),
                               environ=lambda: {})
        self.assertEqual(own_apps.running(own_apps.PET, ROOT, processes=[launcher, real], exclude={100, 200}), [])
        self.assertEqual(own_apps.running(own_apps.PET, ROOT, processes=[launcher, real], exclude=200), [launcher])
        me = SimpleNamespace(pid=200, parents=lambda: [SimpleNamespace(pid=100), SimpleNamespace(pid=4)])
        with unittest.mock.patch("psutil.Process", return_value=me), \
                unittest.mock.patch.object(own_apps, "running", return_value=[]) as looked:
            self.assertTrue(own_apps.one_copy(own_apps.PET))
        self.assertEqual(looked.call_args.kwargs["exclude"], {200, 100, 4})

    def test_a_pet_that_quits_at_once_waits_before_another_try(self):
        import subprocess
        from systems import own_apps
        now = [1000.0]
        started = []

        def start():
            started.append(now[0])
            return subprocess.Popen([sys.executable, "-c", "pass"])

        keeper = own_apps.PetKeeper(Path(tempfile.mkdtemp()), starter=start, stopper=lambda: 0,
                                    checker=lambda: False, clock=lambda: now[0])
        keeper._started()
        keeper._started()   # at once again: waits
        self.assertEqual(len(started), 1)
        now[0] += 31
        keeper._started()
        self.assertEqual(len(started), 2)
        now[0] += 31   # its wait doubled to 60 s
        keeper._started()
        self.assertEqual(len(started), 2)



class ClosingTheGameLibraryTest(unittest.TestCase):
    """The Windows test (2026-12-24): "close the emulator" said "Closed games." and left ES-DE on the screen, and
    "close the game library", "close games" and "close ES-DE" didn't close it at all."""

    def test_what_an_app_started_is_ended_with_it(self):
        # On Windows the launcher is ended, and ES-DE, which it had started, ran on: no process groups there
        import subprocess
        import time
        import psutil
        import supervisor
        launcher = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen("
                                     "[sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"])
        self.addCleanup(lambda: [p.kill() for p in (launcher,) if p.poll() is None])
        started = []
        for _ in range(100):
            started = psutil.Process(launcher.pid).children()
            if started:
                break
            time.sleep(0.05)
        self.assertTrue(started)
        self.addCleanup(lambda: [p.kill() for p in started if p.is_running()])
        service = supervisor.SupervisorService.__new__(supervisor.SupervisorService)
        service.apps, service._app_log_handles, service.last_error = {"games": launcher}, {}, ""
        service._cleanup_dead_apps = service._save_state = lambda: None
        with unittest.mock.patch.object(supervisor.os, "name", "nt"):
            self.assertTrue(service._close_managed_process("games")["ok"])
        self.assertIsNotNone(launcher.poll())
        _gone, left = psutil.wait_procs(started, timeout=5)
        self.assertEqual(left, [])

    def test_close_the_game_ends_the_one_it_started_and_the_library_stays(self):
        # Started from the library, a game isn't one BMO started himself: "close the game" would have said it was
        # closed, with it on the screen (2026-12-24)
        import subprocess
        import threading
        import time
        import psutil
        import supervisor
        folder = Path(tempfile.mkdtemp())
        (folder / "game_launcher.py").write_text("import subprocess, sys, time\n"
                                                 "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                                                 "time.sleep(60)\n")
        library = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable"
                                    ", sys.argv[1], 'launch-file', '--system', 'gamecube', '--rom', 'x.iso']).wait(); "
                                    "time.sleep(60)", str(folder / "game_launcher.py")])   # waits, as ES-DE does
        self.addCleanup(lambda: [p.kill() for p in psutil.Process(os.getpid()).children(recursive=True)
                                 if p.is_running()])
        started = []
        for _ in range(200):   # the launcher and its "Dolphin" (not other helpers: Wine adds a console one)
            launchers = [p for p in psutil.Process(library.pid).children(recursive=True) if supervisor._starts_a_game(p)]
            if launchers and launchers[0].children():
                started = [launchers[0], *launchers[0].children(recursive=True)]
                break
            time.sleep(0.05)
        self.assertEqual(len(started), 2)
        service = supervisor.SupervisorService.__new__(supervisor.SupervisorService)
        service.apps, service._app_log_handles, service.last_error = {"games": library}, {}, ""
        service._cleanup_dead_apps = service._save_state = lambda: None
        service.lock = threading.RLock()
        self.assertEqual(service.close_game(), {"ok": True, "app": "game-session", "already_stopped": False})
        _gone, left = psutil.wait_procs(started, timeout=5)
        self.assertEqual(left, [])
        self.assertIsNone(library.poll())   # the library itself stays
        self.assertTrue(service.close_game()["already_stopped"])   # nothing left to close: it says so, as before

    def test_ending_it_doesnt_wait_for_a_parent_to_reap_it(self):
        # The live test (2026-12-24): "close the game" took the whole 5 s timeout. The ended launcher lay waiting
        # for its parent to reap it, and a process in that state still counts as running.
        import subprocess
        import time
        import psutil
        import supervisor
        parent = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable,"
                                   " '-c', 'import time; time.sleep(60)']); time.sleep(60)"])   # never reaps it
        self.addCleanup(lambda: [p.kill() for p in psutil.Process(os.getpid()).children(recursive=True)
                                 if p.is_running()])
        child = []
        for _ in range(200):
            child = psutil.Process(parent.pid).children()
            if child:
                break
            time.sleep(0.05)
        started = time.monotonic()
        supervisor._end_all(child, timeout=5.0)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertFalse(supervisor._still_running(child[0]))
        self.assertIsNone(parent.poll())

    def test_its_names_close_it_said_any_way(self):
        import command_router

        class LibraryOpen(command_router.SupervisorStub):
            def __init__(self):
                self.closed = []

            def status(self):
                return {"ok": True, "apps": {"games": 41}}

            def close_game(self):
                return {"ok": True, "app": "game-session", "already_stopped": True}

            def close_app(self, name):
                self.closed.append(name)
                return {"ok": True, "app": name, "already_stopped": False}

        for said in ("close the game library", "Close the game library.", "close games", "Close games.",
                     "quit my games", "close ES-DE", "Close ES-DE.", "close ESDE", "close emulation station",
                     "close the emulator", "Close the emulator.", "close the games library"):
            stub = LibraryOpen()
            where, reply = command_router.route(said, supervisor=stub)
            self.assertEqual((reply, stub.closed), ("Closed games.", ["games"]), said)
        self.assertEqual(command_router.route("close the game library")[1], "That's already closed.")  # not open
        self.assertEqual(command_router.route("Launch games.")[1], "Launching games.")
        self.assertEqual(command_router.route("Open the game library.")[1], "Launching games.")
        chat = command_router.make()
        self.assertTrue(chat._watching_command("close ES-DE"))  # over the game library itself, too



class MediaFoldersOnWindowsTest(unittest.TestCase):
    def test_a_drive_letter_keeps_its_colon(self):
        # The Windows test (2026-12-24): split at ":", his Videos folder became "C" and "\\Users\\...\\Videos"
        import config
        with unittest.mock.patch.object(config.os, "pathsep", ";"), \
                unittest.mock.patch.dict(os.environ, {"BEMO_MEDIA_DIRS": r"C:\Users\someone\Videos;D:\Films;"}):
            self.assertEqual([str(p) for p in config._folders("BEMO_MEDIA_DIRS", Path("unused"))],
                             [r"C:\Users\someone\Videos", r"D:\Films"])


class FakeUser32:
    """Windows' window calls, written down; a screen at `dpi` with a taskbar 40 pixels high."""

    def __init__(self, dpi=96, width=1920, height=1080):
        self.calls, self.dpi, self.size = [], dpi, (width, height)

    def AllowSetForegroundWindow(self, who):
        self.calls.append(("allow", who))
        return 1

    def SetWindowPos(self, hwnd, after, x, y, cx, cy, flags):
        self.calls.append(("place", hwnd, after, flags))
        return 1

    def SetForegroundWindow(self, hwnd):
        self.calls.append(("front", hwnd))
        return 0   # Windows wouldn't: it stays above the others anyway

    def SetProcessDpiAwarenessContext(self, context):
        self.calls.append(("real pixels", context.value))
        return 1

    def GetDpiForSystem(self):
        return self.dpi

    def SystemParametersInfoW(self, what, _number, area, _flags):
        area._obj.right, area._obj.bottom = self.size[0], self.size[1] - 40
        return 1


class ToTheFrontOnWindowsTest(unittest.TestCase):
    """The Windows test (2026-12-24): "open calculator" opened behind his face, and his face came up behind the
    window in use: Windows lets a window come to the front only when the program in front allows it."""

    def test_what_he_opens_may_come_forward(self):
        from systems.adapters import windows_desktop as wd
        user32 = FakeUser32()
        self.assertTrue(wd.let_the_next_one_forward(user32))
        self.assertEqual(user32.calls, [("allow", 0xFFFFFFFF)])

    def test_his_face_goes_above_the_others_when_it_opens(self):
        from systems.adapters import windows_desktop as wd
        user32 = FakeUser32()
        self.assertTrue(wd.to_the_front(0x1234, user32))
        flags = wd.SWP_NOSIZE | wd.SWP_NOMOVE | wd.SWP_SHOWWINDOW
        self.assertEqual(user32.calls, [("place", 0x1234, -1, flags), ("place", 0x1234, -2, flags), ("front", 0x1234)])

    def test_nothing_off_windows(self):
        from systems.adapters import windows_desktop as wd
        with unittest.mock.patch.object(wd.os, "name", "posix"):
            self.assertFalse(wd.let_the_next_one_forward())
            self.assertFalse(wd.to_the_front(0x1234))

    def test_his_face_lets_what_it_opens_or_switches_to_come_forward(self):
        import command_router
        chat = command_router.make()
        with unittest.mock.patch("systems.adapters.windows_desktop.let_the_next_one_forward") as allowed:
            for action in ("launch", "open", "window_focus", "window_close", "gui_windows"):
                chat._app_action(action, {})
        self.assertEqual(allowed.call_count, 3)

    def test_his_face_window_when_it_opens(self):
        import app
        with unittest.mock.patch.object(app.os, "name", "nt"), \
                unittest.mock.patch("systems.adapters.windows_desktop.to_the_front", return_value=True) as raised:
            self.assertTrue(app.App._to_the_front_on_windows(info=lambda: {"window": 0x1234}))
            self.assertFalse(app.App._to_the_front_on_windows(info=lambda: {}))   # SDL didn't say: it opens as it was
        raised.assert_called_once_with(0x1234)


class ScaledScreenOnWindowsTest(unittest.TestCase):
    """The Windows test (2026-12-24): at 125% or 150% his own apps came out stretched and blurry, the Frame Editor
    bigger than the screen, and his face 1536 x 864 in a corner after the scale changed while he ran."""

    def test_his_apps_ask_for_real_pixels_before_pygame_or_tk_starts(self):
        for script in ("frame_editor.py", "drawing_chat_app.py"):
            text = (ROOT / script).read_text(encoding="utf-8")
            self.assertLess(text.index('"SDL_WINDOWS_DPI_AWARENESS", "permonitorv2"'), text.index("import pygame"),
                            script)
        from systems.adapters import windows_display as wd
        user32 = FakeUser32()
        self.assertTrue(wd.ask_for_real_pixels(user32))
        self.assertEqual(user32.calls, [("real pixels", ctypes.c_void_p(-4).value)])

    def test_sized_for_the_scale_and_kept_inside_the_screen(self):
        from systems.adapters import windows_display as wd
        self.assertEqual(wd.window_size((1280, 800), FakeUser32(96)), (1280, 800))
        self.assertEqual(wd.window_size((1280, 800), FakeUser32(120)), (1600, 1000))
        self.assertEqual(wd.window_size((1280, 800), FakeUser32(144)), (1920, 1040))   # not under the taskbar
        self.assertEqual([wd.whole_scale(3, FakeUser32(dpi)) for dpi in (96, 120, 144, 192)], [3, 4, 5, 6])
        with unittest.mock.patch.object(wd.os, "name", "posix"):
            self.assertEqual((wd.scale(), wd.work_area(), wd.window_size((1280, 800)), wd.whole_scale(3)),
                             (1.0, None, (1280, 800), 3))

    def test_the_drawing_chats_canvas_as_big_as_fits(self):
        import drawing_chat_app as app
        from systems.adapters import windows_display as wd
        for dpi, expected in ((96, 3), (144, 4)):   # at 150%, 5 would be 1532 x 1064: under the taskbar
            with unittest.mock.patch.object(app.pygame.display, "get_desktop_sizes", return_value=[(1920, 1080)]), \
                    unittest.mock.patch.object(wd, "_user32", return_value=FakeUser32(dpi)):
                self.assertEqual(app.pick_scale(), expected, dpi)

    def test_the_pet_at_a_whole_number_scale(self):
        import desktop_pet
        from systems.adapters import windows_display as wd
        made = []
        user32 = FakeUser32(144)
        with unittest.mock.patch.object(wd, "_user32", return_value=user32), \
                unittest.mock.patch.object(desktop_pet, "PetWindow",
                                           lambda folder, scale, place: made.append(scale) or SimpleNamespace(
                                               run=lambda: None)):
            desktop_pet.main(["--frames", str(ROOT / "sprites" / "pet")])
        self.assertEqual(made, [5])
        self.assertEqual(user32.calls[0][0], "real pixels")

    def test_his_face_is_made_again_when_the_scale_or_the_screen_changes(self):
        import app
        face = app.App.__new__(app.App)
        face._display, face._screen_checked_at, face.fullscreen = object(), 0.0, False
        live = {"now": (1920, 1080)}
        face.display_manager = SimpleNamespace(current_state=lambda: SimpleNamespace(width=1920, height=1080),
                                               live_mode=lambda: live["now"], apply_startup=unittest.mock.Mock())
        face._apply_display_state = unittest.mock.Mock()
        with unittest.mock.patch.object(app.os, "name", "nt"):
            self.assertFalse(face._check_the_screen_on_windows(now=10.0, window_size=lambda: (1920, 1080)))
            self.assertFalse(face._check_the_screen_on_windows(now=11.0, window_size=lambda: (1536, 864)))  # soon
            self.assertTrue(face._check_the_screen_on_windows(now=12.5, window_size=lambda: (1536, 864)))
            face._apply_display_state.assert_called_once_with(force=True)
            live["now"] = (1280, 720)   # a new resolution in Windows' Settings
            self.assertTrue(face._check_the_screen_on_windows(now=15.0, window_size=lambda: (1920, 1080)))
            face.display_manager.apply_startup.assert_called_once_with()
        with unittest.mock.patch.object(app.os, "name", "posix"):   # Linux: the Supervisor's screen watcher
            self.assertFalse(face._check_the_screen_on_windows(now=99.0, window_size=lambda: (1, 1)))

if __name__ == "__main__":
    unittest.main()
