"""The music visualizer (2026-12-16): bouncing coloured bars in the middle of the bottom of the music screen, following
the music's peaks, with the bouncing notes passing behind them."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import music_bars as mb
from systems.music_screen import COLORS


class FakePeaks:
    def __init__(self, levels, available=True):
        self.next, self.available = levels, available

    def levels(self):
        return list(self.next)


SIGNAL = """
import math, struct, sys, time
rate, t = 22050, 0
while True:
    frame = bytearray()
    for i in range(1024):
        s = t / rate
        v = 0.6 * math.sin(2 * math.pi * 80 * s) + 0.2 * math.sin(2 * math.pi * 3000 * s)
        frame += struct.pack("<h", int(v * 25000))
        t += 1
    sys.stdout.buffer.write(frame); sys.stdout.buffer.flush()
    time.sleep(0.04)
"""


class Bands(unittest.TestCase):
    def test_spaced_like_pitch_and_never_empty(self):
        edges = mb.band_edges()
        self.assertEqual(len(edges), mb.BARS)
        for (a, b), (c, d) in zip(edges, edges[1:]):
            self.assertLess(a, b)
            self.assertEqual(b, c)
        self.assertLessEqual(edges[-1][1], mb.CHUNK // 2 + 1)
        widths = [b - a for a, b in edges]
        self.assertGreater(widths[-1], widths[0])  # wider in Hz up high, like the ear hears pitch


class TheBars(unittest.TestCase):
    def test_rise_at_once_fall_slowly_and_the_caps_bounce(self):
        peaks = FakePeaks([1.0] * mb.BARS)
        bars = mb.Bars(peaks=peaks)
        for _ in range(10):
            bars.update(0.03)
        self.assertGreater(bars.heights[0], 0.95)
        self.assertGreater(bars.caps[0], 0.95)
        peaks.next = [0.0] * mb.BARS
        bars.update(0.05)
        self.assertGreater(bars.heights[0], 0.8)  # falls, not drops
        self.assertGreaterEqual(bars.caps[0], bars.heights[0])
        for _ in range(60):
            bars.update(0.05)
        self.assertLess(bars.heights[0], 0.05)
        self.assertGreaterEqual(bars.caps[0], bars.heights[0])

    def test_colour_follows_loudness(self):
        self.assertEqual(mb.Bars.color(0.0), COLORS[4])  # blue when quiet
        self.assertEqual(mb.Bars.color(1.0), COLORS[7])  # pink at a peak
        self.assertEqual(len({mb.Bars.color(k / 10) for k in range(11)}), 6)

    def test_middle_of_the_bottom_on_any_screen(self):
        bars = mb.Bars(peaks=FakePeaks([0.5] * mb.BARS))
        for w, h in ((800, 480), (1280, 720), (1920, 1080)):
            left, top, bar_w, gap, block, blocks = bars.layout(w, h)
            total = mb.BARS * bar_w + (mb.BARS - 1) * gap
            self.assertLessEqual(abs(left - (w - total - left)), 1)  # centred
            bottom = top + blocks * block * 2
            self.assertLess(bottom, h)
            self.assertGreater(bottom, h * 0.85)
            self.assertGreater(top, h * 0.5)

    def test_without_a_monitor_they_still_move(self):
        bars = mb.Bars(peaks=FakePeaks([0.0] * mb.BARS, available=False))
        bars.update(0.05)
        first = list(bars.heights)
        for _ in range(10):
            bars.update(0.05)
        self.assertNotEqual(first, bars.heights)
        self.assertTrue(all(0.0 < h < 0.5 for h in bars.heights))

    def test_drawn_over_the_notes(self):
        import pygame
        pygame.init()
        screen = pygame.Surface((640, 360))
        screen.fill((10, 20, 30))
        bars = mb.Bars(peaks=FakePeaks([1.0] * mb.BARS))
        for _ in range(10):
            bars.update(0.03)
        bars.draw(screen)
        left, top, bar_w, gap, block, blocks = bars.layout(640, 360)
        lit = screen.get_at((left + 1, top + blocks * block * 2 - block))[:3]
        self.assertNotEqual(lit, (10, 20, 30))
        source = (ROOT / "systems" / "render.py").read_text()
        self.assertLess(source.index("self._music_notes.draw(screen)"), source.index("self._music_bars.draw(screen)"))


class NotesAboveTheBars(unittest.TestCase):
    def test_they_bounce_on_the_bars_highest_reach(self):
        from systems.music_screen import Notes, NOTES
        bars = mb.Bars(peaks=FakePeaks([1.0] * mb.BARS))
        for w, h in ((800, 480), (1280, 720)):
            floor = bars.ceiling(w, h)
            left, top, bar_w, gap, block, blocks = bars.layout(w, h)
            self.assertLess(floor, top - block * 2)  # above the highest cap
            notes = Notes(seed=4)
            for _ in range(2000):
                notes.update(0.05, w, h, floor)
                for note in notes._notes:
                    tall = len(NOTES[note["kind"]]) * notes.pixel(h, note["big"])
                    self.assertLessEqual(note["y"] + tall, floor + 0.5)
                    self.assertGreaterEqual(note["y"], -0.5)

    def test_without_bars_they_use_the_whole_screen(self):
        from systems.music_screen import Notes
        notes = Notes(seed=4)
        seen = 0
        for _ in range(3000):
            notes.update(0.05, 800, 480)
            seen = max(seen, max(n["y"] for n in notes._notes))
        self.assertGreater(seen, 480 * 0.6)

    def test_wired_in(self):
        source = (ROOT / "systems" / "render.py").read_text()
        self.assertIn("floor = self._music_bars.ceiling(screen.get_width(), screen.get_height())", source)
        self.assertIn("self._music_notes.update(dt, screen.get_width(), screen.get_height(), floor)", source)


class TheSound(unittest.TestCase):
    def test_levels_from_what_is_playing_and_let_go_after(self):
        peaks = mb.AudioPeaks(command=[sys.executable, "-c", SIGNAL])
        deadline = time.monotonic() + 10
        levels = peaks.levels()
        while time.monotonic() < deadline and max(levels) < 0.3:
            time.sleep(0.1)
            levels = peaks.levels()
        self.assertGreater(max(levels), 0.3)
        self.assertTrue(peaks.available)
        proc = peaks._proc
        peaks._asked = time.monotonic() - mb.IDLE_SECONDS - 1  # nobody has asked for a while
        peaks._thread.join(timeout=5)
        self.assertFalse(peaks._thread.is_alive())
        self.assertIsNotNone(proc.poll())  # the monitor reader stopped
        self.assertEqual(peaks._levels, [0.0] * mb.BARS)

    def test_a_missing_monitor_isnt_retried_every_frame(self):
        peaks = mb.AudioPeaks(command=["/nonexistent/parec"])
        peaks.levels()
        peaks._thread.join(timeout=5)
        self.assertFalse(peaks.available)
        first = peaks._thread
        peaks.levels()
        self.assertIs(peaks._thread, first)  # not started again for a while

    def test_only_the_output_monitor_never_the_microphone(self):
        source = (ROOT / "systems" / "music_bars.py").read_text()
        self.assertIn('"-d", "@DEFAULT_MONITOR@"', source)


if __name__ == "__main__":
    unittest.main()
