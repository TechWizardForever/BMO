"""BMO's frame editor (roadmap #3, 2026-12-22): draw and fix the pictures BMO is made of, pixel by pixel.

    .venv/bin/python frame_editor.py                  the face's own sprites (sprites/)
    .venv/bin/python frame_editor.py FOLDER           any folder of PNG frames
    .venv/bin/python frame_editor.py --new FOLDER --size 32x32 --frames 4

Left mouse draws with the tool, right mouse picks a color, the wheel zooms, the middle button (or Space) drags the
picture. Keys: B pencil, E eraser, F fill, I picker, L line, R box (Shift for a filled one), M mirror, G grid,
O onion skin, V on BMO's face, [ ] brush size, H flip (Shift+H upside down), Shift+arrows move the picture,
Left/Right the frame before or after, Alt+Left/Right move the frame in the order, Ctrl+N new frame, Ctrl+D copy,
Delete removes it, P plays the frames, Ctrl+Z / Ctrl+Y undo and redo, Ctrl+S save, Ctrl+E export them side by side.
The frames themselves are systems/pixel_frames.py. The runner game's obstacles are drawn in code; tools/code_sprites.py
brings them out as frames for this editor and back in.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

from systems import pixel_frames as pf  # noqa: E402

TITLE = "BMO Frame Editor"
BG, PANEL, EDGE = (6, 20, 18), (12, 34, 31), (40, 90, 80)
TEXT, DIM, ACCENT, WARN = (215, 245, 235), (120, 160, 150), (108, 245, 206), (255, 196, 92)
TOP, LEFT, RIGHT, BOTTOM = 44, 92, 250, 118
TOOLS = (("pencil", "Pencil", "B"), ("eraser", "Eraser", "E"), ("fill", "Fill", "F"), ("picker", "Pick", "I"),
         ("line", "Line", "L"), ("box", "Box", "R"))
TOGGLES = (("mirror", "Mirror", "M"), ("grid", "Grid", "G"), ("onion", "Onion", "O"), ("face", "On face", "V"))


def _zenity(*args: str) -> str | None:
    """What zenity's dialog gave back, or None when it was cancelled or zenity isn't here."""
    if not shutil.which("zenity"):
        return None
    try:
        done = subprocess.run(["zenity", *args], capture_output=True, text=True, timeout=600, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def parse_size(text: str) -> tuple[int, int]:
    width, _, height = str(text).lower().partition("x")
    size = (int(width), int(height or width))
    if not all(1 <= n <= 1024 for n in size):
        raise ValueError("frames are 1 to 1024 pixels on a side")
    return size


class Button:
    def __init__(self, rect, label, action, key=""):
        self.rect, self.label, self.action, self.key = pygame.Rect(rect), label, action, key


class FrameEditor:
    def __init__(self, frames: pf.FrameSet, size=(1280, 800)):
        self.frames = frames
        self.current = frames.names[0]
        self.tool, self.brush, self.filled = "pencil", 1, False
        self.toggles = {"mirror": False, "grid": True, "onion": False, "face": False}
        self.colors = pf.palette(frames.images.values())
        self.color = pf.BMO_COLORS[1]
        self.zoom, self.offset = 1, [0, 0]
        self.playing, self.play_index, self.play_clock = False, 0, 0.0
        self.status, self.status_until = "", 0.0
        self.quit_asked = False
        self._drag = None        # the tool's stroke: (start pixel, last pixel)
        self._pan = None         # (mouse start, offset start)
        self._space = False
        self._slider = None
        self._surfaces = {}      # frame name -> (image id, version, pygame surface)
        self._fonts, self._checker = {}, {}
        self._version = {}
        self.size = size
        self.buttons: list[Button] = []
        self.fit()

    # --- layout -----------------------------------------------------------------------------------------

    @property
    def canvas(self) -> pygame.Rect:
        w, h = self.size
        return pygame.Rect(LEFT, TOP, max(50, w - LEFT - RIGHT), max(50, h - TOP - BOTTOM))

    def image(self):
        return self.frames.images[self.current]

    def fit(self) -> None:
        """The whole frame as big as the canvas allows, in the middle."""
        image, area = self.image(), self.canvas
        self.zoom = max(1, min((area.width - 20) // image.width, (area.height - 20) // image.height))
        self.offset = [area.centerx - image.width * self.zoom // 2, area.centery - image.height * self.zoom // 2]

    def to_pixel(self, pos):
        return ((pos[0] - self.offset[0]) // self.zoom, (pos[1] - self.offset[1]) // self.zoom)

    def say(self, text: str, seconds: float = 4.0) -> None:
        self.status, self.status_until = text, time.monotonic() + seconds

    def changed(self, name=None) -> None:
        name = name or self.current
        self._version[name] = self._version.get(name, 0) + 1

    # --- actions --------------------------------------------------------------------------------------------

    def select(self, name: str) -> None:
        if name in self.frames.names and name != self.current:
            before = self.frames.images.get(self.current)  # None when the shown frame was just deleted
            self.current = name
            if before is None or before.size != self.image().size:
                self.fit()

    def step(self, by: int) -> None:
        names = self.frames.names
        self.select(names[(names.index(self.current) + by) % len(names)])

    def new_frame(self, copy=False) -> None:
        self.current = self.frames.add(self.current, copy=copy)
        self.changed()

    def delete_frame(self) -> None:
        shown = self.frames.delete(self.current)
        if shown is None:
            self.say("A set needs at least one frame.")
        else:
            self.say(f"Removed {self.current}; saving keeps it in .deleted.")
            self.select(shown)

    def move_frame(self, by: int) -> None:
        self.frames.move(self.current, by)

    def undo(self) -> None:
        if self.frames.undo(self.current):
            self.changed()

    def redo(self) -> None:
        if self.frames.redo(self.current):
            self.changed()

    def transform(self, how) -> None:
        self.frames.replace(self.current, how(self.image()))
        self.changed()

    def save(self) -> None:
        try:
            written = self.frames.save()
        except OSError as error:
            self.say(f"Couldn't save: {error.strerror or error}", 8)
            return
        self.say(f"Saved {len(written)} file{'s' if len(written) != 1 else ''} in {self.frames.folder}.")

    def export(self) -> None:
        default = Path.home() / "Pictures" / f"{self.frames.folder.name or 'frames'}-strip.png"
        chosen = _zenity("--file-selection", "--save", "--confirm-overwrite", f"--filename={default}",
                         "--title=Save the frames side by side")
        if not chosen:
            self.say("Export needs zenity's save box." if not shutil.which("zenity") else "Not exported.")
            return
        path = Path(chosen if chosen.lower().endswith(".png") else chosen + ".png")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.frames.strip().save(path)
        except OSError as error:
            self.say(f"Couldn't export: {error.strerror or error}", 8)
            return
        self.say(f"Exported {len(self.frames.names)} frames to {path}.")

    def open_folder(self) -> None:
        if self.frames.unsaved:
            self.say("Save first (Ctrl+S): this set has changes.", 6)
            return
        chosen = _zenity("--file-selection", "--directory", "--title=Open a folder of frames",
                         f"--filename={self.frames.folder}/")
        if not chosen:
            return
        if any(Path(chosen).glob("*.png")):
            self.load(pf.FrameSet.load(chosen))
        else:
            self.say("That folder has no PNG frames. Use New to start a set there.", 6)

    def new_set(self) -> None:
        if self.frames.unsaved:
            self.say("Save first (Ctrl+S): this set has changes.", 6)
            return
        form = _zenity("--forms", "--title=New frames", "--text=Size and number of frames",
                       "--add-entry=Width (pixels)", "--add-entry=Height (pixels)", "--add-entry=Frames")
        if not form:
            self.say("New needs zenity's boxes." if not shutil.which("zenity") else "No new set.")
            return
        try:
            width, height, count = (part.strip() for part in form.split("|"))
            size, count = parse_size(f"{width}x{height or width}"), max(1, min(64, int(count or 1)))
        except ValueError:
            self.say("Width and height are 1 to 1024, frames 1 to 64.", 6)
            return
        folder = _zenity("--file-selection", "--directory", "--save", "--title=Folder for the new frames")
        if folder:
            if any(Path(folder).glob("*.png")):
                self.say("That folder already has frames: open it instead.", 6)
                return
            self.load(pf.FrameSet.new(folder, size, count))
            self.say(f"New set of {count} frames, {size[0]}x{size[1]}. Ctrl+S saves it.")

    def load(self, frames: pf.FrameSet) -> None:
        self.frames, self.current = frames, frames.names[0]
        self.colors = pf.palette(frames.images.values())
        self._surfaces.clear()
        self.fit()

    def close(self) -> bool:
        """True when it can close now; with unsaved changes the first close only warns."""
        if self.frames.unsaved and not self.quit_asked:
            self.quit_asked = True
            self.say("Unsaved changes: Ctrl+S saves them, or close again to quit without saving.", 10)
            return False
        return True

    # --- drawing with the tools -------------------------------------------------------------------------------

    def paint_color(self):
        return pf.CLEAR if self.tool == "eraser" else self.color

    def press(self, pixel, shift=False) -> None:
        image, mirror = self.image(), self.toggles["mirror"]
        if self.tool == "picker":
            picked = pf.pick(image, *pixel)
            if picked is not None:
                self.color = picked
            return
        if not (0 <= pixel[0] < image.width and 0 <= pixel[1] < image.height):
            return
        if self.tool == "fill":
            if pf.fill(image.copy(), *pixel, self.color):
                pf.fill(self.frames.before_change(self.current), *pixel, self.color)
                self.changed()
            return
        self.filled = shift
        if self.tool in ("pencil", "eraser"):
            pf.paint(self.frames.before_change(self.current), *pixel, self.paint_color(), self.brush, mirror)
            self.changed()
        else:
            self.frames.before_change(self.current)  # the shape's undo step: the frame before it
        self._drag = (pixel, pixel, image.copy())

    def drag(self, pixel) -> None:
        start, last, before = self._drag
        if self.tool in ("pencil", "eraser"):
            pf.line(self.image(), last, pixel, self.paint_color(), self.brush, self.toggles["mirror"])
        else:  # a line or box follows the mouse until it's let go
            image = before.copy()
            if self.tool == "line":
                pf.line(image, start, pixel, self.color, self.brush, self.toggles["mirror"])
            else:
                pf.rectangle(image, start, pixel, self.color, self.filled, self.toggles["mirror"])
            self.frames.images[self.current] = image
        self._drag = (start, pixel, before)
        self.changed()

    def release(self, pixel) -> None:
        if self._drag and self.tool in ("line", "box"):
            self.drag(pixel)
        self._drag = None

    # --- events ---------------------------------------------------------------------------------------------

    def handle(self, event) -> bool:
        """One event; False when the editor should close."""
        if event.type == pygame.QUIT:
            return not self.close()
        if event.type == pygame.VIDEORESIZE:
            self.size = (max(640, event.w), max(480, event.h))
            self.fit()
        elif event.type == pygame.KEYDOWN:
            return self.key(event)
        elif event.type == pygame.KEYUP and event.key == pygame.K_SPACE:
            self._space = False
        elif event.type == pygame.MOUSEWHEEL:
            self.zoom_at(pygame.mouse.get_pos(), 1 if event.y > 0 else -1)
        elif event.type == pygame.MOUSEBUTTONDOWN:
            self.mouse_down(event)
        elif event.type == pygame.MOUSEMOTION:
            self.mouse_move(event)
        elif event.type == pygame.MOUSEBUTTONUP:
            if event.button == 1 and self._drag:
                self.release(self.to_pixel(event.pos))
            if event.button in (1, 2):
                self._pan = None
            self._slider = None
        return True

    def key(self, event) -> bool:
        ctrl, shift, alt = (event.mod & pygame.KMOD_CTRL, event.mod & pygame.KMOD_SHIFT, event.mod & pygame.KMOD_ALT)
        k = event.key
        if ctrl:
            actions = {pygame.K_z: self.redo if shift else self.undo, pygame.K_y: self.redo, pygame.K_s: self.save,
                       pygame.K_e: self.export, pygame.K_n: self.new_frame, pygame.K_d: lambda: self.new_frame(True),
                       pygame.K_o: self.open_folder}
            if k == pygame.K_q:
                return not self.close()
            if k in actions:
                actions[k]()
            return True
        arrows = {pygame.K_LEFT: (-1, 0), pygame.K_RIGHT: (1, 0), pygame.K_UP: (0, -1), pygame.K_DOWN: (0, 1)}
        if k in arrows:
            dx, dy = arrows[k]
            if shift:
                self.transform(lambda image: pf.nudge(image, dx, dy))
            elif alt and dx:
                self.move_frame(dx)
            elif dx:
                self.step(dx)
            return True
        letters = {pygame.K_b: "pencil", pygame.K_e: "eraser", pygame.K_f: "fill", pygame.K_i: "picker",
                   pygame.K_l: "line", pygame.K_r: "box"}
        toggles = {pygame.K_m: "mirror", pygame.K_g: "grid", pygame.K_o: "onion", pygame.K_v: "face"}
        if k in letters:
            self.tool = letters[k]
        elif k in toggles:
            self.toggles[toggles[k]] = not self.toggles[toggles[k]]
        elif k == pygame.K_LEFTBRACKET:
            self.brush = max(1, self.brush - 1)
        elif k == pygame.K_RIGHTBRACKET:
            self.brush = min(16, self.brush + 1)
        elif k == pygame.K_h:
            self.transform(lambda image: pf.flip(image, horizontal=not shift))
        elif k == pygame.K_p:
            self.playing, self.play_clock = not self.playing, time.monotonic()
        elif k == pygame.K_DELETE:
            self.delete_frame()
        elif k == pygame.K_SPACE:
            self._space = True
        elif k in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
            self.zoom_at(self.canvas.center, 1)
        elif k in (pygame.K_MINUS, pygame.K_KP_MINUS):
            self.zoom_at(self.canvas.center, -1)
        elif k == pygame.K_0:
            self.fit()
        elif k == pygame.K_ESCAPE:
            self._drag = None
        return True

    def zoom_at(self, pos, direction: int) -> None:
        before = self.zoom
        self.zoom = max(1, min(64, self.zoom + direction * max(1, self.zoom // 4)))
        if self.zoom != before:  # the pixel under the mouse stays under it
            for i in (0, 1):
                self.offset[i] = int(pos[i] - (pos[i] - self.offset[i]) * self.zoom / before)

    def mouse_down(self, event) -> None:
        for button in self.buttons:
            if button.rect.collidepoint(event.pos) and event.button == 1:
                button.action()
                return
        if self._slider_at(event.pos) is not None and event.button == 1:
            self._slider = self._slider_at(event.pos)
            self._set_slider(event.pos)
            return
        if not self.canvas.collidepoint(event.pos):
            return
        if event.button == 2 or (event.button == 1 and self._space):
            self._pan = (event.pos, list(self.offset))
        elif event.button == 3:
            picked = pf.pick(self.image(), *self.to_pixel(event.pos))
            if picked is not None:
                self.color = picked
        elif event.button == 1:
            self.press(self.to_pixel(event.pos), bool(pygame.key.get_mods() & pygame.KMOD_SHIFT))

    def mouse_move(self, event) -> None:
        if self._pan:
            start, offset = self._pan
            self.offset = [offset[0] + event.pos[0] - start[0], offset[1] + event.pos[1] - start[1]]
        elif self._slider is not None:
            self._set_slider(event.pos)
        elif self._drag and event.buttons[0]:
            pixel = self.to_pixel(event.pos)
            if pixel != self._drag[1]:
                self.drag(pixel)

    # --- the color sliders ------------------------------------------------------------------------------------

    def _slider_rects(self):
        x = self.size[0] - RIGHT + 14
        return [pygame.Rect(x + 18, TOP + 216 + i * 22, RIGHT - 50, 14) for i in range(4)]

    def _slider_at(self, pos):
        return next((i for i, rect in enumerate(self._slider_rects()) if rect.inflate(0, 8).collidepoint(pos)), None)

    def _set_slider(self, pos) -> None:
        rect = self._slider_rects()[self._slider]
        value = round(255 * min(1.0, max(0.0, (pos[0] - rect.left) / rect.width)))
        color = list(self.color)
        color[self._slider] = value
        self.color = tuple(color)

    # --- drawing the editor ---------------------------------------------------------------------------------

    def surface(self, name):
        image = self.frames.images[name]
        key = (id(image), self._version.get(name, 0))
        cached = self._surfaces.get(name)
        if not cached or cached[0] != key:
            cached = (key, pygame.image.frombuffer(image.tobytes(), image.size, "RGBA").copy())
            self._surfaces[name] = cached
        return cached[1]

    def draw(self, screen) -> None:
        self.buttons = []
        screen.fill(BG)
        self._draw_canvas(screen)
        self._draw_top(screen)
        self._draw_tools(screen)
        self._draw_side(screen)
        self._draw_frames(screen)

    def _font(self, size):
        if size not in self._fonts:
            self._fonts[size] = pygame.font.Font(None, size)
        return self._fonts[size]

    def _text(self, screen, text, pos, color=TEXT, size=18):
        screen.blit(self._font(size).render(str(text), True, color), pos)

    def _button(self, screen, rect, label, action, on=False, key=""):
        rect = pygame.Rect(rect)
        pygame.draw.rect(screen, (24, 70, 62) if on else PANEL, rect, border_radius=6)
        pygame.draw.rect(screen, ACCENT if on else EDGE, rect, width=1, border_radius=6)
        words = self._font(18).render(label, True, TEXT)
        screen.blit(words, words.get_rect(center=rect.center))
        self.buttons.append(Button(rect, label, action, key))

    def _draw_canvas(self, screen):
        area, image = self.canvas, self.image()
        pygame.draw.rect(screen, (3, 12, 11), area)
        width, height = image.width * self.zoom, image.height * self.zoom
        target = pygame.Rect(self.offset[0], self.offset[1], width, height)
        screen.set_clip(area)
        if self.toggles["face"]:
            pygame.draw.rect(screen, pf.FACE_BACKGROUND[:3], target)
        else:  # clear pixels show as a checkerboard
            screen.blit(self.checker(width, height), target)
        names = self.frames.names
        index = names.index(self.current)
        if self.toggles["onion"] and index > 0 and self.frames.images[names[index - 1]].size == image.size:
            ghost = pygame.transform.scale(self.surface(names[index - 1]), (width, height))
            ghost.set_alpha(80)
            screen.blit(ghost, target)
        screen.blit(pygame.transform.scale(self.surface(self.current), (width, height)), target)
        if self.toggles["grid"] and self.zoom >= 8:
            for x in range(image.width + 1):
                pygame.draw.line(screen, (30, 60, 55), (target.left + x * self.zoom, target.top),
                                 (target.left + x * self.zoom, target.bottom))
            for y in range(image.height + 1):
                pygame.draw.line(screen, (30, 60, 55), (target.left, target.top + y * self.zoom),
                                 (target.right, target.top + y * self.zoom))
        if self.toggles["mirror"]:
            middle = target.left + width // 2
            pygame.draw.line(screen, WARN, (middle, target.top), (middle, target.bottom))
        pygame.draw.rect(screen, EDGE, target, width=1)
        screen.set_clip(None)

    def checker(self, width, height, cell=None):
        """The checkerboard behind clear pixels, made once for each size."""
        cell = cell or max(4, self.zoom * max(1, 8 // self.zoom))
        key = (width, height, cell)
        if key not in self._checker:
            board = pygame.Surface((width, height))
            board.fill((96, 104, 102))
            for y in range(0, height, cell):
                for x in range((y // cell) % 2 * cell, width, 2 * cell):
                    board.fill((70, 78, 76), pygame.Rect(x, y, cell, cell))
            if len(self._checker) > 8:
                self._checker.clear()
            self._checker[key] = board
        return self._checker[key]

    def _draw_top(self, screen):
        pygame.draw.rect(screen, PANEL, (0, 0, self.size[0], TOP))
        for i, (label, action) in enumerate((("Open", self.open_folder), ("New", self.new_set),
                                             ("Save", self.save), ("Export", self.export))):
            self._button(screen, (8 + i * 74, 8, 68, 28), label, action)
        image = self.image()
        mark = "  (unsaved)" if self.frames.unsaved else ""
        self._text(screen, f"{self.frames.folder.name or self.frames.folder}  /  {self.current}  "
                           f"{image.width}x{image.height}  x{self.zoom}{mark}", (312, 15),
                   WARN if mark else TEXT, 20)
        if self.status and time.monotonic() < self.status_until:
            self._text(screen, self.status, (312, 31), ACCENT, 16)

    def _draw_tools(self, screen):
        pygame.draw.rect(screen, PANEL, (0, TOP, LEFT, self.size[1] - TOP))
        y = TOP + 10
        for key, label, letter in TOOLS:
            self._button(screen, (8, y, LEFT - 16, 30), f"{label} {letter}", lambda k=key: setattr(self, "tool", k),
                         on=self.tool == key)
            y += 36
        y += 10
        for key, label, letter in TOGGLES:
            self._button(screen, (8, y, LEFT - 16, 30), f"{label} {letter}",
                         lambda k=key: self.toggles.__setitem__(k, not self.toggles[k]), on=self.toggles[key])
            y += 36
        self._text(screen, f"Brush {self.brush}", (12, y + 8), DIM)
        self._button(screen, (8, y + 28, 34, 26), "-", lambda: setattr(self, "brush", max(1, self.brush - 1)))
        self._button(screen, (48, y + 28, 34, 26), "+", lambda: setattr(self, "brush", min(16, self.brush + 1)))

    def _draw_side(self, screen):
        x0 = self.size[0] - RIGHT
        pygame.draw.rect(screen, PANEL, (x0, TOP, RIGHT, self.size[1] - TOP - BOTTOM))
        self._text(screen, "Colors", (x0 + 14, TOP + 10), DIM)
        size, columns = 26, 8
        for i, color in enumerate(self.colors[:32]):
            rect = pygame.Rect(x0 + 14 + (i % columns) * (size + 2), TOP + 30 + (i // columns) * (size + 2), size, size)
            pygame.draw.rect(screen, color[:3], rect)
            if tuple(color) == tuple(self.color):
                pygame.draw.rect(screen, ACCENT, rect.inflate(4, 4), width=2)
            self.buttons.append(Button(rect, "color", lambda c=color: setattr(self, "color", tuple(c))))
        y = TOP + 30 + 4 * (size + 2) + 8
        pygame.draw.rect(screen, (96, 104, 102), (x0 + 14, y, 50, 50))
        swatch = pygame.Surface((50, 50), pygame.SRCALPHA)
        swatch.fill(self.color)
        screen.blit(swatch, (x0 + 14, y))
        self._text(screen, "#%02x%02x%02x  alpha %d" % (*self.color[:3], self.color[3]), (x0 + 72, y + 6), TEXT, 18)
        self._button(screen, (x0 + 72, y + 24, 110, 24), "Keep color", self.keep_color)
        for i, (rect, name) in enumerate(zip(self._slider_rects(), "RGBA")):
            self._text(screen, name, (rect.left - 16, rect.top), DIM)
            pygame.draw.rect(screen, (30, 50, 46), rect, border_radius=4)
            knob = rect.left + rect.width * self.color[i] // 255
            pygame.draw.rect(screen, ACCENT, (knob - 3, rect.top - 2, 6, rect.height + 4), border_radius=2)
        self._draw_preview(screen, x0, TOP + 316)

    def _draw_preview(self, screen, x0, y):
        self._text(screen, f"Preview  {self.frames.fps:g} frames a second", (x0 + 14, y), DIM)
        box = pygame.Rect(x0 + 14, y + 20, RIGHT - 28, RIGHT - 60)
        if self.toggles["face"]:
            pygame.draw.rect(screen, pf.FACE_BACKGROUND[:3], box)
        else:
            screen.blit(self.checker(box.width, box.height, 8), box)
        names = self.frames.names
        if self.playing:
            now = time.monotonic()
            if now - self.play_clock >= 1.0 / self.frames.fps:
                self.play_index, self.play_clock = (self.play_index + 1) % len(names), now
            name = names[self.play_index % len(names)]
        else:
            name = self.current
        frame = self.surface(name)
        scale = max(1, min(box.width // frame.get_width(), box.height // frame.get_height()))
        if scale == 1 and (frame.get_width() > box.width or frame.get_height() > box.height):
            ratio = min(box.width / frame.get_width(), box.height / frame.get_height())
            shown = pygame.transform.smoothscale(frame, (int(frame.get_width() * ratio), int(frame.get_height() * ratio)))
        else:
            shown = pygame.transform.scale(frame, (frame.get_width() * scale, frame.get_height() * scale))
        screen.blit(shown, shown.get_rect(center=box.center))
        y = box.bottom + 8
        self._button(screen, (x0 + 14, y, 70, 26), "Stop P" if self.playing else "Play P",
                     lambda: setattr(self, "playing", not self.playing), on=self.playing)
        self._button(screen, (x0 + 90, y, 34, 26), "-", lambda: self._fps(-1))
        self._button(screen, (x0 + 130, y, 34, 26), "+", lambda: self._fps(1))

    def keep_color(self):
        """The color made with the sliders, first after BMO's own in the palette."""
        if tuple(self.color) not in self.colors:
            self.colors.insert(len(pf.BMO_COLORS), tuple(self.color))
            del self.colors[32:]

    def _fps(self, by):
        self.frames.fps = max(1.0, min(60.0, self.frames.fps + by))
        self.frames.order_changed = True

    def _draw_frames(self, screen):
        top = self.size[1] - BOTTOM
        pygame.draw.rect(screen, PANEL, (LEFT, top, self.size[0] - LEFT, BOTTOM))
        for i, (label, action) in enumerate((("+ New", self.new_frame), ("Copy", lambda: self.new_frame(True)),
                                             ("Delete", self.delete_frame), ("< Move", lambda: self.move_frame(-1)),
                                             ("Move >", lambda: self.move_frame(1)))):
            self._button(screen, (LEFT + 10 + i * 76, top + 8, 70, 24), label, action)
        x = LEFT + 10
        names = self.frames.names
        start = max(0, min(names.index(self.current) - 4, len(names) - 1))
        for name in names[start:]:
            if x + 76 > self.size[0]:
                break
            rect = pygame.Rect(x, top + 38, 72, 72)
            pygame.draw.rect(screen, pf.FACE_BACKGROUND[:3], rect)  # the face's dark eyes show on it
            thumb = self.surface(name)
            ratio = min(64 / thumb.get_width(), 64 / thumb.get_height())
            small = pygame.transform.smoothscale(thumb, (max(1, int(thumb.get_width() * ratio)),
                                                         max(1, int(thumb.get_height() * ratio))))
            screen.blit(small, small.get_rect(center=rect.center))
            pygame.draw.rect(screen, ACCENT if name == self.current else EDGE, rect,
                             width=2 if name == self.current else 1)
            self.buttons.append(Button(rect, name, lambda n=name: self.select(n)))
            x += 78


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BMO's frame editor")
    parser.add_argument("folder", nargs="?", default=str(ROOT / "sprites"), help="a folder of PNG frames")
    parser.add_argument("--new", action="store_true", help="start a new set of blank frames in FOLDER")
    parser.add_argument("--size", default="32x32", help="new frames' size, e.g. 32x32")
    parser.add_argument("--frames", type=int, default=4, help="how many new frames")
    args = parser.parse_args(argv)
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
    screen = pygame.display.set_mode((1280, 800), pygame.RESIZABLE)
    editor = FrameEditor(frames, screen.get_size())
    clock = pygame.time.Clock()
    while True:
        for event in pygame.event.get():
            if not editor.handle(event):
                pygame.quit()
                return 0
            if event.type == pygame.VIDEORESIZE:
                screen = pygame.display.set_mode(editor.size, pygame.RESIZABLE)
        editor.draw(screen)
        pygame.display.flip()
        clock.tick(60)


if __name__ == "__main__":
    raise SystemExit(main())
