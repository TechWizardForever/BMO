"""The frame editor's studio (roadmap #3, 2026-12-23): characters made, named, opened, drawn on, put on BMO's face,
exported, imported and deleted through its screens; the select tool and the ellipse; the face that blinks and talks;
the color picker. Driven with made-up events on a hidden screen."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())
os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from systems import characters as ch  # noqa: E402
from systems import pixel_frames as pf  # noqa: E402
from systems.sprite_studio import app as studio_app  # noqa: E402
from systems.sprite_studio.editor import FrameEditor  # noqa: E402
from systems.sprite_studio.face_preview import FacePreview, mouths_for  # noqa: E402
from systems.sprite_studio.widgets import ColorPicker  # noqa: E402

RED = (255, 0, 0, 255)


def key(k, mod=0, text=""):
    return pygame.event.Event(pygame.KEYDOWN, key=k, mod=mod, unicode=text)


class Studio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode((1280, 800))

    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.studio = studio_app.Studio(self.data, ROOT / "sprites", (1280, 800))

    def type_name(self, words):
        self.studio.modal.entry = ""
        for letter in words:
            self.studio.handle(pygame.event.Event(pygame.TEXTINPUT, text=letter))
        self.studio.handle(key(pygame.K_RETURN))

    def test_a_new_character_named_and_opened(self):
        self.studio.new_character(like=ch.BMO)
        self.assertIsNotNone(self.studio.modal)
        self.type_name("Robo Pal")
        self.assertIsNone(self.studio.modal)
        self.assertIsInstance(self.studio.screen_, studio_app.CharacterScreen)
        self.assertEqual(self.studio.screen_.character.name, "Robo Pal")
        self.assertEqual([c.name for c in self.studio.library.characters()], ["BMO", "Robo Pal"])

    def test_a_cancelled_name_makes_nothing(self):
        self.studio.new_character(like=None)
        self.studio.handle(key(pygame.K_ESCAPE))
        self.assertEqual(len(self.studio.library.characters()), 1)

    def test_bmo_himself_isnt_drawn_on(self):
        self.studio.open_character(ch.BMO)
        self.studio.screen_.edit_face("O")
        self.assertIsInstance(self.studio.screen_, studio_app.CharacterScreen)
        self.assertIn("copy him", self.studio.status)

    def test_a_part_opened_drawn_saved_and_back(self):
        robo = self.studio.library.create("Robo")
        self.studio.open_character(robo.slug)
        self.studio.screen_.edit_face("O")
        editor = self.studio.screen_
        self.assertIsInstance(editor, FrameEditor)
        self.assertEqual((editor.current, editor.fixed), ("O", True))
        editor.color = RED
        editor.press((5, 5))
        editor.save()
        self.assertEqual(pf.FrameSet.load(robo.face).images["O"].getpixel((5, 5)), RED)
        editor.new_frame()                         # a face keeps just its parts
        self.assertEqual(len(editor.frames.names), 16)
        editor.go_back()
        self.assertIsInstance(self.studio.screen_, studio_app.CharacterScreen)

    def test_a_missing_or_broken_part_starts_blank_in_the_editor(self):
        robo = self.studio.library.create("Robo")
        (robo.face / "TH.png").unlink()
        (robo.face / "O.png").write_bytes(b"not a picture")
        self.studio.open_character(robo.slug)
        self.assertEqual(self.studio.screen_.missing, ["O", "TH"])
        self.studio.screen_.edit_face("TH")
        editor = self.studio.screen_
        self.assertEqual((len(editor.frames.names), editor.current), (16, "TH"))
        self.assertIn("Started blank", self.studio.status)
        self.assertTrue(editor.toggles["face"])                 # a face's parts are drawn on its color
        editor.color = RED
        editor.press((5, 5))
        editor.save()
        self.assertFalse((robo.face / pf.ORDER_FILE).exists())  # a face's parts go by name
        self.assertEqual(pf.FrameSet.load(robo.face).images["TH"].getpixel((5, 5)), RED)
        self.assertEqual(pf.FrameSet.load(robo.face).images["O"].size, ch.MOUTH)
        editor.go_back()
        self.assertEqual(self.studio.screen_.missing, ["O"])      # opens now, but nothing drawn in it

    def test_a_face_color_tried_cancelled_and_kept(self):
        robo = self.studio.library.create("Robo")
        self.studio.open_character(robo.slug)
        screen = self.studio.screen_
        for answer, kept in ((pygame.K_ESCAPE, ch.FACE_COLOR), (pygame.K_RETURN, None)):
            screen._start_color()
            self.assertEqual(len(screen.picking.rects(0, 0)), 2)  # a face is never see-through: no strip for it
            self.studio.draw(self.screen)
            square = screen.picking.rects(*screen.picking_at)[0]
            corner = (square.right - 1, square.top)
            screen.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=corner))
            tried = screen.preview.face_color
            self.assertNotEqual(tried, ch.FACE_COLOR)              # the face shows it at once
            screen.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=corner))
            screen.handle(key(answer))
            self.assertIsNone(screen.picking)
            self.assertIsInstance(self.studio.screen_, studio_app.CharacterScreen)
            self.assertEqual(self.studio.library.get(robo.slug).face_color, kept or tried)
            self.assertEqual(screen.preview.face_color, kept or tried)

    def test_put_on_the_face_only_when_whole(self):
        robo = self.studio.library.create("Robo")
        (robo.face / "TH.png").unlink()
        self.studio.put_on_face(robo.slug)
        self.assertEqual(ch.chosen_face(self.data), ch.BMO)
        self.assertIn("missing", self.studio.status)
        pf.blank(ch.MOUTH).save(robo.face / "TH.png")    # there, but nothing drawn: BMO's face would be empty
        self.studio.put_on_face(robo.slug)
        self.assertEqual(ch.chosen_face(self.data), ch.BMO)
        (robo.face / "TH.png").write_bytes((ROOT / "sprites" / "TH.png").read_bytes())
        self.studio.put_on_face(robo.slug)
        self.assertEqual(ch.chosen_face(self.data), robo.slug)

    def test_export_import_and_delete(self):
        robo = self.studio.library.create("Robo")
        out = self.data / "robo.zip"
        real = studio_app._zenity
        try:
            studio_app._zenity = lambda *args: str(out)
            self.studio.export(robo.slug)
            self.assertTrue(out.is_file())
            self.studio.import_()
        finally:
            studio_app._zenity = real
        self.assertEqual([c.name for c in self.studio.library.characters()], ["BMO", "Robo", "Robo"])
        ch.choose_face(self.data, robo.slug)
        self.studio.delete(robo.slug)
        self.studio.handle(key(pygame.K_RETURN))           # yes
        self.assertEqual(len(self.studio.library.characters()), 2)
        self.assertEqual(ch.chosen_face(self.data), ch.BMO)  # the face goes back to BMO
        self.assertTrue(any((self.data / "characters" / ".deleted").iterdir()))

    def test_the_export_box_says_its_type_and_starts_in_documents_on_windows(self):
        # The Windows test (2026-12-24): it opened in the home folder, its "Save as type" blank
        robo = self.studio.library.create("Robo")
        home, asked, real = self.data / "someone", [], studio_app._zenity
        (home / "Documents").mkdir(parents=True)
        try:
            studio_app._zenity = lambda *args: asked.append(args)   # cancelled
            # Windows' own Documents first (2026-12-25: moved into OneDrive, it isn't the one in the home folder)
            onedrive = home / "OneDrive" / "Documents"
            onedrive.mkdir(parents=True)
            with mock.patch.object(studio_app.Path, "home", lambda: home), \
                    mock.patch.object(studio_app, "_zenity_missing", return_value=False):   # a box, cancelled
                for name, known in (("posix", None), ("nt", None), ("nt", onedrive)):
                    with mock.patch.object(studio_app.windows_system, "documents_folder", return_value=known), \
                            mock.patch.object(studio_app.os, "name", name):
                        self.studio.export(robo.slug)
        finally:
            studio_app._zenity = real
        self.assertEqual([[arg for arg in args if arg.startswith(("--filename=", "--file-filter="))] for args in asked],
                         [[f"--filename={home / 'robo.zip'}", "--file-filter=*.zip"],
                          [f"--filename={home / 'Documents' / 'robo.zip'}", "--file-filter=*.zip"],
                          [f"--filename={onedrive / 'robo.zip'}", "--file-filter=*.zip"]])

    def test_every_screen_draws_at_any_size(self):
        robo = self.studio.library.create("Robo")
        for size in ((1024, 680), (1600, 1000)):
            screen = pygame.display.set_mode(size)
            self.studio.size = size
            self.studio.home()
            self.studio.draw(screen)
            self.studio.open_character(robo.slug)
            self.studio.screen_.preview.talk("hello")
            self.studio.draw(screen)
            self.studio.screen_.tab = "pet"
            self.studio.draw(screen)
            self.studio.screen_._start_color()
            self.studio.draw(screen)
            self.studio.screen_.edit_pet()
            self.studio.draw(screen)
            self.studio.new_character()
            self.studio.draw(screen)
            self.studio.modal = None
        pygame.display.set_mode((1280, 800))


class Selecting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1280, 800))

    def setUp(self):
        frames = pf.FrameSet.new(Path(tempfile.mkdtemp()), (10, 10), 1)
        pf.rectangle(frames.before_change("frame-01"), (1, 1), (2, 2), RED, filled=True)
        self.editor = FrameEditor(frames, (1280, 800))
        self.editor.tool = "select"

    def image(self):
        return self.editor.image()

    def test_move_a_picked_part_and_undo_it_in_one(self):
        e = self.editor
        e.press_select((1, 1))
        e.drag_select((2, 2))
        e.release_select()
        e.press_select((1, 1))                     # inside: lift and move
        e.drag_select((5, 6))
        e.release_select()
        e.put_down()
        self.assertEqual((self.image().getpixel((5, 6)), self.image().getpixel((1, 1))), (RED, pf.CLEAR))
        e.undo()
        self.assertEqual(self.image().getpixel((1, 1)), RED)

    def test_copy_paste_cut_and_clear(self):
        e = self.editor
        e.press_select((1, 1))
        e.drag_select((2, 2))
        e.release_select()
        e.copy_selection()
        e.paste()
        e.selection["at"] = (7, 7)
        e.put_down()
        self.assertEqual((self.image().getpixel((7, 7)), self.image().getpixel((1, 1))), (RED, RED))
        e.press_select((7, 7))
        e.drag_select((8, 8))
        e.release_select()
        e.copy_selection(cut=True)
        self.assertEqual(self.image().getpixel((7, 7)), pf.CLEAR)
        e.press_select((1, 1))
        e.drag_select((2, 2))
        e.release_select()
        e.handle(key(pygame.K_DELETE))
        self.assertEqual(self.image().getpixel((1, 1)), pf.CLEAR)

    def test_arrows_nudge_a_lifted_part_and_esc_puts_it_down(self):
        e = self.editor
        e.press_select((1, 1))
        e.drag_select((2, 2))
        e.release_select()
        e.press_select((1, 1))
        e.release_select()
        e.handle(key(pygame.K_RIGHT))
        e.handle(key(pygame.K_ESCAPE))
        self.assertIsNone(e.selection)
        self.assertEqual((self.image().getpixel((3, 1)), self.image().getpixel((1, 1))), (RED, pf.CLEAR))

    def test_ellipse_with_its_key(self):
        e = self.editor
        e.handle(key(pygame.K_c))
        self.assertEqual(e.tool, "ellipse")
        e.color = RED
        e.press((0, 4))
        e.drag((9, 9))
        e.release((9, 9))
        self.assertEqual(self.image().getpixel((4, 9)), RED)


class TheFaceAlive(unittest.TestCase):
    def test_mouth_shapes_for_words(self):
        self.assertEqual(mouths_for("the map"), ["TH", "AE", "Mouth_Small", "BMP", "AE", "BMP"])
        self.assertEqual(mouths_for("Row!"), ["R", "O", "QW", "Mouth_Small"])

    def test_it_blinks_and_talks(self):
        clock = [100.0]
        face = FacePreview({}, ch.FACE_COLOR, clock=lambda: clock[0])
        self.assertEqual(face.now()[:2], ("Left_Eye_Open", "Right_Eye_Open"))
        clock[0] += 2.0                                    # as BMO's face: shut a fifth of a second every four
        self.assertEqual(face.now()[:2], ("Left_Eye_Closed", "Right_Eye_Closed"))
        clock[0] += 0.21
        self.assertEqual(face.now()[0], "Left_Eye_Open")
        clock[0] += 3.9
        self.assertEqual(face.now()[0], "Left_Eye_Open")
        clock[0] += 0.2
        self.assertEqual(face.now()[0], "Left_Eye_Closed")
        face.talk("ma")
        self.assertEqual(face.now()[2], "BMP")
        clock[0] += 1.0
        self.assertEqual(face.now()[2], "Mouth_Small")    # done talking: resting


class ThePicker(unittest.TestCase):
    def test_a_color_round_trips_and_drags(self):
        picker = ColorPicker((63, 191, 174, 200))
        self.assertEqual(picker.color, (63, 191, 174, 200))
        square, hue, alpha = picker.rects(0, 0)
        picker.press((square.right - 1, square.top), 0, 0)   # full shade, full brightness
        self.assertEqual(max(picker.color[:3]), 255)
        picker.release()
        picker.press((alpha.left, alpha.centery), 0, 0)
        self.assertEqual(picker.color[3], 0)


if __name__ == "__main__":
    unittest.main()
