"""BMO Lite's installer on Windows (2026-12-23): install-windows.cmd (pinned to the same downloads and release key as
BMO himself) and installer/windows_setup.py, on made-up pip, registry, shortcuts and processes: the packages at
their exact versions, the downloads, the "Hey BMO" detector, the Start menu, starting at sign-in (no automatic login),
Windows' list of apps, and stopping only BMO's own programs. Tried under Windows Python in Wine too."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from installer import windows_setup as ws  # noqa: E402
from systems import own_apps, windows_install as wi  # noqa: E402

CMD = ROOT / "install-windows.cmd"


class Registry:
    HKEY_CURRENT_USER, REG_SZ, REG_DWORD, KEY_SET_VALUE = "HKCU", 1, 4, 2

    def __init__(self):
        self.keys = {}

    class _Key:
        def __init__(self, values):
            self.values = values

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def CreateKey(self, root, path):
        return self._Key(self.keys.setdefault(path, {}))

    def OpenKey(self, root, path, reserved=0, access=0):
        if path not in self.keys:
            raise FileNotFoundError(path)
        return self._Key(self.keys[path])

    def SetValueEx(self, key, name, reserved, kind, value):
        key.values[name] = (kind, value)

    def DeleteValue(self, key, name):
        if name not in key.values:
            raise FileNotFoundError(name)
        del key.values[name]

    def DeleteKey(self, root, path):
        if path not in self.keys:
            raise FileNotFoundError(path)
        del self.keys[path]


class BootstrapTest(unittest.TestCase):
    """The .cmd is what a person downloads: it must match what BMO himself pins."""

    def setUp(self):
        self.text = CMD.read_bytes().decode("ascii")

    def test_windows_line_endings_everywhere(self):
        self.assertNotIn("\n", self.text.replace("\r\n", ""))
        self.assertIn("*.cmd -text", (ROOT / ".gitattributes").read_text())

    def test_the_release_key_is_bmos(self):
        signers = [line for line in (ROOT / "installer" / "allowed_signers").read_text().splitlines()
                   if line.strip() and not line.startswith("#")]
        self.assertEqual(len(signers), 1)
        self.assertIn(f"echo {signers[0]}\r\n", self.text)

    def test_its_downloads_are_the_pinned_ones(self):
        pieces = wi.pieces()
        for name in ("uv", "git", "openssh"):
            piece = pieces[name]
            line = next(line for line in self.text.splitlines() if line.startswith("call :fetch") and
                        piece.file_name in line)
            address = line.split('"')[1].replace("%GH%", "https://github.com")
            self.assertEqual(address, piece.url)
            self.assertTrue(line.endswith(f" {piece.file_name} {piece.sha256} || goto failed"), line)
            unpack = next(line for line in self.text.splitlines() if line.startswith(f"call :unpack {piece.file_name}"))
            self.assertEqual(unpack.split()[3], piece.place.name)
            self.assertEqual(unpack.split()[4] if piece.inside else "||", piece.inside or "||")

    def test_it_checks_the_signature_before_running_anything_of_his(self):
        verify = self.text.index("verify-tag")
        self.assertLess(verify, self.text.index("checkout --quiet --force --detach"))
        self.assertLess(verify, self.text.index("windows_setup.py install"))
        self.assertIn(r"gpg.ssh.program=%TOOLS%\openssh\ssh-keygen.exe", self.text)
        self.assertEqual(Path(wi.SSH_KEYGEN).relative_to(wi.TOOLS), Path("openssh", "ssh-keygen.exe"))
        self.assertIn("--managed-python", self.text)   # never a Python that came with something else

    def test_each_download_named_with_a_bar_not_a_table(self):
        self.assertIn('\r\necho %~2\r\ncurl.exe -fL -# ', self.text)   # the Windows test (2026-12-24)
        self.assertEqual(self.text.count("echo Installing BMO..."), 1)

    def test_his_python_is_the_one_he_runs_on_linux_and_leaves_nothing_outside_his_folder(self):
        # The Windows test (2026-12-24): python3.12.exe in %USERPROFILE%\.local\bin and a registry entry were left
        self.assertIn("\r\nuv python install 3.12.16 --no-bin --no-registry || goto failed\r\n", self.text)
        self.assertIn(" --managed-python --python 3.12.16 .venv ", self.text)


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data = self.tmp / "data"
        patches = [mock.patch.dict(os.environ, {"BEMO_DATA_DIR": str(self.data), "APPDATA": str(self.tmp / "roam")}),
                   mock.patch.object(ws, "HOME", self.tmp / "BMO"), mock.patch.object(ws, "say")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_packages_at_their_exact_versions_tried_again_when_one_fails(self):
        ran, results = [], iter([1, 0, 0, 0])
        run = lambda argv, **kw: ran.append(argv) or SimpleNamespace(returncode=next(results))  # noqa: E731
        ws.install_packages("python.exe", run=run, sleep=lambda s: None)
        self.assertEqual([argv[-1].rsplit(os.sep, 1)[-1] for argv in ran],
                         ["build-tools.lock", "build-tools.lock", "requirements.lock", "windows.lock"])
        self.assertNotIn("--no-deps", ran[0])
        self.assertIn("--no-deps", ran[2])
        self.assertIn("--no-deps", ran[3])
        with self.assertRaises(SystemExit):
            ws.install_packages("python.exe", run=lambda argv, **kw: SimpleNamespace(returncode=1),
                                sleep=lambda s: None)

    def test_progress_goes_up_in_steps_of_five(self):
        out = mock.Mock()
        progress = ws.Progress(out)
        piece = SimpleNamespace(size=1000)
        for have in range(0, 1001, 10):
            progress(piece, have)
        shown = [call.args[0] for call in out.write.call_args_list]
        self.assertEqual(len(shown), 21)
        self.assertEqual(shown[-1], "\r  100% of 1 KB")
        self.assertEqual([ws.size_text(n) for n in (5_036, 63_516_051, 6_180_446_624)], ["5 KB", "64 MB", "6.2 GB"])

    def test_only_what_is_missing_is_downloaded(self):
        done = []
        with mock.patch.object(wi, "installed", side_effect=lambda piece: piece.name != "brain"):
            ws.install_pieces(install=lambda piece, progress=None: done.append(piece.name))
        self.assertEqual(done, ["brain"])

    def test_what_install_windows_cmd_fetched_is_put_in_with_nothing_said_again(self):
        # The Windows test (2026-12-24): "Getting uv (16 MB)..." for what the .cmd had fetched a minute before
        done, said, downloads = [], [], self.tmp / "dl"
        downloads.mkdir()
        (downloads / "uv.zip").write_bytes(b"x")
        pieces = {"uv": SimpleNamespace(name="uv", what="uv", unpack="zip", file_name="uv.zip", size=1_000),
                  "mpv": SimpleNamespace(name="mpv", what="mpv", unpack="7z", file_name="mpv.7z", size=2_000)}
        with mock.patch.object(wi, "pieces", return_value=pieces), mock.patch.object(wi, "installed", return_value=False), \
                mock.patch.object(wi, "DOWNLOADS", downloads), \
                mock.patch.object(ws, "say", side_effect=lambda text="": said.append(text)):
            ws.install_pieces(install=lambda piece, progress=None: done.append(piece.name))
        self.assertEqual((done, said), (["uv", "mpv"], ["Getting mpv (2 KB)...", ""]))

    def test_the_same_whisper_for_listening_and_standby_is_made_once(self):
        # The Windows test (2026-12-24): "Downloading/caching Whisper model: base.en" came twice
        import contextlib
        import io
        import prefetch_runtime_models as prm
        made = []
        state = {"tts": f"{prm.config.TTS_BACKEND}:{prm.config.TTS_MODEL}"}

        def prefetched(state, *, state_key, **_):
            made.append(state_key)
            state[state_key] = "ready"

        with mock.patch.object(prm, "_load", return_value=state), mock.patch.object(prm, "_save"), \
                mock.patch.object(prm, "_prefetch_whisper", side_effect=prefetched), \
                mock.patch.object(prm.config, "STANDBY_WAKE_STT_MODEL", prm.config.STT_MODEL), \
                mock.patch.object(prm.config, "STANDBY_WAKE_STT_COMPUTE_TYPE", prm.config.STT_COMPUTE_TYPE), \
                contextlib.redirect_stdout(io.StringIO()):
            prm.prefetch()
        self.assertEqual((made, state["whisper_standby"]), (["whisper_main"], "ready"))

    def test_the_public_hey_bmo_detector_never_over_one_trained_here(self):
        folder = self.data / "models" / "wakeword"
        folder.mkdir(parents=True)
        (folder / "hey_bmo.onnx").write_bytes(b"trained for this PC")
        ws.install_wake_word()
        self.assertEqual((folder / "hey_bmo.onnx").read_bytes(), b"trained for this PC")
        self.assertEqual((folder / "embedding_model.onnx").read_bytes(),
                         (ROOT / "assets" / "wakeword" / "embedding_model.onnx").read_bytes())

    def test_icons_stay_sharp(self):
        from PIL import Image
        ico = ws.make_icon(ROOT / "assets" / "icons" / "bemo-desktop-pet.png", self.tmp / "icons" / "bmo.ico")
        with Image.open(ico) as made:
            self.assertIn((256, 256), made.info["sizes"])
            self.assertIn((16, 16), made.info["sizes"])

    def test_start_menu_sign_in_and_the_list_of_apps_and_back_out(self):
        python = str(self.tmp / "BMO" / "bemo" / ".venv" / "Scripts" / "python.exe")
        Path(python).parent.mkdir(parents=True)
        Path(python).with_name("pythonw.exe").touch()
        registry, made = Registry(), []
        ws.add_entries(python, registry, make_shortcut=lambda *args: made.append(args))
        names = [Path(args[0]).name for args in made]
        self.assertEqual(names, ["BMO.lnk"] + [f"{app.menu_name}.lnk" for app in own_apps.APPS])
        bmo = made[0]
        self.assertEqual(bmo[1], str(Path(python).with_name("pythonw.exe")))   # no console window
        self.assertTrue(bmo[2].endswith('bmo_windows.pyw" --awake'))
        self.assertTrue(Path(bmo[4]).is_file() and bmo[4].endswith(".ico"))
        run = registry.keys[ws.RUN_KEY]["BMO"][1]
        self.assertTrue(run.endswith('bmo_windows.pyw"') and "--awake" not in run)   # asleep until "Hey BMO"
        listed = registry.keys[ws.UNINSTALL_KEY]
        self.assertEqual((listed["DisplayName"][1], listed["Publisher"][1]), ("BMO", "TechWizardForever"))
        self.assertRegex(listed["DisplayVersion"][1], r"^\d+\.\d+\.\d+$")
        uninstall = listed["UninstallString"][1]   # pythonw: no console window comes and goes (2026-12-24)
        self.assertTrue(uninstall.startswith(f'"{Path(python).with_name("pythonw.exe")}" ') and
                        uninstall.endswith('windows_setup.py" uninstall --box'), uninstall)
        for link in names:
            (ws.start_menu() / link).touch()
        ws.remove_entries(python, registry)
        self.assertEqual(list(ws.start_menu().iterdir()), [])
        self.assertNotIn("BMO", registry.keys[ws.RUN_KEY])
        self.assertNotIn(ws.UNINSTALL_KEY, registry.keys)
        ws.remove_entries(python, registry)   # gone already: fine

    def test_the_movies_and_tv_shows_folders_are_made_and_taken_away_again_while_empty(self):
        """2026-12-24, on a real Windows PC: a video put straight in Videos wasn't found (only these two are read)."""
        home, record = self.tmp / "someone", self.tmp / "BMO" / "made-folders.json"
        record.parent.mkdir()
        (home / "Videos" / "TV Shows").mkdir(parents=True)   # one there already: theirs, and never taken away
        self.assertEqual(ws.make_video_folders(home, record), [home / "Videos" / "Movies"])
        self.assertEqual(ws.make_video_folders(home, record), [])   # a repair makes nothing again
        ws.remove_video_folders(record)
        self.assertEqual(sorted(p.name for p in (home / "Videos").iterdir()), ["TV Shows"])
        ws.make_video_folders(home, record)
        (home / "Videos" / "Movies" / "A Movie.mkv").write_bytes(b"x")   # put in it since
        ws.remove_video_folders(record)
        self.assertTrue((home / "Videos" / "Movies" / "A Movie.mkv").exists())
        ws.remove_video_folders(self.tmp / "missing.json")   # an install from before this: nothing to take away

    def test_uninstalled_from_windows_list_of_apps_it_says_so_in_a_box(self):
        shown = []
        with mock.patch.object(ws, "stop_bmo"), mock.patch.object(ws, "remove_entries"), \
                mock.patch.object(ws, "remove_video_folders"), mock.patch.object(ws, "remove_later"):
            self.assertEqual(ws.uninstall(SimpleNamespace(everything=False, box=True), box=shown.append), 0)
            ws.uninstall(SimpleNamespace(everything=False, box=False), box=shown.append)   # in a console: printed
        self.assertEqual(len(shown), 1)
        self.assertRegex(shown[0], r"^BMO is uninstalled\.\n\nHis memories and settings stay in .+ \(delete that "
                                   r"folder to remove them too\)\.$")

    def test_whispers_model_goes_in_his_folder_unless_a_bmo_before_put_it_in_the_usual_place(self):
        home = self.tmp / "someone"
        with mock.patch.object(wi, "DOWNLOADS", self.tmp / "BMO" / "downloads"):
            ours = wi.DOWNLOADS / "huggingface"
            self.assertEqual(wi.hugging_face_home(home), ours)
            (home / ".cache" / "huggingface").mkdir(parents=True)
            self.assertIsNone(wi.hugging_face_home(home))   # 1.46.0's: used there, so he hears with no internet
            ours.mkdir(parents=True)
            self.assertEqual(wi.hugging_face_home(home), ours)

    def test_a_first_install_has_no_psutil_yet_and_nothing_to_stop(self):
        """2026-12-24, on a real Windows PC: every first install stopped here, psutil not being in yet."""
        with mock.patch.dict(sys.modules, {"psutil": None}):
            self.assertEqual(ws.stop_bmo(), 0)

    def test_only_bmos_own_programs_are_stopped(self):
        home = str(ws.HOME)

        def process(pid, exe, cmdline=()):
            look = mock.Mock(side_effect=OSError(87, "Invalid parameter")) if exe == "hidden" else mock.Mock(
                return_value=exe)
            return SimpleNamespace(pid=pid, exe=look, cmdline=mock.Mock(return_value=list(cmdline)),
                                   terminate=mock.Mock())

        running = [process(1, os.path.join(home, "bemo", ".venv", "Scripts", "python.exe")),   # started this one
                   process(2, os.path.join(home, "python", "python.exe")),                       # this one
                   process(3, os.path.join(home, "engines", "llama.cpp", "llama-server.exe")),
                   process(4, os.path.join(home + "-other", "app.exe")),
                   process(5, None), process(6, "hidden"),   # Windows wouldn't say
                   process(7, "hidden", [os.path.join(home, "bemo", ".venv", "Scripts", "pythonw.exe"), "app.py"])]
        self.assertEqual(ws.stop_bmo(running, keep={1, 2}, wait=lambda procs, timeout: None), 2)
        self.assertEqual([p.pid for p in running if p.terminate.called], [3, 7])   # 7: its command line (Wine)



