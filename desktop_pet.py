"""BMO's desktop pet (roadmap #5, 2026-12-22): a little BMO who stays on top of the desktop.

    .venv/bin/python desktop_pet.py [--scale 3] [--frames sprites/pet]

Drag him anywhere; he remembers where. Double-click opens BMO's face, and starts BMO when he's in standby. While BMO
talks, the pet's mouth moves with BMO's face (systems/pet_link.py); while BMO is in standby he sleeps; now and then he
blinks, and a click makes him wave. He comes out by himself while BMO's face is out of sight (minimized, or behind
another window on its screen), and goes when it's back, when BMO sleeps or shuts down, and when he starts
(systems/own_apps.FaceWatcher and PetKeeper, 2026-12-23). Right-click: Open BMO, or Hide the pet. His frames are sprites/pet (change them
in frame_editor.py; tools/make_pet_frames.py drew the first ones), or the pet of the character put on BMO's face in
frame_editor.py (systems/characters.pet_source). The window part for each OS is systems/adapters/pet_window.py.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from systems import pet_link  # noqa: E402

FACE_TITLE = "Bemo / WIB"     # app.py's window title
BLINK_SECONDS, WAVE_SECONDS = 0.16, 1.4
STATUS_EVERY = 2.0


class Pet:
    """Which frame to show, from what BMO is doing; no window here, so it's tested without a screen."""

    def __init__(self, names, *, heard=pet_link.heard, rand=random.random, clock=time.monotonic):
        self.names, self.heard, self.rand, self.clock = list(names), heard, rand, clock
        self.bemo_running = True
        self.wave_until = 0.0
        self.next_blink = clock() + 2.0 + 4.0 * rand()
        self.blink_until = 0.0

    def _have(self, name, fallback="idle"):
        return name if name in self.names else fallback if fallback in self.names else self.names[0]

    def wave(self) -> None:
        self.wave_until = self.clock() + WAVE_SECONDS

    def frame(self) -> str:
        now = self.clock()
        if not self.bemo_running:
            return self._have("sleep")
        mouth = self.heard()
        if mouth is not None:
            return self._have(pet_link.pet_mouth(mouth))
        if now < self.wave_until:
            return self._have("wave")
        if now >= self.next_blink:
            self.blink_until = now + BLINK_SECONDS
            self.next_blink = now + 2.5 + 4.5 * self.rand()
        return self._have("blink") if now < self.blink_until else self._have("idle")


