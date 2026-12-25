"""BMO's core paths that no test ran before 2026-12-22 (the coverage check that day): the brain's streamed answer,
Whisper's call, how an answer is cut into spoken pieces, changing brains, building a whole BMO, and the movie's
"Hey BMO" listener. Each is pinned to what it does now, so tidying the code around them can't change it unnoticed."""
import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import numpy as np  # noqa: E402
import speech_recognition as sr  # noqa: E402

import config  # noqa: E402
from systems import chat as chat_module  # noqa: E402
from systems.chat import Chat, State  # noqa: E402
from windows_skips import full_edition  # noqa: E402


def bare():
    c = Chat.__new__(Chat)
    c.stop_event = threading.Event()
    c.active_profile_name = config.MAIN_MODEL_PROFILE
    c.chat_history = []
    c.state = None
    c._visual_lock = threading.RLock()
    return c


class FakeClient:
    """The engine's chat API: hands back the pieces given, and keeps what it was sent."""

    def __init__(self, pieces):
        self.pieces, self.sent = pieces, None

    def chat(self, **kwargs):
        self.sent = kwargs
        return iter(self.pieces)

    def close(self):
        pass


def piece(text="", *, done=False, thinking="", tool_calls=None):
    message = {"role": "assistant", "content": text}
    if thinking:
        message["thinking"] = thinking
    if tool_calls:
        message["tool_calls"] = tool_calls
    out = {"message": message, "done": done}
    if done:
        out.update(done_reason="stop", eval_count=5, prompt_eval_count=50, eval_duration=10**9,
                   prompt_eval_duration=10**8, total_duration=2 * 10**9, load_duration=0)
    return out


class StreamedAnswer(unittest.TestCase):
    def run_round(self, pieces, tools=None, chat=None):
        c = chat or bare()
        client = FakeClient(pieces)
        # Ollama's own chat() too: an answer cut off mid-sentence is finished through it (_finish_main_sentence). It
        # went to the real brain: under Windows Python (2026-12-23) this PC's Ollama, which loaded Main and kept it, and
        # here BMO's own engine, so the test failed whenever BMO wasn't running. A stand-in finishes the sentence now.
        finish = lambda **kwargs: {"message": {"role": "assistant", "content": "and sleep well."}}  # noqa: E731
        with mock.patch.object(chat_module.ollama, "Client", lambda: client), \
                mock.patch.object(chat_module.ollama, "chat", side_effect=finish):
            result = c._stream_chat_round([{"role": "user", "content": "hi"}], tools, allow_speech=False)
        return c, client, result

    def test_a_plain_answer_comes_back_whole(self):
        c, client, (message, text, calls) = self.run_round([piece("Hello "), piece("there. "),
                                                            piece("How are you?", done=True)])
        self.assertEqual(text, "Hello there. How are you?")
        self.assertEqual(message, {"role": "assistant", "content": "Hello there. How are you?"})
        self.assertEqual(calls, [])
        self.assertTrue(client.sent["stream"])
        self.assertEqual(client.sent["model"], c.active_model)
        self.assertNotIn("tools", client.sent)

    def test_a_tool_call_comes_back_with_the_tools_sent(self):
        call = {"function": {"name": "get_weather", "arguments": {"city": "Denver"}}}
        tools = [{"type": "function", "function": {"name": "get_weather", "parameters": {}}}]
        _, client, (message, text, calls) = self.run_round([piece("", tool_calls=[call]), piece("", done=True)],
                                                           tools=tools)
        self.assertEqual(client.sent["tools"], tools)
        self.assertEqual([c["function"]["name"] for c in calls], ["get_weather"])
        self.assertEqual(text, "")

    def test_hidden_thinking_is_not_the_answer(self):
        _, _, (_, text, _) = self.run_round([piece(thinking="Let me think about cats."), piece("Cats purr."),
                                             piece("", done=True)])
        self.assertEqual(text, "Cats purr.")

    def test_no_emoji_in_the_answer(self):
        _, _, (_, text, _) = self.run_round([piece("Good night \U0001F319"), piece("", done=True)])
        self.assertNotIn("\U0001F319", text)
        self.assertEqual(text, "Good night and sleep well.")  # the cut-off sentence finished, still without one

    def test_an_answer_repeating_itself_is_stopped(self):
        c, _, (_, text, calls) = self.run_round([piece("I am BMO. ") for _ in range(400)] + [piece("", done=True)])
        self.assertEqual(c._turn_abort_reason, "runaway output")
        self.assertLess(len(text), len("I am BMO. ") * 400)
        self.assertEqual(calls, [])

    def test_a_cancelled_turn_stops_reading(self):
        c = bare()
        c._turn_cancelled = lambda: True
        _, _, (_, text, _) = self.run_round([piece("This should "), piece("not be read."), piece("", done=True)],
                                            chat=c)
        self.assertEqual(text, "")


