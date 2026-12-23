"""A little feeling in BMO's voice (2026-12-22, the owner's note): each line's mood from its words, Piper's own
settings for it, and the small pitch change; off unless BEMO_VOICE_MOOD says "pace" or "pitch"."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

import config  # noqa: E402
from systems import voice_mood as vm  # noqa: E402
from systems.piper_streaming import PiperSpeechEngine  # noqa: E402


class Moods(unittest.TestCase):
    def test_from_the_words(self):
        for text, mood in (("Whoa, you actually did it!", "excited"), ("That's the coolest thing ever.", "excited"),
                           ("Yes! Yes!", "excited"), ("I'm really sorry you're feeling down.", "sad"),
                           ("Oh no, the timer broke.", "sad"), ("Do you want to play?", "question"),
                           ("Sure, it's Canberra.", "happy"), ("We did it!", "happy"),
                           ("Your timer is set for ten minutes.", "calm"), ("", "calm")):
            self.assertEqual(vm.mood_of(text), mood, text)

    def test_settings_for_each_style(self):
        self.assertEqual(vm.settings("excited", "off"), ({}, 1.0))
        self.assertEqual(vm.settings("excited", "pace"),
                         ({"length_scale": 0.88, "noise_scale": 0.80, "noise_w_scale": 0.95}, 1.0))
        values, pitch = vm.settings("excited", "pitch")
        self.assertAlmostEqual(values["length_scale"], 0.88 * 1.10)
        self.assertEqual(pitch, 1.10)
        self.assertEqual(vm.settings("calm", "pitch"), ({}, 1.0))

    def test_repitch_keeps_the_sound_and_shortens_it(self):
        audio = np.sin(np.arange(22050) / 10).astype(np.float32)
        out = vm.repitch(audio, 1.10)
        self.assertAlmostEqual(len(out), len(audio) / 1.10, delta=2)
        self.assertEqual(out.dtype, np.float32)
        self.assertIs(vm.repitch(audio, 1.0), audio)


class FakeVoice:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, **kwargs):
        self.calls.append(kwargs)
        yield SimpleNamespace(sample_rate=22050, audio_int16_bytes=np.zeros(11000, "<i2").tobytes())


class InBMOsSpeech(unittest.TestCase):
    def engine(self):
        engine = PiperSpeechEngine.__new__(PiperSpeechEngine)
        engine.voice, engine.sample_rate, engine._synthesis_lock = FakeVoice(), 22050, threading.Lock()
        return engine

    def speak(self, style, text):
        engine, before = self.engine(), config.VOICE_MOOD
        config.VOICE_MOOD = style
        try:
            chunks = list(engine.stream(text))
        finally:
            config.VOICE_MOOD = before
        return engine.voice.calls[0], chunks

    def test_off_says_it_as_before(self):
        self.assertEqual(config.VOICE_MOOD, os.environ.get("BEMO_VOICE_MOOD", "off"))
        kwargs, chunks = self.speak("off", "Whoa, you did it!")
        self.assertEqual(kwargs, {})
        self.assertEqual(len(chunks[0].audio), 11000)

    def test_pitch_sets_piper_and_moves_the_pitch(self):
        kwargs, chunks = self.speak("pitch", "Whoa, you did it!")
        self.assertAlmostEqual(kwargs["syn_config"].length_scale, 0.88 * 1.10)
        self.assertAlmostEqual(len(chunks[0].audio), 11000 / 1.10, delta=2)

    def test_pace_only_sets_piper(self):
        kwargs, chunks = self.speak("pace", "I'm sorry, that's hard.")
        self.assertEqual(kwargs["syn_config"].length_scale, 1.15)
        self.assertEqual(len(chunks[0].audio), 11000)


if __name__ == "__main__":
    unittest.main()
