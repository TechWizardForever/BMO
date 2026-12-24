"""The frame editor's frames (roadmap #3, 2026-12-22): a folder of PNGs, in order, drawn on, undone and saved whole."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from PIL import Image  # noqa: E402

from systems import pixel_frames as pf  # noqa: E402

RED, BLUE = (255, 0, 0, 255), (0, 0, 255, 255)


def folder_with(*names, size=(4, 4)):
    folder = Path(tempfile.mkdtemp())
    for name in names:
        pf.blank(size).save(folder / f"{name}.png")
    return folder


class OpeningAndSaving(unittest.TestCase):
    def test_a_folder_opens_in_name_order_or_its_own(self):
        folder = folder_with("b", "a", "c")
        (folder / "notes.txt").write_text("not a frame")
        self.assertEqual(pf.FrameSet.load(folder).names, ["a", "b", "c"])
        (folder / pf.ORDER_FILE).write_text(json.dumps({"frames": ["c", "a", "gone"], "fps": 12}))
        frames = pf.FrameSet.load(folder)
        self.assertEqual(frames.names, ["c", "a", "b"])  # its order, a missing file left out, a new one at the end
        self.assertEqual(frames.fps, 12)
        self.assertFalse(frames.unsaved)

    def test_the_faces_own_sprites_open(self):
        frames = pf.FrameSet.load(ROOT / "sprites")
        self.assertIn("Left_Eye_Open", frames.names)
        self.assertEqual(frames.images["Left_Eye_Open"].size, (80, 80))
        self.assertEqual(frames.images["O"].size, (200, 200))
        self.assertTrue(all(image.mode == "RGBA" for image in frames.images.values()))

    def test_only_changed_frames_are_written(self):
        folder = folder_with("a", "b")
        frames = pf.FrameSet.load(folder)
        pf.paint(frames.before_change("b"), 1, 1, RED)
        written = frames.save()
        self.assertEqual(written, [folder / "b.png"])  # no order of its own: no frames.json
        self.assertEqual(Image.open(folder / "b.png").convert("RGBA").getpixel((1, 1)), RED)
        self.assertFalse(frames.unsaved)
        self.assertFalse((folder / pf.ORDER_FILE).exists())

    def test_a_new_set_saves_its_frames_and_order(self):
        folder = Path(tempfile.mkdtemp()) / "pet"
        frames = pf.FrameSet.new(folder, (32, 32), count=3)
        self.assertEqual(frames.names, ["frame-01", "frame-02", "frame-03"])
        frames.save()
        self.assertEqual(sorted(p.name for p in folder.glob("*.png")), ["frame-01.png", "frame-02.png", "frame-03.png"])
        self.assertEqual(json.loads((folder / pf.ORDER_FILE).read_text())["frames"], frames.names)

    def test_a_deleted_frame_is_kept_aside_not_destroyed(self):
        folder = folder_with("a", "b")
        frames = pf.FrameSet.load(folder)
        self.assertEqual(frames.delete("a"), "b")
        self.assertIsNone(frames.delete("b"))  # the last frame stays
        frames.save()
        self.assertFalse((folder / "a.png").exists())
        self.assertTrue((folder / ".deleted" / "a.png").exists())
        self.assertEqual(pf.FrameSet.load(folder).names, ["b"])

    def test_names_are_never_paths(self):
        for bad in ("../face", "a/b", "", ".hidden", "x" * 70):
            with self.assertRaises(ValueError, msg=bad):
                pf.safe_name(bad)
        self.assertEqual(pf.safe_name("Walk 1.png"), "Walk 1")


class TheFrames(unittest.TestCase):
    def test_add_copy_move_rename(self):
        frames = pf.FrameSet.load(folder_with("a", "b"))
        pf.paint(frames.before_change("a"), 0, 0, RED)
        copy = frames.add("a", copy=True)
        self.assertEqual(frames.names, ["a", copy, "b"])
        self.assertEqual(frames.images[copy].getpixel((0, 0)), RED)
        blank = frames.add("b")
        self.assertEqual(frames.images[blank].getpixel((0, 0)), pf.CLEAR)
        frames.move(blank, -10)
        self.assertEqual(frames.names[0], blank)
        self.assertEqual(frames.rename(blank, "start"), "start")
        self.assertIn("start", frames.names)
        with self.assertRaises(ValueError):
            frames.rename("start", "a")

    def test_undo_and_redo_each_frame(self):
        frames = pf.FrameSet.load(folder_with("a", "b"))
        pf.paint(frames.before_change("a"), 0, 0, RED)
        pf.paint(frames.before_change("a"), 1, 0, BLUE)
        pf.paint(frames.before_change("b"), 2, 2, RED)
        self.assertTrue(frames.undo("a"))
        self.assertEqual(frames.images["a"].getpixel((1, 0)), pf.CLEAR)
        self.assertEqual(frames.images["a"].getpixel((0, 0)), RED)
        self.assertEqual(frames.images["b"].getpixel((2, 2)), RED)  # the other frame keeps its own steps
        self.assertTrue(frames.redo("a"))
        self.assertEqual(frames.images["a"].getpixel((1, 0)), BLUE)
        self.assertFalse(frames.redo("a"))

    def test_the_strip_has_every_frame_side_by_side(self):
        frames = pf.FrameSet.new(Path(tempfile.mkdtemp()), (3, 2), count=2)
        pf.paint(frames.before_change("frame-02"), 0, 0, RED)
        strip = frames.strip()
        self.assertEqual(strip.size, (6, 2))
        self.assertEqual(strip.getpixel((3, 0)), RED)


class TheTools(unittest.TestCase):
    def test_paint_and_mirror(self):
        image = pf.blank((5, 3))
        pf.paint(image, 1, 1, RED, mirror=True)
        self.assertEqual((image.getpixel((1, 1)), image.getpixel((3, 1))), (RED, RED))
        pf.paint(image, 2, 1, BLUE, size=3)
        self.assertEqual(image.getpixel((1, 0)), BLUE)
        pf.paint(image, -5, -5, RED)  # off the frame: nothing, no error

    def test_a_line_has_no_gaps(self):
        image = pf.blank((8, 8))
        pf.line(image, (0, 0), (7, 3), RED)
        painted = [(x, y) for y in range(8) for x in range(8) if image.getpixel((x, y)) == RED]
        self.assertEqual(len({x for x, _ in painted}), 8)  # every column from 0 to 7
        self.assertIn((0, 0), painted)
        self.assertIn((7, 3), painted)

    def test_rectangle(self):
        image = pf.blank((6, 6))
        pf.rectangle(image, (1, 1), (3, 4), RED)
        self.assertEqual(image.getpixel((1, 4)), RED)
        self.assertEqual(image.getpixel((2, 2)), pf.CLEAR)
        pf.rectangle(image, (0, 0), (1, 1), BLUE, filled=True, mirror=True)
        self.assertEqual(image.getpixel((5, 1)), BLUE)

    def test_fill_stops_at_other_colors(self):
        image = pf.blank((5, 5))
        pf.line(image, (2, 0), (2, 4), RED)
        self.assertEqual(pf.fill(image, 0, 0, BLUE), 10)  # the two columns on the left only
        self.assertEqual(image.getpixel((4, 4)), pf.CLEAR)
        self.assertEqual(pf.fill(image, 0, 0, BLUE), 0)
        self.assertEqual(pf.pick(image, 0, 0), BLUE)
        self.assertIsNone(pf.pick(image, 9, 9))

    def test_flip_and_nudge(self):
        image = pf.blank((3, 3))
        image.putpixel((0, 0), RED)
        self.assertEqual(pf.flip(image).getpixel((2, 0)), RED)
        self.assertEqual(pf.flip(image, horizontal=False).getpixel((0, 2)), RED)
        moved = pf.nudge(image, 1, 2)
        self.assertEqual((moved.getpixel((1, 2)), moved.getpixel((0, 0))), (RED, pf.CLEAR))

    def test_palette_starts_with_bmos_colors(self):
        image = pf.blank((4, 4))
        pf.rectangle(image, (0, 0), (3, 3), RED, filled=True)
        image.putpixel((0, 0), (9, 9, 9, 128))  # a half-clear edge pixel isn't a palette color
        colors = pf.palette([image])
        self.assertEqual(colors[:len(pf.BMO_COLORS)], list(pf.BMO_COLORS))
        self.assertIn(RED, colors)
        self.assertNotIn((9, 9, 9, 128), colors)

    def test_onion_and_on_face(self):
        under, image = pf.blank((2, 2)), pf.blank((2, 2))
        under.putpixel((0, 0), RED)
        image.putpixel((1, 1), BLUE)
        ghosted = pf.onion(under, image)
        self.assertLess(ghosted.getpixel((0, 0))[3], 255)
        self.assertGreater(ghosted.getpixel((0, 0))[3], 0)
        self.assertEqual(ghosted.getpixel((1, 1)), BLUE)
        face = pf.on_face(image)
        self.assertEqual(face.size, (4, 4))
        self.assertEqual(face.getpixel((0, 0)), pf.FACE_BACKGROUND)
        self.assertEqual(face.getpixel((3, 3)), BLUE)



class PickedParts(unittest.TestCase):
    """The select tool's pieces and the ellipse (2026-12-23)."""

    def test_ellipse_outline_filled_and_mirrored(self):
        image = pf.blank((9, 9))
        pf.ellipse(image, (0, 0), (8, 8), RED)
        self.assertEqual(image.getpixel((4, 0)), RED)
        self.assertEqual(image.getpixel((4, 4)), pf.CLEAR)
        pf.ellipse(image, (2, 2), (6, 6), BLUE, filled=True)
        self.assertEqual(image.getpixel((4, 4)), BLUE)
        wide = pf.blank((10, 4))
        pf.ellipse(wide, (0, 0), (2, 3), RED, filled=True, mirror=True)
        self.assertEqual(wide.getpixel((8, 2)), RED)

    def test_box_kept_on_the_frame(self):
        self.assertEqual(pf.box_of((5, 6), (1, 2), (10, 10)), (1, 2, 6, 7))
        self.assertEqual(pf.box_of((-3, -3), (20, 2), (10, 10)), (0, 0, 10, 3))
        self.assertIsNone(pf.box_of((12, 12), (15, 15), (10, 10)))

    def test_cut_copy_put_and_move(self):
        image = pf.blank((6, 6))
        pf.rectangle(image, (1, 1), (2, 2), RED, filled=True)
        piece = pf.cut_out(image, pf.box_of((1, 1), (2, 2), image.size), clear=False)
        self.assertEqual(image.getpixel((1, 1)), RED)                 # a copy leaves it
        moved = pf.cut_out(image, (1, 1, 3, 3))
        self.assertEqual(image.getpixel((1, 1)), pf.CLEAR)             # a cut doesn't
        pf.put(image, moved, (3, 3))
        self.assertEqual((image.getpixel((3, 3)), image.getpixel((4, 4))), (RED, RED))
        pf.put(image, piece, (5, 5))                                   # hanging off the edge: what fits
        self.assertEqual(image.getpixel((5, 5)), RED)
        base = pf.blank((3, 3))
        base.putpixel((1, 1), BLUE)
        pf.put(base, pf.blank((3, 3)), (0, 0))                         # see-through pixels change nothing
        self.assertEqual(base.getpixel((1, 1)), BLUE)

    def test_canvas_resize_keeps_the_picture(self):
        image = pf.blank((2, 2))
        image.putpixel((0, 0), RED)
        bigger = pf.resize_canvas(image, (6, 4))
        self.assertEqual(bigger.size, (6, 4))
        self.assertEqual(bigger.getpixel((2, 1)), RED)
        self.assertEqual(pf.resize_canvas(image, (4, 4), anchor="top-left").getpixel((0, 0)), RED)


if __name__ == "__main__":
    unittest.main()
