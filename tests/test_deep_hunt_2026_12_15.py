"""The December 15 deep bug hunt (45 bugs): wrong answers to everyday questions, timers, movies and radio, apps and
BMO's own commands, volume, projects, tidy-ups and the engine."""
import os
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.chdir(ROOT)

import config
from systems import grounding, media, music, pc_status, reminders, sound, spoken_dates
from systems.weather import Place, WeatherService, days_asked
from chat_source import chat_source  # noqa: E402

SOURCE = chat_source()


class Questions(unittest.TestCase):
    def test_todays_weather_is_weather_not_the_date(self):
        for asked in ("what's today's weather", "what is today's forecast", "what's today's high"):
            self.assertEqual(grounding.live_data_topic(asked), "weather", asked)
        for asked in ("what's today's date", "what's the date", "what day is it", "what's today"):
            self.assertEqual(grounding.live_data_topic(asked), "date", asked)

    def test_another_day_isnt_today(self):
        for asked in ("what's the date tomorrow", "what day is it tomorrow"):
            self.assertEqual(grounding.live_data_topic(asked), "tomorrow", asked)
        self.assertIsNone(grounding.live_data_topic("what's the date of easter"))
        now = datetime(2026, 12, 15, 10, 0).astimezone()
        self.assertEqual(grounding.clock_reply("tomorrow", now), "Tomorrow is Wednesday, December 16, 2026.")

    def test_the_time_somewhere_else(self):
        self.assertEqual(grounding.live_data_topic("what time is it in Tokyo"), "time_in")
        self.assertEqual(grounding.time_in_place("what's the time in New York please"), "New York")
        self.assertEqual(grounding.live_data_topic("what time is it"), "time")

    def test_version(self):
        self.assertEqual(grounding.live_data_topic("what version are you"), "version")
        from systems.chat import Chat
        self.assertRegex(Chat._version_reply(), r"^I'm BMO version \d+\.\d+")

    def test_holidays(self):
        today = date(2026, 12, 15)
        dates = [(today + timedelta(days=i)).isoformat() for i in range(16)]
        self.assertEqual(grounding.live_data_topic("what's the weather on christmas"), "weather")
        self.assertEqual(days_asked("what's the weather on christmas", dates), [10])
        self.assertEqual(days_asked("what will the weather be christmas eve", dates), [9])
        self.assertEqual(spoken_dates.read("thanksgiving", date(2026, 11, 1)).dates, [date(2026, 11, 26)])
        self.assertEqual(spoken_dates.read("new year's day", today).dates, [date(2027, 1, 1)])

    def test_more_weather_questions(self):
        for asked in ("is it raining", "is it windy", "what's the humidity", "what is the uv index", "is there a storm coming",
                      "how much rain will we get", "will it freeze tonight", "what's the wind like", "when is sunset",
                      "what time does the sun go down", "is it going to be nice tomorrow", "what's the high today"):
            self.assertEqual(grounding.live_data_topic(asked), "weather", asked)
        self.assertIsNone(grounding.live_data_topic("is it raining in the movie"))

    def test_one_thing_answers(self):
        today = date.today()
        days = [(today + timedelta(days=i)).isoformat() for i in range(16)]
        data = {"current": {"time": f"{days[0]}T14:45", "temperature_2m": 44, "wind_speed_10m": 8, "wind_gusts_10m": 17,
                            "relative_humidity_2m": 81, "weather_code": 3},
                "daily": {"time": days, "weather_code": [3] * 16, "temperature_2m_max": [48] * 16,
                          "temperature_2m_min": [30] + [36] * 15, "precipitation_probability_max": [40] * 16,
                          "precipitation_sum": [0.42] + [0] * 15, "snowfall_sum": [0] * 16, "wind_speed_10m_max": [12] * 16,
                          "uv_index_max": [1.6] * 16, "sunrise": [d + "T07:41" for d in days],
                          "sunset": [d + "T16:37" for d in days]}}
        service = WeatherService(fetch=lambda *a, **k: data)
        place = Place("Salem", "Oregon", "US", 44.9, -123.0)
        self.assertTrue(service.report(place, "when is sunset").startswith("Sunset in Salem is at 4:37 PM today."))
        self.assertTrue(service.report(place, "what's the humidity").startswith("The humidity in Salem is 81 percent"))
        self.assertTrue(service.report(place, "will it freeze tonight").startswith("Yes, the low in Salem tonight is 30"))
        self.assertTrue(service.report(place, "how much rain tomorrow").startswith("No rain is expected in Salem tomorrow."))
        self.assertTrue(service.report(place, "is it windy").startswith("The wind in Salem is 8 miles per hour right now, "
                                                                         "gusting to 17."))

    def test_no_false_no_weather_line(self):
        self.assertNotIn("weather data", grounding.HONEST_REPLIES["fabricated"])

    def test_library_counts(self):
        videos = [media.describe(Path(p)) for p in ("/v/Movies/Up (2009).mkv", "/v/Movies/Ponyo (2008).mkv",
                                                    "/v/TV/Twin Peaks/Twin Peaks - S01E01 - Pilot.mkv")]
        self.assertEqual(media.library_count("how many movies do I have", videos), "You have 2 movies and 1 show.")
        self.assertEqual(media.library_count("how many shows do I have", videos), "You have 1 show.")
        self.assertEqual(media.library_count("how many songs do I have", [], 40), "You have 40 songs.")
        self.assertIsNone(media.library_count("how many movies has Miyazaki made", videos))

    def test_pc_status(self):
        self.assertEqual(pc_status.asked("how hot is the cpu"), "temperature")
        self.assertEqual(pc_status.asked("what s the cpu temperature"), "temperature")
        self.assertEqual(pc_status.asked("how much disk space is left"), "disk")
        self.assertIsNone(pc_status.asked("how hot is the sun"))
        self.assertIsNone(pc_status.asked("how much space is in the box"))
        reading = mock.Mock(label="Tctl", current=68.3)
        self.assertEqual(pc_status.temperature_reply(lambda: {"k10temp": [reading]}),
                         "The processor is at 68 degrees Celsius. That's comfortable.")
        self.assertIn("500 gigabytes free of 1000", pc_status.disk_reply(usage=lambda p: (10 ** 12, 5 * 10 ** 11, 5 * 10 ** 11)))


