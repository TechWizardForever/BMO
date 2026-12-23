"""The bug hunt of 2026-12-22, from real use since 1.40: two freezes near Windows screensavers, movie rewinds and
Whisper's mishearings over a movie, sleep and wake wordings, space news and the Geminids, repeating, closed screens,
moving within a song, screen brightness, games before music, and the coding tools on request."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from systems.chat import Chat  # noqa: E402


class TheScreensavers(unittest.TestCase):
    def manager(self):
        from systems.windows_screensaver import WindowsScreensaverManager
        root = Path(tempfile.mkdtemp())
        (root / "savers").mkdir()
        for name in ("3D Maze.scr", "Jungle.scr"):
            (root / "savers" / name).write_text("x")
        return WindowsScreensaverManager(root / "savers", wine_prefix=root / "prefix", search_removable=False)

    def test_wine_may_not_switch_the_screen_mode(self):
        m = self.manager()
        with mock.patch("subprocess.run") as run:
            m._keep_screen_mode("/usr/bin/wine")
            m._keep_screen_mode("/usr/bin/wine")  # once
        calls = [c.args[0] for c in run.call_args_list]
        self.assertEqual(len(calls), 2)
        self.assertEqual({c[5] for c in calls}, {"UseXRandR", "UseXVidMode"})
        self.assertTrue(all(c[1:4] == ["reg", "add", r"HKCU\Software\Wine\X11 Driver"] and c[-2:] == ["N", "/f"]
                            for c in calls))
        self.assertTrue((m.wine_prefix / "bmo-keeps-screen-mode").exists())
        fresh = self.manager()
        fresh.wine_prefix = m.wine_prefix
        with mock.patch("subprocess.run") as run:
            fresh._keep_screen_mode("/usr/bin/wine")  # another BMO process: the mark says it's done
        run.assert_not_called()

    def test_a_saver_that_changes_the_mode_is_skipped_from_then_on(self):
        m = self.manager()
        savers = m.discover()
        maze = next(p for p in savers if p.name == "3D Maze.scr")
        m.display = mock.Mock()
        m.display.query.return_value = {"output": "VGA-1", "width": 640, "height": 480}
        m.display.set_mode.return_value = (True, None)
        m._screen_before = {"output": "VGA-1", "width": 1024, "height": 768}
        m._restore_screen_locked(maze)
        m.display.set_mode.assert_called_once()
        for _ in range(20):
            self.assertEqual(m._choose(savers).name, "Jungle.scr")
        other = self.manager()  # the standby saver, in the Supervisor: the same file
        other._mode_changers_path = m._mode_changers_path
        self.assertEqual(other._choose(savers).name, "Jungle.scr")


class TheMovie(unittest.TestCase):
    def test_rewinds_with_the_movie_named_and_whispers_versions(self):
        from systems import media
        c = Chat.__new__(Chat)
        for said, seconds in (("Rewind the movie two minutes.", -120), ("rewind it two minutes", -120),
                              ("skip the movie ahead 5 minutes", 300), ("we're wind one minute.", -60),
                              ("rewind the movie", -10), ("fast forward the episode a minute", 60)):
            self.assertEqual(media.control_command(said), ("Seek", seconds), said)
            self.assertTrue(c._watching_command(said), said)
        self.assertEqual(media.control_command("stop the shell."), ("Stop", 0.0))
        self.assertEqual(media.position_command("jump the movie to 10 minutes"), 600)
        self.assertIsNone(media.control_command("skip the movie"))  # next episode or a jump: not guessed


class SleepAndWake(unittest.TestCase):
    def test_words_after_go_to_sleep(self):
        for said in ("go to sleep for now", "go to sleep buddy", "time for bed please", "go to sleep now"):
            self.assertTrue(Chat._is_sleep_command(said), said)
        for said in ("sleeping bag", "go to sleep and dream of me"):
            self.assertFalse(Chat._is_sleep_command(said), said)

    def test_whispers_wake_words_left_in_front(self):
        self.assertEqual(Chat._as_said("They'd be more volume 80%"), "volume 80%")
        self.assertEqual(Chat._as_said("he'd be most switched to main"), "switched to main")
        self.assertEqual(Chat._as_said("They would be more fun"), "They would be more fun")


class TheSky(unittest.TestCase):
    def test_space_news_and_the_geminids(self):
        from systems import sky
        for said in ("show me space news", "Show me Space News.", "any space news", "what's new in space",
                     "did I miss the Geminids?", "did I miss the Gemini's Meteor Shower?"):
            self.assertEqual(sky.request(said), "events", said)
        self.assertEqual(sky.shower_named("did I miss the Gemini's Meteor Shower?"), "Geminids")
        self.assertIsNone(sky.request("I'm a Gemini"))
        self.assertIsNone(sky.request("tell me the news"))


def bare_chat():
    c = Chat.__new__(Chat)
    c.said = []
    c._say_local = lambda command, text: c.said.append(text) or True
    c._game_or_video_open = lambda: False
    c.voice_gate = mock.Mock()
    return c


class Repeating(unittest.TestCase):
    def test_what_he_said_is_kept_and_said_again(self):
        from systems.chat import _StreamingSpeechPipeline
        c = bare_chat()
        c.stop_event = threading.Event()
        c._turn_cancelled = lambda: False
        c._voice_on = lambda: True
        c._update_input_locked = lambda: False

        def answer(request):
            pipe = _StreamingSpeechPipeline(c)
            pipe._start = lambda: None
            pipe.enqueue("Hi everyone!")
            pipe.enqueue("I'm BMO.")
        c._handle_one_request = answer
        c._handle_request_safely("say hi to everyone")
        self.assertEqual(c._last_spoken, "Hi everyone! I'm BMO.")
        self.assertIsNone(c._spoken_now)  # "Yeah?" for the next Hey BMO isn't part of it
        self.assertTrue(c._handle_repeat("repeat what you just said."))
        self.assertEqual(c.said[-1], "Hi everyone! I'm BMO.")
        self.assertFalse(c._handle_repeat("repeat what you just said, but a little more excited."))  # the brain's

    def test_repeat_after_me(self):
        c = bare_chat()
        for said, words in (("repeat after me. Hi everybody, I'm Bemo.", "Hi everybody, I'm Bemo."),
                            ("Repeat exactly what I say, no extra words. Hello everybody, nice to meet you.",
                             "Hello everybody, nice to meet you."),
                            ("repeat exactly after me and don't add anything. Hi everyone, I'm Bemo. Nice to meet you.",
                             "Hi everyone, I'm Bemo. Nice to meet you."),
                            ("repeat what I'm about to say exactly with no extra words. Hello everybody.", "Hello everybody.")):
            self.assertTrue(c._handle_repeat(said), said)
            self.assertEqual(c.said[-1], words, said)
        self.assertTrue(c._handle_repeat("Repeat after me."))
        self.assertEqual(c.said[-1], "Go ahead.")
        self.assertTrue(c._handle_repeat("Hello everybody, I'm Bemo!"))
        self.assertEqual(c.said[-1], "Hello everybody, I'm Bemo!")
        self.assertFalse(c._handle_repeat("say hi to everyone"))

    def test_nothing_yet_and_a_movie(self):
        c = bare_chat()
        self.assertTrue(c._handle_repeat("say that again"))
        self.assertEqual(c.said[-1], "I haven't said anything yet.")
        c._game_or_video_open = lambda: True
        self.assertFalse(c._handle_repeat("say that again"))  # goes back in the movie


class ClosedScreens(unittest.TestCase):
    def test_already_closed(self):
        from systems import library
        c = bare_chat()
        c.library_view = library.LibraryView()
        c._closes_carousel = lambda command: False
        for said in ("close the weather.", "close the radar", "close the help screen", "close the forecast"):
            self.assertTrue(c._handle_library_command(said), said)
            self.assertEqual(c.said[-1], "That's already closed.")
        for said in ("close the game", "close Firefox", "close the music"):
            self.assertFalse(c._ALREADY_CLOSED.match(c._plain_words(said)), said)


class InASong(unittest.TestCase):
    def test_the_player_knows_where_it_is(self):
        from systems import music
        clock, starts = [100.0], []

        class Proc:
            pid = 7

            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                pass
        p = music.MusicPlayer(start=lambda path, offset=0.0: starts.append((path, offset)) or Proc(),
                              signal_to=lambda pid, sig: None, clock=lambda: clock[0])
        p.handle({"op": "play", "paths": ["/m/a.mp3", "/m/b.mp3"]})
        clock[0] += 40
        p.handle({"op": "pause"})
        clock[0] += 100
        p.handle({"op": "resume"})
        clock[0] += 5
        self.assertTrue(p.handle({"op": "seek", "seconds": -30})["ok"])
        self.assertEqual(starts[-1], ("/m/a.mp3", 15.0))
        p.handle({"op": "seek", "to": 120})
        self.assertEqual(starts[-1], ("/m/a.mp3", 120.0))
        p.handle({"op": "play", "paths": ["http://radio"], "stations": [{"name": "X", "url": "http://radio", "about": ""}]})
        self.assertEqual(p.handle({"op": "seek", "seconds": 30}), {"ok": False, "radio": True})

    def test_bmo_sends_it(self):
        c = bare_chat()
        sent = []
        state = {"ok": True, "song": "A Song", "radio": False}
        c._music = lambda op, **k: sent.append((op, k)) or ({"ok": True} if op == "seek" else state)
        self.assertTrue(c._seek_in_song("fast forward one minute."))
        self.assertEqual(sent[-1], ("seek", {"seconds": 60.0}))
        self.assertTrue(c._seek_in_song("go to 2 minutes"))
        self.assertEqual(sent[-1], ("seek", {"to": 120.0}))
        state["radio"] = True
        self.assertTrue(c._seek_in_song("rewind"))
        self.assertIn("radio station", c.said[-1])
        state.update(radio=False, song=None)
        self.assertFalse(c._seek_in_song("rewind"))  # nothing on: someone else's
        state["song"] = "A Song"
        c._music = lambda op, **k: {"ok": False} if op == "seek" else state  # a Supervisor from before this
        self.assertTrue(c._seek_in_song("rewind"))
        self.assertIn("next song", c.said[-1])


class Brightness(unittest.TestCase):
    def test_words(self):
        from systems import brightness as b
        self.assertEqual(b.parse("can you turn down your screen brightness?"), {"kind": "change", "delta": -0.2})
        self.assertEqual(b.parse("turn up the brightness a little"), {"kind": "change", "delta": 0.1})
        self.assertEqual(b.parse("brightness 70 percent"), {"kind": "set", "level": 0.7})
        self.assertEqual(b.parse("full brightness"), {"kind": "set", "level": 1.0})
        self.assertIsNone(b.parse("turn down the volume"))
        self.assertIsNone(b.parse("dim the lights"))

    def test_applied_never_too_dark_and_kept(self):
        from systems import brightness as b
        runs = []

        def run(argv, **k):
            runs.append(argv)
            return mock.Mock(returncode=0, stdout="VGA-1 connected 1024x768+0+0\nHDMI-1 disconnected\n")
        path = Path(tempfile.mkdtemp()) / "brightness.json"
        screen = b.Brightness(path, run=run)
        self.assertEqual(screen.apply(0.1), 0.3)  # never below 30%
        self.assertIn(["xrandr", "--output", "VGA-1", "--brightness", "0.30"], runs)
        self.assertEqual(json.loads(path.read_text())["level"], 0.3)
        runs.clear()
        b.Brightness(path, run=run).restore()
        self.assertIn(["xrandr", "--output", "VGA-1", "--brightness", "0.30"], runs)
        self.assertEqual(b.spoken(0.8), "Screen brightness 80 percent.")


class GamesAndCodingTools(unittest.TestCase):
    def test_only_an_exact_game_name_comes_before_a_song(self):
        entry = mock.Mock(title="Mario Kart: Double Dash!!", filename="Mario Kart Double Dash.iso")
        with mock.patch("systems.games.GameLibrary") as lib:
            lib.return_value.scan.return_value = [entry]
            self.assertTrue(Chat._game_named("mario kart double dash"))
            self.assertFalse(Chat._game_named("mario"))

    def test_install_the_coding_tools(self):
        c = bare_chat()
        with mock.patch("systems.updates.default_updater") as updater:
            updater.return_value.start_coding_packages.return_value = " I'm adding the coding tools in the background now."
            self.assertTrue(c._handle_coding_tools("install the coding tools"))
            self.assertEqual(c.said[-1], "I'm adding the coding tools in the background now.")
            updater.return_value.start_coding_packages.return_value = ""
            self.assertTrue(c._handle_coding_tools("Hey BMO, add the coding tools"))
            self.assertEqual(c.said[-1], "The coding tools are all installed.")
        self.assertFalse(c._handle_coding_tools("install Firefox"))



class RoundTwo(unittest.TestCase):
    """Phrasings found by probing everyday wordings."""

    def test_wordings(self):
        from systems import desktop_settings, updates
        self.assertEqual(desktop_settings.parse_setting("make the mouse bigger")["kind"], "pointer")
        self.assertEqual(desktop_settings.parse_setting("make the text bigger")["kind"], "text")
        self.assertTrue(Chat._TASK_LIST.match("what are my tasks"))
        for said in ("install updates", "install the update", "update BMO"):
            self.assertTrue(updates.is_update_request(said), said)
        self.assertFalse(updates.is_update_request("update the computer"))
        self.assertTrue(Chat._ALREADY_CLOSED.match("close the library"))


class RoundThree(unittest.TestCase):
    """The owner's own requests since November, replayed: the ones BMO still missed."""

    def test_jumps(self):
        from systems import media
        for said, seconds in (("fast forward an hour and eleven minutes.", 4260), ("fast forward in hour and ten minutes.", 4200),
                              ("skip ahead one minute in the song.", 60), ("go back 1 minute 30 seconds", -90),
                              ("rewind 2 minutes and 30 seconds", -150), ("skip ahead an hour and a half", 5400)):
            self.assertEqual(media.control_command(said), ("Seek", seconds), said)
        self.assertEqual(media.position_command("fast forward to one hour and eight minutes."), 4080)

    def test_project_mount_sleep_and_folders(self):
        from systems import library
        self.assertEqual(library.open_request("project mount."), "projects")
        for said in ("He'd be my go to sleep", "Hey B-Melt, go to sleep."):
            self.assertTrue(Chat._is_sleep_command(Chat._normalize_command_text(said)), said)
            self.assertTrue(Chat.__new__(Chat)._watching_command(said), said)  # over a movie too
        for said in ("my kids go to sleep at 8", "don't go to sleep"):
            self.assertFalse(Chat._is_sleep_command(Chat._normalize_command_text(said)), said)
        self.assertTrue(Chat._SHOW_FOLDER.match("show my downloads"))
        self.assertFalse(Chat._REPEAT_AFTER.match("say exactly how many episodes there are"))



