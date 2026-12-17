"""The music visualizer (2026-12-16, the owner's design): bouncing coloured bars in the middle of the bottom of the music
screen, each bar's height and colour following the music's loudness in its range of pitches, with a cap on each bar
that's knocked up by a peak and falls back. The bouncing notes (systems/music_screen.py) bounce on top of the bars'
highest reach (ceiling()), so the two never cross (the owner's pick of three layouts, 2026-12-16).

The levels come from what the computer is playing: the sound output's monitor (PulseAudio/PipeWire, `parec`), read in a
background thread only while the music screen is showing, and stopped a few seconds after it isn't. Nothing is recorded
or kept, and the microphone is never used. Without a monitor the bars sway gently on their own.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import threading
import time

from systems.music_screen import COLORS

BARS = 20
RATE = 22050
CHUNK = 1024  # samples per reading: about 46 ms
LOW, HIGH = 60.0, 9000.0  # Hz, the range the bars cover, spaced like the ear hears pitch
WIDTH, HEIGHT, BOTTOM = 0.62, 0.34, 0.06  # of the screen: the bars' area, and its gap above the bottom edge
IDLE_SECONDS = 3.0  # the monitor is let go this long after the screen stops asking
RISE, FALL = 0.55, 1.6  # a bar rises this share of the way at once; falls this much of full height a second
CAP_FALL = 0.9  # a cap's fall speed gained each second (it accelerates, like a bounce coming down)


def band_edges(bars: int = BARS, rate: int = RATE, chunk: int = CHUNK, low: float = LOW, high: float = HIGH):
    """FFT bin ranges [start, end) for each bar, log-spaced from low to high Hz, each at least one bin wide."""
    per_bin = rate / chunk
    edges = []
    last = max(1, int(low / per_bin))
    for k in range(1, bars + 1):
        top = int(low * (high / low) ** (k / bars) / per_bin)
        top = max(top, last + 1)
        edges.append((last, top))
        last = top
    return edges


class AudioPeaks:
    """Each bar's level, 0 to 1, from the sound the computer is playing. Started by the first levels() call, stopped
    IDLE_SECONDS after the last one."""

    def __init__(self, bars: int = BARS, *, command=None, clock=time.monotonic):
        self._bars = bars
        self._command = command
        self._clock = clock
        self._levels = [0.0] * bars
        self._lock = threading.Lock()
        self._asked = 0.0
        self._thread = None
        self._proc = None
        self._gain = 1e-3  # the loudest recent level, so quiet and loud songs both fill the bars
        self._band_gain = [1e-3] * bars  # each band's own loudest recent level
        self.available = True
        self._retry_at = 0.0  # after the monitor failed, it's tried again only after a while, not every frame

    def _monitor_command(self):
        if self._command is not None:
            return self._command
        if not shutil.which("parec"):
            return None
        return ["parec", "-d", "@DEFAULT_MONITOR@", "--format=s16le", f"--rate={RATE}", "--channels=1",
                "--latency-msec=30"]

    def levels(self) -> list[float]:
        self._asked = self._clock()
        if (self._thread is None or not self._thread.is_alive()) and self._asked >= self._retry_at:
            command = self._monitor_command()
            if command is None:
                self.available = False
                self._retry_at = self._asked + 30.0
            else:
                self.available = True
                self._thread = threading.Thread(target=self._run, args=(command,), name="bemo-music-bars", daemon=True)
                self._thread.start()
        with self._lock:
            return list(self._levels)

    def _run(self, command):
        import numpy as np
        edges = band_edges(self._bars)
        window = np.hanning(CHUNK)
        try:
            self._proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          stdin=subprocess.DEVNULL)
        except OSError:
            self.available = False
            self._retry_at = self._clock() + 30.0
            return
        try:
            need = CHUNK * 2
            while self._clock() - self._asked < IDLE_SECONDS:
                data = self._proc.stdout.read(need)
                if not data or len(data) < need:
                    self.available = False
                    self._retry_at = self._clock() + 30.0
                    break
                samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
                spectrum = np.abs(np.fft.rfft(samples * window))
                raw = [float(spectrum[a:b].mean()) if b <= len(spectrum) else 0.0 for a, b in edges]
                loudest = max(raw) if raw else 0.0
                # Follows a louder song at once and a quieter one over a few seconds, the whole and each band: music
                # has far more bass than treble, so against the loudest band alone the high bars hardly moved.
                self._gain = max(loudest, self._gain * 0.995, 1e-3)
                floor = self._gain * 0.04  # a band never scaled up past this, so near-silence stays low
                self._band_gain = [max(v, g * 0.993, floor) for v, g in zip(raw, self._band_gain)]
                with self._lock:
                    self._levels = [min(1.0, math.sqrt(v / g)) * 0.92 for v, g in zip(raw, self._band_gain)]
        finally:
            self.stop()

    def stop(self):
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass
        with self._lock:
            self._levels = [0.0] * self._bars


class Bars:
    """The bars. update() follows the music; draw() puts them on a surface of any size."""

    def __init__(self, bars: int = BARS, *, peaks: AudioPeaks | None = None):
        self._count = bars
        self.peaks = peaks or AudioPeaks(bars)
        self.heights = [0.0] * bars
        self.caps = [0.0] * bars
        self._cap_speed = [0.0] * bars
        self._t = 0.0

    def update(self, dt: float) -> None:
        dt = max(0.0, min(0.1, dt))
        self._t += dt
        levels = self.peaks.levels()
        if not self.peaks.available:  # no monitor: a gentle sway, so the screen still moves
            levels = [0.18 + 0.12 * math.sin(self._t * 2.1 + k * 0.6) for k in range(self._count)]
        for k, level in enumerate(levels[:self._count]):
            height = self.heights[k]
            height = height + (level - height) * RISE if level > height else max(level, height - FALL * dt)
            self.heights[k] = height
            if height >= self.caps[k]:  # a peak knocks the cap up
                self.caps[k], self._cap_speed[k] = height, 0.0
            else:  # and it falls back, faster and faster
                self._cap_speed[k] += CAP_FALL * dt
                self.caps[k] = max(height, self.caps[k] - self._cap_speed[k] * dt)

    @staticmethod
    def color(level: float) -> tuple:
        """A bar's colour from how loud it is: cool when quiet, hot at a peak (the notes' own colours)."""
        ramp = (4, 3, 2, 1, 0, 7)  # blue, green, yellow, orange, red-pink, pink
        return COLORS[ramp[min(len(ramp) - 1, int(max(0.0, level) * len(ramp)))]]

    def layout(self, w: int, h: int):
        """(left, top, bar width, gap, block height, blocks) of the bars' area, the middle of the bottom of w x h."""
        area_w, area_h = int(w * WIDTH), int(h * HEIGHT)
        bar_w = max(2, int(area_w / (self._count * 1.35)))
        gap = max(1, int(bar_w * 0.35))
        total = self._count * bar_w + (self._count - 1) * gap
        block = max(2, h // 96)  # the notes' pixel size: the same blocky look
        blocks = max(4, area_h // (block * 2))
        left = (w - total) // 2
        top = h - int(h * BOTTOM) - blocks * block * 2
        return left, top, bar_w, gap, block, blocks

    def ceiling(self, w: int, h: int) -> int:
        """The highest a bar or its cap can reach on a w x h screen, with a small gap: the notes bounce on it."""
        left, top, bar_w, gap, block, blocks = self.layout(w, h)
        return max(0, top - block * 2 - block * 3)

    def draw(self, surface) -> None:
        import pygame
        w, h = surface.get_size()
        left, top, bar_w, gap, block, blocks = self.layout(w, h)
        step = block * 2  # each block and the dark line under it
        bottom = top + blocks * step
        for k in range(self._count):
            x = left + k * (bar_w + gap)
            lit = int(round(self.heights[k] * blocks))
            color = self.color(self.heights[k])
            for b in range(max(1, lit)):  # always at least one block, so a quiet bar still shows
                y = bottom - (b + 1) * step
                pygame.draw.rect(surface, color, (x, y + (step - block * 1.5), bar_w, int(block * 1.5)))
            cap = min(blocks - 1, int(round(self.caps[k] * blocks)))
            cap_y = bottom - (cap + 1) * step - block
            light = tuple(min(255, c + 90) for c in color)
            pygame.draw.rect(surface, light, (x, max(top - step, cap_y), bar_w, block))