class WhisperCall(unittest.TestCase):
    def setUp(self):
        self.c = bare()
        self.sent = []
        self.c._stt_hotwords = lambda: "Bemo"

    def hearing(self, *texts, ratio=1.0):
        def transcribe(samples, **kwargs):
            self.sent.append((len(samples), kwargs))
            return [SimpleNamespace(text=t, compression_ratio=ratio) for t in texts], None
        self.c.stt = SimpleNamespace(transcribe=transcribe)

    @staticmethod
    def audio(seconds):
        rate = int(config.STT_SAMPLE_RATE)
        return sr.AudioData((np.ones(int(rate * seconds), dtype=np.int16) * 100).tobytes(), rate, 2)

    def test_what_is_heard_comes_back_with_its_limits(self):
        self.hearing(" Hey Bemo,", " what time is it?")
        self.assertEqual(self.c._transcribe_local(self.audio(2.5)), "Hey Bemo, what time is it?")
        samples, kwargs = self.sent[0]
        self.assertEqual(samples, int(config.STT_SAMPLE_RATE * 2.5))
        self.assertEqual(kwargs["max_new_tokens"], int(min(config.STT_MAX_NEW_TOKENS_CAP,
                                                           32 + 2.5 * config.STT_MAX_TOKENS_PER_AUDIO_SECOND)))
        self.assertEqual(kwargs["beam_size"], config.STT_BEAM_SIZE)
        self.assertFalse(kwargs["condition_on_previous_text"])
        self.assertEqual(kwargs["hotwords"], "Bemo")

    def test_no_audio_or_no_words_is_nothing(self):
        self.hearing("")
        self.assertIsNone(self.c._transcribe_local(sr.AudioData(b"", int(config.STT_SAMPLE_RATE), 2)))
        self.assertIsNone(self.c._transcribe_local(self.audio(1.0)))

    def test_only_the_start_when_asked(self):
        self.hearing("Hey Bemo")
        self.c._transcribe_local(self.audio(6.0), head_seconds=2.0)
        self.assertEqual(self.sent[0][0], int(config.STT_SAMPLE_RATE * 2.0))

    def test_too_many_words_for_the_audio_is_dropped(self):
        self.hearing(" ".join(["word"] * 60))
        self.assertIsNone(self.c._transcribe_local(self.audio(1.0)))

    def test_a_runaway_repeat_is_dropped(self):
        self.hearing("thank you " * 40, ratio=9.0)
        self.assertIsNone(self.c._transcribe_local(self.audio(4.0)))

    def test_an_older_whisper_without_hotwords_still_hears(self):
        calls = []

        def transcribe(samples, **kwargs):
            calls.append(dict(kwargs))
            if "hotwords" in kwargs:
                raise TypeError("transcribe() got an unexpected keyword argument 'hotwords'")
            return [SimpleNamespace(text="hello there", compression_ratio=1.0)], None
        self.c.stt = SimpleNamespace(transcribe=transcribe)
        self.assertEqual(self.c._transcribe_local(self.audio(2.0)), "hello there")
        self.assertEqual(["hotwords" in k for k in calls], [True, False])