class WindowsComTest(unittest.TestCase):
    """systems/adapters/windows_com.py: the Start menu shortcuts through Windows' own IShellLinkW (made for real under
    Wine: 2026-12-23, four .lnk files that start BMO and his apps)."""

    def test_guids_read_as_windows_writes_them(self):
        from systems.adapters import windows_com as com
        found = com.guid("{00021401-0000-0000-C000-000000000046}")
        self.assertEqual((found.Data1, found.Data2, found.Data3, bytes(found.Data4)),
                         (0x00021401, 0, 0, bytes.fromhex("C000000000000046")))
        self.assertEqual(com.guid("000214F9-0000-0000-C000-000000000046").Data1, 0x000214F9)

    def test_a_shortcut_is_its_target_arguments_folder_icon_and_description_then_saved(self):
        from systems.adapters import windows_com as com
        calls = []

        def method(pointer, index, *argtypes, restype=None):
            def call(*args):
                calls.append((pointer, index, args))
                if index == 0:   # QueryInterface: hands back the IPersistFile
                    args[1]._obj.value = 2
                return 0
            return call

        with mock.patch.object(com, "method", method):
            com.make_shortcut("C:/menu/BMO.lnk", "C:/BMO/pythonw.exe", '"bmo_windows.pyw" --awake', "C:/BMO/bemo",
                              "C:/BMO/icons/bmo.ico", "Wake BMO up", make=lambda clsid, iid: 1)
        link = [(index, args) for pointer, index, args in calls if pointer == 1]
        self.assertEqual(link[:5], [(20, ("C:/BMO/pythonw.exe",)), (11, ('"bmo_windows.pyw" --awake',)),
                                    (9, ("C:/BMO/bemo",)), (17, ("C:/BMO/icons/bmo.ico", 0)), (7, ("Wake BMO up",))])
        saved = [(index, args) for pointer, index, args in calls if getattr(pointer, "value", pointer) == 2]
        self.assertEqual(saved, [(6, ("C:/menu/BMO.lnk", 1)), (2, ())])   # saved, then let go
        self.assertEqual(link[-1], (2, ()))