class RoundFour(unittest.TestCase):
    def test_a_snooze_said_while_the_alarm_speaks_stands(self):
        from systems import reminders
        now = [1_800_000_000.0]
        keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", clock=lambda: now[0])

        def speak(text):  # "Hey BMO, snooze" lands while the alarm is still talking
            keeper.handle({"op": "snooze", "minutes": 9})
        keeper._say = speak
        keeper.handle({"op": "add", "kind": reminders.ALARM, "due": now[0] + 60, "task": "wake up", "seconds": 0})
        now[0] += 61
        keeper.check_once()  # the first ring isn't ringing yet when it starts: nothing to snooze
        now[0] += 61
        keeper.check_once()  # the second ring is snoozed mid-sentence
        alarm = keeper.book.items(reminders.ALARM)[0]
        self.assertAlmostEqual(alarm["due"], now[0] + 9 * 60, delta=1)
        self.assertEqual(alarm["rings"], 0)


class RoundFive(unittest.TestCase):
    """Everyday wordings probed in each state (idle, a movie, music, the radio)."""

    def test_more_ways_to_ask_for_a_repeat(self):
        c = bare_chat()
        c._last_spoken = "It's sunny and 40 degrees."
        for said in ("I didn't catch that.", "Sorry, what?", "say that one more time", "Sorry, can you repeat that?",
                     "I didn't hear you", "I missed that"):
            self.assertTrue(c._handle_repeat(said), said)
            self.assertEqual(c.said[-1], "It's sunny and 40 degrees.", said)
        for said in ("I didn't catch the bus", "what was that noise", "say it", "sorry"):
            self.assertFalse(c._handle_repeat(said), said)

    def test_up_to_date(self):
        from systems import updates
        for said in ("Are you up to date?", "is there a new version", "is there a newer version of BMO", "do you need an update"):
            self.assertTrue(updates.is_update_request(said), said)
        for said in ("what version are you", "is the weather up to date", "is there a new version of Minecraft"):
            self.assertFalse(updates.is_update_request(said), said)

    def test_brightness_all_the_way_and_too_bright(self):
        from systems import brightness as b
        self.assertEqual(b.parse("turn the brightness all the way up"), {"kind": "set", "level": 1.0})
        self.assertEqual(b.parse("turn the brightness all the way down"), {"kind": "set", "level": b.LOWEST})
        self.assertEqual(b.parse("it's too bright"), {"kind": "change", "delta": -0.2, "vague": True})
        self.assertEqual(b.parse("it's way too dark"), {"kind": "change", "delta": 0.3, "vague": True})
        self.assertEqual(b.parse("the screen is too bright"), {"kind": "change", "delta": -0.2})  # names the screen
        for said in ("it's too bright outside", "that's too dark"):
            self.assertIsNone(b.parse(said), said)
        c = bare_chat()
        c._project_mode = lambda: True
        self.assertFalse(c._handle_brightness("it's too dark"))  # maybe the project's own colors

    def test_over_a_movie(self):
        from systems import media
        c = Chat.__new__(Chat)
        for said in ("dim the screen", "it's too bright", "how long is this movie?", "how much is left"):
            self.assertTrue(c._watching_command(said), said)
        self.assertTrue(media.time_left_request("how much is left?"))
        for said in ("how long is this episode", "how long does this movie last", "what's the running time of this movie"):
            self.assertTrue(media.length_request(said), said)
        self.assertFalse(media.length_request("how long is it until Christmas"))

    def test_restart_the_song(self):
        c = bare_chat()
        c.state = None
        sent = []
        state = {"ok": True, "song": "A Song", "radio": False}
        c._music = lambda op, **k: sent.append(op) or ({"ok": True} if op == "again" else state)
        for said in ("restart the song", "start over", "go to the beginning", "go back to the start of the song"):
            sent.clear()
            self.assertTrue(c._seek_in_song(said), said)
            self.assertEqual(sent[-1], "again", said)
        c._music = lambda op, **k: sent.append(op) or ({"ok": False} if op == "again" else state)  # before 1.40
        sent.clear()
        self.assertTrue(c._seek_in_song("restart the song"))
        self.assertEqual(sent, ["status", "again", "previous", "next"])
        state["radio"] = True
        self.assertTrue(c._seek_in_song("start over"))
        self.assertIn("radio station", c.said[-1])
        state.update(radio=False, song=None)
        self.assertFalse(c._seek_in_song("start over"))  # nothing on: someone else's
        state["song"] = "A Song"
        for said in ("restart the movie", "restart the episode", "start the show over"):
            self.assertFalse(c._seek_in_song(said), said)  # a video named: not the song, music or not
        c._game_or_video_open = lambda: True
        self.assertFalse(c._seek_in_song("start over"))  # the movie's

    def test_alarm_wordings(self):
        from systems import reminders
        for said in ("stop ringing", "be quiet", "shut up", "I'm getting up", "I'm up now"):
            self.assertEqual(reminders.parse(said), {"action": "stop_ringing"}, said)
        for said, minutes in (("snooze it", 9), ("snooze for 10", 10), ("give me five more minutes", 5),
                              ("just 5 more minutes please", 5)):
            self.assertEqual(reminders.parse(said), {"action": "snooze", "minutes": minutes}, said)
        for said in ("turn the alarm off", "alarm off", "shut the alarm off"):
            self.assertEqual(reminders.parse(said), {"action": "cancel", "kind": reminders.ALARM, "all": False}, said)
        self.assertIsNone(reminders.parse("okay"))

    def test_watching_and_listening_wordings(self):
        from systems import library, media, music
        for said in ("let's watch a movie", "I want to watch something", "can we watch a movie", "it's movie night", "watch tv"):
            self.assertEqual(library.open_request(said), "movies", said)
        self.assertIsNone(library.open_request("watch Spirited Away"))  # a title: the player's
        self.assertEqual(media.play_request("can I watch Spirited Away"), "spirited away")
        for said in ("let's listen to some music", "I'd like to hear some music", "put the music on", "play me some music",
                     "turn the music on", "can I listen to some music"):
            self.assertEqual(music.request(said), "play all", said)
        self.assertIsNone(music.request("listen to the radio"))
        self.assertTrue(Chat._VAGUE_LISTEN.match("me a song"))

    def test_play_me_a_song_by_name(self):
        c = bare_chat()
        sent = []
        c._game_named = lambda what: False
        c._music = lambda op, **k: sent.append((op, k)) or {"ok": True, "song": "Bohemian Rhapsody"}
        with mock.patch("systems.music.find", side_effect=lambda what, folders: (["/m/br.mp3"], "song")
                        if what == "bohemian rhapsody" else ([], "")):
            self.assertTrue(c._play_by_name("play me Bohemian Rhapsody", "me bohemian rhapsody", True))
        self.assertEqual(sent[-1], ("play", {"paths": ["/m/br.mp3"]}))
        self.assertEqual(c.said[-1], "Playing Bohemian Rhapsody.")


