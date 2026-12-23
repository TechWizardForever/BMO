"""Typing to BMO (2026-12-07): any letter key opens a box at the bottom of his screen, and Enter sends what's in it, as if
it had been said with "Hey BMO" in front. Talking still works while it's open and leaves the box alone. After 15 seconds
without a key the box hides (empty, or with words not sent yet); the words stay for the next key.

Keys in the box: Enter sends, Shift+Enter starts a new line, Esc hides it, Backspace / Delete, Left / Right / Home / End
(Ctrl moves or deletes a word), Up / Down bring back what was sent before, Ctrl+V or Shift+Insert pastes (line breaks and
indents kept, 2026-12-13: pasted code had lost its layout), Ctrl+U clears what's left of the cursor.
With the box hidden, Esc and Backspace keep their old jobs (close BMO, stop his reply) and the brain-swap game keeps its
keys; Backspace opens the box only when it holds words and BMO isn't answering.
"""
from __future__ import annotations

import time
import unicodedata

import pygame
from systems.quiet_failures import noted


class Typed(str):
    """A message from the typing box rather than the microphone: meant for BMO, so it needs no "Hey BMO", and a typed
    "yes" answers his questions like "Hey BMO, yes"."""


class Clicked(Typed):
    """A click on a project in the projects sidebar (2026-12-08): BMO opens it when he's listening again. `slug` is
    the project; the words are only for the log."""

    def __new__(cls, slug):
        clicked = super().__new__(cls, f"open project {slug}")
        clicked.slug = slug
        return clicked


class BrainPicked(Typed):
    """A brain picked in the brain menu on the projects screen (2026-12-09): BMO loads it when he's listening again.
    `profile` is the brain; the words are only for the log."""

    def __new__(cls, profile):
        picked = super().__new__(cls, f"use the {profile} brain")
        picked.profile = profile
        return picked


class ProjectAction(Typed):
    """A workbench control queued for the chat thread with its project ID."""

    def __new__(cls, action, slug):
        picked = super().__new__(cls, action)
        picked.action, picked.slug = action, slug
        return picked


class DropHint(Typed):
    """A file dropped on BMO's window outside project mode (2026-12-09): he says how, when he's listening again."""

    def __new__(cls):
        return super().__new__(cls, "dropped a file")


MAX_CHARS = 60000  # about a 1,500-line program (2026-12-13; it was 4,000, and a paste stopped there)
HISTORY = 20
_SEND = (pygame.K_RETURN, pygame.K_KP_ENTER)


