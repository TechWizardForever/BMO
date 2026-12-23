"""BMO's desktop pet (roadmap #5, 2026-12-22): which frame he shows, the mouth he hears from BMO's face, his frames, and
his window cut to his outline on X11."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEMO_DATA_DIR", tempfile.mkdtemp())

import desktop_pet as dp  # noqa: E402
from systems import pet_link  # noqa: E402
from systems.adapters import pet_window  # noqa: E402

NAMES = ["idle", "blink", "talk-1", "talk-2", "talk-3", "sleep", "wave"]


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class WhichFrame(unittest.TestCase):
    def pet(self, heard=lambda: None):
        clock = Clock()
        return dp.Pet(NAMES, heard=heard, rand=lambda: 0.0, clock=clock), clock

    def test_he_sleeps_while_bmo_is_in_standby(self):
        pet, _ = self.pet(heard=lambda: 6)
        pet.bemo_running = False
        self.assertEqual(pet.frame(), "sleep")

    def test_his_mouth_follows_bmos_face(self):
        mouth = [6]
        pet, _ = self.pet(heard=lambda: mouth[0])
        self.assertEqual(pet.frame(), "talk-2")   # O
        mouth[0] = 2
        self.assertEqual(pet.frame(), "talk-3")   # AE
        mouth[0] = None
        self.assertEqual(pet.frame(), "idle")

    def test_a_click_waves_then_he_blinks_now_and_then(self):
        pet, clock = self.pet()
        pet.wave()
        self.assertEqual(pet.frame(), "wave")
        clock.now += dp.WAVE_SECONDS + 0.1
        self.assertEqual(pet.frame(), "idle")
        clock.now = pet.next_blink
        self.assertEqual(pet.frame(), "blink")
        clock.now += dp.BLINK_SECONDS + 0.01
        self.assertEqual(pet.frame(), "idle")

    def test_missing_frames_fall_back(self):
        pet = dp.Pet(["idle"], heard=lambda: 6, rand=lambda: 0.0, clock=Clock())
        self.assertEqual(pet.frame(), "idle")
        pet.bemo_running = False
        self.assertEqual(pet.frame(), "idle")


class TheMouthLink(unittest.TestCase):
    def test_the_face_writes_only_news_and_the_pet_hears_it_fresh(self):
        where = Path(tempfile.mkdtemp()) / "bemo-mouth"
        clock = Clock()
        teller = pet_link.Teller(where, clock=clock)
        teller.tell(pet_link.RESTING)
        self.assertEqual(where.read_text(), "1")
        self.assertIsNone(pet_link.heard(where))       # resting: not talking
        teller.tell(6)
        self.assertEqual(pet_link.heard(where), 6)
        where.write_text("6")
        mtime = where.stat().st_mtime
        teller.tell(6)                                  # the same mouth a moment later: nothing written
        self.assertEqual(where.stat().st_mtime, mtime)
        clock.now += 0.6
        teller.tell(6)                                  # still talking: freshened
        self.assertIsNone(pet_link.heard(where, now=where.stat().st_mtime + 2))  # BMO gone mid-word: stops

    def test_every_face_mouth_has_a_pet_mouth(self):
        for frame in range(10):
            self.assertIn(pet_link.pet_mouth(frame), ("talk-1", "talk-2", "talk-3"))

    def test_the_face_tells_the_pet(self):
        source = (ROOT / "systems" / "render.py").read_text()
        self.assertIn("self._pet_teller.tell(self.current_mouth_frame)", source)


class TheFrames(unittest.TestCase):
    def test_his_frames_are_there(self):
        from systems import pixel_frames as pf
        frames = pf.FrameSet.load(ROOT / "sprites" / "pet")
        self.assertEqual(frames.names, NAMES)
        self.assertTrue(all(frames.images[n].size == (36, 40) for n in NAMES))  # room for his bent arms (2026-12-23)

    def test_drawing_again_keeps_hand_made_changes(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import make_pet_frames
        folder = Path(tempfile.mkdtemp()) / "pet"
        make_pet_frames.main([str(folder)])
        from PIL import Image
        Image.new("RGBA", (32, 40), (255, 0, 0, 255)).save(folder / "idle.png")
        (folder / "wave.png").unlink()
        make_pet_frames.main([str(folder)])
        self.assertEqual(Image.open(folder / "idle.png").convert("RGBA").getpixel((0, 0)), (255, 0, 0, 255))
        self.assertTrue((folder / "wave.png").exists())

    def test_mask_bits(self):
        bits = pet_window.mask_bits(10, 2, lambda x, y: x in (0, 9) and y == 1)
        self.assertEqual(bits, bytes([0, 0, 0b1, 0b10]))


@unittest.skipUnless(shutil.which("xvfb-run") and shutil.which("scrot"), "needs xvfb-run and scrot")
class OnAnXScreen(unittest.TestCase):
    def test_his_window_is_cut_to_his_outline(self):
        script = Path(tempfile.mkdtemp()) / "pet_check.py"
        shot = script.with_name("shot.png")
        script.write_text(f'''
import sys, subprocess, tempfile, time
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
import desktop_pet as dp
w = dp.PetWindow(Path({str(ROOT / "sprites" / "pet")!r}), 3, Path(tempfile.mkdtemp()) / "pet.json")
w.root.geometry("+100+100")
w.show("idle")
for _ in range(6):
    w.root.update(); time.sleep(0.05)
subprocess.run(["scrot", "-o", {str(shot)!r}], check=True)
print(w.mode)
''')
        done = subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 640x480x24", sys.executable, str(script)],
                              capture_output=True, text=True, timeout=90,
                              env={**os.environ, "BEMO_DATA_DIR": tempfile.mkdtemp()})
        self.assertIn("shape", done.stdout, done.stderr[-500:])
        from PIL import Image
        image = Image.open(shot).convert("RGB")
        self.assertEqual(image.getpixel((101, 101)), (0, 0, 0))        # his rounded corner: the screen behind
        self.assertNotEqual(image.getpixel((100 + 3 * 15, 100 + 3 * 25)), (0, 0, 0))   # his body


if __name__ == "__main__":
    unittest.main()
