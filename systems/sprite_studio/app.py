"""The frame editor's screens (roadmap #3, 2026-12-23, the owner: "save multiple characters"): your characters as
cards (BMO himself first), a character's own screen (its face's parts, its pet, its face alive and talking, its face
color), and the drawing screen (systems/sprite_studio/editor.py) for any of them."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pygame

from systems import characters as ch
from systems import pixel_frames as pf
from systems.adapters import windows_system
from systems.quiet_failures import noted
from systems.sprite_studio import look
from systems.sprite_studio.editor import FrameEditor, _zenity
from systems.sprite_studio.face_preview import FacePreview
from systems.sprite_studio.widgets import Ask, ColorPicker, Hits, button, hex_of

HELLO = "Hi! I'm {name}. Want to play a game with me?"


def _surface(path: Path):
    try:
        return pygame.image.load(str(path)).convert_alpha() if pygame.display.get_surface() else pygame.image.load(str(path))
    except (pygame.error, FileNotFoundError):
        return None


def face_surfaces(character) -> dict:
    return {name: picture for name, _ in ch.FACE_PARTS
            if (picture := _surface(character.face / f"{name}.png")) is not None}


def _preview_surface(library, slug, width):
    image = library.preview(slug, width)
    return pygame.image.frombuffer(image.tobytes(), image.size, "RGBA").copy()


class Home:
    """Every character as a card; pick one, then open, copy, rename, delete, export, or put it on BMO's face."""

    def __init__(self, studio):
        self.studio, self.hits = studio, Hits()
        self.picked = ch.BMO
        self._cards, self._last_click = {}, (None, 0.0)
        self.refresh()

    def refresh(self):
        self.list = self.studio.library.characters()
        self._cards = {}
        if self.picked not in {c.slug for c in self.list}:
            self.picked = ch.BMO

    def card(self, slug):
        if slug not in self._cards:
            self._cards[slug] = _preview_surface(self.studio.library, slug, 216)
        return self._cards[slug]

    def handle(self, event):
        if event.type == pygame.MOUSEMOTION:
            self.hits.hover(event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.hits.click(event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.studio.open_character(self.picked)
            elif event.key in (pygame.K_LEFT, pygame.K_RIGHT):
                slugs = [c.slug for c in self.list]
                step = -1 if event.key == pygame.K_LEFT else 1
                self.picked = slugs[(slugs.index(self.picked) + step) % len(slugs)]
        return True

    def _choose(self, slug):
        then, self._last_click = self._last_click, (slug, time.monotonic())
        self.picked = slug
        if then[0] == slug and time.monotonic() - then[1] < 0.4:
            self.studio.open_character(slug)

    def draw(self, screen):
        self.hits.clear()
        w, h = screen.get_size()
        screen.fill(look.TEAL)
        pygame.draw.rect(screen, look.TEAL_DEEP, (0, 0, w, 74))
        pygame.draw.line(screen, look.INK, (0, 74), (w, 74), 3)
        look.text(screen, "Characters", (24, 2), look.TITLE, look.CREAM)
        on_face = self.studio.library.get(ch.chosen_face(self.studio.data)) or self.studio.library.bmo()
        look.text(screen, f"BMO's face shows: {on_face.name}", (26, 44), color=look.YELLOW)
        cols = max(1, (w - 300) // 252)
        for i, character in enumerate(self.list):
            x, y = 24 + (i % cols) * 252, 96 + (i // cols) * 232
            if y + 220 > h:
                break
            picked = character.slug == self.picked
            card = pygame.Rect(x, y, 236, 214)
            inner = look.panel(screen, card, look.YELLOW if picked else look.MINT)
            screen_rect = pygame.Rect(inner.left + 8, inner.top + 8, 216, 122)
            pygame.draw.rect(screen, look.INK, screen_rect.inflate(6, 6))
            screen.blit(self.card(character.slug), screen_rect)
            look.text(screen, character.name, (inner.left + 10, screen_rect.bottom + 10), width=200)
            note = "BMO himself" if character.builtin else character.slug
            look.text(screen, note, (inner.left + 10, screen_rect.bottom + 34), color=look.TEAL_DEEP, width=200)
            if character.slug == on_face.slug:  # the one on BMO's face: a star on a dark badge
                badge = pygame.Rect(inner.right - 40, screen_rect.bottom + 8, 32, 32)
                pygame.draw.rect(screen, look.INK, badge)
                screen.blit(look.icon("star"), look.icon("star").get_rect(center=badge.center))
            self.hits.add(card, lambda s=character.slug: self._choose(s), "Click to pick, twice to open")
        x = w - 262
        look.panel(screen, (x, 92, 244, h - 112), look.MINT)
        picked = self.studio.library.get(self.picked)
        mine = picked is not None and not picked.builtin
        y = 108
        for label, action, glyph, enabled, fill, tip in (
                ("Open", lambda: self.studio.open_character(self.picked), "face", True, look.GREEN,
                 "Its face and pet  Enter"),
                ("New from BMO", lambda: self.studio.new_character(like=ch.BMO), "plus", True, None,
                 "A copy of BMO to change"),
                ("New, blank", lambda: self.studio.new_character(like=None), "plus", True, None,
                 "Every part empty, at the face's sizes"),
                ("Copy", lambda: self.studio.new_character(like=self.picked), "copy", True, None, "A copy of this one"),
                ("Rename", lambda: self.studio.rename(self.picked), "pencil", mine, None, "A new name"),
                ("Put on BMO's face", lambda: self.studio.put_on_face(self.picked), "star", True, look.YELLOW,
                 "BMO's face shows this one (from his next start)"),
                ("Export", lambda: self.studio.export(self.picked), "save", True, None, "Save it as a .zip"),
                ("Import", self.studio.import_, "back", True, None, "A character from a .zip"),
                ("Delete", lambda: self.studio.delete(self.picked), "trash", mine, look.RED,
                 "Kept aside in characters/.deleted")):
            button(screen, self.hits, (x + 14, y, 216, 44), label, action, icon=glyph, enabled=enabled, fill=fill,
                   tip=tip)
            y += 54
        self.studio.draw_status(screen)
        self.hits.tip(screen)


class CharacterScreen:
    """One character: its face's parts and its pet, its face moving, its face color."""

    def __init__(self, studio, slug):
        self.studio, self.hits = studio, Hits()
        self.character = studio.library.get(slug)
        self.tab = "face"
        self.picking, self.picking_at = None, (0, 0)
        self._pet_clock, self._pet_index = time.monotonic(), 0
        self.refresh()

    def refresh(self):
        self.character = self.studio.library.get(self.character.slug)
        self.preview = FacePreview(face_surfaces(self.character), self.character.face_color)
        self.pet = pf.FrameSet.load(self.character.pet, skip_broken=True) if any(self.character.pet.glob("*.png")) else None
        if self.pet is not None and not self.pet.names:
            self.pet = None
        self._pet_index = 0
        self.missing = self.studio.library.missing_face_parts(self.character.slug)
        self.thumbs = {}

    def thumb(self, path: Path, size):
        key = (str(path), size)
        if key not in self.thumbs:
            picture = _surface(path)
            if picture is None:
                self.thumbs[key] = None
            else:  # pixel art grows by whole pixels, so it stays sharp
                ratio = min(size / picture.get_width(), size / picture.get_height())
                grow = pygame.transform.scale if ratio >= 1 else pygame.transform.smoothscale
                ratio = int(ratio) if ratio >= 1 else ratio
                self.thumbs[key] = grow(picture, (max(1, int(picture.get_width() * ratio)),
                                                  max(1, int(picture.get_height() * ratio))))
        return self.thumbs[key]

    def handle(self, event):
        if self.picking is not None:
            x, y = self.picking_at
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and self.picking.press(event.pos, x, y):
                self.preview.face_color = self.picking.color[:3]
                return True
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                self.color_cancel()
                return True
            if event.type == pygame.KEYDOWN and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.color_done()
                return True
            if event.type == pygame.MOUSEMOTION and self.picking.dragging:
                self.picking.move(event.pos, x, y)
                self.preview.face_color = self.picking.color[:3]
                return True
            if event.type == pygame.MOUSEBUTTONUP and self.picking.dragging:
                self.picking.release()
                return True
        if event.type == pygame.MOUSEMOTION:
            self.hits.hover(event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.hits.click(event.pos)
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.studio.home()
        return True

    def edit_face(self, part=None):
        if self.character.builtin:
            self.studio.say("This is BMO himself: copy him (Copy, at the top) to make one to change.")
            return
        frames = pf.FrameSet.load(self.character.face, skip_broken=True)
        started = []
        for name, _ in ch.FACE_PARTS:  # a part that's missing or won't open starts blank, at the face's size for it
            if name not in frames.names:
                frames.add(name=name, size=ch.PART_SIZE[name])
                started.append(name)
        order = [name for name, _ in ch.FACE_PARTS]
        frames.names = order + [n for n in frames.names if n not in order]
        frames.order_changed = False  # the face's parts go by name, so no frames.json beside them
        self.studio.edit(frames, f"{self.character.name}: face", labels=ch.PART_NAMES, fixed=True,
                         face_color=self.character.face_color, start=part)
        if started:
            self.studio.say(f"Started blank: {', '.join(ch.PART_NAMES[n] for n in started[:3])}"
                            f"{' and more' if len(started) > 3 else ''} (missing, or the picture wouldn't open).", 8)

    def edit_pet(self):
        if self.character.builtin:
            self.studio.say("This is BMO himself: copy him (Copy, at the top) to make one to change.")
            return
        if self.pet is None:
            self.pet = pf.FrameSet.new(self.character.pet, ch.PET_SIZE, 1)
        self.studio.edit(self.pet, f"{self.character.name}: pet", face_color=self.character.face_color)

    def color_done(self):
        if self.picking is not None and not self.character.builtin:
            self.studio.library.set_face_color(self.character.slug, self.picking.color[:3])
            self.studio.say(f"Face color {hex_of(self.picking.color)}.")
            self.refresh()
        self.picking = None

    def color_cancel(self):
        self.picking = None
        self.preview.face_color = tuple(self.character.face_color)

    def draw(self, screen):
        self.hits.clear()
        w, h = screen.get_size()
        screen.fill(look.TEAL)
        pygame.draw.rect(screen, look.TEAL_DEEP, (0, 0, w, 74))
        pygame.draw.line(screen, look.INK, (0, 74), (w, 74), 3)
        button(screen, self.hits, (14, 16, 96, 42), "Back", self.studio.home, icon="back", tip="To the characters  Esc")
        look.text(screen, self.character.name, (126, 2), look.TITLE, look.CREAM, width=w - 760)
        look.text(screen, "BMO himself: copy him to make your own" if self.character.builtin else
                  "Click a part to draw on it", (128, 44), color=look.YELLOW)
        x = w - 14
        for label, action, glyph, fill, enabled in (
                ("Put on BMO's face", lambda: self.studio.put_on_face(self.character.slug), "star", look.YELLOW, True),
                ("Copy", lambda: self.studio.new_character(like=self.character.slug), "copy", None, True),
                ("Rename", lambda: self.studio.rename(self.character.slug), "pencil", None,
                 not self.character.builtin)):
            width = look.font(look.TEXT).size(label)[0] + 52
            x -= width
            button(screen, self.hits, (x, 16, width, 42), label, action, icon=glyph, fill=fill, enabled=enabled)
            x -= 10
        tabs_y = 88
        for i, (key, label) in enumerate((("face", "Face"), ("pet", "Pet"))):
            button(screen, self.hits, (24 + i * 128, tabs_y, 120, 40), label, lambda k=key: setattr(self, "tab", k),
                   on=self.tab == key)
        area = pygame.Rect(24, tabs_y + 52, w - 560, h - tabs_y - 76)
        look.panel(screen, area, look.MINT)
        if self.tab == "face":
            self._draw_parts(screen, area)
        else:
            self._draw_pet(screen, area)
        self._draw_alive(screen, pygame.Rect(w - 520, tabs_y, 496, h - tabs_y - 24))
        self.studio.draw_status(screen)
        self.hits.tip(screen)

    def _draw_parts(self, screen, area):
        x0, y = area.left + 18, area.top + 14
        size = 96
        for title, parts, per_row in (("Eyes", ch.EYES, 6), ("Mouths", ch.MOUTHS, 5)):
            look.text(screen, title, (x0, y), color=look.TEAL_DEEP)
            y += 26
            for i, (name, label) in enumerate(parts):
                rect = pygame.Rect(x0 + (i % per_row) * (size + 16), y + (i // per_row) * (size + 34), size, size)
                pygame.draw.rect(screen, look.INK, rect)
                pygame.draw.rect(screen, self.character.face_color, rect.inflate(-4, -4))
                picture = self.thumb(self.character.face / f"{name}.png", size - 12)
                if picture is not None:
                    screen.blit(picture, picture.get_rect(center=rect.center))
                if rect.collidepoint(self.hits.mouse):
                    pygame.draw.rect(screen, look.YELLOW, rect.inflate(6, 6), 3)
                look.text(screen, label.replace("Mouth for ", "").replace("Left eye, ", "L: ").replace(
                    "Right eye, ", "R: "), (rect.centerx, rect.bottom + 12), centre=True, width=size + 12)
                self.hits.add(rect, lambda n=name: self.edit_face(n), label)
            rows = (len(parts) + per_row - 1) // per_row
            y += rows * (size + 34) + 6

    def _draw_pet(self, screen, area):
        x, y = area.left + 18, area.top + 14
        look.text(screen, "The desktop pet's frames", (x, y), color=look.TEAL_DEEP)
        y += 30
        frames = self.pet.names if self.pet else []
        size = 96
        for i, name in enumerate(frames):
            rect = pygame.Rect(x + (i % 5) * (size + 16), y + (i // 5) * (size + 34), size, size)
            pygame.draw.rect(screen, look.INK, rect)
            pygame.draw.rect(screen, look.CREAM, rect.inflate(-4, -4))  # the pet stands on the desktop, not the face
            picture = self.thumb(self.character.pet / f"{name}.png", size - 12)
            if picture is not None:
                screen.blit(picture, picture.get_rect(center=rect.center))
            look.text(screen, name, (rect.centerx, rect.bottom + 12), centre=True)
            self.hits.add(rect, self.edit_pet, f"{name}: click to draw")
        rows = max(1, (len(frames) + 4) // 5)
        button(screen, self.hits, (x, y + rows * (size + 34) + 8, 200, 44), "Draw the pet", self.edit_pet,
               icon="pencil", enabled=not self.character.builtin)

    def _draw_alive(self, screen, area):
        inner = look.panel(screen, area, look.MINT)
        look.text(screen, "How it looks on BMO's face", (inner.left + 14, inner.top + 8), color=look.TEAL_DEEP)
        face = pygame.Rect(inner.left + 14, inner.top + 40, inner.width - 28, (inner.width - 28) * 9 // 16)
        pygame.draw.rect(screen, look.INK, face.inflate(8, 8))
        self.preview.draw(screen, face)
        y = face.bottom + 16
        button(screen, self.hits, (inner.left + 14, y, 170, 44), "Say hello",
               lambda: self.preview.talk(HELLO.format(name=self.character.name)), icon="play",
               tip="Its mouth moves through the shapes")
        button(screen, self.hits, (inner.left + 196, y, 170, 44), "Face color", self._start_color, icon="fill",
               enabled=not self.character.builtin, tip="The color behind the face")
        missing = self.missing
        on_face = ch.chosen_face(self.studio.data) == self.character.slug
        lines = ([("On BMO's face now.", look.TEAL_DEEP)] if on_face and not missing else []) + (
            [("All 16 parts are there: it can go on BMO's face.", look.TEAL_DEEP)] if not missing and not on_face else
            [(f"{len(missing)} part{'s' if len(missing) != 1 else ''} to finish before it can go on BMO's face:",
              look.RED)] + [(f"  {ch.PART_NAMES[name]}", look.INK) for name in missing[:4]])
        if self.picking is None and not (self.tab == "pet" and self.pet):
            for i, (words, colour) in enumerate(lines):
                look.text(screen, words, (inner.left + 14, y + 64 + i * 22), color=colour, width=inner.width - 28)
        if self.tab == "pet" and self.pet:
            now = time.monotonic()
            if now - self._pet_clock >= 1.0 / max(1.0, self.pet.fps):
                self._pet_index, self._pet_clock = (self._pet_index + 1) % len(self.pet.names), now
            frame = self.pet.images[self.pet.names[self._pet_index]]
            shown = pygame.image.frombuffer(frame.tobytes(), frame.size, "RGBA")
            shown = pygame.transform.scale(shown, (frame.width * 4, frame.height * 4))
            screen.blit(shown, shown.get_rect(midtop=(inner.centerx, y + 60)))
        if self.picking is not None:
            px, py = self.picking_at = (inner.left + 14, y + 60)
            last = self.picking.rects(px, py)[-1]
            look.panel(screen, (px - 10, py - 10, self.picking.size + 20, last.bottom + 58 - py), look.CREAM,
                       shadow=look.INK)
            bottom = self.picking.draw(screen, self.hits, px, py)
            half = (self.picking.size - 8) // 2
            button(screen, self.hits, (px, bottom + 10, half, 36), "Cancel", self.color_cancel, tip="Cancel  Esc")
            button(screen, self.hits, (px + half + 8, bottom + 10, half, 36), "Keep", self.color_done,
                   fill=look.GREEN, tip="Keep this color  Enter")

    def _start_color(self):
        self.picking = ColorPicker((*self.character.face_color, 255), see_through=False)


class Studio:
    """The editor's window: the screens, the question box over them, and the words at the bottom."""

    def __init__(self, data: Path, builtin: Path, size=(1280, 800)):
        self.data, self.size = Path(data), size
        self.library = ch.Library(self.data / "characters", Path(builtin))
        self.modal = None
        self.status, self.status_until = "", 0.0
        self.screen_ = Home(self)

    # --- moving between screens ---------------------------------------------------------------------------

    def home(self):
        self.screen_ = Home(self)

    def open_character(self, slug):
        if self.library.get(slug) is not None:
            self.screen_ = CharacterScreen(self, slug)

    def edit(self, frames, title, *, labels=None, fixed=False, face_color=None, start=None):
        back_to = self.screen_

        def back():
            if hasattr(back_to, "refresh"):
                back_to.refresh()
            self.screen_ = back_to
        editor = FrameEditor(frames, self.size, title=title, labels=labels, back=back, fixed=fixed,
                             face_color=face_color)
        if start:
            editor.select(start)
        self.screen_ = editor

    # --- what the buttons ask and do --------------------------------------------------------------------------

    def ask(self, title, done, **kwargs):
        self.modal = Ask(title, done, **kwargs)
        pygame.key.start_text_input()

    def say(self, words, seconds=5.0):
        self.status, self.status_until = words, time.monotonic() + seconds

    def new_character(self, like=ch.BMO):
        base = self.library.get(like) if like else None
        suggestion = f"{base.name} copy" if base is not None and not base.builtin else "My character"

        def done(name):
            if name:
                try:
                    character = self.library.create(name, like=like)
                except ValueError as error:
                    self.say(str(error).capitalize() + ".")
                    return
                self.say(f"Made {character.name}.")
                self.open_character(character.slug)
        self.ask("A name for the new character", done, entry=suggestion,
                 note="A copy of " + (base.name if base else "nobody: every part blank"))

    def rename(self, slug):
        character = self.library.get(slug)
        if character is None or character.builtin:
            return

        def done(name):
            if name:
                try:
                    self.library.rename(slug, name)
                except ValueError as error:
                    self.say(str(error).capitalize() + ".")
                    return
                self.say(f"Renamed to {name}.")
                self.screen_.refresh()
        self.ask(f"A new name for {character.name}", done, entry=character.name)

    def delete(self, slug):
        character = self.library.get(slug)
        if character is None or character.builtin:
            return

        def done(yes):
            if yes:
                self.library.delete(slug)
                if ch.chosen_face(self.data) == slug:
                    ch.choose_face(self.data, ch.BMO)
                self.say(f"{character.name} is in characters/.deleted, if you want it back.")
                self.home()
        self.ask(f"Delete {character.name}?", done, yes="Delete", note="It's kept aside, not destroyed.")

    def put_on_face(self, slug):
        missing = self.library.missing_face_parts(slug)
        if missing:
            self.say(f"Not yet: {ch.PART_NAMES.get(missing[0], missing[0])} needs drawing (it's empty, missing or the "
                     "wrong size).")
            return
        ch.choose_face(self.data, slug)
        name = (self.library.get(slug) or self.library.bmo()).name
        self.say(f"BMO's face will show {name} from his next start.")
        if hasattr(self.screen_, "refresh"):
            self.screen_.refresh()

    def export(self, slug):
        character = self.library.get(slug)
        # Documents on Windows, where a home folder isn't somewhere people keep files; its type shown (2026-12-24).
        # Asked of Windows, which may keep it in OneDrive (2026-12-25)
        documents = Path.home() / "Documents"
        if os.name == "nt":
            try:
                documents = windows_system.documents_folder() or documents
            except (AttributeError, OSError):
                noted("sprite_studio.export")
        default = (documents if os.name == "nt" and documents.is_dir() else Path.home()) / f"{character.slug}.zip"
        chosen = _zenity("--file-selection", "--save", "--confirm-overwrite", f"--filename={default}",
                         "--title=Save the character as a .zip", "--file-filter=*.zip")
        if chosen is None and not _zenity_missing():
            self.say("Not exported.")
            return
        path = Path(chosen) if chosen else default   # without zenity: in the home folder
        if path.suffix.lower() != ".zip":
            path = path.with_suffix(".zip")
        self.library.export_zip(slug, path)
        self.say(f"Saved {character.name} as {path}.")

    def import_(self):
        chosen = _zenity("--file-selection", "--title=A character's .zip", "--file-filter=*.zip")
        if not chosen:
            self.say("Import needs zenity's open box." if _zenity_missing() else "Nothing imported.")
            return
        try:
            character = self.library.import_zip(Path(chosen))
        except (ValueError, OSError) as error:
            self.say(f"Not imported: {error}.")
            return
        self.say(f"Imported {character.name}.")
        self.home()

    # --- the window ---------------------------------------------------------------------------------------

    def handle(self, event) -> bool:
        if self.modal is not None:
            if event.type == pygame.QUIT:
                self.modal = None
            elif not self.modal.handle(event):
                self.modal = None
                pygame.key.stop_text_input()
            return True
        if event.type == pygame.VIDEORESIZE:
            self.size = (max(1024, event.w), max(680, event.h))
            if isinstance(self.screen_, FrameEditor):  # the drawing screen fills the window the studio keeps
                self.screen_.size = self.size
                self.screen_.fit()
            return True
        if isinstance(self.screen_, FrameEditor):
            keep = self.screen_.handle(event)
            if not keep and event.type == pygame.QUIT:
                return False
            return keep
        if event.type == pygame.QUIT:
            return False
        return self.screen_.handle(event)

    def draw(self, screen):
        self.screen_.draw(screen)
        if self.modal is not None:
            self.modal.draw(screen)

    def draw_status(self, screen):
        if self.status and time.monotonic() < self.status_until:
            words = look.font(look.TEXT).size(self.status)[0] + 28
            box = pygame.Rect(0, 0, words, 34)
            box.midbottom = (screen.get_width() // 2, screen.get_height() - 14)
            look.panel(screen, box, look.CREAM, shadow=look.INK)
            look.text(screen, self.status, box.center, centre=True)


def _zenity_missing() -> bool:
    from systems.sprite_studio.editor import boxes_available
    return not boxes_available()