class SpokenPieces(unittest.TestCase):
    def test_whole_sentences_go_and_the_rest_waits(self):
        ready, rest = bare()._pop_speech_chunks("Hello there. How are you? I'm")
        self.assertEqual((ready, rest.strip()), (["Hello there.", "How are you?"], "I'm"))

    def test_a_tiny_sentence_joins_the_next(self):
        ready, rest = bare()._pop_speech_chunks("Hi. How are you today? Fine", min_words=3)
        self.assertEqual(ready, ["Hi. How are you today?"])
        self.assertEqual(rest.strip(), "Fine")

    def test_long_text_without_full_stops_splits_at_a_comma(self):
        text = "one two three four five, six seven eight nine ten eleven twelve"
        ready, rest = bare()._pop_speech_chunks(text, max_words=8)
        self.assertEqual(ready, ["one two three four five,"])
        self.assertEqual(rest.strip(), "six seven eight nine ten eleven twelve")

    def test_at_most_the_pieces_asked_for(self):
        ready, rest = bare()._pop_speech_chunks("One. Two. Three.", max_chunks=1)
        self.assertEqual(ready, ["One."])
        self.assertEqual(rest.strip(), "Two. Three.")


class ChangingBrains(unittest.TestCase):
    def setUp(self):
        self.c = c = bare()
        self.done = []
        c.state = State.READY
        c._project_brains = lambda: None
        c._confirm_specialist_switch = lambda name: self.done.append(("asked", name)) or self.answer
        c._is_model_installed = lambda model: True
        c._handoff_due = lambda name: False
        c._tidy_for_switch = lambda name: False
        c._turn_cancelled = lambda: False
        c._stop_background_warmup = lambda **k: None
        c._begin_model_switch_visual = lambda *a: self.done.append("visual on")
        c._finish_model_switch_visual = lambda ok: self.done.append(("visual off", ok))
        c._supervisor_switch_model = lambda model, **k: self.done.append(("load", model)) or self.loaded
        c._unload_ollama_model = lambda model: None
        c.speak = lambda text: self.done.append(("said", text))
        c._warm_runtime_prompt = lambda **k: None
        self.answer, self.loaded = True, True
        self.other = next(name for name in config.MODEL_PROFILES if name != config.MAIN_MODEL_PROFILE
                          and name != "heavy-coding")

    def test_an_unknown_brain(self):
        self.assertEqual(self.c._switch_profile("no-such-brain"), (False, "I don't know that model profile."))

    def test_the_brain_already_on(self):
        ok, said = self.c._switch_profile(config.MAIN_MODEL_PROFILE)
        self.assertTrue(ok)
        self.assertIn("Already using", said)
        self.assertEqual(self.done, [])

    @full_edition('switching brains')
    def test_no_means_nothing_is_loaded(self):
        self.answer = False
        self.assertEqual(self.c._switch_profile(self.other), (False, "USER_DECLINED_MODEL_SWITCH"))
        self.assertEqual(self.done, [("asked", self.other)])  # asked first, and nothing loaded after a no
        self.assertEqual(self.c.active_profile_name, config.MAIN_MODEL_PROFILE)

    @full_edition('switching brains')
    def test_yes_loads_it_then_says_so(self):
        ok, said = self.c._switch_profile(self.other)
        self.assertTrue(ok, said)
        self.assertEqual(self.c.active_profile_name, self.other)
        model = config.MODEL_PROFILES[self.other]["model"]
        self.assertEqual(self.done[0], ("asked", self.other))
        self.assertLess(self.done.index(("asked", self.other)), self.done.index(("load", model)))
        self.assertIn(("visual off", True), self.done)
        self.assertTrue(any(isinstance(d, tuple) and d[0] == "said" and "loaded and ready" in d[1] for d in self.done))

    @full_edition('switching brains')
    def test_a_brain_that_will_not_load(self):
        self.loaded = False
        ok, said = self.c._switch_profile(self.other)
        self.assertFalse(ok)
        self.assertIn("couldn't load", said)
        self.assertEqual(self.c.active_profile_name, config.MAIN_MODEL_PROFILE)
        self.assertIn(("visual off", False), self.done)