class Reminders(unittest.TestCase):
    def due(self, text, now=datetime(2026, 12, 15, 14, 50)):
        found = reminders.parse(text, now)
        return datetime.fromtimestamp(found["due"]).strftime("%a %H:%M") if found and found.get("due") else found

    def test_clock_phrases(self):
        self.assertEqual(self.due("remind me at 5 o'clock to call"), "Tue 17:00")
        self.assertEqual(self.due("remind me to call at quarter past 3"), "Tue 15:15")
        self.assertEqual(self.due("remind me at half past 4 to go"), "Tue 16:30")
        self.assertEqual(self.due("remind me at a quarter to 6 to leave"), "Tue 17:45")
        self.assertEqual(self.due("remind me at five thirty to call"), "Tue 17:30")
        self.assertEqual(self.due("remind me in the morning to call"), "Wed 09:00")
        self.assertEqual(self.due("remind me to feed the cat at 6 in the morning"), "Wed 06:00")

    def test_hours(self):
        self.assertEqual(self.due("remind me at 12:30 to eat"), "Wed 12:30")
        self.assertEqual(self.due("remind me at 2 to eat"), "Wed 14:00")
        self.assertEqual(self.due("remind me at 6 to eat", datetime(2026, 12, 15, 23, 30)), "Wed 06:00")

    def test_alarms_names_and_missing_tasks(self):
        self.assertEqual(self.due("set an alarm for 6:30"), "Wed 06:30")
        self.assertEqual(self.due("wake me up at 7"), "Wed 07:00")
        self.assertEqual(reminders.parse("set a timer for 10 minutes called pasta")["name"], "pasta")
        self.assertEqual(reminders.parse("remind me in 2 hours"), {"action": "need_task"})
        self.assertIn('if asked.get("action") in ("need_time", "need_task", "need_both"):', SOURCE)

    def test_a_failing_voice_backs_off_and_gives_up(self):
        clock = [1000.0]
        keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", clock=lambda: clock[0],
                                          say=mock.Mock(side_effect=OSError("no sound device")))
        keeper.book.add("timer", 1000.0, seconds=60)
        keeper.check_once()
        tries = keeper._say.call_count
        keeper.check_once()
        self.assertEqual(keeper._say.call_count, tries)  # not again a second later
        for _ in range(30):
            clock[0] += 700
            keeper.check_once()
        self.assertEqual(keeper._say.call_count, keeper.MAX_TRIES)
        self.assertEqual(keeper.book.items(), [])