class WindowsScreenTest(unittest.TestCase):
    def test_the_main_screen_in_real_pixels_and_no_mode_changes(self):
        from systems.adapters import windows_display as wd

        class User32:
            def EnumDisplaySettingsW(self, device, which, mode):
                mode._obj.dmPelsWidth, mode._obj.dmPelsHeight, mode._obj.dmDisplayFrequency = 2560, 1440, 144
                return 1

        found = wd.WindowsDisplayBackend(User32()).query()
        self.assertEqual((found["width"], found["height"], found["modes"], found["current_rate"]),
                         (2560, 1440, ((2560, 1440),), 144.0))
        self.assertEqual(found["rates"], {(2560, 1440): (144.0,)})
        backend = wd.WindowsDisplayBackend(mock.Mock(EnumDisplaySettingsW=mock.Mock(return_value=0)))
        self.assertIsNone(backend.query())
        self.assertFalse(backend.set_mode("main", 1280, 720)[0])
        self.assertTrue(backend.set_transform("main", 2560, 1440, wd.IDENTITY))
        self.assertFalse(backend.set_transform("main", 2560, 1440, "0.9,0,10,0,0.9,10,0,0,1"))
        from systems.display import IDENTITY_TRANSFORM
        self.assertEqual(wd.IDENTITY, IDENTITY_TRANSFORM)


if __name__ == "__main__":
    unittest.main()
