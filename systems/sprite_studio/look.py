"""How the frame editor looks (2026-12-23, the owner: "make the program look better and less AI generated"): BMO's own
colors (his teal body, his face's mint, the dark lines his face is drawn with, the yellow, red, green and blue of his
buttons), a pixel font, and small icons drawn pixel by pixel for it, all with hard edges like the art being made.

The font is Jersey 10, drawn on a grid of 75 units to its 1,400: at 19 pixels each of its pixels is one of the screen's
and at 38 two, so its letters stay as square as the art. At sizes in between a pixel smears here and there; Pixelify
Sans, tried first, never lined up at any size and its 2s read as 8s.
"""
from __future__ import annotations

from pathlib import Path

import pygame

ROOT = Path(__file__).resolve().parents[2]
FONT_FILE = ROOT / "assets" / "fonts" / "Jersey10-Regular.ttf"
TEXT, TITLE = 19, 38  # the font's two sharp sizes

INK = (4, 18, 22)            # the face's own dark lines
TEAL = (63, 191, 174)        # BMO's body
TEAL_DARK = (40, 150, 136)
TEAL_DEEP = (24, 104, 96)
MINT = (163, 230, 202)       # his face
MINT_LIGHT = (205, 245, 226)
CREAM = (238, 250, 240)
YELLOW = (245, 211, 58)      # the D-pad: what's picked
RED = (232, 65, 75)          # the round button: what removes
GREEN = (76, 192, 101)       # the triangle: what keeps
BLUE = (63, 127, 224)
CHECK_A, CHECK_B = (196, 214, 208), (226, 238, 233)

_fonts: dict = {}


def font(size: int) -> pygame.font.Font:
    if not pygame.font.get_init():
        # pygame was quit since (a test's pygame.quit()), and its fonts with it: drawing with one crashed SDL_ttf on
        # Windows (2026-12-24), so they're made again
        _fonts.clear()
        pygame.font.init()
    if size not in _fonts:
        try:
            _fonts[size] = pygame.font.Font(str(FONT_FILE), size)
        except (OSError, FileNotFoundError):
            _fonts[size] = pygame.font.Font(None, int(size * 1.25))
    return _fonts[size]


def text(screen, words, pos, size=TEXT, color=INK, centre=False, width=None, middle=False):
    """Words without smoothing (pixel letters stay sharp); cut with ".." when they'd run past `width`. `pos` is their
    top left, their middle (`centre`), or the middle of their left side (`middle`)."""
    words = str(words)
    shown = font(size).render(words, False, color)
    if width and shown.get_width() > width:
        while words and font(size).size(words + "..")[0] > width:
            words = words[:-1]
        shown = font(size).render(words + "..", False, color)
    rect = (shown.get_rect(center=pos) if centre else shown.get_rect(midleft=pos) if middle else
            shown.get_rect(topleft=pos))
    screen.blit(shown, rect)
    return rect


def panel(screen, rect, fill=MINT, *, edge=INK, shadow=TEAL_DEEP, sunk=False):
    """A pixel panel: a 2-pixel dark line, a light top-left edge and a shadow, as a sprite would be drawn."""
    rect = pygame.Rect(rect)
    if not sunk:
        pygame.draw.rect(screen, shadow, rect.move(3, 3))
    pygame.draw.rect(screen, edge, rect)
    inner = rect.inflate(-4, -4)
    pygame.draw.rect(screen, fill, inner)
    light = tuple(min(255, c + 28) for c in fill)
    dark = tuple(max(0, c - 30) for c in fill)
    top, bottom = (dark, light) if sunk else (light, dark)
    pygame.draw.line(screen, top, inner.topleft, (inner.right - 1, inner.top), 2)
    pygame.draw.line(screen, top, inner.topleft, (inner.left, inner.bottom - 1), 2)
    pygame.draw.line(screen, bottom, (inner.left, inner.bottom - 1), (inner.right - 1, inner.bottom - 1), 2)
    pygame.draw.line(screen, bottom, (inner.right - 1, inner.top), (inner.right - 1, inner.bottom - 1), 2)
    return inner


