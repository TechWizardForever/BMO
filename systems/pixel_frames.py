"""Frames for BMO's pictures (roadmap #3, 2026-12-22): the face's sprites, and new sets for Lite and the desktop pet,
edited in frame_editor.py.

A frame set is a folder of PNG files, one frame each. frames.json beside them, when there is one, gives their order
and the animation's speed; without it the files are in name order. Frames may differ in size (the face's eyes are
80x80, its mouths 200x200). Everything here works on Pillow images, so it's tested without a screen; the drawing
tools change one frame in place and say which part changed.
"""
from __future__ import annotations

import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw

from systems import safe_files

ORDER_FILE = "frames.json"
CLEAR = (0, 0, 0, 0)
# BMO's own colors first in every palette: his face, its dark lines, the mouth's greens and teeth (sprites/*.png)
BMO_COLORS = ((163, 230, 202, 255), (4, 18, 22, 255), (64, 160, 120, 255), (117, 211, 150, 255),
              (185, 192, 189, 255), (255, 255, 255, 255), (27, 175, 132, 255), (90, 235, 185, 255))
FACE_BACKGROUND = BMO_COLORS[0]
UNDO_STEPS = 100
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}")


def safe_name(name: str) -> str:
    """A frame's file name without .png: letters, digits, spaces, _ . -, never a path."""
    name = str(name or "").strip()
    if name.lower().endswith(".png"):
        name = name[:-4]
    if not _NAME.fullmatch(name) or name in (".", ".."):
        raise ValueError(f"not a frame name: {name!r}")
    return name


def blank(size: tuple[int, int]) -> Image.Image:
    return Image.new("RGBA", (max(1, int(size[0])), max(1, int(size[1]))), CLEAR)


class History:
    """Undo and redo for each frame: whole snapshots (a 200x200 frame is 160 KB), the last UNDO_STEPS kept."""

    def __init__(self, steps: int = UNDO_STEPS):
        self.steps = steps
        self._undo: dict[str, list[Image.Image]] = {}
        self._redo: dict[str, list[Image.Image]] = {}

    def keep(self, name: str, image: Image.Image) -> None:
        """Before a change: the frame as it is now."""
        stack = self._undo.setdefault(name, [])
        stack.append(image.copy())
        del stack[:-self.steps]
        self._redo.pop(name, None)

    def undo(self, name: str, current: Image.Image) -> Image.Image | None:
        if not self._undo.get(name):
            return None
        self._redo.setdefault(name, []).append(current.copy())
        return self._undo[name].pop()

    def redo(self, name: str, current: Image.Image) -> Image.Image | None:
        if not self._redo.get(name):
            return None
        self._undo.setdefault(name, []).append(current.copy())
        return self._redo[name].pop()

    def rename(self, old: str, new: str) -> None:
        for stacks in (self._undo, self._redo):
            if old in stacks:
                stacks[new] = stacks.pop(old)

    def forget(self, name: str) -> None:
        self._undo.pop(name, None)
        self._redo.pop(name, None)


