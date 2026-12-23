"""Movie night, live 2026-11-28 (Nausicaa): "pause" heard as "Buzz" and "play the movie" as "Today the movie" got
refusals; "Hey BMO" alone got a spoken "Yeah?" that turned the microphone off as the command came; and Whisper
writing its own hint ("Bemo Thun...") over the movie woke him four times, each answered out loud."""
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems import media
from systems.chat import Chat
from chat_source import chat_source, method_source  # noqa: E402

SOURCE = chat_source()


class MisheardDuringAMovie(unittest.TestCase):
    def test_what_whisper_wrote_that_night(self):
        for said, meant in (("Buzz", "pause"), ("Buzz Buzz", "pause"), ("Paws.", "pause"), ("pose", "pause"),
                            ("Today the movie", "play"), ("Play the Movie", "play"), ("lay", "play"),
                            ("pause the move", "pause")):
            self.assertEqual(media.sounds_like_control(said), meant, said)

    def test_only_short_sentences_and_only_pause_or_play(self):
        for said in ("what is this", "I like this part", "turn it up", "stop", "Today is Friday",
                     "Please help me, Lord, you find the valley in danger"):
            self.assertIsNone(media.sounds_like_control(said), said)

    def test_tried_before_the_refusal_and_only_with_a_video_on(self):
        branch = method_source('_handle_one_request', source=SOURCE)
        branch = branch[:branch.index("        if self._handle_local_command(request):\n            return")]
        self.assertLess(branch.index("for piece in reversed(self._command_pieces(request)):"),
                        branch.index("meant = media.sounds_like_control(piece)"))
        self.assertLess(branch.index("meant = media.sounds_like_control(piece)"),
                        branch.index('logger.info("WATCHING: not a game or video command'))
        self.assertIn("if movie_on:", branch)
        self.assertIn('hint = "Sorry, I didn\'t catch that. Say pause, play or stop."', branch)  # a game has its own (2026-12-22)
        self.assertIn("hint if words <= 4 and not question", branch)
        self.assertIn('f"I\'ll answer that once the {what} is off."', branch)


class SilentWake(unittest.TestCase):
    def test_no_yeah_over_a_movie_or_game(self):
        wake = SOURCE[SOURCE.index('logger.info("Wake phrase acknowledged; one immediate follow-up command armed")'):]
        wake = wake[:wake.index("continue")]
        self.assertLess(wake.index("if self._game_or_video_open():"), wake.index("self.speak(config.VOICE_WAKE_ACKNOWLEDGEMENT)"))


class HintEcho(unittest.TestCase):
    def test_bemo_thunar_is_never_a_wake(self):
        for heard, left in (("Bemo Thun", ""), ("Bemo, Thun.", ""), ("Bemo Thunar", ""),
                            ("Bemo Thunar you find the valley in danger! Princess!", "you find the valley in danger! Princess!")):
            self.assertEqual(Chat._hint_echo(heard, {"Thunar"}), left, heard)

    def test_real_wakes_are_left_alone(self):
        for heard in ("Hey Bemo, pause.", "Bemo, open Thunar", "Bemo Thursday is my day", "pause"):
            self.assertIsNone(Chat._hint_echo(heard, {"Thunar"}), heard)
        self.assertIsNone(Chat._hint_echo("Bemo Thun", set()))  # no app hint in use: nothing to echo

    def test_checked_in_every_transcription(self):
        stt = SOURCE[SOURCE.index("        max_ratio = max((float(getattr(s, \"compression_ratio\""):]
        self.assertLess(stt.index("echo = self._hint_echo(text, extra)"), stt.index('reason = "only the hotword hint"'))


if __name__ == "__main__":
    unittest.main()