class RoundSix(unittest.TestCase):
    """Times that were understood but already gone today got "I didn't catch the time"."""

    def test_a_time_already_gone_today(self):
        from datetime import datetime
        from systems import reminders
        night = datetime(2026, 12, 22, 21, 15)  # a Tuesday, 9:15 PM
        for said in ("set an alarm for 7 tonight", "remind me at 8 tonight to call mom", "remind me this afternoon to water"):
            self.assertEqual(reminders.parse(said, now=night), {"action": "passed"}, said)
        self.assertEqual(reminders.parse("remind me tonight to call mom", now=night), {"action": "need_time", "what": "reminder"})
        joined = reminders.parse("remind me tonight to call mom at 10", now=night)  # his question answered
        self.assertEqual((datetime.fromtimestamp(joined["due"]).hour, joined["task"]), (22, "call mom"))
        for said in ("set an alarm for 10 tonight", "remind me at 9 to lock the door"):  # still ahead: set as before
            self.assertEqual(reminders.parse(said, now=night)["action"], "add", said)
        c = bare_chat()
        c._reminder_waiting = None
        with mock.patch("systems.reminders.parse", return_value={"action": "passed"}):
            self.assertTrue(c._handle_reminder_command("set an alarm for 7 tonight"))
        self.assertEqual(c.said[-1], "That time has already passed today. Say it again with another time.")

    def test_songs_by_name_accents_and_folders(self):
        from systems import music
        root = Path(tempfile.mkdtemp())
        for name in ("Beyoncé - Halo.mp3", "Guns N' Roses - Sweet Child O' Mine.mp3",
                     "Queen/A Night at the Opera/11 Bohemian Rhapsody.flac"):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b"")
        for said, by, song in (("beyonce", "artist", "Beyoncé - Halo.mp3"), ("guns and roses", "artist", "Guns N' Roses - Sweet Child O' Mine.mp3"),
                               ("queen", "artist", "11 Bohemian Rhapsody.flac"),
                               ("a night at the opera", "album", "11 Bohemian Rhapsody.flac")):
            found, how = music.find(said, [root])
            self.assertEqual((how, [p.name for p in found]), (by, [song]), said)
        self.assertEqual(music.find("opera", [root]), ([], ""))  # whole names only, as before

    def test_home_on_the_help_screen(self):
        from systems import help_center
        for said in ("home", "go home", "back to the home page"):
            self.assertTrue(help_center.asks_back(said), said)
        self.assertFalse(help_center.asks_back("home depot"))


class RoundSeven(unittest.TestCase):
    """With a list on the screen: a pick left to BMO, and "play all"."""

    def chat_with(self, kind, count=6):
        from systems import library
        c = bare_chat()
        c.library_view = library.LibraryView()
        c.library_view.open(kind, [library.Item(f"Item {n}", "song" if kind == "music" else "movie", f"/x/{n}.mp3")
                                   for n in range(count)])
        c._closes_carousel = lambda command: False
        c.picked = []
        c._library_action = lambda command, action, number=0: c.picked.append((action, number)) or True
        return c

    def test_pick_one_for_me(self):
        c = self.chat_with("movies")
        for said in ("play a random one", "pick one for me", "surprise me", "you choose", "play something"):
            self.assertTrue(c._handle_library_command(said), said)
            action, number = c.picked[-1]
            self.assertEqual(action, "play", said)
            self.assertTrue(1 <= number <= 6, said)
        c._handle_library_command("play number 3")
        self.assertEqual(c.picked[-1], ("play", 3))
        m = self.chat_with("music")
        m._handle_library_command("surprise me")
        self.assertEqual(m.picked[-1], ("shuffle", 0))
        m._handle_library_command("play them all")
        self.assertEqual(m.picked[-1], ("play", 1))

    def test_vague_words_are_not_game_names(self):
        from systems import media_phrases
        for said in ("play all", "play everything", "play it", "play a random one"):
            self.assertIsNone(media_phrases.game_request(said), said)
        self.assertEqual(media_phrases.game_request("play Zelda"), ("zelda", True))
        self.assertEqual(media_phrases.game_request("play something"), ("something", True))  # the music's, after

    def test_play_it_with_the_music_paused(self):
        from systems import music
        for said in ("play it", "continue", "carry on"):
            self.assertEqual(music.request(said, playing=True), "resume", said)
            self.assertIsNone(music.request(said), said)  # nothing on: not the music's
        self.assertIsNone(music.request("play it again", playing=True))  # the song from its start, elsewhere


class RoundEight(unittest.TestCase):
    """Timers, alarms and the weather asked about the ways people ask."""

    def test_plural_cancels_all_and_more_questions(self):
        from systems import reminders
        self.assertTrue(reminders.parse("clear my timers")["all"])
        self.assertTrue(reminders.parse("delete my reminders")["all"])
        self.assertTrue(reminders.parse("cancel my alarms")["all"])
        self.assertFalse(reminders.parse("cancel my alarms for tomorrow")["all"])  # which ones: the soonest, as before
        self.assertFalse(reminders.parse("cancel the timer")["all"])
        self.assertEqual(reminders.parse("cancel the pizza timer")["name"], "pizza")
        for said, name in (("how much time on the pizza timer", "pizza"), ("when does the pizza timer go off", "pizza"),
                           ("when does my timer go off", None), ("time left on the timer", None)):
            self.assertEqual(reminders.parse(said), {"action": "list", "kind": reminders.TIMER, **({"name": name} if name else {})},
                             said)
        for said in ("how long until my alarm", "when does my alarm go off"):
            self.assertEqual(reminders.parse(said), {"action": "list", "kind": reminders.ALARM}, said)

    def test_what_about_tomorrow_with_the_weather_up(self):
        from systems import library
        c = bare_chat()
        c.library_view = library.LibraryView()
        home = mock.Mock()
        home.name = "Springfield"
        c._weather_tools = lambda: (mock.Mock(load=lambda: home), None)
        asked = []
        c._weather_reply = lambda topic, command: asked.append(command) or "Tomorrow, sunny."
        c._show_weather = lambda command: None
        c.speak = lambda text: c.said.append(text)
        c._archive_local_exchange = lambda *a: None
        self.assertFalse(c._weather_follow_up("what about tomorrow"))  # no weather up: Main's, as before
        c.library_view.open("weather", [library.Item("Today", "weather", "0")], extra={"place": "SPRINGFIELD"})
        for said, sent in (("What about tomorrow?", "what's the weather tomorrow"), ("and Saturday", "what's the weather saturday"),
                           ("how about the weekend", "what's the weather the weekend")):
            self.assertTrue(c._weather_follow_up(said), said)
            self.assertEqual(asked[-1], sent, said)
        self.assertEqual(c.said[-1], "Tomorrow, sunny.")
        c.library_view.open("weather", [library.Item("Today", "weather", "0")], extra={"place": "PARIS"})
        c._weather_follow_up("what about tomorrow")
        self.assertEqual(asked[-1], "what's the weather tomorrow in Paris")  # the place on the screen
        self.assertFalse(c._weather_follow_up("what about my keys"))

    def test_shuffle_off_and_repeat_said_honestly(self):
        c = bare_chat()
        state = {"ok": True, "song": "A Song", "radio": False}
        c._music = lambda op, **k: state
        self.assertTrue(c._music_cant("turn off shuffle"))
        self.assertEqual(c.said[-1], "I can't turn shuffle off in the middle. Say play music to hear them in order.")
        self.assertTrue(c._music_cant("repeat this song"))
        self.assertEqual(c.said[-1], "I can't repeat a song yet. Say play it again when it's done.")
        self.assertFalse(c._music_cant("repeat after me"))
        state["song"] = None
        self.assertFalse(c._music_cant("turn off shuffle"))  # nothing on: someone else's

    def test_sleep_later_is_said_honestly(self):
        for said in ("go to sleep in 10 minutes", "go to sleep after this song", "turn off in half an hour",
                     "go to sleep at 11", "sleep when the movie ends"):
            self.assertTrue(Chat._SLEEP_LATER.match(said), said)
        for said in ("go to sleep", "sleep in tomorrow", "go to sleep now", "i want to sleep in"):
            self.assertFalse(Chat._SLEEP_LATER.match(said), said)


