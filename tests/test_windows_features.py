"""BMO's features on Windows (2026-12-23): sound settings (systems/adapters/windows_sound.py: volume, mute and the
output, the same calls as pactl's on Linux, here on a made-up Core Audio; reading Windows' real one was tried under
Wine), opening apps by name from Windows' own Start menu list, USB drives by drive letter, and the frame editor's
save and open boxes as Windows' own."""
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

    def test_linux_keeps_its_script_and_the_crt_size(self):
        from systems import games
        with tempfile.TemporaryDirectory() as tmp:
            library = games.GameLibrary(Path(tmp, "games"), ROOT)
            library.windows = False
            library.esde_appimage.parent.mkdir(parents=True, exist_ok=True)
            library.esde_appimage.touch()
            self.assertIn("--resolution", library.frontend_command(640, 480))
            self.assertEqual(library._launcher_text(), str(ROOT / "game_launcher.sh"))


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


if __name__ == "__main__":
    unittest.main()
