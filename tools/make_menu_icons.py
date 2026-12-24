"""The menu icons of BMO's own apps (systems/own_apps.py, 2026-12-23), drawn from his own pixel art: the desktop pet's
resting frame; for the frame editor the same frame with the editor's pencil; for the drawing chat a speech bubble with
strokes in it. Pixels stay square (whole-number scaling only), on a see-through 128 x 128.

    .venv/bin/python tools/make_menu_icons.py       writes the three into assets/icons
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SIZE = 128


def pencil(scale: int) -> Image.Image:
    from systems.sprite_studio import look
    paint = {"#": look.INK, "o": look.CREAM, "y": look.YELLOW, "r": look.RED}
    image = Image.new("RGBA", (12, 12), (0, 0, 0, 0))
    for y, row in enumerate(look.ICONS["pencil"][:12]):
        for x, cell in enumerate(row[:12]):
            if cell in paint:
                image.putpixel((x, y), (*paint[cell], 255))
    return image.resize((12 * scale, 12 * scale), Image.Resampling.NEAREST)


def pet_icon(frame: Image.Image) -> Image.Image:
    scale = min(SIZE // frame.width, SIZE // frame.height)
    big = frame.resize((frame.width * scale, frame.height * scale), Image.Resampling.NEAREST)
    icon = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    icon.alpha_composite(big, ((SIZE - big.width) // 2, (SIZE - big.height) // 2))
    return icon


def editor_icon(frame: Image.Image) -> Image.Image:
    icon = pet_icon(frame)
    tool = pencil(5)  # 60 x 60, its point at the bottom left, over his right side
    icon.alpha_composite(tool, (SIZE - tool.width, SIZE - tool.height))
    return icon


# The drawing chat: a speech bubble with a few strokes drawn in it ("#" dark line, "o" paper, "r" red, "y" yellow,
# "t" teal), 16 x 16, shown at 8x
BUBBLE = ["................",
          ".##############.",
          "#oooooooooooooo#",
          "#oooooooooooooo#",
          "#oorrooooooyooo#",
          "#orooroooyyyyyo#",
          "#oooooroooyyyoo#",
          "#ooooooroyoooyo#",
          "#oooooooooooooo#",
          "#otttttttttttoo#",
          "#oooooooooooooo#",
          ".####o#########.",
          "....#o#.........",
          "....##..........",
          "................",
          "................"]


def chat_icon() -> Image.Image:
    from systems.sprite_studio import look
    paint = {"#": look.INK, "o": look.CREAM, "y": look.YELLOW, "r": look.RED, "t": (63, 191, 176)}
    image = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for y, row in enumerate(BUBBLE):
        assert len(row) == 16, row
        for x, cell in enumerate(row):
            if cell in paint:
                image.putpixel((x, y), (*paint[cell], 255))
    return image.resize((SIZE, SIZE), Image.Resampling.NEAREST)


def main() -> int:
    frame = Image.open(ROOT / "sprites" / "pet" / "idle.png").convert("RGBA")
    out = ROOT / "assets" / "icons"
    out.mkdir(parents=True, exist_ok=True)
    pet_icon(frame).save(out / "bemo-desktop-pet.png")
    editor_icon(frame).save(out / "bemo-frame-editor.png")
    chat_icon().save(out / "bemo-drawing-chat.png")
    print(f"wrote bemo-desktop-pet.png, bemo-frame-editor.png and bemo-drawing-chat.png in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