@dataclass
class FrameSet:
    folder: Path
    names: list[str] = field(default_factory=list)
    images: dict[str, Image.Image] = field(default_factory=dict)
    fps: float = 8.0
    changed: set[str] = field(default_factory=set)
    removed: set[str] = field(default_factory=set)
    order_changed: bool = False
    history: History = field(default_factory=History)
    broken: list[str] = field(default_factory=list)  # pictures load(skip_broken=True) couldn't open

    # --- opening and saving -------------------------------------------------------------------------------------

    @classmethod
    def load(cls, folder: str | Path, *, skip_broken: bool = False) -> "FrameSet":
        """The folder's PNGs in frames.json's order. A picture that won't open (cut short, not a PNG) stops it, or with
        `skip_broken` is left out and named in .broken."""
        folder = Path(folder).expanduser()
        files = {p.stem: p for p in sorted(folder.glob("*.png")) if p.is_file()}
        names, fps = sorted(files), 8.0
        try:
            saved = json.loads((folder / ORDER_FILE).read_text(encoding="utf-8"))
            listed = [n for n in saved.get("frames", []) if n in files]
            names = listed + [n for n in names if n not in listed]  # new files at the end
            fps = float(saved.get("fps", fps))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        images, broken = {}, []
        for name in names:
            try:
                with Image.open(files[name]) as image:
                    images[name] = image.convert("RGBA")
            except (OSError, ValueError, Image.DecompressionBombError):
                if not skip_broken:
                    raise
                broken.append(name)
        return cls(folder=folder, names=[n for n in names if n in images], images=images,
                   fps=max(1.0, min(60.0, fps)), broken=broken)

    @classmethod
    def new(cls, folder: str | Path, size: tuple[int, int], count: int = 1) -> "FrameSet":
        frames = cls(folder=Path(folder).expanduser())
        for _ in range(max(1, int(count))):
            frames.add(size=size)
        frames.order_changed = True
        return frames

    @property
    def unsaved(self) -> bool:
        return bool(self.changed or self.removed or self.order_changed)

    def save(self) -> list[Path]:
        """The changed frames, each whole or not at all; frames.json when the order or speed was set here. Frames
        deleted here are moved to the folder's .deleted, not destroyed."""
        self.folder.mkdir(parents=True, exist_ok=True)
        written = []
        for name in self.names:
            if name in self.changed:
                out = io.BytesIO()
                self.images[name].save(out, "PNG")
                path = self.folder / f"{name}.png"
                safe_files.write_bytes(path, out.getvalue())
                written.append(path)
        for name in sorted(self.removed - set(self.names)):
            path = self.folder / f"{name}.png"
            if path.exists():
                (self.folder / ".deleted").mkdir(exist_ok=True)
                path.replace(self.folder / ".deleted" / path.name)
        if self.order_changed or (self.folder / ORDER_FILE).exists():
            path = self.folder / ORDER_FILE
            safe_files.write_json(path, {"frames": list(self.names), "fps": self.fps})
            written.append(path)
        self.changed.clear()
        self.removed.clear()
        self.order_changed = False
        return written

    def strip(self) -> Image.Image:
        """Every frame side by side, bottoms lined up: one picture for Lite and the pet to cut up again."""
        width = sum(self.images[n].width for n in self.names)
        height = max((self.images[n].height for n in self.names), default=1)
        out = blank((max(1, width), height))
        x = 0
        for name in self.names:
            image = self.images[name]
            out.alpha_composite(image, (x, height - image.height))
            x += image.width
        return out

    # --- the frames themselves --------------------------------------------------------------------------------

    def _free_name(self, base: str = "frame") -> str:
        taken = set(self.names) | self.removed
        number = 1
        while f"{base}-{number:02d}" in taken:
            number += 1
        return f"{base}-{number:02d}"

    def add(self, after: str | None = None, *, size: tuple[int, int] | None = None, copy: bool = False,
            name: str | None = None) -> str:
        """A blank frame (or a copy of `after`) placed after `after`, or at the end."""
        source = self.images.get(after) if after else None
        if copy and source is not None:
            image = source.copy()
        else:
            if size is None:
                size = source.size if source is not None else (32, 32)
            image = blank(size)
        new = safe_name(name) if name else self._free_name(f"{after}-copy" if copy and after else "frame")
        if new in self.names:
            raise ValueError(f"there's already a frame called {new}")
        index = self.names.index(after) + 1 if after in self.names else len(self.names)
        self.names.insert(index, new)
        self.images[new] = image
        self.changed.add(new)
        self.removed.discard(new)
        self.order_changed = True
        return new

    def delete(self, name: str) -> str | None:
        """Gone from the set (kept in .deleted when saved); returns the frame to show next."""
        if name not in self.names or len(self.names) == 1:
            return None
        index = self.names.index(name)
        self.names.remove(name)
        self.images.pop(name, None)
        self.changed.discard(name)
        self.removed.add(name)
        self.history.forget(name)
        self.order_changed = True
        return self.names[min(index, len(self.names) - 1)]

    def move(self, name: str, step: int) -> None:
        index = self.names.index(name)
        to = max(0, min(len(self.names) - 1, index + step))
        if to != index:
            self.names.insert(to, self.names.pop(index))
            self.order_changed = True

    def rename(self, old: str, new: str) -> str:
        new = safe_name(new)
        if new == old:
            return old
        if new in self.names:
            raise ValueError(f"there's already a frame called {new}")
        self.names[self.names.index(old)] = new
        self.images[new] = self.images.pop(old)
        self.history.rename(old, new)
        self.changed.discard(old)
        self.changed.add(new)
        self.removed.add(old)
        self.order_changed = True
        return new

    # --- changes, with undo ---------------------------------------------------------------------------------

    def before_change(self, name: str) -> Image.Image:
        """Call before drawing on a frame: keeps the undo step and marks it changed; returns the frame's image."""
        self.history.keep(name, self.images[name])
        self.changed.add(name)
        return self.images[name]

    def replace(self, name: str, image: Image.Image) -> None:
        self.before_change(name)
        self.images[name] = image.convert("RGBA")

    def undo(self, name: str) -> bool:
        image = self.history.undo(name, self.images[name])
        if image is None:
            return False
        self.images[name] = image
        self.changed.add(name)
        return True

    def redo(self, name: str) -> bool:
        image = self.history.redo(name, self.images[name])
        if image is None:
            return False
        self.images[name] = image
        self.changed.add(name)
        return True


