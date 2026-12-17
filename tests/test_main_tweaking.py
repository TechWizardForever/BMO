"""Main "tweaking out" on 2026-12-14: answers ending in emoji ("...notices. 💬✨") counted as cut off, so he was told to
finish them, made up a new tail each time ("...and I've got a new game mode ready", "You've earned it.") and then said
"Sorry, I couldn't finish that last thought"; and "go to sleep" after a misheard wake word, or with more heard after it,
went to him instead of putting him to sleep."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems.turn_speech import ends_in_sentence


class EmojiEndings(unittest.TestCase):
    def test_emoji_after_the_stop_is_finished(self):
        for said in ("She's lucky to have someone who notices. 💬✨", "Good night. 🌙✨", "Stay safe. 🛑",
                     "Want to test it? 😄", "Done! 👍🏽", "*Bold.* ✨", "Beep."):
            self.assertTrue(ends_in_sentence(said), said)

    def test_really_unfinished_is_still_unfinished(self):
        for said in ("half a sen", "half a sen 😄", "👍", "", "and then the"):
            self.assertFalse(ends_in_sentence(said), said)


class NoEmoji(unittest.TestCase):
    """Owner 2026-12-14: "There should never be emojis at all"."""

    def test_taken_out(self):
        from systems.turn_speech import strip_emoji
        self.assertEqual(strip_emoji("She's lucky. 💬✨"), "She's lucky. ")
        self.assertEqual(strip_emoji("Done! 👍🏽 Next"), "Done! Next")
        self.assertEqual(strip_emoji("Rock 🎮💥 on"), "Rock on")
        self.assertEqual(strip_emoji("It is 72 °F © 2026 → ok"), "It is 72 °F © 2026 → ok")  # signs stay

    def test_every_brain_and_not_code(self):
        src = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('if piece and "".join(content_parts).count("```") % 2 == 0:\n                    piece = strip_emoji(piece)',
                      src)


class Reboot(unittest.TestCase):
    """Plain "reboot." went to Main, who play-acted a reboot (live 2026-12-14)."""

    def test_short_forms_restart_bmo(self):
        from unittest import mock
        from systems.chat import Chat
        for said, restarts in (("reboot.", True), ("Reboot", True), ("reload", True), ("restart BMO", True),
                               ("reboot yourself", True), ("restart", False), ("restart the movie", False)):
            c = Chat.__new__(Chat)
            c.supervisor = mock.Mock()
            c.speak = lambda *a, **k: None
            c._current_turn_explicit_wake = True
            handled = c._handle_supervisor_command(said)
            self.assertEqual(bool(c.supervisor.restart_bemo.called), restarts, said)
            if restarts:
                self.assertTrue(handled, said)


class FusedWakeWord(unittest.TestCase):
    """"Ybemo, go to sleep." (live 2026-12-14): the name run together with the sound before it is still the name."""

    def test_heard_as_one_word(self):
        from voice_commands import VoiceSessionGate
        gate = VoiceSessionGate(wake_aliases=("hey bemo", "bemo", "bmo"))
        for said, rest in (("Ybemo, go to sleep.", "go to sleep."), ("Abemo, play music", "play music"),
                           ("Hibemo, stop the music", "stop the music"), ("Heybemo what time is it", "what time is it")):
            self.assertEqual(gate.parse(said), (True, rest), said)
        for said in ("Nemo is a fish", "the gizmo works", "Remonk show me my movies"):
            self.assertEqual(gate.parse(said)[0], False, said)


class ToolsStayOffered(unittest.TestCase):
    """In a week, 31 of Main's 99 requests re-read his whole prompt (20 s each), half of them because his tools came
    and went between turns; the tools a brain has had stay offered in chat mode too (2026-12-15)."""

    def test_in_every_mode(self):
        src = (ROOT / "systems" / "chat.py").read_text()
        block = src[src.index("def _tool_schemas_for_active_profile"):][:9000]
        self.assertIn('where = self.project_manager.active_slug if self._project_mode() else "chat mode"', block)
        self.assertIn("allowed = allowed | offered", block)
        self.assertNotIn("        if self._project_mode():\n            # In a project the tools", block)


class GoingToSleep(unittest.TestCase):
    def setUp(self):
        from systems.chat import Chat
        self.chat = Chat
        self.asleep = lambda said: Chat._is_sleep_command(Chat._normalize_command_text(said))

    def test_heard_live(self):
        for said in ("Ybemo, go to sleep.", "go to sleep. They must be stopped.", "go to sleep."):
            self.assertTrue(self.asleep(said), said)

    def test_other_ways(self):
        for said in ("Hey BMO, go to sleep", "sleep", "time for bed. goodnight", "Bemo go to bed"):
            self.assertTrue(self.asleep(said), said)

    def test_not_sleep(self):
        for said in ("sleep. tell me a story", "I can't go to sleep", "how do I go to sleep faster",
                     "go to bed now. Thanks", "what's sleep apnea"):
            self.assertFalse(self.asleep(said), said)

    def test_wired_in(self):
        self.assertIn("if self._is_sleep_command(normalized):", (ROOT / "systems" / "chat.py").read_text())


if __name__ == "__main__":
    unittest.main()
