"""The sound a done timer or an alarm going off makes (2026-12-22, the owner: "ring for 15 seconds unless canceled early",
then "it should be constant, not just a couple lame tones", and "the alarms should be like timers too"): after its line,
a ring that doesn't stop until 15 seconds after it went off, or until it's stopped, played by the desktop's sound player.
The sound is made here the first time (a short wave file), so there's nothing to download."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path

from loguru import logger

RATE = 22050
STYLES = ("clock", "bell", "tune")
STYLE = "tune"  # the ring a done timer or alarm plays: the owner's pick of three (2026-12-22)


def chime(rate: int):
    """Two soft notes, like a kitchen timer's ding-ding: BMO's own, played before a timer's or reminder's line
    (say_cli.py)."""
    import numpy as np
    notes = []
    for freq in (880.0, 1174.7):
        t = np.arange(int(rate * 0.22)) / rate
        tone = 0.25 * np.sin(2 * np.pi * freq * t) * np.exp(-6 * t)
        notes += [tone, np.zeros(int(rate * 0.06))]
    return np.concatenate(notes).astype(np.float32)


def _edges(n, rate, attack=0.004, release=0.012):
    """Soft starts and ends, so no beep clicks."""
    import numpy as np
    out = np.ones(n)
    a, r = max(1, int(rate * attack)), max(1, int(rate * release))
    out[:a], out[n - r:] = np.linspace(0, 1, a), np.linspace(1, 0, r)
    return out


def ring_cycle(style: str, rate: int = RATE):
    """One turn of a ring, about a second; played over and over it doesn't stop."""
    import numpy as np
    if style == "clock":  # a bedside alarm clock: four quick beeps, a breath, again
        t = np.arange(int(rate * 0.09)) / rate
        beep = (np.sin(2 * np.pi * 1400 * t) + 0.3 * np.sin(2 * np.pi * 4200 * t)) * _edges(len(t), rate)
        gap = np.zeros(int(rate * 0.06))
        cycle = np.concatenate([np.concatenate([beep, gap]) for _ in range(4)] + [np.zeros(int(rate * 0.34))])
    elif style == "bell":  # an electric bell: a small bell struck 18 times a second, about a second at a time
        t = np.arange(int(rate / 18)) / rate
        strike = sum(a * np.sin(2 * np.pi * 1000 * f * t) * np.exp(-d * t)
                     for f, a, d in ((1.0, 1.0, 9), (2.76, 0.5, 14), (5.40, 0.25, 22)))
        cycle = np.concatenate([np.tile(strike * _edges(len(t), rate, 0.001, 0.002), 20), np.zeros(int(rate * 0.35))])
    elif style == "tune":  # a bright little tune going up and round: C, E, G, high C, twice, a breath
        notes = []
        for _ in range(2):
            for f in (1046.5, 1318.5, 1568.0, 2093.0):
                t = np.arange(int(rate * 0.14)) / rate
                note = (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t)) * np.exp(-9 * t)
                notes.append(note * _edges(len(t), rate, 0.003, 0.02))
        cycle = np.concatenate(notes + [np.zeros(int(rate * 0.25))])
    else:
        raise ValueError(style)
    return (0.42 * cycle / np.max(np.abs(cycle))).astype(np.float32)


def make_ring(path: Path, style: str = STYLE, seconds: float = 16.0) -> Path:
    """A ring as a wave file, its turns one after another for `seconds`."""
    import numpy as np
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cycle = ring_cycle(style)
    sound = np.tile(cycle, int(np.ceil(seconds * RATE / len(cycle))))[:int(seconds * RATE)]
    pcm = (np.clip(sound, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    tmp = path.with_suffix(".part")
    with wave.open(str(tmp), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm)
    tmp.replace(path)
    return path


class WindowsSound:
    """The ring on Windows (2026-12-23): none of paplay, pw-play or aplay there, but Windows' own Python has winsound,
    which plays the wave file itself. Like a player's process: poll() is None until it's over, terminate() stops it."""

    def __init__(self, path: Path, *, sound=None, clock=time.monotonic):
        if sound is None:
            import winsound as sound
        with wave.open(str(path), "rb") as ring:
            seconds = ring.getnframes() / float(ring.getframerate())
        self._sound, self._clock, self._over = sound, clock, False
        self._ends = clock() + seconds
        sound.PlaySound(str(path), sound.SND_FILENAME | sound.SND_ASYNC)

    def poll(self):
        return 0 if self._over or self._clock() >= self._ends else None

    def terminate(self) -> None:
        if not self._over:
            self._over = True
            self._sound.PlaySound(None, 0)  # None stops what's playing


def _player() -> list[str] | None:
    for name, args in (("paplay", []), ("pw-play", []), ("aplay", ["-q"])):
        found = shutil.which(name)
        if found:
            return [found, *args]
    return None


class Chime:
    """Rings without a break until a time, or until stopped. folder holds the ring's wave file; play(path) starts it
    and returns a process (or None) with poll() and terminate(); clock and wait are for tests."""

    def __init__(self, folder: Path, *, style: str = STYLE, play=None, clock=time.time, wait=None):
        self.path = Path(folder) / f"ring-{style}.wav"
        self.style, self.clock = style, clock
        self._play = play or self._play_once
        self._wait = wait
        self._stop = threading.Event()  # the ring going now's: each ring has its own
        self._lock = threading.Lock()
        self._until = 0.0
        self._thread = None
        self._process = None

    def _going(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    @property
    def ringing(self) -> bool:
        with self._lock:
            return self._going() and self.clock() < self._until

    def ring(self, until: float) -> None:
        with self._lock:
            self._until = max(self._until, float(until))
            if self._going():
                return
            # A new one, even while a stopped one is still ending: a ring right after a stop (it was quiet for a line
            # that couldn't be said) isn't lost with it.
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._loop, args=(self._stop,), name="bemo-ring", daemon=True)
            self._thread.start()

    def stop(self) -> bool:
        """True if it was ringing."""
        with self._lock:
            was = self._going()
            self._until = 0.0
            self._stop.set()
            process, self._process = self._process, None
        self._end(process)
        return was

    @staticmethod
    def _end(process) -> None:
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:  # already finished
                pass

    def _loop(self, stop: threading.Event) -> None:
        wait = self._wait or stop.wait
        try:
            if not self.path.is_file():
                make_ring(self.path, self.style)
            while not stop.is_set() and self.clock() < self._until:
                process = self._play(self.path)
                with self._lock:
                    if self._stop is stop:
                        self._process = process
                if process is None:
                    return
                while process.poll() is None and not stop.is_set() and self.clock() < self._until:
                    wait(0.05)
                self._end(process)  # its 15 seconds are up
        except Exception:
            logger.exception("The ring couldn't play")

    @staticmethod
    def _play_once(path: Path):
        if os.name == "nt":
            return WindowsSound(path)
        player = _player()
        if not player:
            return None
        return subprocess.Popen([*player, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