# --- the drawing tools: each changes `image` in place ------------------------------------------------------------

def _mirror_x(image, x):
    return image.width - 1 - x


def _inside(image, x, y):
    return 0 <= x < image.width and 0 <= y < image.height


def paint(image: Image.Image, x: int, y: int, color, size: int = 1, mirror: bool = False) -> None:
    """A square brush of `size` pixels centred on x, y; with `mirror`, the same on the other side."""
    size = max(1, int(size))
    half = (size - 1) // 2
    centres = [(int(x), int(y))] + ([(_mirror_x(image, int(x)), int(y))] if mirror else [])
    for px, py in centres:
        for dy in range(-half, size - half):
            for dx in range(-half, size - half):
                if _inside(image, px + dx, py + dy):
                    image.putpixel((px + dx, py + dy), tuple(color))


def line(image: Image.Image, a, b, color, size: int = 1, mirror: bool = False) -> None:
    """Every pixel from a to b (a brush stroke between two mouse positions too), so a fast drag has no gaps."""
    (x0, y0), (x1, y1) = (int(a[0]), int(a[1])), (int(b[0]), int(b[1]))
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    error = dx + dy
    while True:
        paint(image, x0, y0, color, size, mirror)
        if (x0, y0) == (x1, y1):
            return
        twice = 2 * error
        if twice >= dy:
            error += dy
            x0 += sx
        if twice <= dx:
            error += dx
            y0 += sy


def rectangle(image: Image.Image, a, b, color, filled: bool = False, mirror: bool = False) -> None:
    left, right = sorted((int(a[0]), int(b[0])))
    top, bottom = sorted((int(a[1]), int(b[1])))
    boxes = [(left, right)] + ([(_mirror_x(image, right), _mirror_x(image, left))] if mirror else [])
    draw = ImageDraw.Draw(image)
    for x0, x1 in boxes:
        if filled:
            draw.rectangle([x0, top, x1, bottom], fill=tuple(color))
        else:
            draw.rectangle([x0, top, x1, bottom], outline=tuple(color))


def fill(image: Image.Image, x: int, y: int, color) -> int:
    """Flood fill of the touching pixels of exactly the same color (not diagonals); returns how many changed."""
    x, y = int(x), int(y)
    if not _inside(image, x, y):
        return 0
    pixels = image.load()
    target, color = pixels[x, y], tuple(color)
    if target == color:
        return 0
    todo, count = [(x, y)], 0
    while todo:
        px, py = todo.pop()
        if not _inside(image, px, py) or pixels[px, py] != target:
            continue
        pixels[px, py] = color
        count += 1
        todo += [(px + 1, py), (px - 1, py), (px, py + 1), (px, py - 1)]
    return count


def pick(image: Image.Image, x: int, y: int):
    return image.getpixel((int(x), int(y))) if _inside(image, x, y) else None


def flip(image: Image.Image, horizontal: bool = True) -> Image.Image:
    return image.transpose(Image.Transpose.FLIP_LEFT_RIGHT if horizontal else Image.Transpose.FLIP_TOP_BOTTOM)


