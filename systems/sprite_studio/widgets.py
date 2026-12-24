"""The frame editor's controls (2026-12-23): buttons that light up under the mouse and say what they do, a color picker
(a square of shades for one color, a strip of colors, a strip of see-through), a box to type a name in, and a yes-or-no
question. Each screen draws them every frame and keeps their hit areas, so a click finds what's under it."""
from __future__ import annotations

import colorsys
import time

import numpy as np
import pygame

from systems.sprite_studio import look


class Hits:
    """Where each control was drawn this frame, what it does, and what it says when the mouse rests on it."""

    def __init__(self):
        self.areas: list[tuple[pygame.Rect, object, str]] = []
        self.mouse, self._since, self._over = (0, 0), 0.0, None

    def clear(self):
        self.areas = []

    def add(self, rect, action, tip=""):
        self.areas.append((pygame.Rect(rect), action, tip))

    def at(self, pos):
        for rect, action, tip in reversed(self.areas):
            if rect.collidepoint(pos):
                return rect, action, tip
        return None

    def click(self, pos) -> bool:
        found = self.at(pos)
        if found and found[1] is not None:
            found[1]()
            return True
        return False

    def hover(self, pos):
        found = self.at(pos)
        if (found and found[0]) != self._over:
            self._over, self._since = found and found[0], time.monotonic()
        self.mouse = pos
        return found

    def tip(self, screen):
        """After the mouse has rested a moment on a control, its words in a small box beside it."""
        found = self.at(self.mouse)
        if (found and found[0]) != self._over:  # a new control under the mouse: its moment starts now
            self._over, self._since = found and found[0], time.monotonic()
        if not found or not found[2] or time.monotonic() - self._since < 0.45:
            return
        words = found[2]
        width = look.font(look.TEXT).size(words)[0] + 16
        x = min(self.mouse[0] + 14, screen.get_width() - width - 4)
        y = min(self.mouse[1] + 18, screen.get_height() - 30)
        look.panel(screen, (x, y, width, 26), look.CREAM, shadow=look.INK)
        look.text(screen, words, (x + 8, y + 13), middle=True)


def button(screen, hits, rect, label="", action=None, *, icon=None, on=False, tip="", fill=None, enabled=True):
    rect = pygame.Rect(rect)
    over = enabled and rect.collidepoint(hits.mouse)
    colour = fill or (look.YELLOW if on else look.MINT_LIGHT if over else look.MINT)
    if not enabled:
        colour = look.TEAL_DARK
    inner = look.panel(screen, rect, colour, sunk=on)
    x = inner.left + 6
    if icon:
        picture = look.icon(icon)
        place = picture.get_rect(midleft=(x, inner.centery)) if label else picture.get_rect(center=inner.center)
        screen.blit(picture, place)
        x = place.right + 6
    if label:
        if icon:
            look.text(screen, label, (x, inner.centery), color=look.INK if enabled else look.TEAL_DEEP,
                      width=inner.right - x - 4, middle=True)
        else:
            look.text(screen, label, inner.center, color=look.INK if enabled else look.TEAL_DEEP, centre=True,
                      width=inner.width - 8)
    hits.add(rect, action if enabled else None, tip)
    return rect


# --- the color picker ---------------------------------------------------------------------------------------

