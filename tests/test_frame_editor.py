"""The frame editor's window (roadmap #3, 2026-12-22), driven with made-up mouse and key events on a hidden screen."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())
os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

import frame_editor as fe  # noqa: E402
from systems import pixel_frames as pf  # noqa: E402

RED = (255, 0, 0, 255)


def event(kind, **values):
    return pygame.event.Event(kind, **values)


def key(k, mod=0):
    return event(pygame.KEYDOWN, key=k, mod=mod, unicode="")


class Editor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode((1280, 800))

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()) / "sprites"
        shutil.copytree(ROOT / "sprites", self.folder)
        self.frames = pf.FrameSet.load(self.folder)
        self.editor = fe.FrameEditor(self.frames, (1280, 800))
        self.editor.select("O")
        self.editor.color = RED

    def at(self, x, y):
        e = self.editor
        return (e.offset[0] + x * e.zoom + e.zoom // 2, e.offset[1] + y * e.zoom + e.zoom // 2)

    def stroke(self, start, end, shift=False):
        if shift:
            pygame.key.set_mods(pygame.KMOD_SHIFT)
        self.editor.handle(event(pygame.MOUSEBUTTONDOWN, button=1, pos=self.at(*start)))
        self.editor.handle(event(pygame.MOUSEMOTION, pos=self.at(*end), rel=(1, 1), buttons=(1, 0, 0)))
        self.editor.handle(event(pygame.MOUSEBUTTONUP, button=1, pos=self.at(*end)))
        pygame.key.set_mods(0)

    def test_its_boxes_can_be_clicked_while_it_waits_for_them(self):
        # The live test (2026-12-24): the save box opened from a click couldn't be clicked; SDL held the mouse for
        # this window while it waited inside that click. Checked on a test display: with this, the mouse is free.
        text = (ROOT / "frame_editor.py").read_text(encoding="utf-8")
        self.assertLess(text.index('os.environ.setdefault("SDL_MOUSE_AUTO_CAPTURE", "0")'), text.index("import pygame"))

    def test_a_pencil_stroke_has_no_gaps_and_undoes(self):
        self.stroke((10, 10), (40, 12))
        image = self.frames.images["O"]
        self.assertTrue(all(image.getpixel((x, 10 + (x - 10) * 2 // 30)) == RED or
                            image.getpixel((x, 11 + (x - 10) * 2 // 30)) == RED for x in range(10, 41)))
        self.editor.handle(key(pygame.K_z, pygame.KMOD_CTRL))
        self.assertNotEqual(self.frames.images["O"].getpixel((10, 10)), RED)
        self.editor.handle(key(pygame.K_y, pygame.KMOD_CTRL))
        self.assertEqual(self.frames.images["O"].getpixel((10, 10)), RED)

    def test_a_mirrored_box_and_one_undo_for_it(self):
        self.editor.handle(key(pygame.K_r))
        self.editor.handle(key(pygame.K_m))
        self.stroke((5, 150), (30, 170))
        image = self.frames.images["O"]
        self.assertEqual((image.getpixel((5, 150)), image.getpixel((194, 150))), (RED, RED))
        self.assertNotEqual(image.getpixel((15, 160)), RED)  # an outline
        self.editor.handle(key(pygame.K_z, pygame.KMOD_CTRL))
        self.assertNotEqual(self.frames.images["O"].getpixel((5, 150)), RED)  # the whole box, not one drag step

    def test_shift_makes_a_filled_box(self):
        self.editor.handle(key(pygame.K_r))
        self.stroke((5, 150), (30, 170), shift=True)
        self.assertEqual(self.frames.images["O"].getpixel((15, 160)), RED)

    def test_right_click_picks_a_color(self):
        self.editor.handle(event(pygame.MOUSEBUTTONDOWN, button=3, pos=self.at(100, 100)))
        self.assertEqual(self.editor.color, self.frames.images["O"].getpixel((100, 100)))

    def test_keys_pick_tools_and_frames(self):
        e = self.editor
        for k, tool in ((pygame.K_e, "eraser"), (pygame.K_f, "fill"), (pygame.K_i, "picker"), (pygame.K_l, "line"),
                        (pygame.K_b, "pencil")):
            e.handle(key(k))
            self.assertEqual(e.tool, tool)
        e.handle(key(pygame.K_RIGHT))
        self.assertEqual(e.current, self.frames.names[self.frames.names.index("O") + 1])
        e.handle(key(pygame.K_d, pygame.KMOD_CTRL))
        self.assertTrue(e.current.endswith("-copy-01"))
        e.handle(key(pygame.K_DELETE))
        self.assertNotIn("copy", e.current)

    def test_closing_with_changes_asks_first_and_save_writes_them(self):
        self.stroke((10, 10), (12, 10))
        self.assertTrue(self.editor.handle(event(pygame.QUIT)))  # first close: only a warning
        self.assertIn("Unsaved", self.editor.status)
        self.editor.handle(key(pygame.K_s, pygame.KMOD_CTRL))
        self.assertFalse(self.frames.unsaved)
        self.assertEqual(pf.FrameSet.load(self.folder).images["O"].getpixel((10, 10)), RED)
        self.assertFalse(self.editor.handle(event(pygame.QUIT)))

    def test_it_draws_every_view(self):
        e = self.editor
        for toggle in ("onion", "face", "grid", "mirror"):
            e.toggles[toggle] = True
        e.playing = True
        e.draw(self.screen)
        e.handle(key(pygame.K_EQUALS))
        e.draw(self.screen)
        self.assertGreater(len(e.hits.areas), 20)

    def test_export_lines_the_frames_up(self):
        out = Path(tempfile.mkdtemp()) / "strip"
        from systems.sprite_studio import editor as studio_editor
        real = studio_editor._zenity
        studio_editor._zenity = lambda *args: str(out)
        try:
            self.editor.export()
        finally:
            studio_editor._zenity = real
        self.assertTrue(Path(str(out) + ".png").exists())


class Starting(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(fe.parse_size("32x16"), (32, 16))
        self.assertEqual(fe.parse_size("64"), (64, 64))
        with self.assertRaises(ValueError):
            fe.parse_size("0x5")

    def test_a_folder_without_frames_says_so(self):
        self.assertEqual(fe.main([tempfile.mkdtemp()]), 2)


if __name__ == "__main__":
    unittest.main()
