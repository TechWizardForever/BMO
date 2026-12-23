"""The runner game's obstacles, rows of letters in runner_world.py, out to PNG frames for the frame editor and back
in (roadmap #3, 2026-12-22): unchanged frames change nothing, an edited one only its own lines."""
import ast
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

import code_sprites as cs  # noqa: E402
from systems import pixel_frames as pf  # noqa: E402

GRAY = (178, 176, 170, 255)   # COLORS["a"]


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()) / "runner"
        self.source = Path(tempfile.mkdtemp()) / "runner_world.py"
        shutil.copy(ROOT / "systems" / "runner_world.py", self.source)
        self.names = cs.export(self.folder, self.source)

    def art(self):
        return ast.literal_eval(cs._art_node(self.source.read_text()).value)

    def test_every_frame_goes_out_in_the_games_colors(self):
        self.assertEqual(self.names, ["block-1", "tall-1", "wide-1", "bug-1", "bug-2"])
        block = pf.FrameSet.load(self.folder).images["block-1"]
        self.assertEqual(block.size, (8, 12))
        self.assertEqual(block.getpixel((3, 0)), GRAY)
        self.assertEqual(block.getpixel((0, 0))[3], 0)

    def test_nothing_changed_writes_nothing(self):
        before = self.source.read_text()
        self.assertFalse(cs.import_(self.folder, self.source))
        self.assertEqual(self.source.read_text(), before)

    def test_written_out_the_way_its_written_by_hand(self):
        text = (ROOT / "systems" / "runner_world.py").read_text()
        node = cs._art_node(text)
        self.assertEqual(cs._source_of(ast.literal_eval(node.value)),
                         "\n".join(text.splitlines()[node.lineno - 1:node.end_lineno]))

    def test_an_edit_changes_only_its_own_lines(self):
        before = self.source.read_text().splitlines()
        frames = pf.FrameSet.load(self.folder)
        frames.before_change("block-1").putpixel((0, 0), GRAY)
        frames.save()
        self.assertTrue(cs.import_(self.folder, self.source))
        after = self.source.read_text().splitlines()
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(len(before), len(after))
        self.assertEqual(len(changed), 1)
        self.assertIn('"a..aa..."', after[changed[0]])

    def test_colors_the_game_doesnt_have_are_named(self):
        frames = pf.FrameSet.load(self.folder)
        frames.before_change("wide-1").putpixel((0, 0), (255, 0, 0, 255))
        frames.save()
        with self.assertRaises(ValueError) as caught:
            cs.import_(self.folder, self.source)
        self.assertIn("#ff0000", str(caught.exception))

    def test_a_new_frame_joins_its_obstacle(self):
        frames = pf.FrameSet.load(self.folder)
        frames.add("bug-2", copy=True, name="bug-3")
        frames.save()
        self.assertTrue(cs.import_(self.folder, self.source))
        self.assertEqual(len(self.art()["bug"]), 3)
        frames = pf.FrameSet.load(self.folder)
        frames.add("bug-3", copy=True, name="bug-9")
        frames.save()
        with self.assertRaises(ValueError):
            cs.import_(self.folder, self.source)


if __name__ == "__main__":
    unittest.main()
