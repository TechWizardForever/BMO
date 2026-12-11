"""A sentence that ends inside Markdown emphasis is a whole sentence (live 2026-12-10): asked "what was the first thing
I asked you?", Main answered with the question in italics, and BMO said only "The first thing you asked was:"; the rest
was held as unfinished and Main's last unfinished words are never spoken."""
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems.turn_speech import complete_sentences, ends_in_sentence, speakable_units
from systems.voice import prepare_spoken_text


class EmphasisAtTheEnd(unittest.TestCase):
    def test_the_live_answer_is_all_spoken(self):
        answer = "The first thing you asked was:\n\n*How does a refrigerator keep food cold?*"
        units, tail = speakable_units(answer, final=True)
        self.assertEqual(tail, "")
        self.assertEqual(units[-1], "*How does a refrigerator keep food cold?*")
        self.assertEqual(prepare_spoken_text(units[-1]), "How does a refrigerator keep food cold?")

    def test_bold_and_underscores_close_a_sentence_too(self):
        self.assertEqual(complete_sentences("**Really?** Yes. _Done._ And then"),
                         (["**Really?**", "Yes.", "_Done._"], "And then"))
        self.assertEqual(speakable_units("You asked: *Why is the sky blue?*", final=True),
                         (["You asked: *Why is the sky blue?*"], ""))

    def test_it_agrees_with_the_sentence_finisher(self):
        # Main's last words are finished by the brain only when ends_in_sentence says they aren't, so both must agree.
        for text in ("*Why is the sky blue?*", "**Done.**", "Okay!_"):
            self.assertTrue(ends_in_sentence(text))
            self.assertEqual(complete_sentences(text)[1], "")

    def test_streaming_still_waits_for_the_next_character(self):
        self.assertEqual(speakable_units("It is *cold?*"), ([], "It is *cold?*"))
        self.assertEqual(speakable_units("It is *cold?* Then"), (["It is *cold?*"], "Then"))
        self.assertEqual(complete_sentences("Unfinished *thought"), ([], "Unfinished *thought"))


if __name__ == "__main__":
    unittest.main()
