"""The second Windows test (a new Windows 11 PC, BMO 1.46.1, 2026-12-24 and 25): what its report found, each fixed here."""
import contextlib
import ctypes
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import supervisor  # noqa: E402
from installer import windows_setup as ws  # noqa: E402
from systems import windows_install as wi  # noqa: E402


class EverySupervisorListens(unittest.TestCase):
    """Started awake (the installer's last step, the Start menu, the restart after an update), a Windows Supervisor had
    no "Hey BMO" listener: once his face was closed, he couldn't be woken until the next sign-in."""

    def test_awake_with_standby_starts_his_face_at_once(self):
        def never():
            self.fail("first boot isn't asked about when he starts awake")
        self.assertEqual(supervisor._start_reason(True, True, never), "startup")

    def test_the_other_starts_are_as_before(self):
        self.assertEqual(supervisor._start_reason(False, False, lambda: False), "startup")
        self.assertEqual(supervisor._start_reason(True, False, lambda: True), "first_boot")
        self.assertIsNone(supervisor._start_reason(True, False, lambda: False))

    def test_the_command_line_takes_awake(self):
        seen = {}
        argv = ["supervisor.py", "run", "--standby", "--awake", "--", "python", "__init__.py"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(supervisor, "run_supervised", lambda command, **kw: seen.update(kw, command=command)):
            supervisor.main()
        self.assertEqual(seen, {"standby": True, "awake": True, "command": ["python", "__init__.py"]})

    def test_a_second_start_awake_asks_the_running_one_to_start_him(self):
        src = (ROOT / "supervisor.py").read_text(encoding="utf-8")
        self.assertIn("_hand_over_to_running_supervisor(standby=standby and not awake)", src)


class Reply(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status


class SleepyServer:
    """One file, sent at most `each` bytes a time before the connection closes with no error, the way http.client reads
    a reply cut short; after `dies_after` replies, there's no connection at all."""

    def __init__(self, data, each, dies_after=None):
        self.data, self.each, self.dies_after, self.asked = data, each, dies_after, []

    def __call__(self, request, timeout=None):
        wanted = request.get_header("Range")
        self.asked.append(wanted)
        if self.dies_after is not None and len(self.asked) > self.dies_after:
            raise ConnectionResetError("no network")
        start = int(wanted[6:-1]) if wanted else 0
        return Reply(self.data[start:start + self.each], 206 if start else 200)


class DownloadsGoOn(unittest.TestCase):
    """Twice a laptop went to sleep during the 6.2 GB brain: the reply just ended, the file was taken for a wrong
    one and deleted, and the next run started it again from nothing, though the console said it would go on."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)

    def piece(self, data):
        return wi.Piece("brain", "the brain", "https://example.test/brain.gguf", len(data),
                        hashlib.sha256(data).hexdigest(), self.tmp / "brain.gguf")

    def test_a_reply_cut_short_goes_on_from_where_it_stopped(self):
        data = os.urandom(5000)
        piece, naps, server = self.piece(data), [], SleepyServer(data, each=1200)
        wi.fetch(piece, piece.place, opener=server, sleep=naps.append)
        self.assertEqual(piece.place.read_bytes(), data)
        self.assertEqual(server.asked, [None, "bytes=1200-", "bytes=2400-", "bytes=3600-", "bytes=4800-"])
        self.assertEqual(naps, [5, 5, 5, 5])   # each try brought more, so none counted against it

    def test_one_that_stops_for_good_keeps_its_part_for_the_next_run(self):
        data = os.urandom(5000)
        piece, naps = self.piece(data), []
        with self.assertRaises(wi.DownloadError) as caught:
            wi.fetch(piece, piece.place, opener=SleepyServer(data, each=3750, dies_after=1), sleep=naps.append)
        self.assertEqual(str(caught.exception), "the brain stopped downloading at 75%")
        self.assertNotIn("checksum", str(caught.exception))
        self.assertEqual(piece.place.with_name("brain.gguf.part").read_bytes(), data[:3750])
        wi.fetch(piece, piece.place, opener=SleepyServer(data, each=5000), sleep=naps.append)   # the next run
        self.assertEqual(piece.place.read_bytes(), data)

    def test_a_whole_file_with_the_wrong_checksum_still_goes(self):
        data = os.urandom(5000)
        piece = wi.Piece("brain", "the brain", "https://example.test/brain.gguf", len(data), "0" * 64,
                         self.tmp / "brain.gguf")
        with self.assertRaises(wi.DownloadError) as caught:
            wi.fetch(piece, piece.place, opener=SleepyServer(data, each=5000), sleep=lambda s: None)
        self.assertIn("checksum", str(caught.exception))
        self.assertFalse(piece.place.with_name("brain.gguf.part").exists())


class InstallKeepsThePCAwake(unittest.TestCase):
    def test_awake_with_its_screen_on_until_the_end_even_after_an_error(self):
        calls = []
        kernel = type("Kernel", (), {"SetThreadExecutionState": staticmethod(calls.append)})
        with self.assertRaises(RuntimeError):
            with ws.kept_awake(kernel):
                self.assertEqual(calls, [ws.ES_CONTINUOUS | ws.ES_SYSTEM_REQUIRED | ws.ES_DISPLAY_REQUIRED])
                raise RuntimeError("a download failed")
        self.assertEqual(calls[-1], ws.ES_CONTINUOUS)

    def test_the_install_runs_inside_it(self):
        entered = []

        @contextlib.contextmanager
        def recording():
            entered.append("in")
            yield
            entered.append("out")
        with mock.patch.object(ws, "kept_awake", recording), \
                mock.patch.object(ws, "_install", lambda args: entered.append("install") or 0):
            self.assertEqual(ws.install(object()), 0)
        self.assertEqual(entered, ["in", "install", "out"])

    def test_off_windows_it_does_nothing(self):
        with ws.kept_awake():   # no kernel32 here
            pass


class FirstBootOnWindows(unittest.TestCase):
    def test_a_windows_microphone_is_named_by_what_is_in_its_brackets(self):
        from systems.first_boot import spoken_device
        self.assertEqual(spoken_device("Microphone (ATR4650-USB)"), "ATR4650 USB")   # was "Microphone"
        self.assertEqual(spoken_device("Microphone (2- ATR4650-USB)"), "ATR4650 USB")   # back on another port
        self.assertEqual(spoken_device("Microphone (Realtek(R) Audio)"), "Realtek Audio")
        self.assertEqual(spoken_device("Scarlett Solo (3rd Gen.) Analog Stereo"), "Scarlett Solo")   # Linux's
        self.assertEqual(spoken_device("HD Audio Controller Analog Stereo"), "computer's own microphone socket")

    def chat_io(self):
        from systems import first_boot as fb
        return fb, fb.ChatIO(SimpleNamespace(state=None, setup_view=object()), sound=SimpleNamespace(), wifi=object(),
                             windows=True)

    def test_voice_learning_records_on_one_open_microphone(self):
        fb, io = self.chat_io()
        opened = []

        class Microphone:
            def __init__(self):
                opened.append(self)
                self.recorded, self.closed = 0, False

            def record(self, seconds):
                self.recorded += 1
                return bytes(int(fb.RATE * seconds) * 2)

            def close(self):
                self.closed = True
        with mock.patch.object(fb, "record_default", side_effect=AssertionError("opened afresh")):
            with io.microphone_kept_open(opener=Microphone):
                io.record_voice(2.5)
                io.record_voice(2.5)
        self.assertEqual((len(opened), opened[0].recorded, opened[0].closed), (1, 2, True))
        with mock.patch.object(fb, "record_default", return_value=b"pcm"):
            self.assertEqual(io.record_voice(2.5), b"pcm")   # afterwards each opens its own again

    def test_a_microphone_that_wont_open_leaves_each_recording_its_own(self):
        fb, io = self.chat_io()

        def broken():
            raise OSError("no microphone")
        with mock.patch.object(fb, "record_default", return_value=b"pcm") as recorded:
            with io.microphone_kept_open(opener=broken):
                self.assertEqual(io.record_voice(2.5), b"pcm")
        self.assertEqual(recorded.call_count, 1)

    def test_the_voice_step_runs_inside_it(self):
        from systems import first_boot as fb
        events = []

        class IO:
            @contextlib.contextmanager
            def microphone_kept_open(self):
                events.append("open")
                yield
                events.append("closed")

            def say(self, text):
                pass

            def record_voice(self, seconds):
                events.append("recorded")
                return bytes(int(fb.RATE * seconds) * 2)

            def enroll(self, wakes, talk):
                events.append("enrolled")
                return SimpleNamespace(ok=True, verifier=False, threshold=0.5)
        with mock.patch.object(fb, "level", return_value=fb.Level(10.0, 1000.0)):
            fb.VoiceStep().run(IO())
        self.assertEqual(events[0], "open")
        self.assertEqual(events[-2:], ["enrolled", "closed"])
        self.assertEqual(events.count("recorded"), fb.VoiceStep.WAKES + 1)

    def test_what_came_in_meanwhile_is_left_out(self):
        from systems import first_boot as fb
        reads = []

        class Stream:
            def get_read_available(self):
                return 3000

            def read(self, frames, exception_on_overflow=True):
                reads.append(frames)
                return bytes(frames * 2)

            def stop_stream(self):
                pass

            def close(self):
                pass
        audio = SimpleNamespace(open=lambda **kw: Stream())
        microphone = fb.OpenMicrophone(audio)
        pcm = microphone.record(0.25)
        self.assertEqual(reads[0], 3000)                      # BMO's own "Go.", thrown away
        self.assertEqual(len(pcm), int(fb.RATE * 0.25) * 2)    # then just the time asked for
        microphone.close()


class PetNeverTakesTheKeyboard(unittest.TestCase):
    """2.5 s after Calculator came up in front, the pet's window was the one typing went to."""

    def run_it(self, foreground):
        from systems.adapters import pet_window
        events, fronts = [], list(foreground)

        class Root:
            def withdraw(self):
                events.append("hidden")

            def update_idletasks(self):
                pass

            def winfo_id(self):
                return 7

            def deiconify(self):
                events.append("shown")

        class User32:
            def GetParent(self, child):
                return 70

            def GetWindowLongW(self, window, which):
                return 0x10

            def SetWindowLongW(self, window, which, style):
                events.append(("style", window, which, style))

            def GetForegroundWindow(self):
                return fronts.pop(0)

            def SetForegroundWindow(self, window):
                events.append(("front", window))
        self.assertTrue(pet_window.never_takes_the_keyboard(Root(), User32()))
        return pet_window, events

    def test_its_window_is_never_the_active_one(self):
        pw, events = self.run_it([5, 5])
        self.assertEqual(events, ["hidden", ("style", 70, pw.GWL_EXSTYLE, 0x10 | pw.WS_EX_NOACTIVATE | pw.WS_EX_TOOLWINDOW),
                                  "shown"])

    def test_if_windows_makes_it_so_anyway_the_window_in_front_gets_it_back(self):
        _, events = self.run_it([5, 70])
        self.assertEqual(events[-1], ("front", 5))

    def test_the_pet_does_it_before_it_shows(self):
        text = (ROOT / "desktop_pet.py").read_text(encoding="utf-8")
        self.assertLess(text.index("pet_window.never_takes_the_keyboard(self.root)"), text.index("self.root.mainloop()"))


class Screen:
    """Windows' screen calls: a 1920x1080 screen at `dpi`, a taskbar 40 pixels high, and a window frame of 8-pixel
    borders and a 31-pixel title bar at 100%."""

    def __init__(self, dpi):
        self.dpi, self.calls = dpi, []

    def GetDpiForSystem(self):
        return self.dpi

    def SystemParametersInfoW(self, what, _number, area, _flags):
        area._obj.right, area._obj.bottom = 1920, 1080 - 40
        return 1

    def AdjustWindowRectExForDpi(self, rect, style, menu, extended, dpi):
        pad, title = round(8 * dpi / 96), round(31 * dpi / 96)
        rect._obj.left -= pad
        rect._obj.top -= title
        rect._obj.right += pad
        rect._obj.bottom += pad
        return 1

    def SetProcessDpiAwarenessContext(self, context):
        self.calls.append("real pixels")
        return 1

    def MessageBoxW(self, owner, text, title, flags):
        self.calls.append(("box", text))
        return 1


class FrameEditorFits(unittest.TestCase):
    """At 150% it opened 1942x1064 on a 1920x1080 screen, its bottom under the taskbar; at 125%, 21 pixels under."""

    def test_its_window_with_its_frame_fits_above_the_taskbar(self):
        from systems.adapters import windows_display as wd
        for dpi in (96, 120, 144):
            screen = Screen(dpi)
            inside = wd.window_size((1280, 800), screen)
            around = wd.frame(dpi, screen)
            self.assertLessEqual(inside[0] + around[0], 1920, dpi)
            self.assertLessEqual(inside[1] + around[1], 1040, dpi)
        self.assertEqual(wd.window_size((1280, 800), Screen(96)), (1280, 800))   # at 100% as before
        self.assertEqual(wd.window_size((1280, 800), Screen(120)), (1600, 991))


class WindowsBoxesAndFolders(unittest.TestCase):
    def test_the_uninstall_box_asks_for_real_pixels_first(self):
        screen = Screen(120)
        ws.message_box("BMO is uninstalled.", screen)
        self.assertEqual(screen.calls, ["real pixels", ("box", "BMO is uninstalled.")])

    def test_documents_is_where_windows_keeps_it(self):
        from systems.adapters import windows_system
        import uuid
        asked, freed = [], []

        class Shell32:
            def SHGetKnownFolderPath(self, folder, flags, token, found):
                asked.append(bytes(folder._obj))
                found._obj.value = "C:\\Users\\me\\OneDrive\\Documents"
                return 0

        class Ole32:
            def CoTaskMemFree(self, pointer):
                freed.append(1)
        self.assertEqual(str(windows_system.documents_folder(Shell32(), Ole32())), "C:\\Users\\me\\OneDrive\\Documents")
        self.assertEqual(asked, [uuid.UUID(windows_system.FOLDERID_DOCUMENTS).bytes_le])
        self.assertEqual(freed, [1])

        class NoAnswer:
            def SHGetKnownFolderPath(self, folder, flags, token, found):
                return -2147024894
        self.assertIsNone(windows_system.documents_folder(NoAnswer(), Ole32()))

    @unittest.skipUnless(os.name == "nt", "Windows' own known folder")
    def test_on_windows_it_is_a_folder(self):
        from systems.adapters import windows_system
        self.assertTrue(windows_system.documents_folder().is_dir())

    def test_the_uninstall_waits_for_its_own_end_before_removing_his_folder(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"TEMP": temp}):
            started = []
            script = ws.remove_later(Path(temp) / "BMO", popen=lambda command, **kw: started.append(command), pid=4242)
            lines = script.read_text(encoding="utf-8").splitlines()
        waiting = next(i for i, line in enumerate(lines) if "4242" in line)
        self.assertIn('tasklist /fi "PID eq 4242" /fo csv /nh', lines[waiting])
        self.assertIn("goto wait", lines[waiting])
        self.assertLess(waiting, next(i for i, line in enumerate(lines) if line.startswith("rmdir")))
        self.assertEqual(len(started), 1)


class WhatHeSaysFirst(unittest.TestCase):
    def test_oh_ah_and_hmm_before_a_command_change_nothing(self):
        from systems.voice_intents import canonical
        for said in ("Oh, open calculator.", "Ah, open calculator.", "Hmm, open calculator.", "Um, oh, open calculator.",
                     "Oh. Open calculator."):   # Whisper's full stop after "Oh" (live, 2026-12-25)
            self.assertEqual(canonical(said), "open calculator", said)
        self.assertEqual(canonical("Oh. Set a timer for one minute."), "set a timer for one minute")

    def test_so_oh_open_calculator_opens_it_instead_of_asking_his_brain(self):
        sys.path.insert(0, str(ROOT / "tests"))
        import command_router as router
        plain = router.route("open calculator")[0]
        self.assertNotEqual(plain, "BRAIN")
        self.assertEqual(router.route("Oh, open calculator.")[0], plain)
        self.assertEqual(router.route("Oh. Set a timer for one minute.")[0], router.route("set a timer for one minute")[0])
        self.assertNotEqual(router.route("Oh. Set a timer for one minute.")[0], "BRAIN")

    def test_hey_bmo_with_a_question_mark_is_only_a_wake(self):
        import config
        from voice_commands import VoiceSessionGate
        gate = VoiceSessionGate(wake_aliases=config.VOICE_WAKE_ALIASES)
        self.assertEqual(gate.parse("Hey BMO?"), (True, ""))   # went to his brain as the request "?"
        self.assertEqual(gate.parse("Hey BMO..."), (True, ""))
        self.assertEqual(gate.parse("Hey BMO? What time is it?"), (True, "What time is it?"))


class BareYesForHisOwnSettings(unittest.TestCase):
    """After he asked to save the weather town, a bare "yes" was ignored, and he said to say "Hey BMO, yes"."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "tests"))
        import test_gui_tasks
        test_gui_tasks.ApprovalListeningTests.setUp(self)

    def ask(self, heard, tag):
        import config
        c = self.Mini()
        c.voice_gate = self.Gate(wake_aliases=config.VOICE_WAKE_ALIASES)
        c._active_microphone, c.stop_event = object(), SimpleNamespace(is_set=lambda: False)
        c.spoken, heard = [], list(heard)

        def listen(source, take_typed=False):
            self.now[0] += 5.0
            return heard.pop(0) if heard else None
        c.listen, c.speak = listen, c.spoken.append
        return c, c._confirm_by_voice("Save it?", tag=tag, target="x", timeout=35.0)

    def test_the_weather_town_takes_a_bare_yes(self):
        c, ok = self.ask(["Yes."], "WEATHER_LOCATION")
        self.assertTrue(ok)
        self.assertEqual(c.spoken, ["Save it?"])

    def test_acting_on_the_computer_still_needs_hey_bmo(self):
        c, ok = self.ask(["Yes."], "GUI_APPROVAL")
        self.assertFalse(ok)
        self.assertIn("Say: Hey BMO, yes.", c.spoken)


class MicrophoneOnAnotherPort(unittest.TestCase):
    """Windows moved the USB microphone to another port: his stream failed with "Unanticipated host error", and his face
    ended (code 1) until the Supervisor started it again."""

    def chat(self):
        resets = []
        return SimpleNamespace(stop_event=threading.Event(), _mic_capture_suspended=True,
                               _endpointer=SimpleNamespace(reset=lambda: resets.append(1))), resets

    def test_portaudios_error_opens_the_microphone_again(self):
        from systems.chat_parts import hearing
        chat, resets = self.chat()
        opened = []
        with mock.patch.object(hearing, "reopen_microphone", opened.append):
            self.assertTrue(hearing.HearingPart._microphone_back(chat, "source", OSError(-9999, "Unanticipated host error"),
                                                                 wait=0))
        self.assertEqual((opened, resets, chat._mic_capture_suspended), (["source"], [1], False))

    def test_other_errors_and_a_microphone_that_wont_open_restart_him_as_before(self):
        from systems.chat_parts import hearing
        chat, _ = self.chat()
        with mock.patch.object(hearing, "reopen_microphone", side_effect=AssertionError("not reopened")):
            self.assertFalse(hearing.HearingPart._microphone_back(chat, "source", OSError(5, "I/O error"), wait=0))
        with mock.patch.object(hearing, "reopen_microphone", side_effect=OSError(-9996, "Invalid device")):
            self.assertFalse(hearing.HearingPart._microphone_back(chat, "source", OSError(-9999, "gone"), wait=0))

    def test_the_same_source_gets_a_new_portaudio_and_stream(self):
        from systems.chat_parts import hearing
        import speech_recognition as sr
        events = []

        class Old:
            def close(self):
                events.append("old stream closed")

            def terminate(self):
                events.append("old audio ended")

        class PyAudio:
            def open(self, **kw):
                events.append(("opened", kw["input_device_index"], kw["rate"], kw["input"]))
                return "raw stream"
        source = SimpleNamespace(stream=Old(), audio=Old(), pyaudio_module=SimpleNamespace(PyAudio=PyAudio),
                                 device_index=None, format=8, SAMPLE_RATE=16000, CHUNK=1024)
        hearing.reopen_microphone(source)
        self.assertEqual(events, ["old stream closed", "old audio ended", ("opened", None, 16000, True)])
        self.assertIsInstance(source.stream, sr.Microphone.MicrophoneStream)
        self.assertEqual(source.stream.pyaudio_stream, "raw stream")

    def test_listening_uses_it(self):
        text = (ROOT / "systems" / "chat_parts" / "hearing.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("if self._microphone_back(source, exc):"), 1)
        self.assertEqual(text.count("if not self._microphone_back(source, exc):"), 1)


class SupervisorLinkLogsOneLine(unittest.TestCase):
    """His face closing left socketserver's "Exception occurred during processing of request" and a traceback ending
    in ConnectionResetError [WinError 10054] in his start log."""

    def test_a_part_gone_mid_request_is_one_line_and_anything_else_as_before(self):
        import socketserver
        from systems.adapters import supervisor_link
        with tempfile.TemporaryDirectory() as tmp:
            server = supervisor_link.serve(Path(tmp) / "supervisor.sock", socketserver.StreamRequestHandler,
                                           env={"BEMO_SUPERVISOR_LINK": "tcp"})
            try:
                try:
                    raise ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host")
                except ConnectionResetError:
                    with self.assertLogs("bemo-supervisor", "INFO") as logs, \
                            contextlib.redirect_stderr(io.StringIO()) as printed:
                        server.handle_error(None, ("127.0.0.1", 50000))
                self.assertIn("went away mid-request (ConnectionResetError)", logs.output[0])
                self.assertEqual(printed.getvalue(), "")
                try:
                    raise ValueError("a real bug")
                except ValueError:
                    with contextlib.redirect_stderr(io.StringIO()) as printed:
                        server.handle_error(None, ("127.0.0.1", 50000))
                self.assertIn("Exception occurred", printed.getvalue())
            finally:
                server.server_close()


class TheFirewallQuestion(unittest.TestCase):
    """Opening a Drawing Chat room brought Windows' firewall question unexplained, and its two rules stayed after the
    uninstall: only an administrator can take them off."""

    class Places:
        def __init__(self, asked=False):
            self.asked, self.opened = asked, 0

        def asked_by_the_firewall(self):
            return self.asked

        def remember_firewall_asked(self):
            self.asked = True

        def remember_name(self, name):
            pass

        def look(self, on_found):
            pass

        def open(self):
            self.opened += 1
            return {"id": "mine1", "room": "", "url": "ws://127.0.0.1:1/room", "where": "home"}, None

        def client(self, place, name, token, me, mine, on_message):
            return SimpleNamespace(close=lambda: None, send=lambda *a, **k: None)

    def chat(self, places, windows=True):
        os.environ["SDL_VIDEODRIVER"] = "dummy"
        import drawing_chat_app
        app = drawing_chat_app.DrawingChat(places, "Me", ask_name=False)
        app.windows = windows
        return drawing_chat_app, app

    def test_the_first_room_on_windows_says_what_windows_will_ask_then_opens(self):
        places = self.Places()
        dca, app = self.chat(places)
        app.open_room()
        self.assertEqual((app.status, places.opened), (dca.FIREWALL_NOTE, 0))
        app.open_room()
        self.assertEqual((places.opened, places.asked, app.view), (1, True, "room"))

    def test_once_asked_or_off_windows_it_opens_at_once(self):
        for places, windows in ((self.Places(asked=True), True), (self.Places(), False)):
            _, app = self.chat(places, windows)
            app.open_room()
            self.assertEqual(places.opened, 1)

    def test_the_uninstaller_says_where_the_rules_are_when_a_room_was_opened(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            shown = []
            for asked in (False, True):
                (data / "drawing-chat.json").write_text(f'{{"name": "Me", "firewall_asked": {str(asked).lower()}}}',
                                                        encoding="utf-8")
                with mock.patch.object(ws, "stop_bmo"), mock.patch.object(ws, "remove_entries"), \
                        mock.patch.object(ws, "remove_video_folders"), mock.patch.object(ws, "remove_later"), \
                        mock.patch.object(ws.windows_install, "data_root", return_value=data):
                    ws.uninstall(SimpleNamespace(everything=False, box=True), box=shown.append)
        self.assertNotIn(ws.FIREWALL_RULES_LEFT, shown[0])
        self.assertIn(ws.FIREWALL_RULES_LEFT, shown[1])
        self.assertTrue(shown[1].startswith("BMO is uninstalled."))


class AfterTheInstall(unittest.TestCase):
    def test_it_says_when_hey_bmo_starts_working(self):
        said = []
        steps = ("stop_bmo", "install_packages", "install_pieces", "install_wake_word", "prefetch_speech",
                 "make_video_folders", "add_entries", "open_first_boot", "start_bmo")
        with contextlib.ExitStack() as stack:
            for step in steps:
                stack.enter_context(mock.patch.object(ws, step))
            stack.enter_context(mock.patch.object(ws, "say", said.append))
            ws._install(SimpleNamespace(skip_packages=False, no_start=True))
        self.assertIn("He starts about a minute after you sign in to Windows", said[-1])


class AWeekdayThatIsToday(unittest.TestCase):
    """The full run on a Friday (2026-12-25): "Add a task to order filament by Friday." set no day at all."""

    def test_a_bare_weekday_said_on_that_day_is_next_weeks(self):
        from datetime import datetime
        from systems import reminders
        thursday, friday = datetime(2026, 12, 24, 18, 35), datetime(2026, 12, 25, 18, 35)
        self.assertEqual(reminders._day_and_time(" order filament on friday ", thursday)[0], datetime(2026, 12, 25, 9))
        self.assertEqual(reminders._day_and_time(" order filament on friday ", friday)[0], datetime(2027, 1, 1, 9))
        # with a time, today's when it's still to come
        self.assertEqual(reminders._day_and_time(" call mom on friday at 8 pm ", friday)[0], datetime(2026, 12, 25, 20))


if __name__ == "__main__":
    unittest.main()
