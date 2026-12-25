"""BMO's frame editor (roadmap #3; characters 2026-12-23): draw the pictures BMO is made of, pixel by pixel.

    .venv/bin/python frame_editor.py                  your characters, BMO himself first: their faces and pets
    .venv/bin/python frame_editor.py FOLDER           any folder of PNG frames
    .venv/bin/python frame_editor.py --new FOLDER --size 32x32 --frames 4

The screens are in systems/sprite_studio (characters, a character, drawing); the characters themselves in
systems/characters.py, the frames in systems/pixel_frames.py. The runner game's obstacles are drawn in code;
tools/code_sprites.py brings them out as frames for this editor and back in.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
# Its window class, as its menu entry names it (systems/own_apps.py), so a desktop keeps them together
os.environ.setdefault("SDL_VIDEO_X11_WMCLASS", "frame-editor")
os.environ.setdefault("SDL_VIDEO_WAYLAND_WMCLASS", "frame-editor")
# Real pixels on Windows, as his face has (app.py): else at 125% or 150% Windows stretched it, blurry and bigger than
# the screen (the Windows test, 2026-12-24)
os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")
# Its save and open boxes come up from a click, and it waits for them inside that click: holding the mouse for the
# button's release, SDL kept every click for this window, and the box couldn't be clicked (live test 2026-12-24)
if os.name != "nt":
    os.environ.setdefault("SDL_MOUSE_AUTO_CAPTURE", "0")

import pygame  # noqa: E402

from systems import pixel_frames as pf  # noqa: E402
from systems.sprite_studio.editor import TITLE, FrameEditor, _zenity, parse_size  # noqa: E402,F401


def _run(window, screen) -> int:
    clock = pygame.time.Clock()
    while True:
        for event in pygame.event.get():
            if not window.handle(event):
                pygame.quit()
                return 0
            if event.type == pygame.VIDEORESIZE:
                screen = pygame.display.set_mode(window.size, pygame.RESIZABLE)
        window.draw(screen)
        pygame.display.flip()
        clock.tick(60)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BMO's frame editor")
    parser.add_argument("folder", nargs="?", help="a folder of PNG frames (without one: your characters)")
    parser.add_argument("--new", action="store_true", help="start a new set of blank frames in FOLDER")
    parser.add_argument("--size", default="32x32", help="new frames' size, e.g. 32x32")
    parser.add_argument("--frames", type=int, default=4, help="how many new frames")
    args = parser.parse_args(argv)
    frames = None
    if args.folder:
        folder = Path(args.folder).expanduser()
        if args.new:
            if any(folder.glob("*.png")):
                print(f"{folder} already has frames; open it without --new.", file=sys.stderr)
                return 2
            frames = pf.FrameSet.new(folder, parse_size(args.size), args.frames)
        else:
            if not any(folder.glob("*.png")):
                print(f"No PNG frames in {folder}. Start a set there with --new.", file=sys.stderr)
                return 2
            frames = pf.FrameSet.load(folder)
    pygame.init()
    pygame.display.set_caption(TITLE)
    from systems.adapters import windows_display
    screen = pygame.display.set_mode(windows_display.window_size((1280, 800)), pygame.RESIZABLE)
    if frames is not None:
        return _run(FrameEditor(frames, screen.get_size()), screen)
    import config
    from systems.sprite_studio.app import Studio
    return _run(Studio(Path(config.DATA_ROOT), ROOT / "sprites", screen.get_size()), screen)


if __name__ == "__main__":
    from systems import own_apps
    # One at a time: started again (its menu entry clicked twice), the open one comes to the front instead
    raise SystemExit(main() if own_apps.one_copy(own_apps.EDITOR) else 0)
