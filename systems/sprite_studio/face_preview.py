"""A character's face, moving, as BMO's face would show it (2026-12-23): it blinks as systems/render.py blinks (eyes
shut for a fifth of a second every four seconds), and asked to say something it moves its mouth through the mouth
shapes the words need, a few a second (BMO's own face picks them from the sound instead). It's laid out as
systems/render.py lays the face out (systems/characters.LAYOUT)."""
from __future__ import annotations

import time

import pygame

from systems import characters

MOUTHS_A_SECOND = 9.0
BLINK_EVERY, BLINK_FOR = 4.0, 0.2  # systems/render.py's: open four seconds, then shut a fifth of one
_GROUPS = (("th", "TH"), ("mbp", "BMP"), ("aei", "AE"), ("cdgknstxyzjsh", "CD_GK_NS_TX_YZ"), ("fv", "F"),
           ("l", "L"), ("ou", "O"), ("qw", "QW"), ("r", "R"))


def mouths_for(line: str) -> list[str]:
    """The mouth shapes for a line, a letter at a time ("th" as one); anything else is the resting mouth."""
    said, out, i = str(line).lower(), [], 0
    while i < len(said):
        if said.startswith("th", i):
            out.append("TH")
            i += 2
            continue
        letter = said[i]
        out.append(next((part for letters, part in _GROUPS[1:] if letter in letters), "Mouth_Small"))
        i += 1
    return out


class FacePreview:
    def __init__(self, parts: dict, face_color, *, clock=time.monotonic):
        self.parts, self.face_color, self.clock = parts, tuple(face_color), clock
        self.shut, self.blink_at = False, clock() + 2.0  # the first blink two seconds in, as on BMO's face
        self.line, self.line_start = [], 0.0
        self._scaled = {}

    def talk(self, line: str) -> None:
        self.line, self.line_start = mouths_for(line), self.clock()

    @property
    def talking(self) -> bool:
        return bool(self.line) and (self.clock() - self.line_start) * MOUTHS_A_SECOND < len(self.line)

    def now(self) -> tuple[str, str, str]:
        """(left eye, right eye, mouth) to show at this moment."""
        t = self.clock()
        if t >= self.blink_at:
            self.shut = not self.shut
            self.blink_at = t + (BLINK_FOR if self.shut else BLINK_EVERY)
        left, right = ("Left_Eye_Closed", "Right_Eye_Closed") if self.shut else ("Left_Eye_Open", "Right_Eye_Open")
        mouth = "Mouth_Small"
        if self.talking:
            mouth = self.line[int((t - self.line_start) * MOUTHS_A_SECOND)]
        return left, right, mouth

    def _part(self, name, scale):
        key = (name, round(scale, 3), id(self.parts.get(name)))
        if key not in self._scaled:
            picture = self.parts.get(name)
            if picture is None:
                return None
            size = (max(1, round(picture.get_width() * characters.LAYOUT["zoom"] * scale)),
                    max(1, round(picture.get_height() * characters.LAYOUT["zoom"] * scale)))
            if len(self._scaled) > 96:
                self._scaled.clear()
            self._scaled[key] = pygame.transform.scale(picture, size)
        return self._scaled[key]

    def draw(self, screen, rect) -> None:
        rect = pygame.Rect(rect)
        width, height = characters.LAYOUT["size"]
        scale = min(rect.width / width, rect.height / height)
        face = pygame.Rect(0, 0, round(width * scale), round(height * scale))
        face.center = rect.center
        pygame.draw.rect(screen, self.face_color, face)
        for name, where in zip(self.now(), ("left_eye", "right_eye", "mouth")):
            picture = self._part(name, scale)
            if picture is not None:
                cx, cy = characters.LAYOUT[where]
                screen.blit(picture, picture.get_rect(center=(face.left + round(cx * scale), face.top + round(cy * scale))))
