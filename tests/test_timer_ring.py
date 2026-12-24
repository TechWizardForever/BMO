"""A done timer, and an alarm each time it goes off, rings for 15 seconds unless it's stopped (the owner, 2026-12-22): its
line, then a ring without a break (systems/timer_chime.py), the tune the owner picked. "Stop", "be quiet" or "cancel the
timer" ends a timer's early with "Okay."; "stop", "snooze" or "turn off the alarm" ends an alarm's."""
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from systems import reminders  # noqa: E402
from systems.timer_chime import Chime, make_ring  # noqa: E402


class FakeChime:
    """Like the real one: stop() says whether it was still ringing. events: what happened, in order."""

    def __init__(self, clock):
        self.clock, self.rang, self.stopped, self.until, self.events = clock, [], 0, 0.0, []

    def ring(self, until):
        self.rang.append(until)
        self.events.append("ring")
        self.until = max(self.until, until)

    def stop(self):
        self.stopped += 1
        self.events.append("stop")
        was, self.until = self.clock() < self.until, 0.0
        return was


class FakePlayer:
    """A sound playing: it ends by itself after `lasts` polls, or when terminated."""

    def __init__(self, lasts=None):
        self.lasts, self.polls, self.ended = lasts, 0, False

    def poll(self):
        self.polls += 1
        if self.lasts is not None and self.polls > self.lasts:
            self.ended = True
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True


class TheRing(unittest.TestCase):
    def test_each_ring_is_about_a_second_and_louder_than_the_old_notes(self):
        from systems.timer_chime import STYLE, STYLES, chime, ring_cycle
        self.assertEqual(STYLE, "tune")  # the owner's pick of the three
        for style in STYLES:
            cycle = ring_cycle(style)
            self.assertTrue(0.8 < len(cycle) / 22050 < 1.6, style)
            self.assertAlmostEqual(float(abs(cycle).max()), 0.42, places=2)
            self.assertGreater(float(abs(cycle).max()), float(abs(chime(22050)).max()))

    def test_a_ring_file_lasts_its_seconds(self):
        path = make_ring(Path(tempfile.mkdtemp()) / "ring.wav", "clock", seconds=16)
        with wave.open(str(path)) as ring:
            self.assertEqual((ring.getnchannels(), ring.getsampwidth(), ring.getframerate()), (1, 2, 22050))
            self.assertAlmostEqual(ring.getnframes() / 22050, 16.0, delta=0.01)

    def make(self, players):
        clock = [100.0]
        started = []

        def play(path):
            started.append(clock[0])
            return players.pop(0)

        def wait(seconds):
            clock[0] += seconds
        chime = Chime(Path(tempfile.mkdtemp()), play=play, clock=lambda: clock[0], wait=wait)
        return chime, clock, started

    def test_it_rings_without_a_break_until_its_time(self):
        player = FakePlayer()
        chime, clock, started = self.make([player])
        chime.ring(110.0)
        chime._thread.join(5)
        self.assertEqual(started, [100.0])  # one sound, not a ding every few seconds
        self.assertTrue(player.ended)  # cut off at its time
        self.assertAlmostEqual(clock[0], 110.0, delta=0.06)
        self.assertTrue(chime.path.is_file())  # made the first time

    def test_a_ring_that_runs_out_starts_again(self):
        players = [FakePlayer(lasts=40), FakePlayer()]
        chime, clock, started = self.make(players)
        chime.ring(105.0)
        chime._thread.join(5)
        self.assertEqual(len(started), 2)

    def test_stop_ends_it_at_once(self):
        import threading
        playing = threading.Event()
        player = FakePlayer()
        chime = Chime(Path(tempfile.mkdtemp()), play=lambda path: playing.set() or player)
        chime.ring(__import__("time").time() + 60)
        self.assertTrue(playing.wait(5))
        self.assertTrue(chime.stop())
        self.assertTrue(player.ended)
        chime._thread.join(5)
        self.assertFalse(chime.ringing)

    def test_a_ring_right_after_a_stop_still_rings(self):
        # Quiet for a line, then on again at once (the line couldn't be said): the stopped one, still ending, doesn't
        # take the new one with it.
        import threading
        import time
        started, players = threading.Semaphore(0), []

        def play(path):
            players.append(FakePlayer())
            started.release()
            return players[-1]
        chime = Chime(Path(tempfile.mkdtemp()), play=play)
        chime.ring(time.time() + 60)
        self.assertTrue(started.acquire(timeout=5))
        chime.stop()
        chime.ring(time.time() + 60)
        self.assertTrue(started.acquire(timeout=5))
        self.assertTrue(chime.ringing)
        self.assertTrue(players[0].ended)
        chime.stop()
        chime._thread.join(5)
        self.assertTrue(players[1].ended)
        self.assertEqual(len(players), 2)


