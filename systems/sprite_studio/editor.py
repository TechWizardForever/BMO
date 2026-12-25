"""The frame editor's drawing screen (roadmap #3; redrawn 2026-12-23): one set of frames on a canvas, with the tools.

Left mouse draws with the tool, right mouse picks a color, the wheel zooms, the middle button (or Space) drags the
picture. Keys: B pencil, E eraser, F fill, I picker, L line, R box, C ellipse (Shift for filled ones), S select (drag a
box; drag inside it to move what's in it; Ctrl+C, Ctrl+X, Ctrl+V; Delete clears it; Enter or Esc puts it down),
M mirror, G grid, O onion skin, V on the face's color, [ ] brush size, H flip (Shift+H upside down), Shift+arrows move
the picture (or what's picked), Left/Right the frame before or after, Alt+Left/Right move the frame in the order,
Ctrl+N new frame, Ctrl+D copy, Delete removes it, P plays the frames, Ctrl+Z / Ctrl+Y undo and redo, Ctrl+S save,
Ctrl+E export them side by side. The frames themselves are systems/pixel_frames.py.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pygame

from systems import pixel_frames as pf
from systems.sprite_studio import look
from systems.sprite_studio.widgets import ColorPicker, Hits, button, hex_of

TITLE = "BMO Frame Editor"
TOP, LEFT, RIGHT, BOTTOM = 60, 84, 236, 128
TOOLS = (("pencil", "pencil", "Pencil  B"), ("eraser", "eraser", "Eraser  E"), ("fill", "fill", "Fill  F"),
         ("picker", "picker", "Pick a color  I"), ("line", "line", "Line  L"), ("box", "box", "Box  R (Shift: filled)"),
         ("ellipse", "ellipse", "Ellipse  C (Shift: filled)"), ("select", "select", "Select and move  S"))
TOGGLES = (("mirror", "mirror", "Mirror  M"), ("grid", "grid", "Grid  G"), ("onion", "onion", "Onion skin  O"),
           ("face", "face", "On the face's color  V"))


def boxes_available() -> bool:
    """A save or open box can be shown: zenity's on Linux, Windows' own there."""
    return os.name == "nt" or bool(shutil.which("zenity"))


def _zenity(*args: str) -> str | None:
    """What zenity's dialog gave back, or None when it was cancelled or zenity isn't here. On Windows (2026-12-23) the
    same box is Windows' own (zenity is Linux only)."""
    if os.name == "nt":
        return windows_box(args)
    if not shutil.which("zenity"):
        return None
    try:
        done = subprocess.run(["zenity", *args], capture_output=True, text=True, timeout=600, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def windows_box(args, tk=None, boxes=None) -> str | None:
    """zenity's file boxes (--file-selection, --save, --confirm-overwrite, --filename=, --title=, --file-filter=) as
    Windows' own, through tkinter; the path chosen, or None when cancelled."""
    options = dict(arg.split("=", 1) if "=" in arg else (arg, "") for arg in args)
    if "--file-selection" not in options:
        return None
    if tk is None:
        import tkinter as tk
        from tkinter import filedialog as boxes
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)   # over the editor's window, not behind it
    try:
        kind = {"parent": root, "title": options.get("--title", "")}
        if options.get("--file-filter"):
            kind["filetypes"] = [(options["--file-filter"], options["--file-filter"]), ("*", "*")]
        if "--save" in options:
            default = Path(options.get("--filename") or Path.home())
            chosen = boxes.asksaveasfilename(initialdir=str(default.parent), initialfile=default.name,
                                             confirmoverwrite="--confirm-overwrite" in options, **kind)
        else:
            chosen = boxes.askopenfilename(**kind)
    finally:
        root.destroy()
    return str(chosen) if chosen else None


def parse_size(text: str) -> tuple[int, int]:
    width, _, height = str(text).lower().partition("x")
    size = (int(width), int(height or width))
    if not all(1 <= n <= 1024 for n in size):
        raise ValueError("frames are 1 to 1024 pixels on a side")
    return size


