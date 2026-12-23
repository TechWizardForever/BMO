"""The voice has its own quiet threads: while BMO talks, ONNX's default spinning threads took the CPU from the brain
(2026-11-01 on the 5700U: 9.4-12 tok/s beside them, 14.5-15.8 beside 4 quiet ones)."""
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
import config


class VoiceThreadTests(unittest.TestCase):
    def fake_onnx(self, fail=False):
        calls = {}

        class Options:
            def add_session_config_entry(self, key, value):
                calls[key] = value

        def session(path, sess_options, providers):
            if fail:
                raise RuntimeError("no")
            calls["options"] = sess_options
            return "quiet"
        return types.SimpleNamespace(SessionOptions=Options, InferenceSession=session), calls

    def test_few_threads_that_do_not_spin(self):
        from systems.piper_streaming import quiet_session
        onnx, calls = self.fake_onnx()
        voice = types.SimpleNamespace(session="default")
        with mock.patch.dict(sys.modules, {"onnxruntime": onnx}):
            quiet_session(voice, "/x.onnx", 4)
        self.assertEqual(voice.session, "quiet")
        self.assertEqual(calls["options"].intra_op_num_threads, 4)
        self.assertEqual(calls["session.intra_op.allow_spinning"], "0")

    def test_a_failure_keeps_the_voice(self):
        from systems.piper_streaming import quiet_session
        onnx, _ = self.fake_onnx(fail=True)
        voice = types.SimpleNamespace(session="default")
        with mock.patch.dict(sys.modules, {"onnxruntime": onnx}):
            quiet_session(voice, "/x.onnx", 4)
        self.assertEqual(voice.session, "default")

    def test_half_the_cores_at_most_four(self):
        if not os.environ.get("BEMO_PIPER_THREADS"):
            self.assertEqual(config.PIPER_THREADS, max(1, min(4, config.HARDWARE.physical_cores // 2)))

    def test_the_engine_uses_it(self):
        src = (ROOT / "systems" / "piper_streaming.py").read_text()
        self.assertIn("quiet_session(self.voice, path, config.PIPER_THREADS)", src)


class VoiceBuiltOnce(unittest.TestCase):
    """2026-12-22: the model was loaded twice at every wake, once by PiperVoice.load and again for the quiet threads
    (1.8 s each); now only the quiet session is built, and the library's own load is the fallback."""

    def engine(self, *, without_session=None, quiet=None):
        import tempfile
        from systems import piper_streaming
        folder = Path(tempfile.mkdtemp())
        model = folder / "voice.onnx"
        model.write_bytes(b"")
        (folder / "voice.onnx.json").write_text("{}")
        loads = []

        def library_load(path, use_cuda=False):
            loads.append(path)
            return types.SimpleNamespace(session="default", config=types.SimpleNamespace(sample_rate=22050))
        bare = types.SimpleNamespace(session=None, config=types.SimpleNamespace(sample_rate=22050))
        with mock.patch("piper.PiperVoice.load", side_effect=library_load), \
                mock.patch.object(piper_streaming, "voice_without_session", without_session or (lambda p, c: bare)), \
                mock.patch.object(piper_streaming, "quiet_session",
                                  quiet or (lambda voice, path, threads: setattr(voice, "session", "quiet"))):
            made = piper_streaming.PiperSpeechEngine(model)
        return made, loads

    def test_only_the_quiet_session_is_built(self):
        made, loads = self.engine()
        self.assertEqual((made.voice.session, loads), ("quiet", []))

    def test_the_library_load_when_the_quiet_threads_fail(self):
        made, loads = self.engine(quiet=lambda voice, path, threads: None)
        self.assertEqual((made.voice.session, len(loads)), ("default", 1))

    def test_the_library_load_when_the_voice_cannot_be_made_without_it(self):
        def broken(path, config_path):
            raise RuntimeError("a newer piper")
        made, loads = self.engine(without_session=broken)
        self.assertEqual((made.voice.session, len(loads)), ("quiet", 1))

    def test_the_voice_sounds_the_same(self):
        model = Path.home() / ".bemo" / "voice" / "piper" / "en_US-bemo-best-v3.onnx"
        if not model.is_file():
            raise unittest.SkipTest("BMO's voice isn't on this computer")
        from piper import PiperVoice, SynthesisConfig
        from systems.piper_streaming import PiperSpeechEngine, quiet_session
        steady = SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0)  # no randomness, so the same model sounds the same
        old = PiperVoice.load(str(model), use_cuda=False)
        quiet_session(old, model, config.PIPER_THREADS)
        new = PiperSpeechEngine(model).voice
        for line in ("Hello! I'm BMO, and I'm loaded and ready.", "There's no movie or show on."):
            self.assertEqual(b"".join(c.audio_int16_bytes for c in new.synthesize(line, syn_config=steady)),
                             b"".join(c.audio_int16_bytes for c in old.synthesize(line, syn_config=steady)), line)


if __name__ == "__main__":
    unittest.main()