class RoundNine(unittest.TestCase):
    """Downloads and USB sticks."""

    def test_the_downloads_folder_is_not_his_own_downloads(self):
        from systems import downloads
        self.assertFalse(downloads.is_progress_question("what's in my downloads?"))
        self.assertFalse(downloads.is_progress_question("is the game in my downloads folder"))
        for said in ("how are the downloads going?", "how are my downloads", "what's the download progress"):
            self.assertTrue(downloads.is_progress_question(said), said)
        self.assertTrue(Chat._SHOW_FOLDER.match("what s in my downloads"))
        self.assertEqual(Chat._SHOW_FOLDER.match("show me my documents").group(1), "documents")

    def test_is_it_safe_to_remove_the_usb(self):
        from systems import usb_eject
        for said in ("is it safe to remove the USB?", "is it okay to unplug the flash drive", "can I take out the USB"):
            self.assertTrue(usb_eject.is_request(said), said)
        self.assertFalse(usb_eject.is_request("is it safe to eat this"))

    def test_whats_on_the_usb(self):
        from systems import sort_downloads
        for said in ("what's on the USB?", "what is on my flash drive"):
            self.assertTrue(sort_downloads.is_usb_request(said), said)
        self.assertFalse(sort_downloads.is_usb_request("what's on TV"))


class RoundTen(unittest.TestCase):
    """Small files a freeze could cut off: written whole or not at all."""

    def test_the_skipped_savers_survive_a_cut_off_write(self):
        from systems.windows_screensaver import WindowsScreensaverManager
        root = Path(tempfile.mkdtemp())
        (root / "savers").mkdir()
        (root / "savers" / "3D Maze.scr").write_text("x")
        m = WindowsScreensaverManager(root / "savers", wine_prefix=root / "prefix", search_removable=False)
        maze = m.discover()[0]
        m._remember_mode_changer(maze)
        self.assertEqual(m._mode_changers(), {m._key(maze)})
        self.assertFalse(m._mode_changers_path.with_name(m._mode_changers_path.name + ".tmp").exists())
        with mock.patch("os.replace", side_effect=OSError("cut off")):  # a write that never finished
            m._remember_mode_changer(root / "savers" / "Other.scr")
        self.assertEqual(m._mode_changers(), {m._key(maze)})  # the old list is still whole

    def test_brightness_written_whole(self):
        from systems import brightness as b
        path = Path(tempfile.mkdtemp()) / "brightness.json"
        screen = b.Brightness(path, run=lambda argv, **k: mock.Mock(returncode=0, stdout="VGA-1 connected 1024x768+0+0\n"))
        self.assertEqual(screen.apply(0.5), 0.5)
        self.assertEqual(json.loads(path.read_text())["level"], 0.5)
        self.assertEqual(list(path.parent.iterdir()), [path])  # no half-written file left beside it


class RoundEleven(unittest.TestCase):
    """The time asked the ways people ask: Main is told the date, never the time."""

    def test_the_clock_answers(self):
        from systems.grounding import live_data_topic
        for said in ("tell me the time", "do you know what time it is?", "can you tell me what time it is", "how late is it",
                     "time please", "the time?", "remind me what time it is", "got the time?"):
            self.assertEqual(live_data_topic(said), "time", said)
        for said in ("what day of the week is it", "remind me what day it is", "what year is it?"):
            self.assertEqual(live_data_topic(said), "date", said)
        for said in ("tell me the time of sunset", "what time is it in Tokyo", "do you know what time the store closes",
                     "time to go", "what day of the week is Christmas", "tell me the time you were happiest"):
            self.assertNotIn(live_data_topic(said), ("time", "date"), said)

    def test_what_computer_this_is(self):
        for said in ("what computer are you running on", "what kind of computer is this", "what processor do you have",
                     "what graphics card does this computer have"):
            self.assertTrue(Chat._HARDWARE_QUESTION.search(said), said)
        self.assertFalse(Chat._HARDWARE_QUESTION.search("what computer should i buy"))


class RoundTwelve(unittest.TestCase):
    def test_what_song_is_this_other_ways(self):
        from systems import music
        for said in ("what's this song called", "who's singing", "who's this by", "what band is this", "name this song",
                     "what are we listening to"):
            self.assertEqual(music.request(said), "what", said)
        for said in ("who is this", "what band should I listen to"):
            self.assertIsNone(music.request(said), said)


class RoundThirteen(unittest.TestCase):
    """His own lists asked about the ways people ask (Main can't see them)."""

    def test_lists(self):
        from systems import reminders
        for said, kind in (("what are my reminders", reminders.REMINDER), ("when is my next reminder", reminders.REMINDER),
                           ("do I have any reminders today", reminders.REMINDER), ("what's on my schedule", reminders.REMINDER),
                           ("what are my timers", reminders.TIMER), ("what's my next timer", reminders.TIMER),
                           ("how long is my timer", reminders.TIMER), ("what are my alarms", reminders.ALARM),
                           ("when is my next alarm", reminders.ALARM)):
            self.assertEqual(reminders.parse(said), {"action": "list", "kind": kind}, said)
        self.assertEqual(reminders.parse("what reminders do I have"), {"action": "list", "kind": reminders.REMINDER})
        self.assertEqual(reminders.parse("what timers and reminders do I have"), {"action": "list", "kind": None})

    def test_how_many_games(self):
        import config
        c = bare_chat()
        c.supervisor = mock.Mock()
        c.supervisor.list_games.return_value = {"ok": True, "games": [{"system": "gamecube"}] * 3}
        c.speak = lambda text, **k: c.said.append(text)
        c._archive_local_exchange = lambda *a, **k: None
        c._current_turn_explicit_wake = True
        with mock.patch.object(config, "ENABLE_SUPERVISOR", True):
            self.assertTrue(c._handle_supervisor_command("how many games do I have"))
        self.assertEqual(c.said[-1], "I found 3 GameCube games.")  # the existing answer of "list games"

    def test_what_stations_do_i_have(self):
        from systems import radio
        for said in ("what stations do I have", "what are my saved stations", "list my radio stations"):
            self.assertEqual(radio.request(said), ("list", ""), said)
        self.assertEqual(radio.request("play my stations"), ("saved", ""))
        import config
        c = bare_chat()
        path = Path(tempfile.mkdtemp()) / "radio.json"
        with mock.patch.object(config, "RADIO_STATE_PATH", path), mock.patch.object(config, "ENABLE_RADIO", True, create=True):
            self.assertTrue(c._handle_radio_command("what stations do I have"))
            self.assertIn("haven't saved any stations", c.said[-1])
            stations = radio.Stations(path)
            stations.save({"name": "Jazz One", "url": "http://a", "about": "jazz"})
            stations.save({"name": "Rock Two", "url": "http://b", "about": "rock"})
            self.assertTrue(c._handle_radio_command("what are my saved stations"))
        self.assertEqual(c.said[-1], "Your saved stations are Jazz One and Rock Two. Say play my stations to hear them.")


class RoundFourteen(unittest.TestCase):
    def test_what_was_i_watching(self):
        from systems import media
        for said in ("what was I watching", "what's the last thing I watched", "what was the last movie I watched",
                     "what did I watch last"):
            self.assertTrue(Chat._LAST_WATCHED.match(media._plain(said)), said)
        self.assertFalse(Chat._LAST_WATCHED.match(media._plain("what was I doing")))
        import config
        folder = Path(tempfile.mkdtemp())
        movie = folder / "Spirited.Away.2001.mkv"
        movie.write_bytes(b"x")
        c = bare_chat()
        c._player = lambda: mock.Mock(running=lambda: False, bmo_player_open=lambda: False)
        with mock.patch.object(config, "MEDIA_STATE_PATH", folder / "media.json"), mock.patch.object(config, "MEDIA_DIRS", [folder]):
            self.assertTrue(c._handle_media_command("what was I watching?"))
            self.assertEqual(c.said[-1], "I don't know what you were watching yet. Say play, and its name.")
            media.LastPlayed(config.MEDIA_STATE_PATH).remember(media.describe(movie))
            self.assertTrue(c._handle_media_command("what was I watching?"))
        self.assertEqual(c.said[-1], "The last thing you watched was Spirited Away. Say continue watching to pick it up.")


class RoundFifteen(unittest.TestCase):
    def test_are_any_set(self):
        from systems import reminders
        for said, kind in (("how many timers do I have", reminders.TIMER), ("is there a timer running", reminders.TIMER),
                           ("is my timer still going", reminders.TIMER), ("do I have a timer", reminders.TIMER),
                           ("did you set the timer", reminders.TIMER), ("how many reminders do I have", reminders.REMINDER),
                           ("do I have a reminder", reminders.REMINDER), ("how many alarms do I have", reminders.ALARM),
                           ("are there any alarms", reminders.ALARM), ("is the alarm set", reminders.ALARM),
                           ("did you set my alarm", reminders.ALARM)):
            self.assertEqual(reminders.parse(said), {"action": "list", "kind": kind}, said)
        self.assertEqual(reminders.parse("is the pizza timer still going"), {"action": "list", "kind": reminders.TIMER,
                                                                            "name": "pizza"})