def nudge(image: Image.Image, dx: int, dy: int) -> Image.Image:
    """The whole frame moved by dx, dy pixels; what goes off one side is gone, the other side is clear."""
    out = blank(image.size)
    out.paste(image, (int(dx), int(dy)))
    return out


def palette(images, limit: int = 32) -> list[tuple[int, int, int, int]]:
    """BMO's colors, then the set's most used solid colors, each clearly different; half-clear edge pixels left out."""
    counts = Counter()
    for image in images:
        for count, color in image.getcolors(image.width * image.height) or []:
            if color[3] == 255:
                counts[color] += count
    found = list(BMO_COLORS)
    for color, _ in counts.most_common():
        if len(found) >= limit:
            break
        # not a near twin of one already there (smooth edges leave dozens of almost-black darks)
        if all(sum((a - b) ** 2 for a, b in zip(color[:3], kept[:3])) > 28 ** 2 for kept in found):
            found.append(color)
    return found


def onion(under: Image.Image, image: Image.Image, strength: float = 0.3) -> Image.Image:
    """The frame with the one before it showing faintly underneath, to line an animation up."""
    out = blank(image.size)
    ghost = under.copy()
    ghost.putalpha(ghost.getchannel("A").point(lambda a: int(a * strength)))
    out.alpha_composite(ghost, (0, 0))
    out.alpha_composite(image, (0, 0))
    return out


def on_face(image: Image.Image, scale: int = 2) -> Image.Image:
    """As BMO's face shows it: on his face color, drawn `scale` times bigger (render.py scales the sprites by 2)."""
    out = Image.new("RGBA", image.size, FACE_BACKGROUND)
    out.alpha_composite(image, (0, 0))
    return out.resize((image.width * scale, image.height * scale), Image.Resampling.NEAREST)


def ellipse(image: Image.Image, a, b, color, filled: bool = False, mirror: bool = False) -> None:
    """The ellipse inside the box from a to b (2026-12-23)."""
    left, right = sorted((int(a[0]), int(b[0])))
    top, bottom = sorted((int(a[1]), int(b[1])))
    boxes = [(left, right)] + ([(_mirror_x(image, right), _mirror_x(image, left))] if mirror else [])
    draw = ImageDraw.Draw(image)
    for x0, x1 in boxes:
        if filled:
            draw.ellipse([x0, top, x1, bottom], fill=tuple(color))
        else:
            draw.ellipse([x0, top, x1, bottom], outline=tuple(color))


# --- a picked part of a frame: copied, cut, pasted, moved (2026-12-23) ----------------------------------------

def box_of(a, b, size) -> tuple[int, int, int, int] | None:
    """The pixels between corners a and b, kept on the frame: (left, top, right, bottom), right and bottom past the
    last pixel; None when nothing of it is on the frame."""
    left, right = sorted((int(a[0]), int(b[0])))
    top, bottom = sorted((int(a[1]), int(b[1])))
    left, top = max(0, left), max(0, top)
    right, bottom = min(size[0], right + 1), min(size[1], bottom + 1)
    return (left, top, right, bottom) if left < right and top < bottom else None


def cut_out(image: Image.Image, box, clear: bool = True) -> Image.Image:
    """The pixels in `box` as their own picture; with `clear`, the frame is see-through where they were."""
    piece = image.crop(box)
    if clear:
        image.paste(blank((box[2] - box[0], box[3] - box[1])), box[:2])
    return piece


def put(image: Image.Image, piece: Image.Image, at) -> None:
    """A piece laid on the frame at `at` (its top-left); its see-through pixels leave the frame's as they were."""
    layer = blank(image.size)
    layer.paste(piece, (int(at[0]), int(at[1])))
    image.alpha_composite(layer)


def resize_canvas(image: Image.Image, size, anchor: str = "center") -> Image.Image:
    """The frame on a canvas of another size, its picture kept (centred, or at the top-left), not stretched."""
    out = blank(size)
    x = (size[0] - image.width) // 2 if anchor == "center" else 0
    y = (size[1] - image.height) // 2 if anchor == "center" else 0
    out.paste(image, (x, y))
    return out