class WholeBMO(unittest.TestCase):
    def test_he_can_be_built(self):
        class Anything:
            def __getattr__(self, name):
                return lambda *a, **k: None
        assert os.path.realpath(config.DATA_ROOT) != os.path.realpath(Path.home() / ".bemo")
        # Built, not started: his run loop would load the real brain and listen, and the sky watcher goes online.
        with mock.patch.object(Chat, "run", lambda self: None), \
                mock.patch.object(Chat, "_watch_sky_alerts", lambda self: None):
            c = Chat(display_manager=Anything())
        self.assertEqual(c.active_profile_name, config.MAIN_MODEL_PROFILE)
        self.assertIsNotNone(c.voice_gate)
        self.assertFalse(c.stop_event.is_set())
        self.assertIsNone(c.tts)  # the voice loads when he first speaks


class WhoAnswered(unittest.TestCase):
    """2026-12-22: the log says which of his commands answered (a live check had to guess it from the reply's word
    count), but never what he said (replies stay out of the log, 2026-10-20)."""

    def logged(self, said, state="idle"):
        import contextlib
        import io
        sys.path.insert(0, str(ROOT / "tests"))
        import command_router
        lines = []
        with mock.patch.object(chat_module.logger, "info", lambda text, *args, **kwargs: lines.append(
                text.format(*args) if args else text)), contextlib.redirect_stderr(io.StringIO()):
            command_router.route(Chat._as_said(said), state)
        return [line for line in lines if line.startswith("LOCAL")]

    def test_the_command_that_answered_is_named(self):
        self.assertEqual(self.logged("brightness 50%"), ["LOCAL answered by _handle_brightness"])
        self.assertEqual(self.logged("rewind two minutes", "music"), ["LOCAL answered by _handle_music_command"])

    def test_a_step_of_the_order_itself(self):
        self.assertEqual(self.logged("how hot is the computer"), ["LOCAL answered by a step of the command order itself"])

    def test_nothing_for_the_brain(self):
        self.assertEqual(self.logged("tell me a joke about cats"), [])

    def test_a_name_never_words(self):
        line = self.logged("set a timer for 10 minutes")[0]
        self.assertEqual(line, "LOCAL answered by _handle_reminder_command")

    def test_every_handler_notes_its_name_and_answers_the_same(self):
        handlers = [n for n in dir(Chat) if n.startswith("_handle_") and n not in (
            "_handle_local_command", "_handle_local_command_once", "_handle_one_request")]
        self.assertGreater(len(handlers), 40)
        for name in handlers:
            self.assertTrue(hasattr(getattr(Chat, name), "__wrapped__"), name)
        c = bare()
        c._answered_by = None
        self.assertEqual(Chat._handle_brightness.__wrapped__.__name__, "_handle_brightness")


class StartingUp(unittest.TestCase):
    def test_the_microphone_level_is_checked_during_the_warm_up(self):
        # 2026-12-22: the warm-up feeds only silence to Whisper and the wake watcher, so the level check (about a
        # second of the room) runs beside it, and is done before capture is paused and he says he's ready.
        sys.path.insert(0, str(ROOT / "tests"))
        from chat_source import chat_source
        src = chat_source()
        order = ["checking.start()", "self._warm_listening()\n", "checking.join()",
                 'raise level["failed"]', "self._suspend_microphone_capture(source)\n", 'self._first_boot("listening")']
        at = [src.index(step) for step in order]
        self.assertEqual(at, sorted(at))


class MovieListener(unittest.TestCase):
    def test_nothing_playing_means_no_listener(self):
        c = bare()
        c._ducker = None
        c._keep_movie_ducked = False
        c._movie_status = None
        c._player = lambda: SimpleNamespace(status=lambda: "Paused")
        self.assertIsNone(c._movie_ducker())
        c._player = lambda: SimpleNamespace(status=lambda: "Playing")
        self.assertIsNone(c._movie_ducker())  # the status is kept for 3 seconds, so "Paused" still stands


if __name__ == "__main__":
    unittest.main()