class RoundSixteen(unittest.TestCase):
    """While a game is on."""

    def test_what_game_is_this(self):
        import config
        c = bare_chat()
        c.supervisor = mock.Mock()
        c.supervisor.status.return_value = {"apps": {"game-session": {}}}
        c._current_turn_explicit_wake = True
        c._game_title = "Mario Kart: Double Dash!!"
        with mock.patch.object(config, "ENABLE_SUPERVISOR", True):
            self.assertTrue(c._handle_supervisor_command("what game is this?"))
        self.assertEqual(c.said[-1], "This is Mario Kart: Double Dash!!.")
        for said in ("what am i playing", "what s this game called", "which game is this"):
            self.assertTrue(Chat._WHAT_GAME.match(said), said)

    def test_pause_over_a_game_is_not_told_to_say_pause(self):
        c = bare_chat()
        c._update_input_locked = lambda: False
        c._game_or_video_open = lambda: True
        c._player = lambda: mock.Mock(bmo_player_open=lambda: False)
        c._game_running = lambda: True
        c._handle_local_command = lambda request: False
        c._typed_inbox = lambda: []
        c._owner_continues = lambda request: False
        c._job_waiting = None
        c._handle_one_request("pause")
        self.assertEqual(c.said[-1], "I can't pause or play a game by voice. Say close the game when you're done playing.")
        c._handle_one_request("Melee")  # a game's own sound
        self.assertEqual(c.said[-1], "Sorry, I didn't catch that. Say close the game when you're done playing.")
        c._game_running = lambda: False  # a movie that hasn't shown up yet: the movie's line, as before
        c._handle_one_request("pause")
        self.assertEqual(c.said[-1], "Sorry, I didn't catch that. Say pause, play or stop.")


class RoundSeventeen(unittest.TestCase):
    def test_the_next_episode_with_nothing_on(self):
        from systems import media, media_phrases
        for said in ("play the next episode", "put on another episode", "next episode"):
            self.assertTrue(media_phrases.continue_watching(said), said)
        self.assertFalse(media_phrases.continue_watching("play the next one"))  # music's, maybe
        self.assertEqual(media.control_command("play the next episode")[0], "Next")  # with a show on: the player's


class RoundEighteen(unittest.TestCase):
    def test_a_movie_or_game_quiets_the_music(self):
        c = bare_chat()
        sent, state = [], {"ok": True, "playing": True, "radio": False}
        c._music = lambda op, **k: sent.append(op) or state
        c._quiet_music_for_watching()
        self.assertEqual(sent, ["status", "pause"])
        sent.clear(); state.update(radio=True)
        c._quiet_music_for_watching()
        self.assertEqual(sent, ["status", "stop"])  # a live station can't wait
        sent.clear(); state.update(radio=False, playing=False)
        c._quiet_music_for_watching()
        self.assertEqual(sent, ["status"])  # nothing on: nothing to do
        c._music = lambda op, **k: (_ for _ in ()).throw(RuntimeError("no Supervisor"))
        c._quiet_music_for_watching()  # never in the way of the movie


class RoundNineteen(unittest.TestCase):
    """With the radio on."""

    def test_radio_wordings(self):
        from systems import media_phrases, music, radio, sound
        for said in ("different station", "skip this station", "I don't like this station"):
            self.assertEqual(radio.request(said), ("next", ""), said)
        for said in ("play something else", "try another one", "something else"):
            self.assertEqual(music.request(said, playing=True), "next", said)
        for said in ("what is this", "who is this"):
            self.assertEqual(music.request(said, playing=True), "what", said)
            self.assertIsNone(music.request(said), said)  # nothing on: not the music's
        self.assertIsNone(media_phrases.game_request("play something else"))
        self.assertEqual(sound.parse_sound_command("turn the radio up")["kind"], "change")

    def test_song_wordings(self):
        from systems import media_phrases, music
        for said in ("different song", "play a different song", "I don't like this song", "another song"):
            self.assertEqual(music.request(said), "next", said)
        for said in ("go back one song", "the song before"):
            self.assertEqual(music.request(said), "previous", said)
        self.assertEqual(music.request("pause it", playing=True), "pause")
        self.assertIsNone(music.request("pause it"))  # nothing on: the movie's or no one's
        self.assertIsNone(media_phrases.game_request("play a different song"))


class RoundTwenty(unittest.TestCase):
    def test_the_computers_power_is_never_his(self):
        import config
        c = bare_chat()
        c.supervisor = mock.Mock()
        c._current_turn_explicit_wake = True
        with mock.patch.object(config, "ENABLE_SUPERVISOR", True):
            for said in ("restart the computer", "shut down the PC", "turn the computer off", "put the computer to sleep"):
                self.assertTrue(c._handle_supervisor_command(said), said)
                self.assertEqual(c.said[-1], "I can't control the computer's power. Use its own menu for that.")
        c.supervisor.assert_not_called()
        self.assertFalse(Chat._COMPUTER_POWER.match("shut down"))  # his own standby, as before


class RoundTwentyOne(unittest.TestCase):
    """"Where are we" about a plan or a movie isn't about the place."""

    def test_not_the_place(self):
        from systems.grounding import live_data_topic
        for said in ("where are we on the plan", "where are we with the plan", "where are we in the movie",
                     "where are we in the song"):
            self.assertNotEqual(live_data_topic(said), "location", said)
        for said, topic in (("where are we", "location"), ("where am I", "location"), ("what time is it", "time"),
                            ("what time is it in Tokyo", "time_in"), ("what time is it in the movie", "time")):
            self.assertEqual(live_data_topic(said), topic, said)

    def test_how_far_into_the_movie(self):
        from systems import media
        for said in ("where are we in the movie", "how far in are we", "how far into the episode are we"):
            self.assertTrue(media.where_in_request(said), said)
            self.assertTrue(Chat.__new__(Chat)._watching_command(said), said)
        self.assertFalse(media.where_in_request("where are we"))


class RoundTwentyTwo(unittest.TestCase):
    def test_volume_wordings(self):
        from systems import sound
        self.assertEqual(sound.parse_sound_command("volume to the max"), {"kind": "set", "level": 100})
        self.assertEqual(sound.parse_sound_command("turn the volume to half"), {"kind": "set", "level": 50})
        self.assertEqual(sound.parse_sound_command("mute the music"), {"kind": "mute"})
        self.assertEqual(sound.parse_sound_command("unmute the music"), {"kind": "unmute"})
        for said in ("I can barely hear you", "speak louder"):
            self.assertGreater(sound.parse_sound_command(said)["delta"], 0, said)
        for said in ("talk quieter", "lower your voice"):
            self.assertLess(sound.parse_sound_command(said)["delta"], 0, said)
        self.assertIsNone(sound.parse_sound_command("turn the music into a playlist"))


class RoundTwentyThree(unittest.TestCase):
    def test_plain_words_are_the_movies_while_one_is_on(self):
        c = bare_chat()
        sent = []
        c._music = lambda op, **k: sent.append(op) or {"ok": True, "playing": False, "paused": True, "song": "A Song"}
        c._game_or_video_open = lambda: True  # music paused for the movie (round 18)
        for said in ("pause", "stop", "next"):
            self.assertFalse(c._handle_music_command(said), said)  # the movie's handler takes it next
        self.assertNotIn("stop", sent)
        c._game_or_video_open = lambda: False  # no movie: the music's, as before
        c.state = None
        self.assertTrue(c._handle_music_command("pause"))
        self.assertEqual(sent[-1], "pause")
        c._player = lambda: mock.Mock(running=lambda: True)  # a movie, with the music paused under it
        self.assertFalse(c._handle_music_command("what's playing"))  # the movie's


class RoundTwentyFour(unittest.TestCase):
    def test_a_snoozed_alarm_says_the_time_it_is(self):
        from datetime import datetime
        from systems import reminders
        now = [datetime(2026, 12, 22, 21, 15).timestamp()]
        spoken = []
        keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", clock=lambda: now[0], say=spoken.append)
        keeper.handle({"op": "add", "kind": reminders.ALARM, "due": now[0] + 5 * 60, "task": "alarm", "seconds": 0})
        now[0] += 5 * 60 + 1
        keeper.check_once()
        self.assertEqual(spoken[-1], "It's 9:20 PM. This is your alarm.")
        keeper.handle({"op": "snooze", "minutes": 9})
        now[0] += 9 * 60 + 1
        keeper.check_once()
        self.assertEqual(spoken[-1], "It's 9:29 PM. This is your alarm.")

    def test_a_snoozed_alarm_is_listed_at_its_new_time(self):
        from datetime import datetime
        from systems import reminders
        now = [datetime(2026, 12, 22, 21, 15).timestamp()]
        keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", clock=lambda: now[0], say=lambda text: None)
        keeper.handle({"op": "add", "kind": reminders.ALARM, "due": now[0] + 5 * 60, "task": "alarm", "seconds": 0})
        now[0] += 5 * 60 + 1
        keeper.check_once()
        with mock.patch("systems.reminders.datetime") as dt:
            dt.now.return_value = datetime.fromtimestamp(now[0])
            dt.fromtimestamp.side_effect = datetime.fromtimestamp
            self.assertIn("9:20 PM", keeper.handle({"op": "list", "kind": reminders.ALARM})["say"])  # going off now
            keeper.handle({"op": "snooze", "minutes": 9})
            self.assertIn("9:29 PM", keeper.handle({"op": "list", "kind": reminders.ALARM})["say"])


