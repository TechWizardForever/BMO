"""Questions about a project's facts answered from the facts (2026-12-12). The
brains only see current facts, so measurements and old values were out of their reach."""
from datetime import datetime
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import fact_query

NOW = datetime(2026, 12, 12, 15, 0)


def fact(key, value, units, status, day, hour=10):
    at = datetime(2026, 12, day, hour).astimezone().isoformat()
    return {"key": key, "value": value, "units": units, "status": status, "created_at": at, "updated_at": at}


FACTS = [fact("Intake fan", "23.8", "V", "recorded", 12), fact("Intake fan", "22.1", "V", "recorded", 9),
         fact("Exhaust fan", "12", "V", "recorded", 11), fact("Exhaust fan", "11.6", "volts", "recorded", 3),
         fact("Blade gap", "20.5", "mm", "current", 12), fact("Blade gap", "19.25", "mm", "superseded", 10),
         fact("Shroud depth", "41", "mm", "current", 8), fact("Fan speed", "1200", "rpm", "current", 11),
         fact("Cabinet limit", "43", "degrees", "current", 2), fact("Motor current", "1.8", "A", "recorded", 12, 9),
         fact("Supply voltage", "24", "V", "current", 1), fact("Tip clearance", "0.75", "in", "current", 7)]


def found(said):
    query = fact_query.parse(said)
    return {f"{f['key']} {f['value']}" for f in fact_query.select(FACTS, query, NOW)} if query else None


class Questions(unittest.TestCase):
    def test_what_each_question_finds(self):
        for said, want in (
                ("list the measurements over 20 volts", {"Intake fan 23.8", "Intake fan 22.1"}),
                ("show measurements under 12 volts", {"Exhaust fan 11.6"}),
                ("which facts are in millimeters", {"Blade gap 20.5", "Shroud depth 41"}),
                ("what changed today", {"Intake fan 23.8", "Blade gap 20.5", "Motor current 1.8"}),
                ("show the old values of the blade gap", {"Blade gap 19.25"}),
                ("list measurements for the intake fan", {"Intake fan 23.8", "Intake fan 22.1"}),
                ("list facts between 20 and 50", {"Blade gap 20.5", "Shroud depth 41", "Cabinet limit 43",
                                                  "Supply voltage 24"}),
                ("show readings from yesterday", {"Exhaust fan 12"})):
            self.assertEqual(found(said), want, said)

    def test_other_sentences_are_left_for_the_brain(self):
        for said in ("what time is it", "the facts are clear", "tell me a story about fans", "how do I measure voltage",
                     "what changed in the new kernel version and why does it matter for my laptop",
                     "what changed in the code", "what changed since the last print"):
            self.assertIsNone(fact_query.parse(said), said)

    def test_what_he_says(self):
        self.assertEqual(fact_query.answer(FACTS, "list the measurements over 20 volts", NOW),
                         "2 measurements: Intake fan, 23.8 V (today); Intake fan, 22.1 V (December 9th).")
        self.assertEqual(fact_query.answer(FACTS, "list measurements over 900 volts", NOW), "No measurements match that.")
        many = [fact(f"Part {n}", str(n), "mm", "current", 5) for n in range(8)]
        self.assertTrue(fact_query.answer(many, "list the facts", NOW).endswith("; and 3 more."))


if __name__ == "__main__":
    unittest.main()
