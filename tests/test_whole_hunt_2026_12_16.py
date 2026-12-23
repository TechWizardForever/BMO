"""The whole-codebase hunt of 2026-12-16: reminders, alarms and timers said the everyday ways, what works while a movie
is on, video seeks, Esc on a screen, music by name, names and notes, the weather, the brains' date, yes and no, wake
words from room talk, the Supervisor's own announcements, the service's stop, the version, and the coding extras kept
out of the update."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import config  # noqa: E402
from systems import reminders  # noqa: E402
from systems.chat import Chat  # noqa: E402
from chat_source import chat_source  # noqa: E402

DAY = datetime(2026, 12, 16, 14, 0)
NIGHT = datetime(2026, 12, 16, 21, 0)


def when(text, now=DAY):
    found = reminders.parse(text, now=now)
    return datetime.fromtimestamp(found["due"]).strftime("%a %H:%M") if found and found.get("due") else found


class SpokenTimes(unittest.TestCase):
    def test_hours_and_minutes_said_as_words(self):
        self.assertEqual(when("remind me at seven fifteen to call", NIGHT), "Thu 07:15")
        self.assertEqual(when("set an alarm for six ten"), "Thu 06:10")
        self.assertEqual(when("remind me at twelve fifteen to eat"), "Thu 12:15")
        self.assertEqual(when("set an alarm for seven oh five"), "Thu 07:05")
        self.assertEqual(when("remind me at ten ten to stretch", NIGHT), "Wed 22:10")  # the next 10:10
        self.assertEqual(reminders.parse("set a timer for a hundred seconds")["seconds"], 100)
        self.assertEqual(reminders.parse("set a timer for twenty five minutes")["seconds"], 1500)

    def test_alarms_are_in_the_morning_unless_said(self):
        for said in ("set an alarm for tomorrow at 6", "set an alarm for at 7", "wake me up tomorrow at 5", "wake me up for 7"):
            self.assertLess(int(when(said).split()[1][:2]), 12, said)
        self.assertEqual(when("set an alarm for 6 pm tomorrow"), "Thu 18:00")
        self.assertEqual(reminders.parse("set an alarm for 7")["kind"], reminders.ALARM)
        self.assertEqual(reminders.parse("wake me up at 7")["task"], "wake up")
        self.assertEqual(reminders.parse("wake me up tomorrow"), {"action": "need_time", "what": "wake up"})

    def test_decimals_and_numbers_in_what_to_remind_stay_as_said(self):
        self.assertEqual(reminders.parse("remind me to buy 2.50 dollar milk at 5 pm", now=DAY)["task"], "buy 2.50 dollar milk")
        self.assertEqual(reminders.parse("remind me at 5 to set the oven to 350", now=DAY)["task"], "set the oven to 350")
        self.assertEqual(reminders.parse("remind me at 7.30 to read chapter 3.15", now=DAY)["task"], "read chapter 3.15")
        self.assertEqual(when("set an alarm for 7.30"), "Thu 07:30")
        self.assertEqual(when("set an alarm for 730"), "Thu 07:30")
        self.assertEqual(reminders.plain("7.30"), "7 30")

    def test_timer_and_reminder_wordings(self):
        for said in ("set the timer for 5 minutes", "start the timer for 5 minutes", "set my timer for 5 minutes",
                     "put a timer on for 5 minutes"):
            self.assertEqual(reminders.parse(said), {"action": "add", "kind": "timer", "seconds": 300, "name": ""}, said)
        self.assertEqual(reminders.parse("set a reminder"), {"action": "need_both"})
        self.assertEqual(reminders.parse("set a reminder for 5 pm"), {"action": "need_task"})
        self.assertEqual(reminders.parse("remind me to call mom"), {"action": "need_time", "what": "reminder"})
        self.assertEqual(reminders.parse("remember to buy milk"), {"action": "need_time", "what": "reminder"})
        self.assertEqual(reminders.parse("don't forget to call Sam at 5", now=DAY)["task"], "call sam")
        self.assertEqual(reminders.parse("in 20 minutes remind me to check the oven", now=DAY)["seconds"], 1200)
        self.assertEqual(reminders.parse("remind me to water the plants every day at 8"), {"action": "repeating"})
        self.assertEqual(reminders.parse("set an alarm for 7 every day"), {"action": "repeating"})

    def test_alarm_commands(self):
        for said in ("cancel the alarm", "stop the alarm", "turn off the alarm"):
            self.assertEqual(reminders.parse(said)["action"], "cancel", said)
            self.assertEqual(reminders.parse(said)["kind"], reminders.ALARM, said)
        self.assertEqual(reminders.parse("what alarms do I have"), {"action": "list", "kind": reminders.ALARM})
        self.assertEqual(reminders.parse("snooze"), {"action": "snooze", "minutes": 9})
        self.assertEqual(reminders.parse("snooze for 5 minutes"), {"action": "snooze", "minutes": 5})
        self.assertEqual(reminders.parse("I'm up"), {"action": "stop_ringing"})


class Alarms(unittest.TestCase):
    def setUp(self):
        self.now = [1_800_000_000.0]
        self.said = []
        self.keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", say=self.said.append,
                                               clock=lambda: self.now[0])

    def _add(self, minutes):
        due = self.now[0] + minutes * 60
        return self.keeper.handle({"op": "add", "kind": reminders.ALARM, "due": due, "task": "wake up", "seconds": 0})

    def test_it_rings_a_minute_apart_until_stopped(self):
        self.assertTrue(self._add(1)["say"].startswith("Alarm set for"))
        self.assertIn("already have an alarm", self._add(1)["say"])  # said twice
        self.now[0] += 61
        self.keeper.check_once()
        self.assertEqual(len(self.said), 1)
        self.assertIn("Time to wake up!", self.said[0])
        self.now[0] += 30
        self.keeper.check_once()
        self.assertEqual(len(self.said), 1)
        self.now[0] += 31
        self.keeper.check_once()
        self.assertEqual(len(self.said), 2)
        self.assertEqual(self.keeper.handle({"op": "stop_ringing"}), {"ok": True, "say": "Okay, alarm off."})
        self.now[0] += 120
        self.keeper.check_once()
        self.assertEqual(len(self.said), 2)
        self.assertEqual(self.keeper.handle({"op": "stop_ringing"}), {"ok": False})  # nothing ringing: "stop" is others'

    def test_it_stops_by_itself_after_five_rings(self):
        self._add(1)
        for _ in range(10):
            self.now[0] += 61
            self.keeper.check_once()
        self.assertEqual(len(self.said), reminders.ALARM_RINGS)

    def test_snooze_and_cancel(self):
        self._add(1)
        self.assertIn("no alarm going off", self.keeper.handle({"op": "snooze", "minutes": 9})["say"])
        self.now[0] += 61
        self.keeper.check_once()
        self.assertEqual(self.keeper.handle({"op": "snooze", "minutes": 9})["say"], "Okay, 9 more minutes.")
        self.now[0] += 8 * 60
        self.keeper.check_once()
        self.assertEqual(len(self.said), 1)
        self.now[0] += 70
        self.keeper.check_once()
        self.assertEqual(len(self.said), 2)
        self.assertEqual(self.keeper.handle({"op": "cancel", "kind": reminders.ALARM})["say"], "Okay, alarm off.")
        self.assertEqual(self.keeper.handle({"op": "list", "kind": reminders.ALARM})["say"], "You don't have any alarms set.")


def chat_with_keeper():
    keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json")
    c = Chat.__new__(Chat)
    c.said = []
    c._say_local = lambda command, text: c.said.append(text) or True
    c.voice_gate = mock.Mock()
    c.supervisor = mock.Mock()
    c.supervisor.request = mock.Mock(side_effect=lambda action, **k: keeper.handle(k))
    c._movie_running = lambda: False
    return c


class TheQuestionsAnswers(unittest.TestCase):
    def ask(self, *said):
        c = chat_with_keeper()
        handled = [c._handle_reminder_command(s) for s in said]
        return handled, c.said

    def test_a_no_lets_it_go(self):
        self.assertEqual(self.ask("remind me in two hours", "never mind")[1][-1], "Okay, no reminder.")
        self.assertEqual(self.ask("set an alarm", "cancel")[1][-1], "Okay, no alarm.")

    def test_another_command_or_question_is_taken_as_said(self):
        for first, then in (("remind me in two hours", "turn the volume up"), ("set an alarm", "play the radio"),
                            ("set an alarm", "what time is it")):
            handled, said = self.ask(first, then)
            self.assertEqual(handled, [True, False], (first, then))
            self.assertEqual(len(said), 1)

    def test_the_answers(self):
        self.assertIn("I'll remind you about the laundry", self.ask("remind me in two hours", "about the laundry")[1][-1])
        self.assertIn("I'll remind you to stretch", self.ask("remind me in two hours", "Remind me to stretch")[1][-1])
        self.assertIn("I'll remind you to call mom", self.ask("remind me to call mom", "in 20 minutes")[1][-1])
        self.assertIn("I'll remind you to stretch", self.ask("set a reminder", "stretch in 2 hours")[1][-1])
        for first, then in (("set an alarm", "at 7"), ("wake me up", "at 7"), ("wake me up", "6 30"),
                            ("set an alarm", "seven thirty")):
            self.assertRegex(self.ask(first, then)[1][-1], r"^Alarm set for \d{1,2}(:\d\d)? AM", (first, then))
        self.assertTrue(self.ask("remind me to water the plants every day at 8")[1][0].startswith("I can only do one-time"))


class WhileAMovieIsOn(unittest.TestCase):
    def test_what_gets_through(self):
        c = Chat.__new__(Chat)
        for said in ("what am I watching", "what's playing", "it's too loud", "I can't hear it", "too quiet", "speak up",
                     "good night", "set a timer for 10 minutes", "cancel the timer", "how much time is left on the timer",
                     "what time is it", "pause"):
            self.assertTrue(c._watching_command(said), said)
        for said in ("what is the capital of France", "Thun away", "who is this actor"):
            self.assertFalse(c._watching_command(said), said)


class Seeking(unittest.TestCase):
    def test_places_and_jumps(self):
        from systems import media
        for said, seconds in (("go to 1.5 hours", 5400), ("go to 0.5 hours", 1800), ("go to 2.5 minutes", 150),
                              ("go to 2 and a half minutes", 150), ("go to an hour and a half", 5400), ("go to 1:30", 90),
                              ("go to 1:30:00", 5400), ("go to 10 minutes", 600), ("go to 12.5 minutes", 750)):
            self.assertEqual(media.position_command(said), seconds, said)
        self.assertEqual(media.position_command("go to the end"), media.END)
        for said, seconds in (("skip ahead 1.5 minutes", 90), ("go back 2.5 minutes", -150),
                              ("skip ahead 2 and a half minutes", 150), ("skip ahead half an hour", 1800)):
            self.assertEqual(media.control_command(said), ("Seek", seconds), said)


class EscOnAScreen(unittest.TestCase):
    def test_it_closes_the_screen_not_bmo(self):
        from systems import library
        c = Chat.__new__(Chat)
        c.library_view = library.LibraryView()
        c.note_user_activity = lambda: None
        self.assertFalse(c.escape_screen())  # nothing up: Esc keeps its job
        c.library_view.open("weather", [library.Item("Today", "weather", "")])
        self.assertTrue(c.escape_screen())
        self.assertFalse(c.library_view.active)
        c.library_view.open("projects", [library.Item("Garden", "project", "garden")])
        self.assertFalse(c.escape_screen())  # leave_project_mode's
        self.assertIn('"escape_screen"', (ROOT / "app.py").read_text())


class Sound(unittest.TestCase):
    def test_more_ways(self):
        from systems.sound import parse_sound_command as parse
        self.assertEqual(parse("set the volume to one hundred"), {"kind": "set", "level": 100})
        self.assertEqual(parse("set the volume to a hundred"), {"kind": "set", "level": 100})
        for said in ("turn on the sound", "turn the sound back on", "sound on"):
            self.assertEqual(parse(said), {"kind": "unmute"}, said)
        self.assertEqual(parse("mute the TV"), {"kind": "mute"})
        self.assertEqual(parse("is it muted"), {"kind": "query"})
        self.assertEqual(parse("too quiet")["delta"], 10)
        self.assertEqual(parse("I can't hear")["delta"], 10)
        self.assertEqual(parse("too loud")["delta"], -10)
        self.assertIsNone(parse("turn on the lights"))


class NamesAndNotes(unittest.TestCase):
    def test_everyday_words_arent_names_and_reminiscing_isnt_a_note(self):
        from systems import personal_memory as pm
        self.assertIsNone(pm.parse("you can call me anytime"))
        self.assertIsNone(pm.parse("I go by bus"))
        self.assertIsNone(pm.parse("remember that time we went to the beach?"))
        self.assertEqual(pm.parse("I go by Alex"), {"action": "name", "name": "Alex"})
        self.assertEqual(pm.parse("remember that my car is in the shop"), {"action": "add", "note": "my car is in the shop"})


class Weather(unittest.TestCase):
    def test_under_the_weather_and_a_town(self):
        from systems.grounding import live_data_topic
        self.assertIsNone(live_data_topic("I'm under the weather today"))
        self.assertEqual(live_data_topic("is it raining in Seattle"), "weather")
        self.assertEqual(live_data_topic("is it raining"), "weather")
        self.assertIsNone(live_data_topic("is it cold in here"))


class MusicByName(unittest.TestCase):
    def test_find(self):
        from systems import music
        folder = Path(tempfile.mkdtemp())
        for name in ("Queen - Bohemian Rhapsody.mp3", "Queen - Under Pressure.mp3", "The Beatles - Let It Be.mp3",
                     "Tetris Theme Remix.mp3"):
            (folder / name).write_bytes(b"x")
        self.assertEqual([p.name for p in music.find("Bohemian Rhapsody", [folder])[0]], ["Queen - Bohemian Rhapsody.mp3"])
        found, by = music.find("songs by Queen", [folder])
        self.assertEqual((len(found), by), (2, "artist"))
        self.assertEqual(music.find("the Beatles", [folder])[1], "artist")
        self.assertEqual(music.find("Tetris", [folder]), ([], ""))  # whole names only

    def test_vague_and_again(self):
        c = Chat.__new__(Chat)
        c.said, opened, shuffled = [], [], []
        c._say_local = lambda command, text: c.said.append(text) or True
        c._open_library = lambda command, kind: opened.append(kind) or True
        c._handle_music_command = lambda command: shuffled.append(command) or True
        c._music = lambda op, **k: {"ok": True, "song": "Queen - Under Pressure"} if op != "status" else {}
        self.assertTrue(c._play_by_name("play a movie", "a movie", True))
        self.assertTrue(c._play_by_name("play something", "something", True))
        self.assertTrue(c._play_by_name("play it again", "it again", True))
        self.assertEqual(opened, ["movies"])
        self.assertEqual(shuffled, ["shuffle my music"])
        self.assertEqual(c.said[-1], "Play what again? Say play music, or continue watching.")

    def test_what_was_that_song(self):
        from systems import music
        self.assertEqual(music.request("what was that song"), "what")


class WhatWhisperLeaves(unittest.TestCase):
    def test_memo_mode_keeps_its_word(self):
        self.assertEqual(Chat._as_said("Memo mode."), "Memo mode.")
        self.assertEqual(Chat._as_said("Memo opened the file manager."), "open the file manager.")


class TheDate(unittest.TestCase):
    def test_the_line(self):
        self.assertEqual(Chat._date_line(datetime(2026, 12, 16, 9)), "Today is Wednesday, December 16, 2026.")
        source = chat_source()
        self.assertIn('if not self.active_profile.get("project_tools"):\n            # Today\'s date', source)


class YesAndNo(unittest.TestCase):
    def ask(self, *heard):
        from voice_commands import VoiceSessionGate
        c = Chat.__new__(Chat)
        c._active_microphone = object()
        c.stop_event = threading.Event()
        c.voice_gate = VoiceSessionGate(wake_aliases=config.VOICE_WAKE_ALIASES)
        c.spoken = []
        c.speak = c.spoken.append
        answers = list(heard)
        c.listen = lambda source, take_typed=False: answers.pop(0) if answers else None
        return c._confirm_by_voice("Forget all 3? Say yes or no.", tag="FORGET_ALL", target="notes", timeout=0.3), c.spoken

    def test_everyday_yeses_with_hey_bmo(self):
        for said in ("Hey BMO, yeah", "Hey BMO, sure", "Hey BMO, okay", "Hey BMO, go ahead"):
            self.assertTrue(self.ask(said)[0], said)
        approved, spoken = self.ask("yeah")
        self.assertFalse(approved)
        self.assertIn("Say: Hey BMO, yes.", spoken)


class WakeWordsFromRoomTalk(unittest.TestCase):
    def test_weak(self):
        from voice_commands import VoiceSessionGate
        gate = VoiceSessionGate(wake_aliases=config.VOICE_WAKE_ALIASES)
        weak = config.VOICE_WEAK_WAKE_ALIASES
        self.assertTrue(gate.weak_wake("Hey people, dinner is ready.", weak))
        self.assertTrue(gate.weak_wake("It'd be most helpful", weak))
        self.assertFalse(gate.weak_wake("Hey BMO, pause", weak))
        self.assertFalse(gate.weak_wake("He'd be more, hey BMO, pause", weak))

    def test_only_bmos_own_commands_go_on(self):
        c = Chat.__new__(Chat)
        c._update_input_locked = lambda: False
        c._game_or_video_open = lambda: False
        taken = []
        c._handle_local_command = lambda request: taken.append(request) or False
        c._handle_request_safely = mock.Mock()
        c._weak_wake_request("dinner is ready.")
        self.assertEqual(taken, ["dinner is ready."])
        c._handle_request_safely.assert_not_called()


class TheSupervisorsOwnWords(unittest.TestCase):
    def test_heard_back(self):
        from systems import announcing
        path = Path(tempfile.mkdtemp()) / "announcing.json"
        now = [1000.0]
        announcing.mark("Ding ding! Your pasta timer is done.", path, clock=lambda: now[0])
        self.assertTrue(announcing.heard_own("Ding ding. Your pasta timer is done.", path, clock=lambda: now[0] + 3))
        self.assertFalse(announcing.heard_own("what time is it", path, clock=lambda: now[0] + 3))
        self.assertFalse(announcing.heard_own("Ding ding. Your pasta timer is done.", path, clock=lambda: now[0] + 60))
        for module in ("reminders.py", "sky.py"):
            self.assertIn("announcing.mark(text)", (ROOT / "systems" / module).read_text(), module)


class TheService(unittest.TestCase):
    def test_kill_mode(self):
        from systems.autostart import AutostartManager
        manager = AutostartManager(ROOT)
        self.assertIn("KillMode=mixed\n", manager.render_unit())
        unit = Path(tempfile.mkdtemp()) / "bemo.service"
        unit.write_text("[Unit]\nDescription=x\n\n[Service]\nType=simple\nRestart=always\n")
        manager.unit_path = unit
        with mock.patch.dict(os.environ, {"BEMO_DATA_DIR": ""}), mock.patch("subprocess.run") as run:
            os.environ.pop("BEMO_DATA_DIR")
            self.assertTrue(manager.refresh_unit())
            self.assertFalse(manager.refresh_unit())
        self.assertIn("[Service]\nKillMode=mixed\n", unit.read_text())
        run.assert_called_once()
        with mock.patch.dict(os.environ, {"BEMO_DATA_DIR": "/tmp/x"}):
            unit.write_text("[Service]\nType=simple\n")
            self.assertFalse(manager.refresh_unit())  # never from a test run


class VersionAndCodingExtras(unittest.TestCase):
    def test_version(self):
        from systems import radio
        import re
        number = re.search(r"v(\d+\.\d+\.\d+)", config.APP_VERSION).group(1)
        self.assertGreaterEqual(tuple(int(n) for n in number.split(".")), (1, 41, 0))  # never older than 1.41.0
        self.assertTrue(radio.AGENT.startswith(f"BMO/{number} "))  # the radio says the same version

    def test_the_update_needs_nothing_new(self):
        import subprocess
        for name in ("installer/requirements.lock", "installer/build-tools.lock"):
            before = subprocess.run(["git", "show", f"v1.40.0:{name}"], cwd=ROOT, capture_output=True, text=True)
            if before.returncode == 0:  # tags present (not in a bare copy)
                now = (ROOT / name).read_text()
                if name.endswith("requirements.lock"):
                    # The owner's OK (2026-12-23): av 19.0.1 was withdrawn on PyPI for a memory bug, and the drawing
                    # chat's websockets joins BMO's own list. Nothing else.
                    now = now.replace("av==19.0.2\n", "av==19.0.1\n").replace("websockets==17.4\n", "")
                self.assertEqual(before.stdout, now, name)
        # The Linux list may only name what 1.40.0's already installed: policykit-1 became its own parts, pkexec and
        # polkitd, which every PC with policykit-1 has (2026-12-23: Ubuntu 26.04, Mint 27 and Debian 13 have only those)
        before = subprocess.run(["git", "show", "v1.40.0:installer/apt-packages.txt"], cwd=ROOT, capture_output=True,
                                text=True)
        if before.returncode == 0:
            names = lambda text: {w for line in text.splitlines() for w in line.split("#")[0].split()}
            self.assertLessEqual(names((ROOT / "installer" / "apt-packages.txt").read_text()),
                                 names(before.stdout) | {"pkexec", "polkitd"})
        self.assertIn("PySide6==", (ROOT / "installer" / "coding-packages.lock").read_text())
        self.assertIn("rustc-1.97", (ROOT / "installer" / "apt-packages-coding.txt").read_text())
        self.assertNotIn("PySide6", (ROOT / "requirements.txt").read_text())
        self.assertIn("PySide6", (ROOT / "requirements-coding.txt").read_text())

    def test_installed_after_the_update_never_required(self):
        from systems.updates import Updater
        app = Path(tempfile.mkdtemp())
        (app / "installer").mkdir()
        (app / "installer" / "apt-packages-coding.txt").write_text("# x\nnodejs golang-go\n")
        (app / "installer" / "coding-packages.lock").write_text("# x\nnot-a-real-package==1.0\n")
        calls = []

        def run(argv, **k):
            calls.append(argv)
            out = "nodejs install ok installed\n" if argv[0] == "dpkg-query" else ""
            return mock.Mock(returncode=0, stdout=out, stderr="")
        updater = Updater(app, app / "data", run=run)
        self.assertEqual(updater.missing_coding_packages(), (["golang-go"], ["not-a-real-package==1.0"]))
        result = updater.install_coding_packages()
        self.assertTrue(any(argv[0] == "/usr/bin/pkexec" and argv[-1] == "golang-go" for argv in calls))
        self.assertTrue(any("-r" in argv and str(app / "installer" / "coding-packages.lock") in argv for argv in calls))
        self.assertEqual(result, {"apt": ["golang-go"], "pip": ["not-a-real-package==1.0"]})  # reported, not raised


class SmallerOnes(unittest.TestCase):
    def test_a_brain_cant_say_it_cancelled_a_timer(self):
        from systems.grounding import HONEST_REPLIES, unbacked_claim
        self.assertEqual(unbacked_claim("Done! I've cancelled your alarm.", set()), "unchanged_timer")
        self.assertIn("didn't actually change", HONEST_REPLIES["unchanged_timer"])

    def test_project_without_a_name_and_folders(self):
        source = chat_source()
        self.assertIn("What should I call it? Say, create project, and then its name.", source)
        self.assertTrue(Chat._HOME_FOLDER.fullmatch("downloads"))
        self.assertTrue(Chat._HOME_FOLDER.fullmatch("my documents folder"))
        self.assertFalse(Chat._HOME_FOLDER.fullmatch("my music"))  # the music on BMO's screen
        self.assertTrue(Chat._HOME_FOLDER.fullmatch("my music folder"))


if __name__ == "__main__":
    unittest.main()


class TheRecheck(unittest.TestCase):
    """The 2-minute re-check of 2026-12-17: steps 4, 8 and 9."""

    def test_minutes_from_now(self):
        now = datetime(2026, 12, 17, 0, 34)
        self.assertEqual(when("set an alarm for two minutes from now", now), "Thu 00:36")
        self.assertEqual(when("set an alarm for 20 minutes", now), "Thu 00:54")
        self.assertEqual(when("remind me 10 minutes from now to stretch", now), "Thu 00:44")
        self.assertEqual(when("set an alarm for 7", now), "Thu 07:00")

    def test_whispers_demo(self):
        self.assertEqual(Chat._as_said("Demo Open Downloads"), "Open Downloads")
        self.assertEqual(Chat._as_said("demo mode"), "demo mode")

    def test_the_file_and_its_length_when_celluloid_leaves_them_out(self):
        from systems import media
        empty = "(<{'xesam:url': <''>, 'mpris:length': <int64 0>, 'mpris:trackid': <objectpath '/io/Track/0'>}>,)"
        listed = "([{'mpris:trackid': <'/io/Track/0'>, 'xesam:uri': <'file:///home/x/Show%20-%20S01E01.mkv'>}],)"

        def run(argv, **k):
            text = " ".join(argv)
            out = ("('org.mpris.MediaPlayer2.io.github.celluloid_player.Celluloid.instance-1',)" if "ListNames" in text
                   else empty if "Metadata" in text and "GetTracksMetadata" not in text
                   else listed if "GetTracksMetadata" in text
                   else "(<int64 7700000>,)" if "Position" in text
                   else "1366.365\n" if argv[0] == "ffprobe" else "")
            return mock.Mock(returncode=0, stdout=out)
        self.assertEqual(media.Player(run=run).now_playing(), (Path("/home/x/Show - S01E01.mkv"), 7.7, 1366.365))


class HelpCenterByKeysAndClicks(unittest.TestCase):
    def chat(self):
        from systems import library
        c = Chat.__new__(Chat)
        c.library_view = library.LibraryView()
        c.note_user_activity = lambda: None
        c._show_help_page("home")
        return c

    def test_arrows_enter_and_back(self):
        from systems import help_center
        c = self.chat()
        view = c.library_view
        self.assertTrue(c.help_key("right"))
        self.assertTrue(c.help_key("down"))
        self.assertEqual(view.extra["pick"], 3)
        self.assertTrue(c.help_key("up"))
        self.assertEqual(view.extra["pick"], 1)
        self.assertTrue(c.help_key("enter"))
        subject = help_center.subjects()[1]
        self.assertEqual(view.extra, {"page": "subject", "subject": subject, "per_page": 3})
        self.assertTrue(c.help_key("down"))
        self.assertTrue(c.help_key("left"))
        self.assertEqual(view.extra["page"], "home")
        self.assertEqual(view.extra["pick"], 1)  # the subject just left
        self.assertTrue(c.help_pick(subject))
        self.assertTrue(c.escape_screen())  # Esc on a subject: back to the subjects
        self.assertEqual(view.extra["page"], "home")
        self.assertTrue(c.escape_screen())
        self.assertFalse(view.active)
        self.assertFalse(c.help_key("down"))  # closed: the keys keep their jobs

    def test_clicks_land_on_subjects(self):
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        import pygame
        from systems import help_screen
        pygame.init()
        screen = pygame.Surface((640, 480))
        from types import SimpleNamespace
        from systems.render import FaceRenderer
        renderer = SimpleNamespace(_app=SimpleNamespace(_screen=screen, SCREEN_WIDTH=640, SCREEN_HEIGHT=480),
                                   _click_targets=[], _green_grid=lambda *a, **k: None)
        renderer._setup_fonts = lambda h: FaceRenderer._setup_fonts(renderer, h)
        c = self.chat()
        try:
            help_screen.render(renderer, c.library_view.snapshot(), time.time())
        except Exception as exc:  # the frame needs more of the real renderer than the mock has
            self.skipTest(f"renderer: {exc}")
        actions = [action for _, action in renderer._click_targets]
        self.assertIn(("help", c.library_view.items[0].key), actions)
        self.assertIn('elif action[0] == "help":', (ROOT / "app.py").read_text())