def checker(size, cell=8) -> pygame.Surface:
    board = pygame.Surface(size)
    board.fill(CHECK_B)
    for y in range(0, size[1], cell):
        for x in range((y // cell) % 2 * cell, size[0], 2 * cell):
            board.fill(CHECK_A, pygame.Rect(x, y, cell, cell))
    return board


# --- the icons: 12 x 12, drawn pixel by pixel ("#" dark line, "o" light, "y" yellow, "r" red), shown at 2x ----------

ICONS = {
    "pencil": ["........###.", ".......#ooo#", "......#ooo#.", ".....#ooo#..", "....#ooo#...", "...#ooo#....",
               "..#ooo#.....", ".#yyo#......", ".#yy#.......", "#.##........", "##..........", "............"],
    "eraser": ["............", "......####..", ".....#oooo#.", "....#oooo##.", "...#oooo#.#.", "..#rrrr#.#..",
               ".#rrrr#.#...", "#rrrr#.#....", "#rrr##.#....", ".#rr#.#.....", "..####......", "............"],
    "fill": ["...##.......", "..#oo#......", ".#oooo#.....", "#oooooo#....", "#ooooooo#...", ".#ooooooo#..",
             "..#ooooo#...", "...#ooo#..y.", "....#o#..yyy", ".....#...yyy", ".........yyy", "..........y."],
    "picker": [".........##.", "........####", ".......#####", "......####..", ".....#o##...", "....#oo#....",
               "...#oo#.....", "..#oo#......", ".#oo#.......", "#oo#........", "##..........", "#..........."],
    "line": ["..........##", ".........###", "........###.", ".......###..", "......###...", ".....###....",
             "....###.....", "...###......", "..###.......", ".###........", "###.........", "##.........."],
    "box": ["############", "#..........#", "#..........#", "#..........#", "#..........#", "#..........#",
            "#..........#", "#..........#", "#..........#", "#..........#", "#..........#", "############"],
    "ellipse": ["....####....", "..##....##..", ".#........#.", ".#........#.", "#..........#", "#..........#",
                "#..........#", "#..........#", ".#........#.", ".#........#.", "..##....##..", "....####...."],
    "select": ["##.##.##.##.", "#..........#", "............", "#..........#", "#..........#", "............",
               "#..........#", "#..........#", "............", "#..........#", "#..........#", ".##.##.##.##"],
    "mirror": [".....##.....", "#....##....#", "##...##...##", "###..##..###", "####.##.####", "#####..#####",
               "####.##.####", "###..##..###", "##...##...##", "#....##....#", ".....##.....", "............"],
    "grid": ["#..#..#..#..", "############", "#..#..#..#..", "#..#..#..#..", "############", "#..#..#..#..",
             "#..#..#..#..", "############", "#..#..#..#..", "#..#..#..#..", "############", "#..#..#..#.."],
    "onion": ["#######.....", "#ooooo#.....", "#ooooo#.....", "#ooo#######.", "#ooo#.....#.", "#ooo#.....#.",
              "#####.....#.", "....#.....#.", "....#.....#.", "....#######.", "............", "............"],
    "face": [".##########.", "#oooooooooo#", "#oooooooooo#", "#o##oooo##o#", "#o##oooo##o#", "#oooooooooo#",
             "#oooooooooo#", "#ooo#oo#ooo#", "#oooo##oooo#", "#oooooooooo#", ".##########.", "............"],
    "play": ["..#.........", "..##........", "..#o#.......", "..#oo#......", "..#ooo#.....", "..#oooo#....",
             "..#ooo#.....", "..#oo#......", "..#o#.......", "..##........", "..#.........", "............"],
    "stop": ["............", "..########..", "..#oooooo#..", "..#oooooo#..", "..#oooooo#..", "..#oooooo#..",
             "..#oooooo#..", "..#oooooo#..", "..#oooooo#..", "..########..", "............", "............"],
    "undo": ["............", "...#........", "..##........", ".#o#######..", "#ooooooooo#.", ".#o#######o#",
             "..##.....#o#", "...#.....#o#", ".........#o#", "......####o#", "......#ooo#.", "......####.."],
    "redo": ["............", "........#...", "........##..", "..#######o#.", ".#ooooooooo#", "#o#######o#.",
             "#o#.....##..", "#o#.....#...", "#o#.........", "#o####......", ".#ooo#......", "..####......"],
    "flip": [".....##.....", "....#oo#....", "...#oooo#...", "..########..", ".....##.....", ".....##.....",
             ".....##.....", ".....##.....", "..########..", "...#oooo#...", "....#oo#....", ".....##....."],
    "plus": ["............", ".....##.....", ".....##.....", ".....##.....", ".....##.....", ".##########.",
             ".##########.", ".....##.....", ".....##.....", ".....##.....", ".....##.....", "............"],
    "copy": ["######......", "#oooo#......", "#oooo#......", "#oo#######..", "#oo#ooooo#..", "#oo#ooooo#..",
             "####ooooo#..", "...#ooooo#..", "...#ooooo#..", "...#######..", "............", "............"],
    "trash": ["....####....", "############", ".#oooooooo#.", ".#oo#oo#oo#.", ".#oo#oo#oo#.", ".#oo#oo#oo#.",
              ".#oo#oo#oo#.", ".#oo#oo#oo#.", ".#oo#oo#oo#.", ".#oooooooo#.", "..########..", "............"],
    "save": ["##########..", "#oo#oooo#o#.", "#oo#oooo#oo#", "#oo######oo#", "#oooooooooo#", "#o########o#",
             "#o#oooooo#o#", "#o#oooooo#o#", "#o#oooooo#o#", "#o#oooooo#o#", "############", "............"],
    "back": ["............", ".....#......", "....##......", "...#o#......", "..#oo#######", ".#ooooooooo#",
             "..#oo#######", "...#o#......", "....##......", ".....#......", "............", "............"],
    "star": [".....##.....", ".....##.....", "....#yy#....", "####yyyy####", "#yyyyyyyyyy#", ".#yyyyyyyy#.",
             "..#yyyyyy#..", ".#yyy##yyy#.", ".#yy#..#yy#.", "#yy#....#yy#", "###......###", "............"],
}
_PAINT = {"#": INK, "o": CREAM, "y": YELLOW, "r": RED}
_icons: dict = {}


def icon(name: str, scale: int = 2) -> pygame.Surface:
    key = (name, scale)
    if key not in _icons:
        rows = ICONS[name]
        surface = pygame.Surface((12, 12), pygame.SRCALPHA)
        for y, row in enumerate(rows[:12]):
            for x, cell in enumerate(row[:12]):
                if cell in _PAINT:
                    surface.set_at((x, y), (*_PAINT[cell], 255))
        _icons[key] = pygame.transform.scale(surface, (12 * scale, 12 * scale))
    return _icons[key]
