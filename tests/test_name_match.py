"""Project names said aloud (2026-12-12): Whisper's version of a name finds it, but
only a clear winner counts, and a close name never deletes or makes a project."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import name_match
from systems.projects import ProjectManager

NAMES = {"bench-scratch": "Bench Scratch", "pickle-king": "Pickle King", "weather-monitor-screen": "Weather Monitor Screen",
         "greenhouse-controller": "Greenhouse Controller", "kiln-controller": "Kiln Controller", "robot-arm": "Robot Arm",
         "esp32-thermostat": "ESP32 Thermostat", "garden-sprinklers": "Garden Sprinklers", "red-light-mask": "Red Light Mask"}


class Matching(unittest.TestCase):
    def test_whispers_versions_find_the_name(self):
        for said, slug in (("bench scratched", "bench-scratch"), ("pickle kings", "pickle-king"),
                           ("green house controller", "greenhouse-controller"), ("the weather monitor", "weather-monitor-screen"),
                           ("e s p thirty two thermostat", "esp32-thermostat"), ("esp 32 thermostat", "esp32-thermostat"),
                           ("kill controller", "kiln-controller"), ("the kiln one", "kiln-controller"),
                           ("robot arms", "robot-arm"), ("garden sprinkler", "garden-sprinklers"), ("red light", "red-light-mask")):
            self.assertEqual(name_match.best(said, NAMES), slug, said)

    def test_nothing_close_or_two_close_is_no_match(self):
        for said in ("controller", "screen", "coding", "the door", "robot vacuum", "solar panels", "main", "a new one",
                     "pickle jar", "the light"):
            self.assertIsNone(name_match.best(said, NAMES), said)

    def test_number_words_and_spelled_letters(self):
        self.assertEqual(name_match.plain("the E S P thirty two thermostat project"), "esp 32 thermostat")


class InTheProjectManager(unittest.TestCase):
    def test_find_is_forgiving_but_resolve_stays_exact(self):
        root = Path(tempfile.mkdtemp())
        pm = ProjectManager(data_root=root, projects_root=root / "projects", index_extensions=(".txt",),
                            exclude_dirs=(".git",), max_file_bytes=1000, context_char_budget=1000, retrieval_chunks=2,
                            reindex_interval_seconds=0, auto_git=False)
        pm.create_project("Pickle King")
        pm.create_project("Greenhouse Controller")
        self.assertEqual(pm.find_project("pickle kings"), "pickle-king")
        self.assertEqual(pm.find_project("green house controller"), "greenhouse-controller")
        self.assertIsNone(pm.resolve_project("pickle kings"))  # delete and create keep the exact name
        self.assertIsNone(pm.find_project("bike rack"))


if __name__ == "__main__":
    unittest.main()