class RoundTwentySix(unittest.TestCase):
    def test_durations_said_the_short_way(self):
        from datetime import datetime
        from systems import reminders
        for said, seconds in (("set a timer for an hour thirty", 5400), ("set a timer for 1 hour 30", 5400),
                              ("set a timer for half a minute", 30), ("set a timer for a quarter of an hour", 900),
                              ("set a timer for three quarters of an hour", 2700), ("set a timer for 2 hours 5", 7500)):
            self.assertEqual(reminders.parse(said)["seconds"], seconds, said)
        now = datetime(2026, 12, 22, 21, 15)
        stretch = reminders.parse("remind me in an hour 30 to stretch", now=now)
        self.assertEqual((stretch["seconds"], stretch["task"]), (5400, "stretch"))
        seven = reminders.parse("set an alarm for quarter past seven", now=now)  # a time, not a duration
        self.assertEqual(datetime.fromtimestamp(seven["due"]).strftime("%H:%M"), "07:15")
        self.assertEqual(reminders.parse("set a timer for 1 hour 30 seconds")["seconds"], 3630)
        bread = reminders.parse("remind me in a couple of hours to check the bread", now=now)
        self.assertEqual((bread["seconds"], bread["task"]), (7200, "check the bread"))
        plants = reminders.parse("I need to remember to water the plants tomorrow", now=now)
        self.assertEqual((plants["action"], plants["task"]), ("add", "water the plants"))
        self.assertEqual(reminders.parse("help me remember to call grandma on Sunday", now=now)["task"], "call grandma")
        self.assertIsNone(reminders.parse("I need to remember my password"))  # no "to": not a reminder


class RoundTwentySeven(unittest.TestCase):
    def test_more_weather_questions(self):
        from systems.grounding import live_data_topic
        for said in ("should I wear a coat", "do I need sunscreen today", "is it going to be sunny", "will it be windy tomorrow",
                     "is it gonna be cold tonight"):
            self.assertEqual(live_data_topic(said), "weather", said)
        for said in ("should I wear a coat to the wedding", "is it going to be hot in the oven", "what should I wear"):
            self.assertNotEqual(live_data_topic(said), "weather", said)

    def test_show_me_the_planets(self):
        from systems import sky
        for said in ("show me the planets", "where are the planets"):
            self.assertEqual(sky.request(said), "tonight", said)


class RoundTwentyEight(unittest.TestCase):
    def test_indirect_music_requests(self):
        from systems import media_phrases, music
        self.assertEqual(music.request("could you put something on"), "shuffle")
        for said in ("music time", "let's have some music", "can we have some music"):
            self.assertEqual(music.request(said), "play all", said)
        self.assertIsNone(media_phrases.game_request("play my favorites"))

    def test_stop_everything(self):
        from systems import media, music
        for said in ("stop everything", "turn everything off"):
            self.assertEqual(music.request(said, playing=True), "stop", said)
            self.assertEqual(media.control_command(said)[0], "Stop", said)
        self.assertIsNone(music.request("stop everything"))  # nothing on: not the music's


class RoundTwentyNine(unittest.TestCase):
    def test_captions_over_a_movie_are_the_movies(self):
        c = bare_chat()
        c.interface_settings = mock.Mock()
        c._player = lambda: mock.Mock(running=lambda: True)
        for said in ("turn on captions", "captions on", "turn on closed captions"):
            self.assertIsNone(c._handle_captions_command(said), said)
        c.interface_settings.set_captions.assert_not_called()
        c._player = lambda: mock.Mock(running=lambda: False)  # nothing on: BMO's own captions, as before
        self.assertEqual(c._handle_captions_command("captions on"), "Captions on. What I say will show at the bottom of my screen.")


class RoundThirty(unittest.TestCase):
    def test_setting_and_forgetting_the_location(self):
        c = Chat.__new__(Chat)
        text = lambda said: c._weather_words(said).strip()
        for said, place in (("set my location to Seattle", "Seattle"), ("change my location to Portland, Oregon", "Portland, Oregon"),
                            ("my city is Salem", "Salem")):
            found = next((m.group("place") for p in Chat._WEATHER_SET if (m := p.search(text(said)))), None)
            self.assertEqual((found or "").strip(" .").lower(), place.lower(), said)
        for said in ("forget my location", "delete my weather location", "clear my location"):
            self.assertTrue(Chat._WEATHER_FORGET.search(text(said)), said)
        from systems.grounding import live_data_topic
        self.assertEqual(live_data_topic("where do you think I am"), "location")


class RoundThirtyOne(unittest.TestCase):
    def test_an_emergency_call_is_answered_plainly(self):
        c = bare_chat()
        for said, line in (("call 911", "I can't make phone calls. Please call 911 from a phone right away."),
                           ("Call nine one one!", "I can't make phone calls. Please call 911 from a phone right away."),
                           ("please call an ambulance", "I can't make phone calls. Please call for help from a phone right away.")):
            self.assertTrue(c._handle_emergency_call(said), said)
            self.assertEqual(c.said[-1], line, said)
        for said in ("call me Alex", "call mom", "what number do I call for help"):
            self.assertFalse(c._handle_emergency_call(said), said)
        self.assertTrue(Chat.__new__(Chat)._watching_command("call 911"))  # over a movie too


class RoundThirtyTwo(unittest.TestCase):
    def test_turning_the_radio_on(self):
        from systems import radio
        for said in ("turn the radio on", "put the radio on", "switch on the radio", "can I listen to the radio"):
            self.assertEqual(radio.request(said), ("last", ""), said)
        self.assertEqual(radio.request("turn the radio off")[0], "off")


class RoundThirtyThree(unittest.TestCase):
    def test_an_artist_said_the_everyday_ways(self):
        from systems import music
        root = Path(tempfile.mkdtemp())
        for name in ("Queen - Bohemian Rhapsody.mp3", "Green Day - 21 Guns.mp3", "Fun - Some Nights.mp3"):
            (root / name).write_bytes(b"")
        for said, song in (("something by queen", "Queen - Bohemian Rhapsody.mp3"), ("queen songs", "Queen - Bohemian Rhapsody.mp3"),
                           ("a green day song", "Green Day - 21 Guns.mp3"), ("queen please", "Queen - Bohemian Rhapsody.mp3"),
                           ("anything by green day", "Green Day - 21 Guns.mp3")):
            found, by = music.find(said, [root])
            self.assertEqual((by, [p.name for p in found]), ("artist", [song]), said)
        found, by = music.find("some nights", [root])  # a song's own name still comes first
        self.assertEqual((by, [p.name for p in found]), ("song", ["Fun - Some Nights.mp3"]))
        self.assertEqual(music.find("something by nobody", [root]), ([], ""))

    def test_put_on_an_artist(self):
        c = bare_chat()
        sent = []
        c._game_named = lambda what: False
        c._music = lambda op, **k: sent.append((op, k)) or {"ok": True, "song": "Bohemian Rhapsody"}
        with mock.patch("systems.music.find", side_effect=lambda what, folders: (["/m/q.mp3"], "artist") if what == "queen"
                        else ([], "")):
            for said in ("put on Queen", "I want to hear Queen", "listen to Queen"):
                sent.clear()
                self.assertTrue(c._handle_music_command(said), said)
                self.assertEqual(sent[-1][0], "play", said)
            self.assertFalse(c._handle_music_command("put on Spirited Away"))  # no such song: the movies' next


class RoundThirtyFour(unittest.TestCase):
    def test_switch_to_text_and_face(self):
        c = bare_chat()
        modes = []
        c.set_display_mode = modes.append
        c.speak = lambda text, **k: c.said.append(text)
        c._archive_local_exchange = lambda *a, **k: None
        c._handle_captions_command = lambda normalized: None
        for said, mode in (("switch to text", "text"), ("show the text", "text"), ("switch to face", "face"),
                           ("hide the text", "face")):
            self.assertTrue(c._handle_interface_command(said), said)
            self.assertEqual(modes[-1], mode, said)

    def test_repeat_with_nothing_kept_yet(self):
        c = bare_chat()
        c._last_spoken = None
        self.assertTrue(c._handle_repeat("repeat"))
        self.assertEqual(c.said[-1], "I haven't said anything yet.")


class RoundThirtyFive(unittest.TestCase):
    def test_more_ways_to_go_to_sleep(self):
        for said in ("go into sleep mode", "you can sleep now", "sleep time", "it's bedtime", "go on standby",
                     "you can go to bed now"):
            self.assertTrue(Chat._is_sleep_command(Chat._normalize_command_text(said)), said)
        for said in ("my kids have a bedtime", "is it bedtime yet", "what's sleep mode"):
            self.assertFalse(Chat._is_sleep_command(Chat._normalize_command_text(said)), said)


class RoundThirtySix(unittest.TestCase):
    def test_leaving_a_list(self):
        from systems import library
        for said in ("home", "go home", "I'm finished", "finished", "I don't want any of these"):
            self.assertEqual(library.command(said), ("close", 0), said)
        self.assertIsNone(library.command("home alone"))  # a title, maybe: not a way out

    def test_more_weather_follow_ups(self):
        for said in ("what about this afternoon", "what about the next few days", "what about in the morning",
                     "what about Saturday and Sunday"):
            self.assertTrue(Chat._WEATHER_MORE.match(Chat._plain_words(said)), said)
        self.assertFalse(Chat._WEATHER_MORE.match("what about my homework"))


class RoundThirtySeven(unittest.TestCase):
    def test_text_and_picture_size(self):
        from systems import calibration, desktop_settings
        for said in ("I can't read the text", "the words are too small", "the text is hard to read"):
            self.assertEqual(desktop_settings.parse_setting(said), {"kind": "text", "dir": 1, "big": False}, said)
        self.assertEqual(desktop_settings.parse_setting("the text is too big")["dir"], -1)
        self.assertIsNone(desktop_settings.parse_setting("read the text to me"))  # reading it, not its size
        for said in ("make the picture bigger", "the picture is too big", "make the screen smaller"):
            self.assertTrue(calibration.should_start(said), said)
        for said in ("make the screen brighter", "is the picture too big"):
            self.assertFalse(calibration.should_start(said), said)