class Movies(unittest.TestCase):
    def test_go_to_a_time_is_a_place(self):
        self.assertEqual(media.position_command("go to 10 minutes"), 600.0)
        self.assertEqual(media.position_command("go to 1 hour"), 3600.0)
        self.assertEqual(media.position_command("skip to the 30 minute mark"), 1800.0)
        self.assertIsNone(media.control_command("go to 10 minutes"))
        self.assertIn("player.seek(position - now[1])", SOURCE)

    def test_bare_seeks(self):
        self.assertEqual(media.control_command("jump ahead 10"), ("Seek", 10.0))
        self.assertEqual(media.control_command("forward 30"), ("Seek", 30.0))
        self.assertEqual(media.control_command("back 15 seconds"), ("Seek", -15.0))
        self.assertEqual(media.control_command("skip the episode"), ("Next", 0.0))

    def test_time_left_and_subtitles(self):
        self.assertTrue(media.time_left_request("how long is left"))
        self.assertTrue(media.time_left_request("how much time is left in the movie"))
        self.assertFalse(media.time_left_request("how much time is left on the timer"))
        self.assertTrue(media.subtitles_request("turn on subtitles"))

    def test_last_episode(self):
        videos = [media.describe(Path(f"/v/TV/Show/Show - S0{s}E0{e} - x.mkv")) for s in (1, 2) for e in (1, 2)]
        self.assertEqual(media.find("the last episode of show", videos).path.name, "Show - S02E02 - x.mkv")

    def test_menu_last_and_item(self):
        from systems import library
        self.assertEqual(library.command("play item 4"), ("play", 4))
        self.assertIn('action = ("play", len(view.items))', SOURCE)

    def test_radio_stops_when_every_station_fails(self):
        said, started = [], []
        dead = mock.Mock(pid=1, poll=lambda: 1)
        player = music.MusicPlayer(start=lambda p: started.append(p) or dead, signal_to=lambda *a: None, say=said.append)
        player.handle({"op": "play", "paths": ["http://a", "http://b"], "stations": [{"name": "A"}, {"name": "B"}]})
        for _ in range(30):
            player.tick()
        self.assertEqual(player.queue, [])
        self.assertEqual(len(started), 2 * (1 + player.RADIO_RETRIES))
        import time
        time.sleep(0.1)
        self.assertEqual(said, [music.MusicPlayer.RADIO_DOWN])


class Commands(unittest.TestCase):
    def test_app_names(self):
        from systems.chat import Chat
        self.assertIsNone(Chat._NOT_AN_APP.search("the file manager"))
        self.assertTrue(Chat._NOT_AN_APP.search("the file report.txt"))
        self.assertEqual(Chat._APP_ALIASES["files"], "file manager")
        from systems import library
        self.assertEqual(library.open_request("open the movie menu"), "movies")

    def test_goodnight(self):
        self.assertIn("goodnight", config.VOICE_SLEEP_PHRASES)

    def test_bmo_spelled_as_whisper_writes_it(self):
        self.assertIn('normalized = re.sub(r"\\b(?:bmo|beemo|b m o)\\b", "bemo"', SOURCE)
        self.assertIn("Never a bare \"back up\"", SOURCE)
        self.assertIn("(?:the )?last (?:bemo|bmo|beemo|b m o|project) change", SOURCE)

    def test_volume(self):
        self.assertEqual(sound.parse_sound_command("turn the volume all the way down"), {"kind": "set", "level": 0})
        self.assertEqual(sound.parse_sound_command("volume 7"), {"kind": "set", "level": 70})
        self.assertEqual(sound.parse_sound_command("volume 7 percent"), {"kind": "set", "level": 7})
        self.assertEqual(sound.parse_sound_command("max volume"), {"kind": "set", "level": 100})
        self.assertEqual(sound.parse_sound_command("half volume"), {"kind": "set", "level": 50})
        self.assertEqual(sound.parse_sound_command("set the volume to fifty"), {"kind": "set", "level": 50})
        self.assertEqual(sound.parse_sound_command("turn down"), {"kind": "change", "delta": -sound.STEP})