class TypingBox:
    def __init__(self, send, *, hide_after=15.0, clock=time.monotonic, paste=None):
        self._send = send  # callable(text): the message, once Enter is pressed
        self.hide_after = float(hide_after)
        self._clock = clock
        self._paste = paste  # callable() -> clipboard text, or None
        self.text = ""
        self.cursor = 0
        self.visible = False
        self.last_key = 0.0
        self._history: list[str] = []
        self._recall = None  # where Up / Down are in the history
        self._draft = ""  # what was in the box before Up
        # Completions (2026-12-12): callable(text, history) -> the whole line it
        # likely becomes, or "". Set by BMO; none in tests unless given.
        self.suggester = None
        self.notice = ""  # a word shown over the box until the next key: a paste too long to take

    def show(self):
        self.visible = True
        self.last_key = self._clock()

    def hide(self):
        self.visible = False

    def start_with(self, words):
        """Open with `words` in it, ready to finish ("create project " from a click on "+ New project")."""
        self.show()
        self._edit(words, len(words))

    def tick(self, now=None) -> bool:
        """Hides the box `hide_after` seconds after the last key; its words stay. Whether it's showing."""
        now = self._clock() if now is None else now
        if self.visible and now - self.last_key >= self.hide_after:
            self.visible = False
        return self.visible

    def key(self, key, mod=0, unicode="", *, busy=False, game_keys=()) -> bool:
        """One key press. True when the box took it, so the rest of BMO doesn't act on it too. `busy`: BMO is
        answering (Backspace stops that while the box is hidden); `game_keys`: keys the brain-swap game is using."""
        ctrl = bool(mod & pygame.KMOD_CTRL)
        letter = bool(unicode) and unicode.isprintable() and not ctrl and not (mod & pygame.KMOD_LALT)
        paste = (ctrl and key == pygame.K_v) or (mod & pygame.KMOD_SHIFT and key == pygame.K_INSERT)
        if not self.visible:
            if key in game_keys or key == pygame.K_ESCAPE:
                return False
            if key == pygame.K_BACKSPACE and (busy or not self.text):
                return False
            if not (letter or paste or key in _SEND or key == pygame.K_BACKSPACE):
                return False
            self.show()
            if key in _SEND:
                return True  # opens it, words and all, without sending what you can't see yet
        self.last_key = self._clock()
        self.notice = ""
        if key in _SEND and mod & pygame.KMOD_SHIFT:
            self._insert("\n")
        elif key in _SEND:
            self._send_text()
        elif key == pygame.K_ESCAPE:
            self.hide()
        elif paste:
            text = str(self._clipboard() or "").replace("\r\n", "\n").replace("\r", "\n")
            # Spaces of any kind stay spaces ("10 mm" with a non-breaking one lost it, 2026-12-13).
            text = "".join(ch if ch in "\n\t" or ch.isprintable() else " " if unicodedata.category(ch) == "Zs" else ""
                           for ch in text)
            if len(self.text) + len(text) > MAX_CHARS:
                # Not a cut-off half of it, sent without a word (2026-12-13).
                self.notice = f"That's too long to paste: {len(text):,} characters, and the box takes {MAX_CHARS:,}."
            else:
                self._insert(text)
        elif key == pygame.K_BACKSPACE:
            start = self._word_left() if ctrl else max(0, self.cursor - 1)
            self._edit(self.text[:start] + self.text[self.cursor:], start)
        elif key == pygame.K_DELETE:
            end = self._word_right() if ctrl else min(len(self.text), self.cursor + 1)
            self._edit(self.text[:self.cursor] + self.text[end:], self.cursor)
        elif ctrl and key == pygame.K_u:
            self._edit(self.text[self.cursor:], 0)
        elif (key == pygame.K_TAB or (key == pygame.K_RIGHT and self.cursor == len(self.text))) and self.suggestion():
            self._edit(self.text + self.suggestion(), len(self.text) + len(self.suggestion()))
        elif key == pygame.K_LEFT:
            self.cursor = self._word_left() if ctrl else max(0, self.cursor - 1)
        elif key == pygame.K_RIGHT:
            self.cursor = self._word_right() if ctrl else min(len(self.text), self.cursor + 1)
        elif key == pygame.K_HOME:
            # The line's start in a pasted program (Ctrl+Home: the very start), as Up and Down go by lines (2026-12-13).
            self.cursor = 0 if ctrl else self.text.rfind("\n", 0, self.cursor) + 1
        elif key == pygame.K_END:
            end = self.text.find("\n", self.cursor)
            self.cursor = len(self.text) if ctrl or end < 0 else end
        elif key in (pygame.K_UP, pygame.K_DOWN) and "\n" in self.text:
            self._line(-1 if key == pygame.K_UP else 1)  # a pasted program: up and down its lines, never swapped out
        elif key == pygame.K_UP:
            self._browse(-1)
        elif key == pygame.K_DOWN:
            self._browse(1)
        elif letter:
            self._insert(unicode)
        else:
            return False  # F11 and the like still do their own jobs
        return True

    def suggestion(self) -> str:
        """What a completion would add at the end, shown grey after the cursor; "" with none, or mid-line."""
        if self.suggester is None or self.cursor != len(self.text) or not self.text:
            return ""
        key = (self.text, len(self._history))
        if getattr(self, "_suggested", (None, ""))[0] != key:
            try:
                whole = str(self.suggester(self.text, list(self._history)) or "")
            except Exception:
                noted("typing_box.suggestion")
                whole = ""
            self._suggested = (key, whole[len(self.text):] if whole.lower().startswith(self.text.lower()) else "")
        return self._suggested[1]

    # --- Editing ---------------------------------------------------------------------------------------------------

    def _edit(self, text, cursor):
        self.text, self.cursor = text, cursor
        self._recall = None

    def _insert(self, words):
        words = words[:max(0, MAX_CHARS - len(self.text))]
        if words:
            self._edit(self.text[:self.cursor] + words + self.text[self.cursor:], self.cursor + len(words))

    def _word_left(self):
        i = self.cursor
        while i > 0 and self.text[i - 1] == " ":
            i -= 1
        while i > 0 and self.text[i - 1] != " ":
            i -= 1
        return i

    def _word_right(self):
        i, n = self.cursor, len(self.text)
        while i < n and self.text[i] == " ":
            i += 1
        while i < n and self.text[i] != " ":
            i += 1
        return i

    def _clipboard(self):
        try:
            return self._paste() if self._paste is not None else ""
        except Exception:
            noted("typing_box._clipboard")
            return ""

    def _send_text(self):
        message = self.text if any(char in self.text for char in "\n\t") else " ".join(self.text.split())
        if not message.strip():
            return
        self._send(message)
        if not self._history or self._history[-1] != message:
            self._history = (self._history + [message])[-HISTORY:]
        self._edit("", 0)

    def _line(self, step):
        """The cursor to the line above or below, as near its column as that line allows (2026-12-13: Up swapped a
        pasted program for the last message, and typing then lost it)."""
        start = self.text.rfind("\n", 0, self.cursor) + 1
        column = self.cursor - start
        if step < 0:
            if start == 0:
                return
            end = start - 1
            start = self.text.rfind("\n", 0, end) + 1
        else:
            end = self.text.find("\n", self.cursor)
            if end < 0:
                return
            start = end + 1
            end = self.text.find("\n", start)
            end = len(self.text) if end < 0 else end
        self.cursor = start + min(column, end - start)

    def _browse(self, step):
        """Up: the message sent before (again for older ones); Down: back toward what was being typed."""
        if not self._history:
            return
        if self._recall is None:
            if step > 0:
                return
            self._draft, at = self.text, len(self._history) - 1
        else:
            at = self._recall + step
        if at >= len(self._history):
            self.text, self._recall = self._draft, None
        else:
            self.text, self._recall = self._history[max(0, at)], max(0, at)
        self.cursor = len(self.text)