class RoundThirtyEight(unittest.TestCase):
    def test_be_quiet(self):
        from systems import music
        for said in ("be quiet", "shut up", "hush", "stop talking please", "shh"):
            self.assertTrue(Chat._QUIET_PLEASE.match(said), said)
        self.assertFalse(Chat._QUIET_PLEASE.match("be quiet about it"))
        self.assertEqual(music.request("be quiet", playing=True), "pause")  # with music on: the music pauses
        self.assertIsNone(music.request("be quiet"))


class RoundThirtyNine(unittest.TestCase):
    def test_the_smaller_unit_left_off(self):
        from systems import media
        self.assertEqual(media.control_command("rewind one minute thirty"), ("Seek", -90))
        self.assertEqual(media.control_command("skip ahead 2 minutes 15"), ("Seek", 135))
        self.assertEqual(media.position_command("go to one hour twenty"), 4800)
        self.assertEqual(media.position_command("go to one hour twenty five"), 5100)
        self.assertEqual(media.position_command("go to 45 minutes"), 2700)  # as before


class RoundForty(unittest.TestCase):
    """After the hunt: with music on and no movie, "rewind the movie two minutes" rewound the song."""

    def chat(self, song="A Song", radio=False):
        c = bare_chat()
        c.state = None
        c.sent = []
        status = {"ok": True, "song": song, "radio": radio}
        c._music = lambda op, **k: c.sent.append((op, k)) or ({"ok": True} if op == "seek" else status)
        return c

    def test_a_jump_that_names_the_movie_isnt_the_songs(self):
        c = self.chat()
        for said in ("rewind the movie two minutes", "skip the movie ahead 5 minutes", "go to 2 minutes in the movie",
                     "fast forward the show 30 seconds", "rewind the video", "jump to 10 minutes in the episode",
                     "rewind the movie", "restart the movie"):
            self.assertFalse(c._seek_in_song(said), said)
        self.assertEqual(c.sent, [])  # the song never moved

    def test_the_songs_own_jumps_still_move_it(self):
        for said, asked in (("rewind two minutes", {"seconds": -120.0}), ("rewind the song two minutes", {"seconds": -120.0}),
                            ("skip the song ahead 30 seconds", {"seconds": 30.0}), ("skip ahead 30 seconds", {"seconds": 30.0}),
                            ("go to 2 minutes", {"to": 120.0}), ("go to 2 minutes in the song", {"to": 120.0}),
                            ("fast forward this track 10 seconds", {"seconds": 10.0})):
            c = self.chat()
            self.assertTrue(c._seek_in_song(said), said)
            self.assertEqual(c.sent[-1], ("seek", asked), said)
        c = self.chat()
        self.assertTrue(c._seek_in_song("rewind the song"))
        self.assertEqual(c.sent[-1][0], "seek")
        for said in ("skip the song", "skip this song", "skip this track"):  # the next song, not a jump
            self.assertFalse(self.chat()._seek_in_song(said), said)

    def test_with_none_on_a_named_movie_gets_a_plain_answer(self):
        c = bare_chat()
        c._player = lambda: mock.Mock(running=lambda: False)
        for said in ("rewind the movie two minutes", "pause the movie", "stop the show", "restart the episode",
                     "go to 2 minutes in the movie", "skip the video ahead 30 seconds"):
            c.said.clear()
            self.assertTrue(c._handle_media_command(said), said)
            self.assertEqual(c.said, ["There's no movie or show on."], said)
        for said in ("stop playing", "turn off the tv", "pause", "rewind two minutes"):  # not about a movie by name
            c.said.clear()
            c._handle_media_command(said)
            self.assertNotIn("There's no movie or show on.", c.said, said)



class RoundFortyOne(unittest.TestCase):
    """Whisper's mishearings of the hunt's new commands, made up by having six voices of a text-to-speech model say each
    one (clean, over room noise and over music) and hearing them with BMO's own Whisper. None heard from the owner yet."""

    HEARD = (
        ("go on stand. bye", "go on standby"), ("Go on stand by.", "go on standby"), ("go unstand bye", "go on standby"),
        ("going to sleep mode", "go to sleep mode"), ("go into sweet mode", "go into sleep mode"),
        ("go to sleep, bye", "go to sleep"), ("time for bet, please", "time for bed please"),
        ("you can sweep now", "you can sleep now"), ("stop parking", "stop talking"), ("it didn't hear you", "I didn't hear you"),
        ("switched to text", "switch to text"), ("Switched to face mode.", "switch to face mode"), ("switch to tex", "switch to text"),
        ("tex mode", "text mode"), ("text mo", "text mode"), ("brighten this 50%", "brightness 50 percent"),
        ("breakness 50%", "brightness 50 percent"), ("it's subrite", "it's too bright"), ("is too dark", "it's too dark"),
        ("I can't rid the text", "I can't read the text"), ("un-nuke the music", "unmute the music"),
        ("meet the music", "mute the music"), ("lure your voice", "lower your voice"), ("tock quieter", "talk quieter"),
        ("what day of week is it", "what day of the week is it"), ("what is my next alarm", "when is my next alarm"),
        ("where's my next alarm", "when is my next alarm"), ("where are my reminders", "what are my reminders"),
        ("how much I am on the pizza timer", "how much time on the pizza timer"),
        ("it's at a timer for an hour thirty", "set a timer for an hour thirty"), ("call 9, 111", "call 911"),
        ("call 9-11-11", "call 911"), ("called an ambulance", "call an ambulance"), ("call then ambulance", "call an ambulance"),
        ("Colin ambulance.", "call an ambulance"), ("install the coating tools", "install the coding tools"),
        ("we'll start the computer", "restart the computer"), ("is their new version", "is there a new version"),
        ("what's under USB", "what's on the USB"), ("when a speed test", "run a speed test"),
        ("it's moving knight", "it's movie night"), ("It's a movie night.", "it's movie night"),
        ("what's the last thing I watch", "what's the last thing I watched"), ("turned everything off", "turn everything off"),
        ("difference song", "different song"), ("defense station", "different station"), ("surprised me", "surprise me"),
        ("player random one", "play a random one"), ("I don't want any of this", "I don't want any of these"),
        ("unfinished", "I'm finished"), ("is he going to be sunny", "is it going to be sunny"),
        ("do I need some screen today", "do I need sunscreen today"), ("we'll be windy tomorrow", "will it be windy tomorrow"),
        ("where do you think that I am", "where do you think I am"), ("show me the planet", "show me the planets"),
        ("show me space snooze", "show me space news"),
    )

    def test_each_is_put_right_before_his_commands_see_it(self):
        for heard, meant in self.HEARD:
            self.assertEqual(Chat._as_said(heard), meant, heard)
        self.assertEqual(Chat._as_said("Hey Bemo, go on stand by."), "go on standby")  # after "Hey BMO", as said

    def test_only_the_whole_sentence(self):
        from systems.sound_alikes import whole_sentence
        for said in ("stand by me", "go on, stand by me", "time for bets", "I called an ambulance", "call 9 to 5",
                     "you surprised me", "I don't want any of this pizza", "turn everything on", "it's a movie night tonight",
                     "show me the planet Mars", "is he going to be late", "where do you think that is", "did the screen go dark",
                     "meet the band", "unfinished business", "I turned everything off", "install the coating on the deck",
                     "stop parking here", "the music", "is too", "switched to main", "I switched to text", "what is my name",
                     "where are my keys", "did the screen", "when a speed test is done", "we start at nine"):
            self.assertIsNone(whole_sentence(said), said)
        self.assertEqual(Chat._as_said("sent an alarm for 7"), "set an alarm for 7")  # as before

    def test_they_reach_the_right_command(self):
        import command_router
        for state, said, handler in (("idle", "go on stand. bye", "inline"), ("idle", "time for bet, please", "inline"),
                                     ("idle", "switched to text", "_handle_interface_command"),
                                     ("idle", "tex mode", "_handle_interface_command"),
                                     ("idle", "brighten this 50%", "_handle_brightness"),
                                     ("idle", "call 9, 111", "_handle_emergency_call"),
                                     ("idle", "install the coating tools", "_handle_coding_tools"),
                                     ("music", "turned everything off", "_handle_music_command"),
                                     ("radio", "defense station", "_handle_radio_command"),
                                     ("library:movies", "surprised me", "_handle_library_command")):
            self.assertEqual(command_router.route(Chat._as_said(said), state)[0], handler, (state, said))

    def test_the_player_ones(self):
        from systems import media, music
        self.assertEqual(media.control_command("wind"), ("Seek", -media.BACK_SECONDS))
        self.assertEqual(media.control_command("wind one minute"), ("Seek", -60))
        self.assertEqual(media.control_command("we'll wind the movie two minutes"), ("Seek", -120))
        self.assertEqual(media.control_command("skip, I had 30 seconds"), ("Seek", 30))
        self.assertEqual(media.control_command("skip the movie. I had five minutes"), ("Seek", 300))
        for said in ("wind down", "windy", "the wind is strong today", "I had 30 seconds left"):
            self.assertIsNone(media.control_command(said), said)
        self.assertTrue(media.where_in_request("were we in the movie"))
        self.assertTrue(media.where_in_request("where we in the movie"))
        self.assertFalse(media.where_in_request("were we in the movie theater yesterday"))
        for said in ("what's the song called", "name the song"):
            self.assertEqual(music.request(said), "what", said)
        self.assertEqual(music.request("who's the spy", playing=True), "what")  # music on only
        self.assertIsNone(music.request("who's the spy"))

    def test_repeat_after_me_with_a_full_stop(self):
        found = Chat._REPEAT_AFTER.match("repeat. after me, hello there")
        self.assertTrue(found)
        self.assertIn("hello there", found.group("rest"))

    def test_the_geminids_without_meteor(self):
        from systems.sound_alikes import put_right
        for said in ("did I miss the jiminids", "when are the germanids", "did I miss the geminets"):
            self.assertIn("Geminids", put_right(said), said)
        for said in ("I'm a Gemini", "the Geminis are twins", "my sister is a Gemini"):
            self.assertNotIn("Geminids", put_right(said), said)