def load_place(path: Path):
    try:
        place = json.loads(path.read_text(encoding="utf-8"))
        return int(place["x"]), int(place["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


class PetWindow:
    def __init__(self, folder: Path, scale: int, place_file: Path):
        import tkinter as tk
        from PIL import Image
        from systems.adapters import pet_window
        from systems import pixel_frames as pf

        self.tk, self.pet_window, self.place_file = tk, pet_window, place_file
        frames = pf.FrameSet.load(folder)
        if not frames.names:
            raise SystemExit(f"No pet frames in {folder}")
        self.root = tk.Tk()
        self.root.title("BMO pet")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.mode, self.helper = pet_window.see_through(self.root)
        pet_window.never_takes_the_keyboard(self.root)
        background = pet_window.KEY if self.mode == "key" else "#%02x%02x%02x" % pf.FACE_BACKGROUND[:3]
        size = max(frames.images[n].width for n in frames.names), max(frames.images[n].height for n in frames.names)
        self.width, self.height = size[0] * scale, size[1] * scale
        self.canvas = tk.Canvas(self.root, width=self.width, height=self.height, bg=background, highlightthickness=0,
                                borderwidth=0)
        self.canvas.pack()
        self.photos, self.masks = {}, {}
        for name in frames.names:
            image = frames.images[name].resize((frames.images[name].width * scale, frames.images[name].height * scale),
                                               Image.Resampling.NEAREST)
            canvas = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
            canvas.alpha_composite(image, ((self.width - image.width) // 2, self.height - image.height))
            self.photos[name] = self._photo(canvas)
            alpha = canvas.getchannel("A")
            self.masks[name] = pet_window.mask_bits(self.width, self.height,
                                                    lambda x, y, a=alpha: a.getpixel((x, y)) > 127)
        self.item = self.canvas.create_image(0, 0, anchor="nw", image=self.photos[frames.names[0]])
        self.pet = Pet(frames.names)
        self.shown = None
        self._grab, self._dragged, self._status_at = None, False, 0.0
        x, y = load_place(place_file) or (self.root.winfo_screenwidth() - self.width - 40,
                                          self.root.winfo_screenheight() - self.height - 80)
        self.root.geometry(f"{self.width}x{self.height}+{x}+{y}")
        self.menu = tk.Menu(self.root, tearoff=False)
        self.menu.add_command(label="Open BMO", command=self.open_bmo)
        self.menu.add_command(label="Hide the pet", command=self.root.destroy)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Double-Button-1>", lambda event: self.open_bmo())
        self.canvas.bind("<Button-3>", lambda event: self.menu.tk_popup(event.x_root, event.y_root))

    def _photo(self, image):
        out = io.BytesIO()
        image.save(out, "PNG")
        return self.tk.PhotoImage(data=base64.b64encode(out.getvalue()))

    def show(self, name: str) -> None:
        if name == self.shown:
            return
        self.canvas.itemconfigure(self.item, image=self.photos[name])
        if self.mode == "shape":
            self.root.update_idletasks()
            self.helper.shape(self.root.winfo_id(), self.width, self.height, self.masks[name])
        self.shown = name

    def press(self, event) -> None:
        self._grab, self._dragged = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()), False

    def drag(self, event) -> None:
        if self._grab:
            self._dragged = True
            self.root.geometry(f"+{event.x_root - self._grab[0]}+{event.y_root - self._grab[1]}")

    def release(self, event) -> None:
        if self._dragged:
            from systems import safe_files
            try:
                safe_files.write_json(self.place_file, {"x": self.root.winfo_x(), "y": self.root.winfo_y()})
            except OSError:
                pass
        else:
            self.pet.wave()
        self._grab = None

    def bemo_status(self) -> bool | None:
        import config
        from systems.supervisor import SupervisorClient, SupervisorError
        try:
            return bool(SupervisorClient(config.SUPERVISOR_SOCKET_PATH, timeout=0.5).request("status")
                        .get("bemo_running"))
        except SupervisorError:
            return None

    def open_bmo(self) -> None:
        if self.pet_window.bring_up(FACE_TITLE):
            return
        import config
        from systems.supervisor import SupervisorClient, SupervisorError
        try:
            SupervisorClient(config.SUPERVISOR_SOCKET_PATH, timeout=2).request("start_bemo", reason="pet")
            self.pet.wave()
        except SupervisorError:
            pass

    def tick(self) -> None:
        now = time.monotonic()
        if now - self._status_at >= STATUS_EVERY:
            self._status_at = now
            running = self.bemo_status()
            self.pet.bemo_running = True if running is None else running  # no Supervisor: awake, on his own
        self.show(self.pet.frame())
        self.root.after(100, self.tick)

    def run(self) -> None:
        self.root.after(50, self.tick)
        self.root.mainloop()
        if self.helper is not None and hasattr(self.helper, "close"):
            self.helper.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BMO's desktop pet")
    parser.add_argument("--frames", help="a folder of pet frames (without one: BMO's, or his face's character's)")
    parser.add_argument("--scale", type=int, default=3)
    args = parser.parse_args(argv)
    import config
    from systems import characters
    folder = Path(args.frames) if args.frames else characters.pet_source(Path(config.DATA_ROOT), ROOT / "sprites")
    # On Windows, real pixels at a whole-number scale for its own: at 125% or 150% Windows had stretched him, blurry
    # (the Windows test, 2026-12-24)
    from systems.adapters import windows_display
    windows_display.ask_for_real_pixels()
    scale = min(8, windows_display.whole_scale(max(1, min(8, args.scale))))
    PetWindow(folder, scale, Path(config.DATA_ROOT) / "pet.json").run()
    return 0


if __name__ == "__main__":
    from systems import own_apps
    raise SystemExit(main() if own_apps.one_copy(own_apps.PET) else 0)  # one pet at a time
