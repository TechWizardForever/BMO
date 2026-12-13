"""Completions in the typing box, and the owner's own prompts as commands (2026-12-12)."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import autocomplete, saved_prompts

NAMES = {"projects": ["Heat Pump", "Greenhouse Controller"], "facts": ["intake fan", "blade gap"],
         "files": ["plan.md", "notes.md"]}


class Completions(unittest.TestCase):
    def setUp(self):
        self.commands = autocomplete.command_phrases()

    def test_bmos_own_commands_are_offered(self):
        self.assertIn("compact the chat", self.commands)
        self.assertIn("take a memo", self.commands)
        self.assertTrue(all("<" not in c and "[" not in c and not c.lower().startswith("hey bemo") for c in self.commands))
        self.assertEqual(autocomplete.suggest("compact th", commands=self.commands), "compact the chat")

    def test_names_after_the_words_that_take_them(self):
        say = lambda text: autocomplete.suggest(text, commands=self.commands, names=NAMES)
        self.assertEqual(say("switch to Gre"), "switch to Greenhouse Controller")
        self.assertEqual(say("show the history of no"), "show the history of notes.md")
        self.assertEqual(say("what changed in pl"), "what changed in plan.md")

    def test_what_was_sent_before_comes_first(self):
        said = autocomplete.suggest("list the m", commands=self.commands,
                                    history=["list the measurements over 20 volts"])
        self.assertEqual(said, "list the measurements over 20 volts")

    def test_nothing_for_too_little_or_nothing_known(self):
        self.assertEqual(autocomplete.suggest("co", commands=self.commands), "")
        self.assertEqual(autocomplete.suggest("zebra crossing", commands=self.commands), "")


class TheBox(unittest.TestCase):
    def test_tab_takes_it_and_right_at_the_end(self):
        import pygame
        from systems.typing_box import TypingBox
        box = TypingBox(lambda text: None)
        box.suggester = lambda text, history: "compact the chat" if "compact the chat".startswith(text) else ""
        box.show()
        for letter in "comp":
            box.key(0, 0, letter)
        self.assertEqual(box.suggestion(), "act the chat")
        box.key(pygame.K_TAB)
        self.assertEqual((box.text, box.suggestion()), ("compact the chat", ""))
        box._edit("comp", 4)
        box.key(pygame.K_RIGHT)
        self.assertEqual(box.text, "compact the chat")
        box._edit("comp", 2)  # mid-line: nothing shown, Right moves
        self.assertEqual(box.suggestion(), "")


class Prompts(unittest.TestCase):
    def test_saved_found_by_sound_and_kept_word_for_word(self):
        root = Path(tempfile.mkdtemp()) / "prompts"
        text = "Make a parts list from this project's notes: part, quantity, price, and where to buy it."
        path = saved_prompts.save(root, "parts list", text)
        self.assertEqual(path.name, "parts-list.md")
        self.assertEqual(saved_prompts.find(root, "parts lists"), ("parts list", text))
        self.assertIsNone(saved_prompts.find(root, "tests"))


if __name__ == "__main__":
    unittest.main()
