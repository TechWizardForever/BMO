"""Heavy Coding (2026-12-13): Qwen3.6 as a hand-picked careful coder beside Fast Coding, its room and answer reserve,
and making room for it by asking to close the biggest other apps (systems/coding_memory.py)."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
from systems import coding_memory
from systems.adapters import Window
from systems.chat import Chat
from windows_skips import full_edition  # noqa: E402

GB = 10 ** 9
HEAVY = "heavy-coding" in config.MODEL_PROFILES


class HeavyCoding(unittest.TestCase):
    @unittest.skipUnless(HEAVY, "Heavy Coding GGUF unavailable")
    def test_distinct_voice_choices_and_role(self):
        chat = Chat.__new__(Chat)
        for phrase, name in [("coding", "coding"), ("fast coding", "coding"), ("past coding", "coding"),
                             ("heavy coding", "heavy-coding"), ("heavy codeine", "heavy-coding"),
                             ("qwen 3.6", "heavy-coding"), ("heavy coder", "heavy-coding")]:
            self.assertEqual(chat._match_profile_name(phrase), name, phrase)
        chat.active_profile_name = "heavy-coding"
        self.assertEqual(chat._active_role(), "coding")
        self.assertTrue(chat.active_profile["project_tools"])
        self.assertEqual(config.MODEL_ROUTE_TO_PROFILE["HEAVY_CODING"], "coding")

    @unittest.skipUnless(HEAVY, "Heavy Coding GGUF unavailable")
    def test_room_and_a_whole_answer_always_fits(self):
        heavy, fast = config.MODEL_PROFILES["heavy-coding"], config.MODEL_PROFILES["coding"]
        self.assertEqual((heavy["num_ctx"], heavy["num_predict"], heavy["reply_reserve"]), (92160, 32768, 32768))
        self.assertEqual(heavy["temperature"], 0.6)  # 0 can loop while thinking
        self.assertEqual(fast["reply_reserve"], fast["num_predict"])
        spec = config.ENGINE_MODELS[heavy["model"]]
        self.assertEqual((spec["ctx"], spec["max_ctx"]), (92160, 92160))
        self.assertEqual(spec["min_available_gib"], 22.0)
        # The compaction point stays fixed. The engine honors the request to tidy without thinking.
        self.assertEqual(config.compact_tokens_for("heavy-coding"), 45000)
        self.assertTrue(heavy["tidy_without_thinking"])
        # His thinking goes back with each step and stays in the prompt (2026-12-15); a tidy-up still turns it off.
        self.assertTrue(spec["keep_thinking"])
        self.assertEqual(spec["request"], {"chat_template_kwargs": {"preserve_thinking": True}})
        from systems.engine import to_openai_body
        self.assertEqual(to_openai_body({"messages": [], "think": False}, {}, spec.get("request"))
                         ["chat_template_kwargs"], {"enable_thinking": False, "preserve_thinking": True})

    def test_fast_coding_keeps_its_proportional_budgets(self):
        if not config.ENGINE_READY:
            self.skipTest("no engine on this computer")
        fast = config.MODEL_PROFILES["coding"]
        room = fast["num_ctx"]
        self.assertEqual(fast["num_predict"], room // 3)  # a third to answer, two thirds to work in (2026-12-15)
        self.assertEqual(fast["reply_reserve"], room // 3)
        self.assertEqual(config.compact_tokens_for("coding"), room // 4)

    def test_only_fast_coding_is_told_to_work_quickly(self):
        self.assertTrue(config.MODEL_PROFILES["coding"]["system_prompt"].endswith(config.FAST_CODING_FOCUS))
        if HEAVY:
            self.assertNotIn(config.FAST_CODING_FOCUS, config.MODEL_PROFILES["heavy-coding"]["system_prompt"])

    def test_never_offered(self):
        for wm_class in ("com.anthropic.claude.com.anthropic.Claude", "chatgpt.ChatGPT", "xfce4-terminal.Xfce4-terminal",
                         "gnome-terminal-server.Gnome-terminal", "xed.Xed", "libreoffice.libreoffice-writer",
                         "code.Code", "gimp.Gimp", "openscad.OpenSCAD"):
            self.assertTrue(coding_memory.never_close(wm_class), wm_class)
        for wm_class in ("google-chrome.Google-chrome", "firefox.Firefox", "celluloid.Celluloid", "vlc.vlc"):
            self.assertFalse(coding_memory.never_close(wm_class), wm_class)

    def test_the_smallest_sufficient_app_and_the_question(self):
        apps = [("Google Chrome", 3_800_000_000, 1, ["a"]), ("Firefox", 1_200_000_000, 2, ["b"]),
                ("Vlc", 300_000_000, 3, ["c"])]
        self.assertEqual([a[0] for a in coding_memory.pick(apps, 2 * GB)], ["Google Chrome"])
        self.assertEqual([a[0] for a in coding_memory.pick(apps, GB)], ["Firefox"])
        self.assertEqual([a[0] for a in coding_memory.pick(apps, 4.5 * GB)], ["Google Chrome", "Firefox"])
        self.assertEqual(coding_memory.pick(apps, 10 * GB), [])  # even all of them wouldn't do: none are offered
        self.assertEqual(coding_memory.question(apps[:1], coding_memory.GIB),
                         "Heavy Coding needs about 1.0 gigabytes more available memory. Google Chrome is using "
                         "about 3.5 gigabytes. Close it? Say Hey BMO, yes, or just say no.")

    @patch("systems.coding_memory._bytes", side_effect=lambda procs: 3 * GB)
    @patch("systems.coding_memory._family", side_effect=lambda pid: [pid])
    @patch("systems.coding_memory._bmo_pids", return_value={50})
    def test_bmo_and_protected_apps_are_left_alone(self, bmo, family, size):
        adapter = Mock()
        adapter.available.return_value = (True, "")
        adapter.windows.return_value = {
            "a": Window("a", 10, "google-chrome.Google-chrome", "news"),
            "b": Window("b", 10, "google-chrome.Google-chrome", "mail"),
            "c": Window("c", 50, "pygame.Bemo", "BMO"),
            "d": Window("d", 60, "xfce4-terminal.Xfce4-terminal", "~"),
            "e": Window("e", 70, "chatgpt.ChatGPT", "ChatGPT")}
        apps = coding_memory.closable_apps(adapter)
        self.assertEqual([(a[0], a[2], a[3]) for a in apps], [("Google Chrome", 10, ["a", "b"])])

    @patch("systems.coding_memory.close_app", return_value=True)
    @patch("systems.coding_memory.closable_apps", return_value=[("Google Chrome", 4 * GB, 10, ["a"])])
    @patch("systems.coding_memory.desktop")
    @patch("systems.coding_memory.available_ram_gb")
    def test_asks_first_and_closes_only_on_yes(self, ram, desktop, apps, close):
        ram.return_value = 21.0
        enough, said, closed = coding_memory.make_room(24.0, lambda q: False)
        self.assertEqual((enough, closed), (False, []))
        self.assertEqual(said, "Okay, I'll leave them open. Heavy Coding stays unloaded until there's room.")
        close.assert_not_called()
        asked = []
        readings = iter([21.0, 21.0, 22.1, 24.6])  # Chrome's memory comes back a little after it closes
        ram.side_effect = lambda: next(readings, 24.6)
        clock = iter(range(1000))
        enough, said, closed = coding_memory.make_room(24.0, lambda q: asked.append(q) or True,
                                                       sleep=lambda s: None, clock=lambda: next(clock))
        self.assertEqual((enough, closed), (True, ["Google Chrome"]))
        self.assertEqual(len(asked), 1)
        ram.side_effect = None
        ram.return_value = 25.0
        self.assertEqual(coding_memory.make_room(24.0, lambda q: self.fail("asked with room to spare")), (True, "", []))

    @full_edition('Heavy Coding')
    def test_close_leaves_save_dialog_open_and_checks_process_exit(self):
        adapter = Mock()
        window = Mock(pid=11)
        psutil = Mock(STATUS_ZOMBIE="zombie")
        tidy = Mock()
        tidy.is_running.return_value = False
        adapter.windows.side_effect = [{"w": window}, {}]
        with patch("systems.coding_memory._family", return_value=[tidy]), \
                patch("systems.coding_memory._psutil", return_value=psutil):
            self.assertTrue(coding_memory.close_app(("App", 1, 11, ["w"]), adapter))
        adapter.close.assert_called_once_with("w")

        # Its window gone and the app still running: ended, as the owner said for a hung app (2026-12-13).
        tidy.is_running.return_value = True
        tidy.status.return_value = "running"
        tidy.pid = 4242
        adapter.windows.side_effect = [{"w": window}, {}]
        with patch("systems.coding_memory._family", return_value=[tidy]), \
                patch("systems.coding_memory._psutil", return_value=psutil), \
                patch("systems.coding_memory.os.kill") as kill, \
                patch.object(coding_memory, "EXIT_SECONDS", 0), patch.object(coding_memory, "FORCE_SECONDS", 0):
            self.assertFalse(coding_memory.close_app(("App", 1, 11, ["w"]), adapter))  # it wouldn't end
        self.assertEqual([c.args for c in kill.call_args_list], [(4242, coding_memory.signal.SIGTERM),
                                                                 (4242, coding_memory.signal.SIGKILL)])

        adapter.windows.side_effect = None
        adapter.windows.return_value = {"w": window}
        with patch("systems.coding_memory._family", return_value=[tidy]), \
                patch.object(coding_memory, "GENTLE_SECONDS", 0):
            self.assertFalse(coding_memory.close_app(("App", 1, 11, ["w"]), adapter))

    def test_rechecks_ram_before_closing_each_app(self):
        apps = [("First", 2 * GB, 10, ["a"]), ("Second", 2 * GB, 20, ["b"])]
        for readings, expected in [([21.0, 24.0, 24.0], []),
                                   ([21.0, 21.0, 22.0, 24.0, 24.0, 24.0], [apps[0]])]:
            with patch("systems.coding_memory.closable_apps", return_value=apps), \
                    patch("systems.coding_memory.desktop"), \
                    patch("systems.coding_memory.close_app", return_value=True) as close, \
                    patch("systems.coding_memory.available_ram_gb", side_effect=readings):
                enough, _, closed = coding_memory.make_room(24.0, lambda q: True, sleep=lambda s: None)
                self.assertTrue(enough)
                self.assertEqual(closed, [app[0] for app in expected])
                self.assertEqual([call.args[0] for call in close.call_args_list], expected)

    @patch("systems.coding_memory.make_room", return_value=(True, "", ["Google Chrome"]))
    @patch("hardware.available_ram_gb", return_value=21.0)
    def test_asks_only_when_the_owner_picked_heavy_coding(self, ram, room):
        target = {"model": "heavy-test", "num_ctx": 92160, "keep_alive": "10m"}
        chat = Chat.__new__(Chat)
        chat._confirm_by_voice = Mock(return_value=True)
        chat._last_model_switch_error = "Heavy Coding needs 24 GiB available before loading; 21.0 GiB is available."
        chat._supervisor_switch_model = Mock(return_value=True)
        with patch.dict(config.ENGINE_MODELS, {"heavy-test": {"min_available_gib": 24}}):
            ok, said = chat._finish_heavy_switch(target, False, False)
            self.assertFalse(ok)
            self.assertEqual(said, "Heavy Coding needs about 24 gigabytes free to load, and 21.0 were available "
                                   "after unloading the previous brain. That's about 3.0 gigabytes short.")
            room.assert_not_called()
            self.assertTrue(chat._finish_heavy_switch(target, False, True)[0])
            self.assertEqual(room.call_args.args[0], 24.0)


class OddDesktops(unittest.TestCase):
    """Follow-up 2026-12-13: odd window lists never crash the switch or offer the wrong thing."""

    @patch("systems.coding_memory._bytes", side_effect=lambda procs: 2 * GB)
    @patch("systems.coding_memory._family", side_effect=lambda pid: [pid])
    @patch("systems.coding_memory._bmo_pids", return_value=set())
    def test_nameless_and_pidless_windows_are_never_offered(self, bmo, family, size):
        adapter = Mock()
        adapter.available.return_value = (True, "")
        adapter.windows.return_value = {"a": Window("a", 10, "", "untitled"), "b": Window("b", 0, "vlc.vlc", "film"),
                                        "c": Window("c", -1, "firefox.Firefox", "x")}
        self.assertEqual(coding_memory.closable_apps(adapter), [])

    def test_gone_processes_count_nothing(self):
        self.assertEqual(coding_memory._family(2 ** 22 + 12345), [])
        self.assertEqual(coding_memory._bytes([]), 0)

    @patch("systems.coding_memory.close_app", side_effect=OSError("wmctrl went away"))
    @patch("systems.coding_memory.closable_apps", return_value=[("Vlc", 4 * GB, 10, ["a"])])
    @patch("systems.coding_memory.desktop")
    @patch("systems.coding_memory.available_ram_gb", return_value=21.0)
    def test_a_desktop_that_stops_answering_never_crashes_the_switch(self, ram, desktop, apps, close):
        with patch.object(coding_memory, "MEMORY_BACK_SECONDS", 0):
            self.assertEqual(coding_memory.make_room(24.0, lambda q: True), (False, "", []))

    @patch("systems.coding_memory.available_ram_gb", return_value=0.0)
    def test_no_memory_reading_asks_nothing(self, ram):
        self.assertEqual(coding_memory.make_room(24.0, lambda q: self.fail("asked")), (False, "", []))


if __name__ == "__main__":
    unittest.main()
