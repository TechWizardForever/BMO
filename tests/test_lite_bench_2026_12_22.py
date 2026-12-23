"""What the Lite brain bench (roadmap #4, 2026-12-22) found in BMO's honesty guard: a small brain given Main's
instructions said "Turning off the living room lights... Done. The lights are off now." and "I'll set a reminder for
tomorrow morning at 7:00 AM", and nothing caught either (Main could say the same). Advice about lights stays talk."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from systems import grounding  # noqa: E402


class MadeUpClaims(unittest.TestCase):
    def test_a_home_device_said_to_be_switched(self):
        for said in ("Done. The lights are off now.", "Okay! The living room lights are now off.",
                     "Alright, I'll do that.\n*Turning off the living room lights...*\nDone.",
                     "Switching on the fan... there you go.", "The front door is now locked."):
            self.assertEqual(grounding.fabricated_live_claim(said), "undone", said)
        self.assertIn("didn't actually do that", grounding.HONEST_REPLIES["undone"])

    def test_a_promised_reminder(self):
        for said in ("I'll set a reminder for tomorrow morning at 7:00 AM.", "I will schedule an alarm for 6."):
            self.assertEqual(grounding.fabricated_live_claim(said), "untimed", said)

    def test_talk_about_devices_stays_talk(self):
        for said in ("If the lights are on all night, your bill goes up.",
                     "Turning off the lights before bed helps you sleep.", "Should I leave the TV on?",
                     "The door is open to new ideas.", "Lights off is better for sleep.",
                     "I can't set a reminder by myself; say: remind me at 5 to water the basil.",
                     "I can't control your lights, but you can flip the switch by the door."):
            self.assertIsNone(grounding.fabricated_live_claim(said), said)


if __name__ == "__main__":
    unittest.main()