class ColorPicker:
    """Hue, then shade within it, then how see-through (unless it's a color that's always solid, like a face's): drag
    in the square or along the strips."""

    def __init__(self, color=(4, 18, 22, 255), size=168, *, see_through=True):
        self.size, self.see_through = size, see_through
        self.set(color)
        self._square_for, self._square = None, None
        self._strip = None
        self.dragging = None

    def set(self, color):
        r, g, b = (c / 255 for c in color[:3])
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        self.h, self.s, self.v = (self.h if getattr(self, "h", None) is not None and s == 0 else h), s, v
        self.a = color[3] if len(color) > 3 else 255

    @property
    def color(self):
        r, g, b = colorsys.hsv_to_rgb(self.h, self.s, self.v)
        return (round(r * 255), round(g * 255), round(b * 255), int(self.a))

    def _square_surface(self):
        if self._square_for != self.h:
            n = self.size
            s = np.linspace(0, 1, n)[None, :]
            v = np.linspace(1, 0, n)[:, None]
            r, g, b = colorsys.hsv_to_rgb(self.h, 1, 1)
            top = np.array([r, g, b])
            rgb = (v[..., None] * ((1 - s[..., None]) + s[..., None] * top)) * 255
            self._square = pygame.surfarray.make_surface(rgb.transpose(1, 0, 2).astype(np.uint8))
            self._square_for = self.h
        return self._square

    def _hue_surface(self):
        if self._strip is None:
            row = np.array([colorsys.hsv_to_rgb(i / self.size, 1, 1) for i in range(self.size)]) * 255
            self._strip = pygame.surfarray.make_surface(np.repeat(row[:, None, :], 14, axis=1).astype(np.uint8))
        return self._strip

    def rects(self, x, y):
        """The square, the color strip and, if it has one, the see-through strip."""
        strips = (pygame.Rect(x, y, self.size, self.size), pygame.Rect(x, y + self.size + 10, self.size, 14),
                  pygame.Rect(x, y + self.size + 32, self.size, 14))
        return strips if self.see_through else strips[:2]

    def draw(self, screen, hits, x, y):
        rects = self.rects(x, y)
        for rect in rects:
            pygame.draw.rect(screen, look.INK, rect.inflate(4, 4))
        square, hue = rects[:2]
        screen.blit(self._square_surface(), square)
        screen.blit(self._hue_surface(), hue)
        sx, sy = square.left + round(self.s * (self.size - 1)), square.top + round((1 - self.v) * (self.size - 1))
        pygame.draw.rect(screen, look.CREAM if self.v < 0.5 else look.INK, (sx - 3, sy - 3, 7, 7), 2)
        hits.add(square, None, "Shade: drag to pick")
        hits.add(hue, None, "Color")
        self._marker(screen, hue, self.h)
        if not self.see_through:
            return hue.bottom
        alpha = rects[2]
        screen.blit(look.checker(alpha.size, 7), alpha)
        strip = pygame.Surface(alpha.size, pygame.SRCALPHA)
        r, g, b, _ = self.color
        for i in range(alpha.width):
            pygame.draw.line(strip, (r, g, b, int(255 * i / max(1, alpha.width - 1))), (i, 0), (i, alpha.height))
        screen.blit(strip, alpha)
        self._marker(screen, alpha, self.a / 255)
        hits.add(alpha, None, "How see-through")
        return alpha.bottom

    @staticmethod
    def _marker(screen, rect, value):
        """Where a strip's value is: a small upright bar across it."""
        px = rect.left + round(value * (rect.width - 1))
        pygame.draw.rect(screen, look.INK, (px - 2, rect.top - 3, 5, rect.height + 6))
        pygame.draw.rect(screen, look.CREAM, (px - 1, rect.top - 2, 3, rect.height + 4))

    def press(self, pos, x, y) -> bool:
        for part, rect in zip(("square", "hue", "alpha"), self.rects(x, y)):
            if rect.inflate(6, 6).collidepoint(pos):
                self.dragging = part
                self.move(pos, x, y)
                return True
        return False

    def move(self, pos, x, y):
        rects = self.rects(x, y)
        square, hue = rects[:2]
        if self.dragging == "square":
            self.s = min(1.0, max(0.0, (pos[0] - square.left) / (self.size - 1)))
            self.v = 1 - min(1.0, max(0.0, (pos[1] - square.top) / (self.size - 1)))
        elif self.dragging == "hue":
            self.h = min(0.999, max(0.0, (pos[0] - hue.left) / (self.size - 1)))
        elif self.dragging == "alpha" and len(rects) > 2:
            alpha = rects[2]
            self.a = round(255 * min(1.0, max(0.0, (pos[0] - alpha.left) / (alpha.width - 1))))

    def release(self):
        self.dragging = None


def hex_of(color) -> str:
    return "#%02x%02x%02x" % tuple(color[:3])


# --- small windows over a screen: a name to type, a question ---------------------------------------------------

class Ask:
    """A question in a box: typed words (`entry`) or just yes and no. done(answer) gets the words, True, or None."""

    def __init__(self, title, done, *, entry=None, yes="OK", no="Cancel", note=""):
        self.title, self.done, self.entry, self.yes, self.no, self.note = title, done, entry, yes, no, note
        self.hits = Hits()

    def handle(self, event) -> bool:
        """True while the question stays open."""
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                return self._answer(True)
            if event.key == pygame.K_ESCAPE:
                return self._answer(False)
            if self.entry is not None and event.key == pygame.K_BACKSPACE:
                self.entry = self.entry[:-1]
        elif event.type == pygame.TEXTINPUT and self.entry is not None:
            if len(self.entry) < 40:
                self.entry += event.text
        elif event.type == pygame.MOUSEMOTION:
            self.hits.hover(event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.hits.click(event.pos)
            return getattr(self, "_open", True)
        return True

    def _answer(self, yes: bool) -> bool:
        self._open = False
        if not yes:
            self.done(None)
        else:
            self.done(self.entry if self.entry is not None else True)
        return False

    def draw(self, screen):
        self.hits.clear()
        shade = pygame.Surface(screen.get_size(), pygame.SRCALPHA)
        shade.fill((*look.INK, 150))
        screen.blit(shade, (0, 0))
        width = 520
        height = 160 + (44 if self.entry is not None else 0) + (24 if self.note else 0)
        box = pygame.Rect(0, 0, width, height)
        box.center = screen.get_rect().center
        inner = look.panel(screen, box, look.CREAM, shadow=look.INK)
        look.text(screen, self.title, (inner.left + 18, inner.top + 16), width=inner.width - 36)
        y = inner.top + 58
        if self.note:
            look.text(screen, self.note, (inner.left + 18, y), color=look.TEAL_DEEP, width=inner.width - 36)
            y += 26
        if self.entry is not None:
            field = pygame.Rect(inner.left + 18, y, inner.width - 36, 40)
            look.panel(screen, field, look.CREAM, sunk=True)
            caret = "_" if int(pygame.time.get_ticks() / 500) % 2 else " "
            look.text(screen, self.entry + caret, (field.left + 10, field.centery), width=field.width - 20, middle=True)
            y += 56
        button(screen, self.hits, (inner.right - 260, inner.bottom - 54, 120, 40), self.no,
               lambda: self._answer(False))
        button(screen, self.hits, (inner.right - 130, inner.bottom - 54, 112, 40), self.yes,
               lambda: self._answer(True), fill=look.GREEN)