class OnWindows(unittest.TestCase):
    """No paplay, pw-play or aplay there: Windows' own winsound plays the ring (2026-12-23). A stand-in here."""

    class FakeWinsound:
        SND_FILENAME, SND_ASYNC = 0x20000, 0x1

        def __init__(self):
            self.calls = []

        def PlaySound(self, sound, flags):
            self.calls.append((sound, flags))

    def test_it_plays_the_ring_file_until_its_end_or_a_stop(self):
        from systems import timer_chime
        path = make_ring(Path(tempfile.mkdtemp()) / "ring.wav", seconds=2.0)
        clock, sound = [100.0], self.FakeWinsound()
        playing = timer_chime.WindowsSound(path, sound=sound, clock=lambda: clock[0])
        self.assertEqual(sound.calls, [(str(path), sound.SND_FILENAME | sound.SND_ASYNC)])  # async: never waits
        self.assertIsNone(playing.poll())
        clock[0] += 2.1
        self.assertEqual(playing.poll(), 0)  # over by itself after its two seconds
        playing = timer_chime.WindowsSound(path, sound=sound, clock=lambda: clock[0])
        playing.terminate()
        playing.terminate()
        self.assertEqual(sound.calls[-1], (None, 0))  # stopped, once
        self.assertEqual(sum(1 for call in sound.calls if call == (None, 0)), 1)
        self.assertEqual(playing.poll(), 0)

    def test_windows_uses_it(self):
        from unittest import mock
        from systems import timer_chime
        path = make_ring(Path(tempfile.mkdtemp()) / "ring.wav", seconds=1.0)
        with mock.patch.object(timer_chime.os, "name", "nt"), \
                mock.patch.object(timer_chime, "WindowsSound", side_effect=lambda p: ("winsound", p)):
            self.assertEqual(Chime._play_once(path), ("winsound", path))


