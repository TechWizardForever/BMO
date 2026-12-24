"""Characters for the face and the pet (roadmap #3, 2026-12-23, the owner: "save multiple characters"): BMO's own is
read-only, yours are copied, renamed, deleted (kept aside), exported and imported (checked on the way in), and the face
shows the chosen one only when it has every part, else BMO's own exactly as before."""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

from PIL import Image  # noqa: E402

from systems import characters as ch  # noqa: E402
from systems import pixel_frames as pf  # noqa: E402


class Library(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.lib = ch.Library(self.data / "characters", ROOT / "sprites")

    def test_bmo_comes_first_and_has_every_part(self):
        names = [c.slug for c in self.lib.characters()]
        self.assertEqual(names, ["bmo"])
        self.assertEqual(self.lib.missing_face_parts("bmo"), [])
        self.assertEqual(len(ch.FACE_PARTS), 16)
        self.assertEqual(set(ch.RENDER_MOUTHS), {name for name, _ in ch.MOUTHS})

    def test_a_copy_of_bmo_and_a_blank_one(self):
        copy = self.lib.create("Little Beemo")
        self.assertEqual((copy.slug, copy.name, copy.face_color), ("little-beemo", "Little Beemo", ch.FACE_COLOR))
        self.assertEqual(self.lib.missing_face_parts(copy.slug), [])
        self.assertTrue((copy.pet / "idle.png").is_file())
        blank = self.lib.create("Robo", like=None)
        with Image.open(blank.face / "O.png") as mouth:   # every part at its size, nothing drawn yet
            self.assertEqual((mouth.size, mouth.getchannel("A").getbbox()), (ch.MOUTH, None))
        with Image.open(blank.pet / "idle.png") as idle:
            self.assertEqual(idle.size, ch.PET_SIZE)
        self.assertEqual(json.loads((blank.pet / "frames.json").read_text())["frames"], list(ch.PET_FRAMES))
        self.assertEqual([c.name for c in self.lib.characters()], ["BMO", "Little Beemo", "Robo"])
        self.assertEqual(self.lib.create("Robo").slug, "robo-2")
        self.assertEqual(self.lib.create("bmo").slug, "bmo-copy")    # never BMO's own slug

    def test_bmo_himself_stays_as_he_is(self):
        for change in (lambda: self.lib.rename("bmo", "X"), lambda: self.lib.delete("bmo"),
                       lambda: self.lib.set_face_color("bmo", (0, 0, 0))):
            with self.assertRaises(ValueError):
                change()

    def test_rename_color_and_delete_kept_aside(self):
        character = self.lib.create("Robo")
        self.assertEqual(self.lib.rename(character.slug, "Robo Two").name, "Robo Two")
        self.assertEqual(self.lib.set_face_color(character.slug, (300, -5, 40)).face_color, (255, 0, 40))
        aside = self.lib.delete(character.slug)
        self.assertTrue((aside / "face" / "O.png").is_file())
        self.assertEqual([c.slug for c in self.lib.characters()], ["bmo"])

    def test_names_and_slugs_are_never_paths(self):
        for bad in ("", "a/b", "<script>", "   "):
            with self.assertRaises(ValueError):
                ch.clean_name(bad)
        self.assertEqual(len(ch.clean_name("x" * 60)), 40)   # long names are cut, not refused
        self.assertIsNone(self.lib.get("../characters"))
        self.assertIsNone(self.lib.get("Robo"))

    def test_export_and_import(self):
        character = self.lib.create("Robo")
        Image.new("RGBA", ch.MOUTH, (255, 0, 0, 255)).save(character.face / "O.png")
        zipped = self.lib.export_zip(character.slug, self.data / "robo.zip")
        other = ch.Library(Path(tempfile.mkdtemp()), ROOT / "sprites")
        imported = other.import_zip(zipped)
        self.assertEqual(imported.name, "Robo")
        with Image.open(imported.face / "O.png") as mouth:
            self.assertEqual(mouth.convert("RGBA").getpixel((0, 0)), (255, 0, 0, 255))
        self.assertEqual(other.missing_face_parts(imported.slug), [])

    def zipped(self, files):
        out = Path(tempfile.mkdtemp()) / "c.zip"
        with zipfile.ZipFile(out, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        return out

    def png(self, size=(4, 4)):
        out = io.BytesIO()
        Image.new("RGBA", size).save(out, "PNG")
        return out.getvalue()

    def test_imports_that_arent_characters_are_refused_whole(self):
        info = json.dumps({"name": "Evil"})
        for files in ({"character.json": info, "../escape.png": self.png()},
                      {"character.json": info, "face/run.sh": "#!/bin/sh"},
                      {"character.json": info, "face/O.png": b"not a picture"},
                      {"character.json": info, "face/O.png": self.png((2000, 10))},
                      {"character.json": info, "face/Not_A_Part.png": self.png()},
                      {"face/O.png": self.png()},
                      {"character.json": info, "deep/face/O.png": self.png()}):
            with self.assertRaises(ValueError, msg=list(files)):
                self.lib.import_zip(self.zipped(files))
        self.assertEqual([c.slug for c in self.lib.characters()], ["bmo"])

    def test_preview_is_the_face_at_rest(self):
        image = self.lib.preview("bmo", width=320)
        self.assertEqual(image.size, (320, 180))
        self.assertEqual(image.getpixel((2, 2))[:3], ch.FACE_COLOR)


class WhatTheFaceShows(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.lib = ch.Library(self.data / "characters", ROOT / "sprites")

    def test_bmo_unless_another_is_chosen_and_whole(self):
        self.assertEqual(ch.face_sources(self.data, ROOT / "sprites"), (ROOT / "sprites", ch.FACE_COLOR, "bmo"))
        robo = self.lib.create("Robo")
        self.lib.set_face_color(robo.slug, (10, 20, 30))
        ch.choose_face(self.data, robo.slug)
        self.assertEqual(ch.face_sources(self.data, ROOT / "sprites"), (robo.face, (10, 20, 30), "robo"))
        (robo.face / "TH.png").unlink()        # a part missing: BMO's own face, not a broken one
        self.assertEqual(ch.face_sources(self.data, ROOT / "sprites")[2], "bmo")
        ch.choose_face(self.data, "nobody")
        self.assertEqual(ch.face_sources(self.data, ROOT / "sprites")[2], "bmo")

    def test_a_part_cut_short_or_left_blank_isnt_finished(self):
        robo = self.lib.create("Robo")
        self.assertEqual(self.lib.missing_face_parts(robo.slug), [])
        whole = (robo.face / "O.png").read_bytes()
        (robo.face / "O.png").write_bytes(whole[:120])     # its size reads, its pixels don't
        self.assertEqual(self.lib.missing_face_parts(robo.slug), ["O"])
        pf.blank(ch.MOUTH).save(robo.face / "O.png")        # there, at its size, but nothing drawn
        self.assertEqual(self.lib.missing_face_parts(robo.slug), ["O"])
        blank = self.lib.create("Sketchy", like=None)
        self.assertEqual(len(self.lib.missing_face_parts(blank.slug)), 16)
        ch.choose_face(self.data, blank.slug)
        self.assertEqual(ch.face_sources(self.data, ROOT / "sprites")[2], "bmo")

    def test_the_pet_is_the_face_characters_once_drawn(self):
        builtin = ROOT / "sprites"
        self.assertEqual(ch.pet_source(self.data, builtin), builtin / "pet")
        robo = self.lib.create("Robo")
        ch.choose_face(self.data, robo.slug)
        self.assertEqual(ch.pet_source(self.data, builtin), robo.pet)   # BMO's pet, copied: his own frames
        for picture in robo.pet.glob("*.png"):
            pf.blank(ch.PET_SIZE).save(picture)
        self.assertEqual(ch.pet_source(self.data, builtin), builtin / "pet")  # nothing drawn: BMO's own pet
        pf.blank(ch.PET_SIZE).save(robo.pet / "idle.png")
        (robo.pet / "wave.png").write_bytes(b"not a picture")
        self.assertEqual(ch.pet_source(self.data, builtin), builtin / "pet")  # one won't open: BMO's own pet
        (robo.face / "TH.png").unlink()
        self.assertEqual(ch.pet_source(self.data, builtin), builtin / "pet")  # not on the face: BMO's own pet


class BrokenFrames(unittest.TestCase):
    def test_a_frame_that_wont_open_stops_loading_or_is_skipped(self):
        folder = Path(tempfile.mkdtemp())
        pf.blank((4, 4)).save(folder / "a.png")
        (folder / "b.png").write_bytes(b"not a picture")
        with self.assertRaises(OSError):
            pf.FrameSet.load(folder)
        frames = pf.FrameSet.load(folder, skip_broken=True)
        self.assertEqual((frames.names, frames.broken), (["a"], ["b"]))


if __name__ == "__main__":
    unittest.main()