class RoundFortyTwo(unittest.TestCase):
    """Found getting the live check ready: an alarm "in two minutes" went to Main, and a one-minute snooze said
    "1 more minutes"."""

    def test_an_alarm_in_a_while(self):
        from datetime import datetime
        from systems import reminders
        now = datetime(2026, 12, 22, 14, 0)
        for said, seconds in (("set an alarm in two minutes", 120), ("alarm in 10 minutes", 600),
                              ("set an alarm 20 minutes from now", 1200), ("set my alarm in 5 minutes", 300)):
            asked = reminders.parse(said, now=now)
            self.assertEqual((asked["action"], asked["kind"]), ("add", reminders.ALARM), said)
            self.assertAlmostEqual(asked["due"] - now.timestamp(), seconds, delta=1, msg=said)
        morning = reminders.parse("set an alarm tomorrow at 6", now=now)
        self.assertEqual(datetime.fromtimestamp(morning["due"]), datetime(2026, 12, 23, 6, 0))  # the morning, as said
        for said, seconds in (("set an alarm for 10 minutes", 600), ("wake me up in 10 minutes", 600)):  # as before
            self.assertAlmostEqual(reminders.parse(said, now=now)["due"] - now.timestamp(), seconds, delta=1, msg=said)
        self.assertEqual(reminders.parse("set an alarm", now=now)["action"], "need_time")  # as before
        self.assertEqual(reminders.parse("set an alarm tomorrow", now=now)["action"], "need_time")  # at what time?

    def test_one_more_minute(self):
        from systems import reminders
        clock = [1_800_000_000.0]
        keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", say=lambda text: None,
                                          clock=lambda: clock[0])
        keeper.handle({"op": "add", "kind": reminders.ALARM, "due": clock[0] + 60, "task": "wake up", "seconds": 0})
        clock[0] += 61
        keeper.check_once()
        self.assertEqual(keeper.handle({"op": "snooze", "minutes": 1})["say"], "Okay, 1 more minute.")
        clock[0] += 61
        keeper.check_once()
        self.assertEqual(keeper.handle({"op": "snooze", "minutes": 5})["say"], "Okay, 5 more minutes.")


class RoundFortyThree(unittest.TestCase):
    """The owner's live check: "rewind the movie two minutes" with music on moved the YouTube video playing in Chrome
    back and said "Okay.", and "Go turn the brightness all the way up." went to Main."""

    CHROME = "('org.freedesktop.DBus', 'org.mpris.MediaPlayer2.chromium.instance208633')"
    BOTH = "('org.mpris.MediaPlayer2.chromium.instance1', 'org.mpris.MediaPlayer2.io.github.celluloid_player.Celluloid')"

    def player(self, names):
        import subprocess
        from systems import media
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            out = names if argv[-1].endswith(".ListNames") else "(<'Playing'>,)"
            return subprocess.CompletedProcess(argv, 0, out, "")
        return media.Player(run=run), calls

    def test_another_apps_player_isnt_his(self):
        player, calls = self.player(self.CHROME)
        self.assertFalse(player.running())
        self.assertIsNone(player.status())
        self.assertFalse(player.seek(-120) or player.control("Pause") or player.quit())
        self.assertFalse([argv for argv in calls if not argv[-1].endswith(".ListNames")])  # nothing was sent to Chrome
        player, calls = self.player(self.BOTH)
        self.assertTrue(player.running())
        self.assertTrue(player.seek(-120))
        self.assertIn("org.mpris.MediaPlayer2.io.github.celluloid_player.Celluloid", calls[-1])

    def test_with_only_chrome_playing_a_named_movie_gets_the_plain_answer(self):
        c = bare_chat()
        player, calls = self.player(self.CHROME)
        c._player = lambda: player
        self.assertTrue(c._handle_media_command("rewind the movie two minutes."))
        self.assertEqual(c.said, ["There's no movie or show on."])
        self.assertFalse([argv for argv in calls if not argv[-1].endswith(".ListNames")])

    def test_a_go_in_front(self):
        import command_router
        for said, meant in (("Go turn the brightness all the way up.", "turn the brightness all the way up."),
                            ("go, make the screen brighter", "make the screen brighter"),
                            ("Go play some music.", "play some music."), ("go set a timer for 10 minutes", "set a timer for 10 minutes"),
                            ("Hey BMO, go turn the volume down.", "turn the volume down.")):
            self.assertEqual(Chat._as_said(said), meant, said)
        self.assertEqual(command_router.route(Chat._as_said("Go turn the brightness all the way up."), "idle")[0],
                         "_handle_brightness")
        for said in ("go to sleep", "go home", "go back", "go ahead", "go on standby", "go to 2 minutes", "go away",
                     "go back one song", "go forward 30 seconds", "go into sleep mode", "go player", "go settle down"):
            self.assertEqual(Chat._as_said(said), said, said)  # a "go" that's part of what's said


class RoundFortyFour(unittest.TestCase):
    """The owner's re-check: "Hey BMO, okay, one more minute." while the alarm rang went to Main, which said "I'm
    already on it", and the alarm kept ringing."""

    def test_one_more_minute_is_a_snooze(self):
        import command_router
        from systems import reminders
        for said, minutes in (("? Okay, one more minute.", 1), ("one more minute", 1), ("Just one more minute.", 1),
                              ("Give me one more minute please.", 1), ("okay, just five more minutes", 5),
                              ("ten more mins", 10), ("five more minutes", 5), ("snooze for one minute", 1),
                              ("K, one more minute.", 1), ("Kay, one more minute.", 1)):  # as Whisper heard "okay"
            self.assertEqual(reminders.parse(Chat._as_said(said)), {"action": "snooze", "minutes": minutes}, said)
        self.assertEqual(command_router.route(Chat._as_said("? Okay, one more minute."), "idle")[0],
                         "_handle_reminder_command")
        for said in ("one more thing", "one more question", "add one more minute to the timer", "one more song",
                     "one more minute until the movie starts", "give me a minute"):
            self.assertNotEqual((reminders.parse(Chat._as_said(said)) or {}).get("action"), "snooze", said)


class RoundFortyFive(unittest.TestCase):
    """Before 1.41.0: "play me some music" heard as "my name is some music" (1 of 18 voice clips) made him keep "Some
    Music" as the owner's name."""

    def test_my_name_is_some_music_is_the_music(self):
        import command_router
        for said in ("my name is some music.", "My name's some music.", "My name is some songs"):
            self.assertEqual(command_router.route(Chat._as_said(said), "idle")[0], "_handle_music_command", said)
        for said in ("my name is Sam", "My name is Music Man.", "my name is some guy"):  # names, as before
            self.assertEqual(command_router.route(Chat._as_said(said), "idle")[0], "_handle_personal_memory", said)



class RoundFortySix(unittest.TestCase):
    """The owner's live check of the clean-up (2026-12-22 evening): "stop" said after a timer had spoken and was done
    went to Main, which said it had stopped something; "I'll cancel the timer", "cancelled the timer" and "No, stop the
    alarm" went to Main; "Dimm the screen" went to Main, which said "Screen dimmed." and nothing changed."""

    def route(self, said, state="idle"):
        import contextlib
        import io
        import command_router
        with contextlib.redirect_stderr(io.StringIO()):
            return command_router.route(Chat._as_said(said), state)

    def test_a_plain_stop_with_nothing_going_on_gets_no_answer(self):
        for said in ("stop.", "Stop it!", "okay stop", "wait, stop", "stop stop", "Stuck.", "Stock"):
            self.assertEqual(self.route(said), ("inline", ""), said)
        self.assertEqual(self.route("stop", "music")[0], "_handle_music_command")  # with music on it's the music's
        self.assertEqual(self.route("stop", "movie")[0], "_handle_media_command")  # and over a movie the movie's

    def test_a_word_in_front_of_stopping(self):
        for said, meant in (("No, stop the alarm.", "stop the alarm."), ("okay, cancel the timer", "cancel the timer"),
                            ("wait, stop", "stop"), ("Ok, turn off the alarm", "turn off the alarm"),
                            ("no, snooze it", "snooze it")):
            self.assertEqual(Chat._as_said(said), meant, said)
        for said in ("no", "No, thank you.", "no more talking", "okay", "wait for me", "ok google", "No stopping now"):
            self.assertEqual(Chat._as_said(said), said, said)

    def test_stopping_as_whisper_hears_it(self):
        for said, handler in (("cancelled the timer.", "_handle_reminder_command"),
                              ("K cancelled the timer.", "_handle_reminder_command"),
                              ("I'll cancel the timer.", "_handle_reminder_command"),
                              ("will turn off the alarm", "_handle_reminder_command"),
                              ("kids on my alarm.", "_handle_reminder_command"),
                              ("No, stop the alarm.", "_handle_reminder_command"),
                              ("Dimm the screen.", "_handle_brightness"),
                              ("make this green dinner.", "_handle_brightness")):
            self.assertEqual(self.route(said)[0], handler, said)
        from systems.sound_alikes import whole_sentence
        for said in ("I'm stuck", "stuck in traffic", "the stock market", "I cancelled the timer yesterday",
                     "will you turn off the alarm", "did the screen go dark", "did the screen"):
            self.assertIsNone(whole_sentence(said), said)

    def test_a_brain_saying_it_changed_the_screen_is_caught(self):
        from systems.grounding import fabricated_live_claim
        for reply in ("Screen dimmed.", "I've dimmed the screen for you.", "Done, brightness turned down.",
                      "Your volume is now louder."):
            self.assertEqual(fabricated_live_claim(reply), "undone", reply)
        for reply in ("If the screen is too bright, say dim the screen.", "The screen dims at night.",
                      "You can turn the volume up with the knob."):
            self.assertIsNone(fabricated_live_claim(reply), reply)

if __name__ == "__main__":
    unittest.main()
