"""Questions about the movie library answered from the files (live 2026-12-14: Main said Twin Peaks has 29 episodes in
three seasons; the library has 48), and a list command after something misheard still works the list."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp(prefix="bemo-test-"))
ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
from systems import media
from systems.media import Video, count_question


def library():
    videos = [Video(Path(f"/v/Twin Peaks S01E0{e}.mkv"), "x", "Twin Peaks", 1, (e,)) for e in range(1, 9)]
    videos += [Video(Path(f"/v/Twin Peaks S02E{e:02d}.mkv"), "x", "Twin Peaks", 2, (e,)) for e in range(1, 23)]
    videos += [Video(Path("/v/The Adventures of Jimmy Neutron Boy Genius S00E01.mkv"), "x",
                     "The Adventures of Jimmy Neutron Boy Genius", 0, (1,)),
               Video(Path("/v/The Adventures of Jimmy Neutron Boy Genius S01E01-E02.mkv"), "x",
                     "The Adventures of Jimmy Neutron Boy Genius", 1, (1, 2)),
               Video(Path("/v/Spirited Away.mkv"), "Spirited Away")]
    return videos


class Counts(unittest.TestCase):
    def test_from_the_files(self):
        v = library()
        self.assertEqual(count_question("How many episodes are in Twin Peaks?", v),
                         "I have 30 episodes of Twin Peaks, in 2 seasons: season 1: 8, season 2: 22.")
        self.assertEqual(count_question("how many seasons does Twin Peaks have", v),
                         "I have 2 seasons of Twin Peaks: season 1: 8, season 2: 22.")
        self.assertEqual(count_question("how many episodes in season 2 of twin peaks", v),
                         "I have 22 episodes of season 2 of Twin Peaks.")
        self.assertEqual(count_question("how many episodes are in twin peaks season 1", v),
                         "I have 8 episodes of season 1 of Twin Peaks.")
        self.assertEqual(count_question("how many seasons of twin peaks are there", v),
                         "I have 2 seasons of Twin Peaks: season 1: 8, season 2: 22.")
        self.assertEqual(count_question("how many episodes of jimmy neutron do we have", v),
                         "I have 3 episodes of Jimmy Neutron, in 1 season: season 1: 2, and 1 special.")
        self.assertIn("I don't have season 9", count_question("how many episodes in season 9 of twin peaks", v))

    def test_not_ours_goes_to_the_brain(self):
        v = library()
        for said in ("How many episodes are in Breaking Bad?", "how many eggs are in a dozen", "how many movies"):
            self.assertIsNone(count_question(said, v), said)

    def test_wired_in(self):
        src = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn("counted = media.count_question(command, media.library(config.MEDIA_DIRS))", src)


class TrailingListCommand(unittest.TestCase):
    def test_the_last_sentence_works_the_list(self):
        src = (ROOT / "systems" / "chat.py").read_text()
        self.assertIn('last = re.split(r"(?<=[.!?])\\s+", str(command).strip())[-1]', src)
        from systems import library as lib
        self.assertEqual(lib.command("Scroll down."), ("down", 0))
        self.assertIsNone(lib.command("40 episodes in the season two four. Scroll down."))


if __name__ == "__main__":
    unittest.main()