class Projects(unittest.TestCase):
    def test_phrasings(self):
        for words in ('"what are my projects"', '"close the project"', '"take a snapshot"'):
            self.assertIn(words, SOURCE)
        self.assertIn("the whole project: the project export below", SOURCE)
        self.assertIn('a bare "what changed" is about the files', SOURCE)

    def test_no_spoken_yes_mid_job(self):
        self.assertIn("replace = path.exists() and editing_existing and (on_job or self._confirm_by_voice(", SOURCE)

    def test_a_failed_tidy_up_waits_for_something_new(self):
        self.assertIn('self.__dict__.setdefault("_compact_gave_up", {})[slug]', SOURCE)
        self.assertIn("it couldn't be tidied, and nothing new has been said since", SOURCE)

    def test_typing_counts_as_activity(self):
        from systems.chat import Chat
        c = Chat.__new__(Chat)
        c.task_ledger = None
        import time
        c._idle_since = time.monotonic() - 500
        c._last_user_activity_monotonic = time.monotonic() - 5
        self.assertFalse(c._idle_for_tidy_up())
        c._last_user_activity_monotonic = time.monotonic() - 500
        self.assertTrue(c._idle_for_tidy_up())


class Engine(unittest.TestCase):
    def test_the_brain_before_comes_back(self):
        source = (ROOT / "systems" / "engine.py").read_text()
        block = source[source.index("            try:\n                self.loaded = self._start(model, spec, want)"):]
        self.assertLess(block.index("except EngineError:"), block.index("self._reload_after_refusal(previous)"))