class ADoneTimer(unittest.TestCase):
    def setUp(self):
        self.clock, self.said = [1_800_000_000.0], []

    def keeper(self, chime=None):
        return reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", say=self.said.append,
                                        clock=lambda: self.clock[0], chime=chime)

    def done(self, keeper, seconds=60):
        keeper.handle({"op": "add", "kind": reminders.TIMER, "seconds": seconds})
        self.clock[0] += seconds
        keeper.check_once()
        return self.clock[0]

    def test_it_says_its_line_then_rings_for_15_seconds(self):
        chime = FakeChime(lambda: self.clock[0])
        keeper = self.keeper(chime)
        due = self.done(keeper)
        self.assertEqual(self.said, ["Ding ding! Your 1 minute timer is done."])
        self.assertEqual(chime.rang, [due + 15])
        self.clock[0] += 14
        self.assertTrue(keeper.sounding())
        self.clock[0] += 2
        self.assertFalse(keeper.sounding())
        self.assertEqual(keeper.handle({"op": "stop_ringing"}), {"ok": False})  # it rang its 15 seconds and stopped

    def test_stop_ends_it_early(self):
        chime = FakeChime(lambda: self.clock[0])
        keeper = self.keeper(chime)
        self.done(keeper)
        self.clock[0] += 3
        self.assertEqual(keeper.handle({"op": "stop_ringing"}), {"ok": True, "say": "Okay."})
        self.assertFalse(keeper.sounding())
        self.assertEqual(chime.stopped, 1)

    def test_cancel_the_timer_ends_it_early(self):
        keeper = self.keeper(FakeChime(lambda: self.clock[0]))
        self.done(keeper)
        self.assertEqual(keeper.handle({"op": "cancel", "kind": reminders.TIMER})["say"], "Okay.")
        self.assertEqual(keeper.handle({"op": "cancel", "kind": reminders.TIMER})["say"],
                         "There's no timer like that running.")  # as before, once nothing rings

    def test_after_15_seconds_stop_has_nothing_to_stop(self):
        keeper = self.keeper()  # no chime, as in tests: it rings without a sound
        self.done(keeper)
        self.clock[0] += 16
        self.assertEqual(keeper.handle({"op": "stop_ringing"}), {"ok": False})

    def test_an_alarm_and_a_timer_together(self):
        chime = FakeChime(lambda: self.clock[0])
        keeper = self.keeper(chime)
        keeper.handle({"op": "add", "kind": reminders.ALARM, "due": self.clock[0] + 60, "task": "wake up", "seconds": 0})
        self.done(keeper)
        self.assertEqual(keeper.handle({"op": "stop_ringing"}), {"ok": True, "say": "Okay, alarm off."})
        self.assertFalse(keeper.sounding())
        self.assertEqual(keeper.handle({"op": "stop_ringing"}), {"ok": False})

    def test_stop_is_still_nothing_with_no_timer_done(self):
        keeper = self.keeper(FakeChime(lambda: self.clock[0]))
        self.assertEqual(keeper.handle({"op": "stop_ringing"}), {"ok": False})

    def test_cancel_the_timer_stops_the_ring_not_another_timer(self):
        chime = FakeChime(lambda: self.clock[0])
        keeper = self.keeper(chime)
        keeper.handle({"op": "add", "kind": reminders.TIMER, "seconds": 300})
        self.done(keeper)
        self.assertEqual(keeper.handle({"op": "cancel", "kind": reminders.TIMER}), {"ok": True, "say": "Okay."})
        self.assertFalse(keeper.sounding())
        self.assertEqual(len(keeper.book.items()), 1)  # the 5 minute one is still going

    def test_cancel_all_timers_stops_the_ring_too(self):
        chime = FakeChime(lambda: self.clock[0])
        keeper = self.keeper(chime)
        keeper.handle({"op": "add", "kind": reminders.TIMER, "seconds": 300})
        self.done(keeper)
        self.assertEqual(keeper.handle({"op": "cancel", "kind": reminders.TIMER, "all": True})["say"], "Cancelled the timer.")
        self.assertFalse(keeper.sounding())
        self.assertEqual((chime.stopped, keeper.book.items()), (1, []))

    def test_snooze_stops_a_done_timer(self):
        keeper = self.keeper(FakeChime(lambda: self.clock[0]))
        self.done(keeper)
        self.assertEqual(keeper.handle({"op": "snooze"}), {"ok": True, "say": "Okay."})
        self.assertFalse(keeper.sounding())
        self.assertEqual(keeper.handle({"op": "snooze"})["say"], "There's no alarm going off right now.")

    def test_a_timer_cancelled_as_it_spoke_doesnt_ring(self):
        chime = FakeChime(lambda: self.clock[0])
        keeper = reminders.ReminderKeeper(
            Path(tempfile.mkdtemp()) / "r.json", clock=lambda: self.clock[0], chime=chime,
            say=lambda text: keeper.handle({"op": "cancel", "kind": reminders.TIMER}))
        self.done(keeper)
        self.assertEqual(chime.rang, [])
        self.assertFalse(keeper.sounding())


