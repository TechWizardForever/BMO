"""Draws the desktop pet's first frames (roadmap #5, 2026-12-22): a small pixel BMO, 32x40, in sprites/pet/.

    .venv/bin/python tools/make_pet_frames.py [FOLDER]

A start to change by hand in frame_editor.py (sprites/pet). Running it again only fills in frames that aren't
there, so hand-made changes stay; delete a frame's file to have it drawn fresh.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from systems import pixel_frames as pf  # noqa: E402

SIZE = (36, 40)                   # his body (32x40, as always) from x 2, with room for his arms to bend out
BODY_SIZE = (32, 40)
INK = (4, 18, 22, 255)            # the face's own dark lines
BODY = (63, 191, 174, 255)        # BMO's teal
SHADE = (40, 150, 136, 255)
SCREEN = pf.FACE_BACKGROUND       # his face color, as on the big face
YELLOW, RED, GREEN, BLUE = (245, 211, 58, 255), (232, 65, 75, 255), (76, 192, 101, 255), (63, 127, 224, 255)
LIMB = (52, 168, 156, 255)        # inside his arms and legs (2026-12-23: a tiny bit thicker, with little feet)
ORDER = ("idle", "blink", "talk-1", "talk-2", "talk-3", "sleep", "wave")


def _box(image, left, top, right, bottom, color, outline=INK):
    pf.rectangle(image, (left, top), (right, bottom), color, filled=True)
    pf.rectangle(image, (left, top), (right, bottom), outline)


# His arms (the owner, 2026-12-23): out of his side at the shoulder, a little way out with a bend at the elbow, then
# down (or up, waving), a pixel clear of his body. Rows run down; columns start just right of his body's right edge;
# "K" is his outline color, "T" the teal inside, "." left as it is. His left arm is the same, mirrored.
ARM_DOWN = ("K...", "TK..", "KTK.", ".KTK", ".KTK", ".KTK", ".KTK", ".KTK", ".KTK", "..K.")   # from y 22 (4 lower, the owner, 2026-12-23)
ARM_UP = ("..K.", ".KTK", ".KTK", ".KTK", ".KTK", ".KTK", ".KTK", ".KTK", "KTK.", "TK..", "K...")  # from y 15


def _stamp(image, rows, left, top, mirrored=False):
    for dy, row in enumerate(rows):
        for dx, code in enumerate(reversed(row) if mirrored else row):
            if code != ".":
                pf.paint(image, left + dx, top + dy, INK if code == "K" else LIMB)


def body(arm_up=False):
    image = pf.blank(BODY_SIZE)
    # Legs, a pixel of teal in a dark outline, each with a little foot turned out (the owner's reference, 2026-12-23)
    for leg, toe in ((9, -1), (20, 1)):
        for y in (36, 37):
            pf.paint(image, leg, y, INK)
            pf.paint(image, leg + 1, y, LIMB)
            pf.paint(image, leg + 2, y, INK)
        left, right = min(leg, leg + toe), max(leg + 2, leg + 2 + toe)
        pf.line(image, (left, 38), (right, 38), LIMB)
        pf.paint(image, left, 38, INK)
        pf.paint(image, right, 38, INK)
        pf.line(image, (left, 39), (right, 39), INK)
    _box(image, 2, 2, 29, 35, BODY)
    for x, y in ((2, 2), (29, 2), (2, 35), (29, 35)):   # rounded corners
        image.putpixel((x, y), pf.CLEAR)
    pf.line(image, (3, 34), (28, 34), SHADE)
    _box(image, 5, 5, 26, 19, SCREEN)
    pf.line(image, (8, 25), (12, 25), YELLOW)          # the D-pad
    pf.line(image, (10, 23), (10, 27), YELLOW)
    pf.rectangle(image, (21, 22), (23, 24), RED, filled=True)
    pf.paint(image, 25, 27, GREEN)
    pf.line(image, (24, 28), (26, 28), GREEN)
    pf.paint(image, 19, 28, BLUE)
    pf.line(image, (7, 31), (13, 31), SHADE)           # the slot
    return image


def eyes(image, closed=False):
    for x in (11, 19):
        if closed:
            pf.line(image, (x - 1, 11), (x + 1, 11), INK)
        else:
            pf.rectangle(image, (x, 9), (x + 1, 11), INK, filled=True)


def mouth(image, shape):
    if shape == "smile":
        pf.line(image, (13, 14), (14, 15), INK)
        pf.line(image, (15, 15), (16, 15), INK)
        pf.line(image, (17, 15), (18, 14), INK)
    elif shape == "small":
        pf.rectangle(image, (14, 14), (17, 15), INK, filled=True)
    elif shape == "open":
        _box(image, 13, 13, 18, 17, (64, 160, 120, 255))
    elif shape == "wide":
        pf.rectangle(image, (12, 14), (19, 16), INK)
        pf.line(image, (13, 15), (18, 15), (185, 192, 189, 255))
    elif shape == "flat":
        pf.line(image, (14, 15), (17, 15), INK)


def frames() -> dict[str, object]:
    out = {}
    for name, (closed, shape, arm) in {"idle": (False, "smile", False), "blink": (True, "smile", False),
                                       "talk-1": (False, "small", False), "talk-2": (False, "open", False),
                                       "talk-3": (False, "wide", False), "sleep": (True, "flat", False),
                                       "wave": (False, "smile", True)}.items():
        image = body(arm_up=arm)
        eyes(image, closed)
        mouth(image, shape)
        if name == "sleep":                 # a little Z in the corner of his screen
            pf.line(image, (20, 7), (23, 7), INK)
            pf.line(image, (22, 8), (21, 9), INK)
            pf.line(image, (20, 10), (23, 10), INK)
        whole = pf.blank(SIZE)
        whole.alpha_composite(image, (2, 0))
        _stamp(whole, ARM_UP if arm else ARM_DOWN, 32, 15 if arm else 22)  # his right arm
        _stamp(whole, ARM_DOWN, 0, 22, mirrored=True)                     # his left arm
        out[name] = whole
    return out


def main(argv=None) -> int:
    folder = Path((argv or sys.argv[1:] or [ROOT / "sprites" / "pet"])[0])
    existing = pf.FrameSet.load(folder) if any(folder.glob("*.png")) else pf.FrameSet(folder=folder)
    drawn = frames()
    added = []
    for name in ORDER:
        if name not in existing.names:
            existing.names.append(name)
            existing.images[name] = drawn[name]
            existing.changed.add(name)
            added.append(name)
    existing.fps = 6.0
    existing.order_changed = existing.order_changed or bool(added)
    existing.save()
    print(f"{len(added)} frame(s) drawn in {folder}: {', '.join(added) or 'none, all there'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
