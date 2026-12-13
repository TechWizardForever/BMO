"""Words read off pictures and scanned pages, read once and kept (2026-12-12)."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("BEMO_TEST_CODE_ROOT", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))

from systems import ocr_cache

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def picture(path, lines, turned=0):
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(FONT, 28) if Path(FONT).is_file() else ImageFont.load_default()
    image = Image.new("RGB", (900, 60 + 50 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    for n, line in enumerate(lines):
        draw.text((30, 30 + n * 50), line, fill="black", font=font)
    (image.rotate(turned) if turned else image).save(path)
    return path


class TheCache(unittest.TestCase):
    def test_a_file_is_read_once(self):
        folder = Path(tempfile.mkdtemp())
        path = folder / "a.png"
        path.write_bytes(b"picture bytes")
        reader = mock.Mock(return_value="WORDS")
        self.assertEqual(ocr_cache.cached(path, folder / "project", reader), "WORDS")
        self.assertEqual(ocr_cache.cached(path, folder / "project", reader), "WORDS")
        reader.assert_called_once()
        path.write_bytes(b"other bytes")  # the same name with new contents is read again
        ocr_cache.cached(path, folder / "project", reader)
        self.assertEqual(reader.call_count, 2)
        self.assertEqual(ocr_cache.cached(path, None, reader), "WORDS")  # no project: no cache


@unittest.skipUnless(shutil.which("tesseract"), "Tesseract isn't installed here")
class Reading(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def test_a_label_a_screen_and_an_upside_down_page(self):
        for name, lines, turned in (("label.png", ["MODEL HP-5000", "SERIAL 7741-AX-29", "RATED 240 V 30 A"], 0),
                                    ("screen.png", ["Error 42: sensor timeout", "Retry in 30 seconds"], 0),
                                    ("upside.png", ["SHIP TO DORA", "WEIGHT 2 LBS", "TRACKING NUMBER 316"], 180)):
            words = ocr_cache.image_words(picture(self.folder / name, lines, turned))
            for line in lines:
                self.assertIn(line.split()[0], words, (name, words))

    def test_a_brain_that_cant_see_gets_the_words_once(self):
        from systems import project_files
        workspace = self.folder / "project" / "workspace"
        workspace.mkdir(parents=True)
        label = picture(workspace / "label.png", ["MODEL HP-5000", "SERIAL 7741-AX-29"])
        told = project_files.brief([label], workspace, sees_pictures=False)
        self.assertIn("Text read from it by OCR; a word may be wrong", told)
        self.assertIn("HP-5000", told)
        self.assertEqual(len(list((self.folder / "project" / "ocr-cache").glob("*.json"))), 1)  # kept for next time
        self.assertIn("given to you with this message", project_files.brief([label], workspace, sees_pictures=True))

    def test_a_photo_with_no_words_gives_none(self):
        from PIL import Image, ImageDraw
        image = Image.new("RGB", (600, 200), "white")
        draw = ImageDraw.Draw(image)
        for n in range(0, 600, 30):
            draw.ellipse((n, 50, n + 25, 75), fill=(n % 255, 120, 200))
        image.save(self.folder / "photo.png")
        self.assertEqual(ocr_cache.image_words(self.folder / "photo.png"), "")


if __name__ == "__main__":
    unittest.main()