class FrameEditor:
    """One set of frames. `labels` names frames in plain words (a face's parts); `back` returns to the screen before;
    `fixed` sets (a face's parts) keep their frames, none added or removed; `face_color` is the character's."""

    def __init__(self, frames: pf.FrameSet, size=(1280, 800), *, title="", labels=None, back=None, fixed=False,
                 face_color=None):
        self.frames = frames
        self.current = frames.names[0]
        self.tool, self.brush, self.filled = "pencil", 1, False
        # a face's parts are drawn on its color, as the face shows them (V shows what's see-through instead)
        self.toggles = {"mirror": False, "grid": True, "onion": False, "face": bool(fixed and face_color)}
        self.colors = pf.palette(frames.images.values())
        self.picker = ColorPicker(pf.BMO_COLORS[1])
        self.recent: list = []
        self.zoom, self.offset = 1, [0, 0]
        self.playing, self.play_index, self.play_clock = False, 0, 0.0
        self.status, self.status_until = "", 0.0
        self.quit_asked = False
        self.title, self.labels, self.back, self.fixed = title, dict(labels or {}), back, fixed
        self.face_color = tuple(face_color or pf.FACE_BACKGROUND[:3])
        self.selection = None                # {"box": (l, t, r, b), "piece": Image | None, "at": (x, y), "grab": ...}
        self.clipboard = None
        self._drag = None
        self._pan = None
        self._space = False
        self._surfaces, self._version = {}, {}
        self._checker = {}
        self.size = size
        self.hits = Hits()
        self.fit()

    @property
    def color(self):
        return self.picker.color

    @color.setter
    def color(self, value):
        self.picker.set(tuple(value))

    # --- layout -----------------------------------------------------------------------------------------

    @property
    def canvas(self) -> pygame.Rect:
        w, h = self.size
        return pygame.Rect(LEFT + 12, TOP + 12, max(60, w - LEFT - RIGHT - 24), max(60, h - TOP - BOTTOM - 24))

    def image(self):
        return self.frames.images[self.current]

    def fit(self) -> None:
        """The whole frame as big as the canvas allows, in the middle."""
        image, area = self.image(), self.canvas
        self.zoom = max(1, min((area.width - 24) // image.width, (area.height - 24) // image.height))
        self.offset = [area.centerx - image.width * self.zoom // 2, area.centery - image.height * self.zoom // 2]

    def to_pixel(self, pos):
        return ((pos[0] - self.offset[0]) // self.zoom, (pos[1] - self.offset[1]) // self.zoom)

    def say(self, text: str, seconds: float = 4.0) -> None:
        self.status, self.status_until = text, time.monotonic() + seconds

    def changed(self, name=None) -> None:
        name = name or self.current
        self._version[name] = self._version.get(name, 0) + 1

    def label(self, name) -> str:
        return self.labels.get(name, name)

    def short_label(self, name) -> str:
        """For under a small thumbnail: "L open", "O, U", "Resting"."""
        words = self.label(name)
        for long, short in (("Left eye, ", "L "), ("Right eye, ", "R "), ("Mouth for ", ""), ("Mouth, resting", "Resting"),
                            ("half open", "half")):
            words = words.replace(long, short)
        return words

    # --- frames -------------------------------------------------------------------------------------------

    def select(self, name: str) -> None:
        if name in self.frames.names and name != self.current:
            self.put_down()
            before = self.frames.images.get(self.current)  # None when the shown frame was just deleted
            self.current = name
            if before is None or before.size != self.image().size:
                self.fit()

    def step(self, by: int) -> None:
        names = self.frames.names
        self.select(names[(names.index(self.current) + by) % len(names)])

    def new_frame(self, copy=False) -> None:
        if self.fixed:
            self.say("A face has just these parts; nothing to add here.")
            return
        self.put_down()
        self.current = self.frames.add(self.current, copy=copy)
        self.changed()

    def delete_frame(self) -> None:
        if self.fixed:
            self.say("A face needs every one of its parts.")
            return
        shown = self.frames.delete(self.current)
        if shown is None:
            self.say("A set needs at least one frame.")
        else:
            self.say(f"Removed {self.current}; saving keeps it in .deleted.")
            self.select(shown)

    def move_frame(self, by: int) -> None:
        if not self.fixed:
            self.frames.move(self.current, by)

    def undo(self) -> None:
        self.put_down()
        if self.frames.undo(self.current):
            self.changed()

    def redo(self) -> None:
        if self.frames.redo(self.current):
            self.changed()

    def transform(self, how) -> None:
        self.put_down()
        self.frames.replace(self.current, how(self.image()))
        self.changed()

    def save(self) -> None:
        self.put_down()
        try:
            written = self.frames.save()
        except OSError as error:
            self.say(f"Couldn't save: {error.strerror or error}", 8)
            return
        self.say(f"Saved {len(written)} file{'s' if len(written) != 1 else ''}.")

    def export(self) -> None:
        default = Path.home() / "Pictures" / f"{self.frames.folder.name or 'frames'}-strip.png"
        from systems.sprite_studio import editor as me  # tests change _zenity here
        chosen = me._zenity("--file-selection", "--save", "--confirm-overwrite", f"--filename={default}",
                            "--title=Save the frames side by side", "--file-filter=*.png")
        if not chosen:
            self.say("Export needs zenity's save box." if not boxes_available() else "Not exported.")
            return
        path = Path(chosen if chosen.lower().endswith(".png") else chosen + ".png")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.frames.strip().save(path)
        except OSError as error:
            self.say(f"Couldn't export: {error.strerror or error}", 8)
            return
        self.say(f"Exported {len(self.frames.names)} frames to {path}.")

    def close(self) -> bool:
        """True when it can close now; with unsaved changes the first close only warns."""
        self.put_down()
        if self.frames.unsaved and not self.quit_asked:
            self.quit_asked = True
            self.say("Unsaved changes: Ctrl+S saves them, or close again to leave without saving.", 10)
            return False
        return True

    def go_back(self) -> None:
        if self.back is not None and self.close():
            self.back()

    # --- drawing with the tools -------------------------------------------------------------------------------

    def paint_color(self):
        return pf.CLEAR if self.tool == "eraser" else self.color

    def use_color(self, color) -> None:
        self.color = color
        if tuple(color) in self.recent:
            self.recent.remove(tuple(color))
        self.recent.insert(0, tuple(color))
        del self.recent[8:]

    def press(self, pixel, shift=False) -> None:
        image, mirror = self.image(), self.toggles["mirror"]
        if self.tool == "picker":
            picked = pf.pick(image, *pixel)
            if picked is not None:
                self.use_color(picked)
            return
        if self.tool == "select":
            self.press_select(pixel)
            return
        if not (0 <= pixel[0] < image.width and 0 <= pixel[1] < image.height):
            return
        if self.tool == "fill":
            if pf.fill(image.copy(), *pixel, self.color):
                pf.fill(self.frames.before_change(self.current), *pixel, self.color)
                self.changed()
                self.use_color(self.color)
            return
        self.filled = shift
        if self.tool in ("pencil", "eraser"):
            pf.paint(self.frames.before_change(self.current), *pixel, self.paint_color(), self.brush, mirror)
            self.changed()
            if self.tool == "pencil":
                self.use_color(self.color)
        else:
            self.frames.before_change(self.current)  # the shape's undo step: the frame before it
        self._drag = (pixel, pixel, image.copy())

    def drag(self, pixel) -> None:
        start, last, before = self._drag
        if self.tool in ("pencil", "eraser"):
            pf.line(self.image(), last, pixel, self.paint_color(), self.brush, self.toggles["mirror"])
        else:  # a line, box or ellipse follows the mouse until it's let go
            image = before.copy()
            shape = {"line": lambda: pf.line(image, start, pixel, self.color, self.brush, self.toggles["mirror"]),
                     "box": lambda: pf.rectangle(image, start, pixel, self.color, self.filled, self.toggles["mirror"]),
                     "ellipse": lambda: pf.ellipse(image, start, pixel, self.color, self.filled,
                                                   self.toggles["mirror"])}[self.tool]
            shape()
            self.frames.images[self.current] = image
        self._drag = (start, pixel, before)
        self.changed()

    def release(self, pixel) -> None:
        if self._drag and self.tool in ("line", "box", "ellipse"):
            self.drag(pixel)
            self.use_color(self.color)
        self._drag = None

    # --- the select tool --------------------------------------------------------------------------------------

    def _inside(self, pixel) -> bool:
        if not self.selection:
            return False
        left, top = self.selection["at"]
        box = self.selection["box"]
        width, height = box[2] - box[0], box[3] - box[1]
        return left <= pixel[0] < left + width and top <= pixel[1] < top + height

    def press_select(self, pixel) -> None:
        if self.selection and self._inside(pixel):
            if self.selection["piece"] is None:  # lifted now: one undo step for the whole move
                self.selection["piece"] = pf.cut_out(self.frames.before_change(self.current), self.selection["box"])
                self.changed()
            at = self.selection["at"]
            self.selection["grab"] = (pixel[0] - at[0], pixel[1] - at[1])
            return
        self.put_down()
        self.selection = {"start": pixel, "box": None, "piece": None, "at": pixel, "grab": None}

    def drag_select(self, pixel) -> None:
        if not self.selection:
            return
        if self.selection.get("grab") is not None:
            grab = self.selection["grab"]
            self.selection["at"] = (pixel[0] - grab[0], pixel[1] - grab[1])
        else:
            box = pf.box_of(self.selection["start"], pixel, self.image().size)
            self.selection["box"], self.selection["at"] = box, (box[:2] if box else self.selection["at"])

    def release_select(self) -> None:
        if self.selection:
            self.selection["grab"] = None
            if self.selection["box"] is None:
                self.selection = None

    def put_down(self) -> None:
        """What's picked and moved goes into the frame where it is now."""
        if self.selection and self.selection.get("piece") is not None:
            pf.put(self.image(), self.selection["piece"], self.selection["at"])
            self.changed()
        self.selection = None

    def copy_selection(self, cut=False) -> None:
        if not self.selection or not self.selection.get("box"):
            return
        if self.selection["piece"] is not None:
            self.clipboard = self.selection["piece"].copy()
            if cut:
                self.selection = None
                self.changed()
            return
        image = self.frames.before_change(self.current) if cut else self.image()
        self.clipboard = pf.cut_out(image, self.selection["box"], clear=cut)
        if cut:
            self.selection = None
            self.changed()
        self.say("Cut." if cut else "Copied.", 2)

    def paste(self) -> None:
        if self.clipboard is None:
            return
        self.put_down()
        self.frames.before_change(self.current)
        self.tool = "select"
        self.selection = {"start": (0, 0), "box": (0, 0, self.clipboard.width, self.clipboard.height),
                          "piece": self.clipboard.copy(), "at": (0, 0), "grab": None}
        self.changed()
        self.say("Pasted at the top left: drag it where it goes.", 4)

    def clear_selection(self) -> None:
        if not self.selection or not self.selection.get("box"):
            return
        if self.selection["piece"] is None:
            pf.cut_out(self.frames.before_change(self.current), self.selection["box"])
        self.selection = None
        self.changed()

    # --- events ---------------------------------------------------------------------------------------------

    def handle(self, event) -> bool:
        """One event; False when the editor should close."""
        if event.type == pygame.QUIT:
            return not self.close()
        if event.type == pygame.VIDEORESIZE:
            self.size = (max(800, event.w), max(560, event.h))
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
            self.hits.hover(event.pos)
            self.mouse_move(event)
        elif event.type == pygame.MOUSEBUTTONUP:
            if event.button == 1:
                if self._drag:
                    self.release(self.to_pixel(event.pos))
                if self.tool == "select":
                    self.release_select()
                self.picker.release()
            if event.button in (1, 2):
                self._pan = None
        return True

    def key(self, event) -> bool:
        ctrl, shift, alt = (event.mod & pygame.KMOD_CTRL, event.mod & pygame.KMOD_SHIFT, event.mod & pygame.KMOD_ALT)
        k = event.key
        if ctrl:
            actions = {pygame.K_z: self.redo if shift else self.undo, pygame.K_y: self.redo, pygame.K_s: self.save,
                       pygame.K_e: self.export, pygame.K_n: self.new_frame, pygame.K_d: lambda: self.new_frame(True),
                       pygame.K_c: self.copy_selection, pygame.K_x: lambda: self.copy_selection(cut=True),
                       pygame.K_v: self.paste}
            if k == pygame.K_q:
                return not self.close()
            if k in actions:
                actions[k]()
            return True
        arrows = {pygame.K_LEFT: (-1, 0), pygame.K_RIGHT: (1, 0), pygame.K_UP: (0, -1), pygame.K_DOWN: (0, 1)}
        if k in arrows:
            dx, dy = arrows[k]
            if self.selection and self.selection.get("piece") is not None:
                at = self.selection["at"]
                self.selection["at"] = (at[0] + dx, at[1] + dy)
            elif shift:
                self.transform(lambda image: pf.nudge(image, dx, dy))
            elif alt and dx:
                self.move_frame(dx)
            elif dx:
                self.step(dx)
            return True
        letters = {pygame.K_b: "pencil", pygame.K_e: "eraser", pygame.K_f: "fill", pygame.K_i: "picker",
                   pygame.K_l: "line", pygame.K_r: "box", pygame.K_c: "ellipse", pygame.K_s: "select"}
        toggles = {pygame.K_m: "mirror", pygame.K_g: "grid", pygame.K_o: "onion", pygame.K_v: "face"}
        if k in letters:
            if letters[k] != "select":
                self.put_down()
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
        elif k in (pygame.K_DELETE, pygame.K_BACKSPACE):
            if self.selection and self.selection.get("box"):
                self.clear_selection()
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
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.put_down()
        elif k == pygame.K_ESCAPE:
            if self.selection:
                self.put_down()
            elif self._drag:
                self._drag = None
            elif self.back is not None:
                self.go_back()
        return True

    def zoom_at(self, pos, direction: int) -> None:
        before = self.zoom
        self.zoom = max(1, min(64, self.zoom + direction * max(1, self.zoom // 4)))
        if self.zoom != before:  # the pixel under the mouse stays under it
            for i in (0, 1):
                self.offset[i] = int(pos[i] - (pos[i] - self.offset[i]) * self.zoom / before)

    def _picker_at(self):
        return self.size[0] - RIGHT + 30, TOP + 20

    def mouse_down(self, event) -> None:
        if event.button == 1 and self.picker.press(event.pos, *self._picker_at()):
            return
        if event.button == 1 and self.hits.click(event.pos):
            return
        if not self.canvas.collidepoint(event.pos):
            return
        if event.button == 2 or (event.button == 1 and self._space):
            self._pan = (event.pos, list(self.offset))
        elif event.button == 3:
            picked = pf.pick(self.image(), *self.to_pixel(event.pos))
            if picked is not None:
                self.use_color(picked)
        elif event.button == 1:
            self.press(self.to_pixel(event.pos), bool(pygame.key.get_mods() & pygame.KMOD_SHIFT))

    def mouse_move(self, event) -> None:
        if self.picker.dragging:
            self.picker.move(event.pos, *self._picker_at())
        elif self._pan:
            start, offset = self._pan
            self.offset = [offset[0] + event.pos[0] - start[0], offset[1] + event.pos[1] - start[1]]
        elif self.tool == "select" and event.buttons[0] and self.selection:
            self.drag_select(self.to_pixel(event.pos))
        elif self._drag and event.buttons[0]:
            pixel = self.to_pixel(event.pos)
            if pixel != self._drag[1]:
                self.drag(pixel)

    # --- drawing the editor ---------------------------------------------------------------------------------

    def surface(self, name):
        image = self.frames.images[name]
        key = (id(image), self._version.get(name, 0))
        cached = self._surfaces.get(name)
        if not cached or cached[0] != key:
            cached = (key, pygame.image.frombuffer(image.tobytes(), image.size, "RGBA").copy())
            self._surfaces[name] = cached
        return cached[1]

    def checker(self, width, height, cell=None):
        """The checkerboard behind see-through pixels, made once for each size."""
        cell = cell or max(4, self.zoom * max(1, 8 // self.zoom))
        key = (width, height, cell)
        if key not in self._checker:
            if len(self._checker) > 8:
                self._checker.clear()
            self._checker[key] = look.checker((width, height), cell)
        return self._checker[key]

    def draw(self, screen) -> None:
        self.hits.clear()
        screen.fill(look.TEAL)
        self._draw_canvas(screen)
        self._draw_top(screen)
        self._draw_tools(screen)
        self._draw_side(screen)
        self._draw_frames(screen)
        self.hits.tip(screen)

    def _draw_canvas(self, screen):
        area, image = self.canvas, self.image()
        bezel = look.panel(screen, area.inflate(16, 16), look.TEAL_DARK, sunk=True)
        pygame.draw.rect(screen, look.TEAL_DEEP, bezel)
        width, height = image.width * self.zoom, image.height * self.zoom
        target = pygame.Rect(self.offset[0], self.offset[1], width, height)
        screen.set_clip(area)
        if self.toggles["face"]:
            pygame.draw.rect(screen, self.face_color, target)
        else:
            screen.blit(self.checker(width, height), target)
        names = self.frames.names
        index = names.index(self.current)
        if self.toggles["onion"] and index > 0 and self.frames.images[names[index - 1]].size == image.size:
            ghost = pygame.transform.scale(self.surface(names[index - 1]), (width, height))
            ghost.set_alpha(80)
            screen.blit(ghost, target)
        screen.blit(pygame.transform.scale(self.surface(self.current), (width, height)), target)
        if self.selection and self.selection.get("piece") is not None:
            piece = self.selection["piece"]
            shown = pygame.image.frombuffer(piece.tobytes(), piece.size, "RGBA")
            at = self.selection["at"]
            screen.blit(pygame.transform.scale(shown, (piece.width * self.zoom, piece.height * self.zoom)),
                        (target.left + at[0] * self.zoom, target.top + at[1] * self.zoom))
        if self.toggles["grid"] and self.zoom >= 8:
            for x in range(image.width + 1):
                pygame.draw.line(screen, look.CHECK_A, (target.left + x * self.zoom, target.top),
                                 (target.left + x * self.zoom, target.bottom))
            for y in range(image.height + 1):
                pygame.draw.line(screen, look.CHECK_A, (target.left, target.top + y * self.zoom),
                                 (target.right, target.top + y * self.zoom))
        if self.toggles["mirror"]:
            middle = target.left + width // 2
            pygame.draw.line(screen, look.RED, (middle, target.top), (middle, target.bottom), 2)
        if self.selection and self.selection.get("box"):
            box, at = self.selection["box"], self.selection["at"]
            marquee = pygame.Rect(target.left + at[0] * self.zoom, target.top + at[1] * self.zoom,
                                  (box[2] - box[0]) * self.zoom, (box[3] - box[1]) * self.zoom)
            dash = int(time.monotonic() * 8) % 2
            for i, colour in enumerate((look.INK, look.YELLOW)):
                pygame.draw.rect(screen, colour if dash else (look.YELLOW, look.INK)[i], marquee.inflate(i * 2, i * 2), 1)
        pygame.draw.rect(screen, look.INK, target, 1)
        screen.set_clip(None)

    def _draw_top(self, screen):
        bar = pygame.Rect(0, 0, self.size[0], TOP - 6)
        pygame.draw.rect(screen, look.TEAL_DEEP, bar)
        pygame.draw.line(screen, look.INK, (0, bar.bottom), (self.size[0], bar.bottom), 3)
        x = 10
        if self.back is not None:
            button(screen, self.hits, (x, 8, 96, 38), "Back", self.go_back, icon="back", tip="Back  Esc")
            x += 108
        image = self.image()
        title = self.title or (self.frames.folder.name or str(self.frames.folder))
        look.text(screen, title, (x, 6), color=look.CREAM, width=self.size[0] - x - 420)
        mark = "  unsaved" if self.frames.unsaved else ""
        look.text(screen, f"{self.label(self.current)}   {image.width} x {image.height}   x{self.zoom}{mark}",
                  (x, 28), color=look.YELLOW if mark else look.MINT, width=self.size[0] - x - 420)
        right = self.size[0] - 10
        for label, action, glyph, tip in (("Save", self.save, "save", "Save  Ctrl+S"),
                                          ("", self.redo, "redo", "Redo  Ctrl+Y"),
                                          ("", self.undo, "undo", "Undo  Ctrl+Z"),
                                          ("", self.export, "copy", "Export them side by side  Ctrl+E")):
            width = 104 if label else 48
            right -= width
            button(screen, self.hits, (right, 8, width, 38), label, action, icon=glyph, tip=tip,
                   fill=look.GREEN if label else None)
            right -= 8
        if self.status and time.monotonic() < self.status_until:
            words = look.font(look.TEXT).size(self.status)[0] + 24
            box = pygame.Rect(self.canvas.centerx - words // 2, self.canvas.bottom - 44, words, 32)
            look.panel(screen, box, look.CREAM, shadow=look.INK)
            look.text(screen, self.status, box.center, centre=True)

    def _draw_tools(self, screen):
        x, y = 12, TOP + 8
        for key, glyph, tip in TOOLS:
            button(screen, self.hits, (x, y, 60, 44), "", lambda k=key: self._pick_tool(k), icon=glyph,
                   on=self.tool == key, tip=tip)
            y += 50
        y += 8
        pygame.draw.line(screen, look.TEAL_DEEP, (x, y - 6), (x + 60, y - 6), 2)
        for key, glyph, tip in TOGGLES:
            button(screen, self.hits, (x, y, 60, 44), "", lambda k=key: self.toggles.__setitem__(k, not self.toggles[k]),
                   icon=glyph, on=self.toggles[key], tip=tip)
            y += 50
        look.text(screen, f"Brush {self.brush}", (x + 30, y + 10), centre=True)
        button(screen, self.hits, (x, y + 24, 28, 28), "-", lambda: setattr(self, "brush", max(1, self.brush - 1)),
               tip="Smaller brush  [")
        button(screen, self.hits, (x + 32, y + 24, 28, 28), "+", lambda: setattr(self, "brush", min(16, self.brush + 1)),
               tip="Bigger brush  ]")

    def _pick_tool(self, key):
        if key != "select":
            self.put_down()
        self.tool = key

    def _draw_side(self, screen):
        x0 = self.size[0] - RIGHT
        side = pygame.Rect(x0 + 6, TOP + 6, RIGHT - 12, self.size[1] - TOP - BOTTOM - 6)
        look.panel(screen, side, look.MINT)
        px, py = self._picker_at()
        bottom = self.picker.draw(screen, self.hits, px, py)
        swatch = pygame.Rect(px, bottom + 10, 44, 32)
        screen.blit(look.checker(swatch.size, 8), swatch)
        fill = pygame.Surface(swatch.size, pygame.SRCALPHA)
        fill.fill(self.color)
        screen.blit(fill, swatch)
        pygame.draw.rect(screen, look.INK, swatch, 2)
        look.text(screen, hex_of(self.color), (px + 54, bottom + 10))
        look.text(screen, f"see-through {round(100 - self.color[3] / 2.55)}%", (px + 54, bottom + 28),
                  color=look.TEAL_DEEP)
        y = bottom + 52
        look.text(screen, "Colors", (px, y - 2), color=look.TEAL_DEEP)
        y += 18
        shown = (self.recent + [c for c in self.colors if c not in self.recent])[:32]
        for i, colour in enumerate(shown):
            rect = pygame.Rect(px + (i % 8) * 21, y + (i // 8) * 21, 19, 19)
            pygame.draw.rect(screen, look.INK, rect)
            pygame.draw.rect(screen, colour[:3], rect.inflate(-4, -4))
            if tuple(colour) == tuple(self.color):
                pygame.draw.rect(screen, look.YELLOW, rect.inflate(4, 4), 2)
            self.hits.add(rect, lambda c=colour: self.use_color(tuple(c)), hex_of(colour))
        y += 4 * 21 + 10
        self._draw_preview(screen, px, y, side.bottom - y - 8)

    def _draw_preview(self, screen, x, y, height):
        if height < 60:
            return
        box = pygame.Rect(x, y, 168, max(40, height - 34))
        if self.toggles["face"]:
            pygame.draw.rect(screen, self.face_color, box)
        else:
            screen.blit(self.checker(box.width, box.height, 8), box)
        pygame.draw.rect(screen, look.INK, box, 2)
        names = self.frames.names
        if self.playing:
            now = time.monotonic()
            if now - self.play_clock >= 1.0 / self.frames.fps:
                self.play_index, self.play_clock = (self.play_index + 1) % len(names), now
            name = names[self.play_index % len(names)]
        else:
            name = self.current
        frame = self.surface(name)
        ratio = min((box.width - 8) / frame.get_width(), (box.height - 8) / frame.get_height())
        if ratio >= 1:
            ratio = int(ratio)
            shown = pygame.transform.scale(frame, (frame.get_width() * ratio, frame.get_height() * ratio))
        else:
            shown = pygame.transform.smoothscale(frame, (max(1, int(frame.get_width() * ratio)),
                                                         max(1, int(frame.get_height() * ratio))))
        screen.blit(shown, shown.get_rect(center=box.center))
        button(screen, self.hits, (x, box.bottom + 6, 80, 28), "Stop" if self.playing else "Play",
               lambda: setattr(self, "playing", not self.playing), icon="stop" if self.playing else "play",
               on=self.playing, tip="Play the frames  P")
        look.text(screen, f"{self.frames.fps:g}/s", (x + 127, box.bottom + 20), centre=True)
        button(screen, self.hits, (x + 86, box.bottom + 6, 24, 28), "-", lambda: self._fps(-1), tip="Slower")
        button(screen, self.hits, (x + 144, box.bottom + 6, 24, 28), "+", lambda: self._fps(1), tip="Faster")

    def _fps(self, by):
        self.frames.fps = max(1.0, min(60.0, self.frames.fps + by))
        self.frames.order_changed = True

    def _draw_frames(self, screen):
        top = self.size[1] - BOTTOM
        strip = pygame.Rect(LEFT + 6, top + 6, self.size[0] - LEFT - 12, BOTTOM - 12)
        look.panel(screen, strip, look.MINT)
        x = strip.left + 10
        if not self.fixed:
            for label, action, glyph, tip in (("", self.new_frame, "plus", "New frame  Ctrl+N"),
                                              ("", lambda: self.new_frame(True), "copy", "Copy this frame  Ctrl+D"),
                                              ("", self.delete_frame, "trash", "Remove this frame  Delete"),
                                              ("", lambda: self.move_frame(-1), "back", "Move it left  Alt+Left")):
                button(screen, self.hits, (x, strip.top + 10, 44, 40), label, action, icon=glyph, tip=tip,
                       fill=look.RED if glyph == "trash" else None)
                x += 48
            x += 8
        names = self.frames.names
        index = names.index(self.current)
        size = 76
        per_page = max(1, (strip.right - x - 10) // (size + 10))
        start = max(0, min(index - per_page // 2, len(names) - per_page))
        for name in names[start:start + per_page]:
            rect = pygame.Rect(x, strip.top + 8, size, size)
            pygame.draw.rect(screen, look.INK, rect)
            pygame.draw.rect(screen, self.face_color, rect.inflate(-4, -4))
            thumb = self.surface(name)
            ratio = min((size - 10) / thumb.get_width(), (size - 10) / thumb.get_height())
            small = pygame.transform.smoothscale(thumb, (max(1, int(thumb.get_width() * ratio)),
                                                         max(1, int(thumb.get_height() * ratio))))
            screen.blit(small, small.get_rect(center=rect.center))
            if name == self.current:
                pygame.draw.rect(screen, look.YELLOW, rect.inflate(6, 6), 3)
            look.text(screen, self.short_label(name), (rect.centerx, rect.bottom + 10), centre=True, width=size + 6)
            self.hits.add(rect, lambda n=name: self.select(n), self.label(name))
            x += size + 10
