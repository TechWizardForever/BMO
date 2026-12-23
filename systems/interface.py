"""Runtime presentation settings for Bemo.

Every process start begins in Face mode with TTS enabled. Runtime voice commands
may switch to Text mode and may disable TTS only while Text mode is active.
The JSON file is a diagnostic snapshot of the current session, not a source of
startup state, except captions (BMO's words on his screen while he talks,
2026-11-24): someone who needs them needs them after a restart too, and the
brains' Auto / Manual choice for project mode (2026-12-09).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path


class InterfaceSettings:
    VALID_DISPLAY_MODES = {"face", "text"}

    def __init__(self, path: str | Path, *, default_display_mode: str = "face", default_tts_enabled: bool = True):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._display_mode = self._normalize_mode(default_display_mode)
        self._tts_enabled = bool(default_tts_enabled)
        self._captions = self._saved_captions()
        self._project_brains = self._saved_project_brains()
        self._project_voice = self._saved_project_voice()
        self._second_screen_saver = self._saved_flag("second_screen_saver")
        # Face mode is never allowed to be silent. Startup defaults are written
        # immediately so stale state from a previous session cannot be restored.
        if self._display_mode == "face":
            self._tts_enabled = True
        self._save()

    @classmethod
    def _normalize_mode(cls, value: str) -> str:
        mode = str(value or "").strip().lower()
        return mode if mode in cls.VALID_DISPLAY_MODES else "face"

    def _saved_captions(self) -> bool:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("captions") is True
        except (OSError, ValueError, AttributeError):
            return False

    def _saved_project_brains(self) -> str:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8")).get("project_brains")
        except (OSError, ValueError, AttributeError):
            saved = None
        return "manual" if saved == "manual" else "auto"

    def _saved_flag(self, key: str) -> bool:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get(key) is True
        except (OSError, ValueError, AttributeError):
            return False

    def _saved_project_voice(self) -> bool:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("project_voice") is not False
        except (OSError, ValueError, AttributeError):
            return True

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        with self._lock:
            data = {
                "version": 2,
                "display_mode": self._display_mode,
                "tts_enabled": bool(self._tts_enabled),
                "captions": bool(self._captions),
                "project_brains": self._project_brains,
                "project_voice": bool(self._project_voice),
                "second_screen_saver": bool(self._second_screen_saver),
                "startup_policy": "face-tts-on",
            }
        temp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, self.path)

    @property
    def display_mode(self) -> str:
        with self._lock:
            return self._display_mode

    @property
    def tts_enabled(self) -> bool:
        with self._lock:
            return bool(self._tts_enabled)

    @property
    def captions(self) -> bool:
        with self._lock:
            return bool(self._captions)

    def set_captions(self, enabled: bool) -> bool:
        with self._lock:
            self._captions = bool(enabled)
        self._save()
        return self.captions

    @property
    def project_brains(self) -> str:
        """'auto': in project mode BMO changes brains when another fits the work, without asking; 'manual': only the
        owner changes them (the brain menu on the projects screen, or "use the coding brain")."""
        with self._lock:
            return self._project_brains

    def set_project_brains(self, mode: str) -> str:
        with self._lock:
            self._project_brains = "manual" if str(mode) == "manual" else "auto"
        self._save()
        return self.project_brains

    @property
    def project_voice(self) -> bool:
        """In project mode, whether BMO says his answers out loud as well; they're always in the chat as text
        (2026-12-09, the owner's request). The face always talks."""
        with self._lock:
            return bool(self._project_voice)

    def set_project_voice(self, on: bool) -> bool:
        with self._lock:
            self._project_voice = bool(on)
        self._save()
        return self.project_voice

    @property
    def second_screen_saver(self) -> bool:
        """BMO Lite (2026-12-23, the owner): his screensaver, off until switched on, and then only while his face fills
        a second monitor (a CRT beside someone's own screen). The full BMO's screensaver doesn't use it."""
        with self._lock:
            return bool(self._second_screen_saver)

    def set_second_screen_saver(self, on: bool) -> bool:
        with self._lock:
            self._second_screen_saver = bool(on)
        self._save()
        return self.second_screen_saver

    def status(self) -> dict:
        with self._lock:
            return {
                "display_mode": self._display_mode,
                "tts_enabled": bool(self._tts_enabled),
                "captions": bool(self._captions),
            }

    def set_display_mode(self, mode: str) -> str:
        normalized = self._normalize_mode(mode)
        with self._lock:
            self._display_mode = normalized
            if normalized == "face":
                # Hard invariant: the animated face never runs silently.
                self._tts_enabled = True
        self._save()
        return normalized

    def toggle_display_mode(self) -> str:
        return self.set_display_mode("text" if self.display_mode == "face" else "face")

    def set_tts_enabled(self, enabled: bool) -> bool:
        with self._lock:
            if not enabled and self._display_mode == "face":
                # Reject silent Face mode. Caller can tell the user to enter
                # Text mode first.
                return True
            self._tts_enabled = bool(enabled)
        self._save()
        return self.tts_enabled