class AnAlarm(unittest.TestCase):
    """Like a timer, each time it goes off: its line, then the ring until 15 seconds after it went off; again a minute
    later, five times, until it's stopped or snoozed."""

    def setUp(self):
        self.clock, self.said = [1_800_000_000.0], []
        self.chime = FakeChime(lambda: self.clock[0])
        self.keeper = reminders.ReminderKeeper(Path(tempfile.mkdtemp()) / "r.json", say=self.said.append,
                                               clock=lambda: self.clock[0], chime=self.chime)
        self.keeper.handle({"op": "add", "kind": reminders.ALARM, "due": self.clock[0] + 60, "task": "wake up",
                            "seconds": 0})

    def goes_off(self, after=60):
        self.clock[0] += after
        return self.keeper.check_once()

    def test_it_says_its_line_then_rings_for_15_seconds(self):
        self.assertTrue(self.goes_off()[0].endswith("Time to wake up!"))
        went_off = self.clock[0]
        self.assertEqual(self.chime.rang, [went_off + 15])
        self.assertTrue(self.keeper.sounding(reminders.ALARM))
        self.clock[0] += 16
        self.assertFalse(self.keeper.sounding())

    def test_a_minute_later_it_rings_again_for_15_seconds(self):
        self.goes_off()
        went_off = self.clock[0]
        self.assertEqual(len(self.goes_off()), 1)
        self.assertEqual(self.chime.rang, [went_off + 15, went_off + 75])

    def test_stop_ends_its_ring_and_the_alarm(self):
        self.goes_off()
        self.clock[0] += 4
        self.assertEqual(self.keeper.handle({"op": "stop_ringing"}), {"ok": True, "say": "Okay, alarm off."})
        self.assertFalse(self.keeper.sounding())
        self.assertEqual(self.chime.stopped, 1)
        self.assertEqual(self.goes_off(), [])

    def test_snooze_ends_its_ring_and_it_rings_again_later(self):
        self.goes_off()
        self.clock[0] += 4
        self.assertEqual(self.keeper.handle({"op": "snooze"}), {"ok": True, "say": "Okay, 9 more minutes."})
        self.assertFalse(self.keeper.sounding())
        self.assertEqual(self.chime.stopped, 1)
        self.assertEqual(self.goes_off(), [])
        self.assertEqual(len(self.goes_off(9 * 60)), 1)
        self.assertEqual(len(self.chime.rang), 2)

    def test_turn_off_the_alarm_ends_its_ring(self):
        self.goes_off()
        self.clock[0] += 4
        self.assertEqual(self.keeper.handle({"op": "cancel", "kind": reminders.ALARM})["say"], "Okay, alarm off.")
        self.assertFalse(self.keeper.sounding())
        self.assertEqual(self.goes_off(), [])

    def test_its_last_ring_can_be_stopped_or_snoozed_then_its_gone(self):
        for _ in range(reminders.ALARM_RINGS):
            self.assertEqual(len(self.goes_off()), 1)
        self.clock[0] += 5  # its last ring is going: still an alarm going off
        self.assertEqual(len(self.keeper.book.ringing()), 1)
        self.clock[0] += 11
        self.assertEqual(self.keeper.check_once(), [])
        self.assertEqual(self.keeper.book.items(), [])  # rung out, without another line
        self.assertEqual(len(self.said), reminders.ALARM_RINGS)

    def test_snoozed_on_its_last_ring(self):
        for _ in range(reminders.ALARM_RINGS):
            self.goes_off()
        self.clock[0] += 5
        self.assertEqual(self.keeper.handle({"op": "snooze"}), {"ok": True, "say": "Okay, 9 more minutes."})
        self.assertFalse(self.keeper.sounding())
        self.assertEqual(len(self.goes_off(9 * 60)), 1)

    def test_a_line_isnt_said_over_a_ring(self):
        self.keeper._say = lambda text: (self.said.append(text), self.chime.events.append("say"))
        self.keeper.handle({"op": "add", "kind": reminders.REMINDER, "due": self.clock[0] + 65, "task": "feed the cat",
                            "connector": "to", "seconds": 0})
        self.goes_off()
        went_off = self.clock[0]
        self.goes_off(5)
        self.assertEqual(self.said[-1], "Reminder: feed the cat.")
        self.assertEqual(self.chime.events, ["say", "ring", "stop", "say", "ring"])  # quiet for it, then on again
        self.assertEqual(self.chime.rang, [went_off + 15, went_off + 15])

    def test_an_alarm_cancelled_as_it_spoke_doesnt_ring(self):
        self.keeper._say = lambda text: self.keeper.handle({"op": "cancel", "kind": reminders.ALARM})
        self.goes_off()
        self.assertEqual(self.chime.rang, [])
        self.assertFalse(self.keeper.sounding())
        self.assertEqual(self.keeper.book.items(), [])


if __name__ == "__main__":
    unittest.main()