class ReCheck(unittest.TestCase):
    """The re-check of the 45 fixes (2026-12-15): what the new patterns caught that they shouldn't, and what was missed."""

    def test_general_questions_stay_with_the_brain(self):
        for asked in ("can you write your version of the poem", "what's your version of a good pizza",
                      "how much rain does Seattle get a year", "how much snow does Denver get annually",
                      "what is the uv index of the sun", "explain what the uv index means",
                      "will it freeze if I put it in the freezer", "what's the humidity for storing PLA filament",
                      "what's the wind speed of a hurricane", "how is christmas looking", "what's it like on halloween in japan",
                      "what's the wind speed it can take"):
            self.assertNotIn(grounding.live_data_topic(asked), ("weather", "version"), asked)
        self.assertEqual(grounding.live_data_topic("what time is it in the movie"), "time")
        self.assertEqual(grounding.live_data_topic("what version are you"), "version")
        for asked in ("when is sunset in Paris", "what's the humidity in Tokyo", "how much rain will London get tomorrow",
                      "is it going to be nice tomorrow in Seattle"):
            self.assertEqual(grounding.live_data_topic(asked), "weather", asked)
        self.assertIn("how much (?:rain|snow) will (?!we\\b|it\\b|there\\b)(?P<place>", SOURCE)

    def test_tonight_and_tomorrows_sun(self):
        from systems import weather
        today = date.today()
        days = [(today + timedelta(days=i)).isoformat() for i in range(3)]
        hours = [f"{days[0]}T{h:02d}:00" for h in range(24)] + [f"{days[1]}T{h:02d}:00" for h in range(24)]
        temps = [40] * 24 + [30 if h < 8 else 45 for h in range(24)]
        data = {"current": {"time": f"{days[0]}T20:00"}, "hourly": {"time": hours, "temperature_2m": temps},
                "daily": {"time": days, "temperature_2m_min": [36, 30, 33], "sunrise": [d + "T07:41" for d in days],
                          "sunset": [d + "T16:37" for d in days]}}
        self.assertEqual(weather._tonight_low(data), 30)
        service = WeatherService(fetch=lambda *a, **k: data)
        place = Place("Salem", "Oregon", "US", 44.9, -123.0)
        self.assertEqual(service._specific("when is sunrise", data, place, 0, False), "Sunrise in Salem is at 7:41 AM tomorrow.")
        self.assertEqual(service._specific("will it freeze tonight", data, place, 0, False),
                         "Yes, the low in Salem tonight is 30, below freezing.")

    def test_counts_volume_export_seek(self):
        videos = [media.describe(Path("/v/Movies/Up (2009).mkv"))]
        self.assertIsNone(media.library_count("how many movies are there in harry potter", videos))
        self.assertIsNone(media.library_count("how many songs are there in hamilton", [], 3))
        self.assertIsNone(sound.parse_sound_command("scroll it all the way down"))
        self.assertEqual(sound.parse_sound_command("turn it all the way down"), {"kind": "set", "level": 0})
        self.assertIn('"save project",', SOURCE)
        self.assertIsNone(media.control_command("skip two"))
        self.assertIsNone(media.control_command("back to one"))
        self.assertEqual(media.control_command("jump ahead 10"), ("Seek", 10.0))

    def test_one_station_that_drops(self):
        said = []
        dead = mock.Mock(pid=1, poll=lambda: 1)
        player = music.MusicPlayer(start=lambda p: dead, signal_to=lambda *a: None, say=said.append)
        player.handle({"op": "play", "paths": ["http://a"], "stations": [{"name": "A"}]})
        for _ in range(10):
            player.tick()
        import time
        time.sleep(0.1)
        self.assertEqual(said, [music.MusicPlayer.STATION_DOWN])

    def test_missed(self):
        now = datetime(2026, 12, 15, 14, 50)
        found = reminders.parse("remind me on christmas to call mom", now)
        self.assertEqual(datetime.fromtimestamp(found["due"]).strftime("%m-%d %H:%M"), "12-25 09:00")
        self.assertEqual(reminders.parse("set an alarm", now), {"action": "need_time", "what": "alarm"})
        from systems import library
        self.assertEqual(library.command("scroll all the way down"), ("bottom", 0))
        self.assertIn("so JUnit needs a pom.xml", SOURCE)
        import voice_commands
        listed = " ".join(c.syntax for c in voice_commands.VOICE_COMMANDS)
        for words in ("set an alarm", "what version are you", "what time is it in", "how hot is the CPU", "go to <time>",
                      "how long is left", "when is sunset"):
            self.assertIn(words, listed)


class SecondReCheck(unittest.TestCase):
    """The second re-check (2026-12-15): politeness around whole questions, wordings, and times that aren't towns."""

    def test_politeness_and_wordings(self):
        for asked in ("what's the humidity please", "what's the uv index today please", "when is sunset, BMO",
                      "will it freeze tonight do you think", "what's the humidity like", "what time's sunset",
                      "how much rain are we supposed to get"):
            self.assertEqual(grounding.live_data_topic(asked), "weather", asked)
        for asked in ("what version are you on", "which version are you running", "what's your current version"):
            self.assertEqual(grounding.live_data_topic(asked), "version", asked)
        self.assertIsNone(grounding.live_data_topic("can you write your version of the poem"))
        self.assertIsNone(grounding.live_data_topic("how much rain does seattle get a year please"))
        videos = [media.describe(Path("/v/Movies/Up (2009).mkv"))]
        self.assertEqual(media.library_count("so how many movies do I have, bmo", videos), "You have 1 movie and 0 shows.")

    def test_times_are_not_towns(self):
        from systems.weather import is_time_words
        for words in ("the morning", "night", "all", "a bit", "the next hour", "the next few days"):
            self.assertTrue(is_time_words(words), words)
        for words in ("Paris", "Salem, Oregon", "Night Hawk", "Allentown", "Morningside"):
            self.assertFalse(is_time_words(words), words)
        self.assertIn("and not is_time_words(named)", SOURCE)


if __name__ == "__main__":
    unittest.main()
