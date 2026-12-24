"""Readability settings by voice (settings plan S3): text size, pointer size, panel auto-hide.

Deterministic, no model. Backends are picked from the running desktop:
Xfce (xfconf-query), GNOME-style desktops, Cinnamon and MATE (gsettings), KDE Plasma
(kwriteconfig6/5); anything else says "not on this desktop". Every change is a preview the
chat session keeps or reverts, and a small journal records the previous value first, so a
crash mid-preview is undone at the next start. KDE applies them only when you next log in, so
there a change is kept at once instead (KdeSettings.at_next_login).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

TEXT_LEVELS = (100, 112, 125, 150, 175, 200)   # percent of normal (96 DPI)
POINTER_LEVELS = (24, 32, 48, 64, 96)           # pixels
KINDS = ("text", "pointer", "panel")


def _run(runner, argv):
    done = runner(argv, capture_output=True, text=True, timeout=5, check=False)
    return done.returncode, (done.stdout or "").strip()


class XfceSettings:
    """xfconf-query: xsettings /Xft/DPI and /Gtk/CursorThemeSize, xfce4-panel autohide."""

    name = "Xfce"

    def __init__(self, runner=subprocess.run):
        self._run = runner

    def _get(self, channel, prop):
        code, out = _run(self._run, ["xfconf-query", "-c", channel, "-p", prop])
        return out if code == 0 else None

    def _set(self, channel, prop, kind, value):
        code, _ = _run(self._run, ["xfconf-query", "-c", channel, "-p", prop, "-n", "-t", kind, "-s", str(value)])
        if code != 0:
            raise RuntimeError(f"xfconf-query could not set {prop}")

    def supports(self, kind: str) -> bool:
        return kind in KINDS

    def text_percent(self) -> int:
        dpi = self._get("xsettings", "/Xft/DPI")
        value = int(dpi) if dpi and dpi.lstrip("-").isdigit() else -1
        return 100 if value <= 0 else round(value / 96 * 100)

    def set_text_percent(self, percent: int) -> None:
        if int(percent) == 100:  # back to the desktop's default, as a fresh install has it
            _run(self._run, ["xfconf-query", "-c", "xsettings", "-p", "/Xft/DPI", "-r"])
            return
        self._set("xsettings", "/Xft/DPI", "int", round(96 * int(percent) / 100))

    def pointer(self) -> int:
        size = self._get("xsettings", "/Gtk/CursorThemeSize")
        return int(size) if size and size.isdigit() and int(size) > 0 else 24

    def set_pointer(self, pixels: int) -> None:
        self._set("xsettings", "/Gtk/CursorThemeSize", "int", int(pixels))

    def _panels(self) -> list[str]:
        out = self._get("xfce4-panel", "/panels") or ""
        return [line.strip() for line in out.splitlines() if line.strip().isdigit()]

    def panel_hidden(self) -> bool:
        panels = self._panels()
        return bool(panels) and all((self._get("xfce4-panel", f"/panels/panel-{p}/autohide-behavior") or "0") == "2"
                                    for p in panels)

    def set_panel_hidden(self, hidden: bool) -> None:
        panels = self._panels()
        if not panels:
            raise RuntimeError("no panel found")
        for p in panels:  # 2 = always hide until the pointer touches the edge; 0 = never
            self._set("xfce4-panel", f"/panels/panel-{p}/autohide-behavior", "uint", 2 if hidden else 0)


class GnomeSettings:
    """gsettings org.gnome.desktop.interface (GNOME, Budgie, Unity...). No panel control."""

    name = "GNOME"
    schema = "org.gnome.desktop.interface"

    def __init__(self, runner=subprocess.run):
        self._run = runner

    def supports(self, kind: str) -> bool:
        return kind in ("text", "pointer")

    def _get(self, key, schema=None):
        code, out = _run(self._run, ["gsettings", "get", schema or self.schema, key])
        return out if code == 0 else None

    def _set(self, key, value, schema=None):
        code, _ = _run(self._run, ["gsettings", "set", schema or self.schema, key, str(value)])
        if code != 0:
            raise RuntimeError(f"gsettings could not set {key}")

    def text_percent(self) -> int:
        try:
            return round(float(self._get("text-scaling-factor") or 1.0) * 100)
        except ValueError:
            return 100

    def set_text_percent(self, percent: int) -> None:
        self._set("text-scaling-factor", f"{int(percent) / 100:.2f}")

    def pointer(self) -> int:
        value = (self._get("cursor-size") or "24").split()[-1]
        return int(value) if value.isdigit() else 24

    def set_pointer(self, pixels: int) -> None:
        self._set("cursor-size", int(pixels))


class CinnamonSettings(GnomeSettings):
    """Cinnamon has the same two keys in its own schema (Linux Mint Cinnamon, 2026-12-22: it had no text size)."""

    name = "Cinnamon"
    schema = "org.cinnamon.desktop.interface"


class MateSettings(GnomeSettings):
    """MATE: the text size is the font DPI (0 is MATE's own, 96), the pointer is the mouse's cursor size."""

    name = "MATE"

    def text_percent(self) -> int:
        try:
            dpi = float(self._get("dpi", "org.mate.font-rendering") or 0.0)
        except ValueError:
            dpi = 0.0
        return 100 if dpi <= 0 else round(dpi / 96 * 100)

    def set_text_percent(self, percent: int) -> None:
        # 100: back to MATE's own setting, as a fresh install has it
        self._set("dpi", "0.0" if int(percent) == 100 else f"{96 * int(percent) / 100:.1f}", "org.mate.font-rendering")

    def pointer(self) -> int:
        value = (self._get("cursor-size", "org.mate.peripherals-mouse") or "24").split()[-1]
        return int(value) if value.isdigit() else 24

    def set_pointer(self, pixels: int) -> None:
        self._set("cursor-size", int(pixels), "org.mate.peripherals-mouse")


class KdeSettings:
    """KDE Plasma (2026-12-23): its own font sizes in kdeglobals and the pointer size in kcminputrc, through KDE's own
    kwriteconfig6 (Plasma 6) or kwriteconfig5. Plasma 6 has no font DPI any more ("setting fonts dpi is not supported
    anymore", its own update script, which deletes it); text size there is the size of its six fonts, as its Fonts
    page's "Adjust All Fonts" sets them. KDE reads both when you log in, so a change is kept at once, with nothing on
    screen to preview: at_next_login. No panel control."""

    name = "KDE Plasma"
    at_next_login = True
    # (group, key, Plasma 6's own font for it, its size at 100%): its Fonts page's defaults (fontssettings.kcfg)
    FONTS = (("General", "font", "Noto Sans", 10), ("General", "fixed", "Hack", 10),
             ("General", "smallestReadableFont", "Noto Sans", 8), ("General", "toolBarFont", "Noto Sans", 10),
             ("General", "menuFont", "Noto Sans", 10), ("WM", "activeFont", "Noto Sans", 10))

    def __init__(self, runner=subprocess.run, which=shutil.which):
        self._run = runner
        self.version = 6 if which("kwriteconfig6") else 5

    def supports(self, kind: str) -> bool:
        return kind in ("text", "pointer")

    def _get(self, file, group, key):
        code, out = _run(self._run, [f"kreadconfig{self.version}", "--file", file, "--group", group, "--key", key])
        return out if code == 0 else ""

    def _set(self, file, group, key, value):
        code, _ = _run(self._run, [f"kwriteconfig{self.version}", "--file", file, "--group", group, "--key", key,
                                   str(value)])
        if code != 0:
            raise RuntimeError(f"kwriteconfig could not set {key}")

    @staticmethod
    def _size(font: str) -> float | None:
        """A Qt font as kdeglobals keeps it ("Noto Sans,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"): its point size."""
        try:
            size = float(font.split(",")[1])
        except (IndexError, ValueError):
            return None
        return size if size > 0 else None

    def _default_font(self, family: str, size) -> str:
        weight = "400" if self.version == 6 else "50"  # Qt 6 and Qt 5 count a font's weight differently
        tail = ",0,0,0,0,0,0,0,0,0,0,1" if self.version == 6 else ",0,0,0,0,0"
        return f"{family},{size},-1,5,{weight}{tail}"

    def text_percent(self) -> int:
        size = self._size(self._get("kdeglobals", "General", "font"))
        return 100 if size is None else round(size / self.FONTS[0][3] * 100)

    def set_text_percent(self, percent: int) -> None:
        for group, key, family, size in self.FONTS:
            new = round(size * int(percent) / 100, 1)
            new = int(new) if new == int(new) else new
            font = self._get("kdeglobals", group, key)
            parts = font.split(",")
            if len(parts) >= 3:
                parts[1], parts[2] = str(new), "-1"  # its family, weight and style stay as they were
                font = ",".join(parts)
            else:
                font = self._default_font(family, new)
            self._set("kdeglobals", group, key, font)

    def pointer(self) -> int:
        value = self._get("kcminputrc", "Mouse", "cursorSize")
        return int(value) if value.isdigit() else 24

    def set_pointer(self, pixels: int) -> None:
        self._set("kcminputrc", "Mouse", "cursorSize", int(pixels))


def gsettings_desktop(desktop: str) -> str:
    """Which gsettings backend a desktop's XDG_CURRENT_DESKTOP ("ubuntu:GNOME", "X-Cinnamon", "MATE") uses, or ""."""
    desktop = str(desktop or "").lower()
    if "cinnamon" in desktop:
        return "cinnamon"
    if "mate" in desktop.split(":"):
        return "mate"
    if any(d in desktop for d in ("gnome", "budgie", "unity", "pantheon")):
        return "gnome"
    return ""


def host_desktop_settings(env=os.environ):
    desktop = str(env.get("XDG_CURRENT_DESKTOP") or "").lower()
    if "xfce" in desktop and shutil.which("xfconf-query"):
        return XfceSettings()
    if "kde" in desktop.split(":") and (shutil.which("kwriteconfig6") or shutil.which("kwriteconfig5")):
        return KdeSettings()
    kind = gsettings_desktop(desktop)
    if kind and shutil.which("gsettings"):
        return {"cinnamon": CinnamonSettings, "mate": MateSettings, "gnome": GnomeSettings}[kind]()
    return None


# Only the one asked for is looked up (2026-12-23: all three were, and GNOME, Cinnamon and MATE have no panel control,
# so "make the text bigger" failed on each of them)
def read(settings, kind: str):
    return getattr(settings, {"text": "text_percent", "pointer": "pointer", "panel": "panel_hidden"}[kind])()


def write(settings, kind: str, value) -> None:
    getattr(settings, {"text": "set_text_percent", "pointer": "set_pointer", "panel": "set_panel_hidden"}[kind])(value)


def step(levels, current: int, direction: int) -> int | None:
    """Next level up/down from the current value (which may sit between levels)."""
    if direction > 0:
        return next((v for v in levels if v > current), None)
    return next((v for v in reversed(levels) if v < current), None)


def parse_setting(text: str) -> dict | None:
    """'make the text bigger' -> {'kind': 'text', 'dir': 1}; 'hide the panel' -> {'kind': 'panel', 'value': True}."""
    t = re.sub(r"[^a-z0-9% ]+", " ", str(text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:(?:can|could|would|will) you |please )+", "", t)
    text_word = r"(?:text|font|fonts|writing|letters|words)"
    pointer_word = r"(?:mouse pointer|mouse cursor|pointer|cursor|mouse arrow|arrow|mouse)"  # "make the mouse bigger" (2026-12-22)
    panel_word = r"(?:panel|taskbar|task bar|menu bar|bottom bar|top bar)"
    up = r"\b(?:bigger|larger|large|increase|grow|up)\b"
    down = r"\b(?:smaller|tinier|decrease|shrink|down)\b"
    normal = r"\b(?:normal|default|regular|reset|standard)\b"
    # "I can't read the text", "the words are too small" (hunt 2026-12-22: Main)
    if re.search(rf"\b(?:i )?(?:can t|cant|cannot|can not) read (?:the |your |my )?(?:{text_word}|screen)\b|"
                 rf"\b{text_word} (?:is|are) (?:hard to read|too (?:small|tiny|little))\b", t):
        return {"kind": "text", "dir": +1, "big": False}
    if re.search(rf"\b{text_word} (?:is|are) too (?:big|large|huge)\b", t):
        return {"kind": "text", "dir": -1, "big": False}
    for kind, word, levels in (("text", text_word, TEXT_LEVELS), ("pointer", pointer_word, POINTER_LEVELS)):
        if not re.search(rf"\b{word}\b", t):
            continue
        if kind == "text" and re.search(r"\b(?:type|send|read|write|copy|translate|say)\b", t):
            return None  # "type this text", "read the text": not about text size
        if kind == "text" and re.search(rf"\b{pointer_word}\b", t):
            continue
        if re.search(normal, t):
            return {"kind": kind, "value": levels[0]}
        size = re.search(r"\b(\d{2,3})\s*(?:%|percent|pixels?|px)?\b", t)
        if size and re.search(r"\b(?:size|to|at|percent|pixels?|%)\b", t):
            return {"kind": kind, "value": int(size.group(1))}
        if re.search(up, t):
            return {"kind": kind, "dir": +1, "big": bool(re.search(r"\b(?:a lot|much|way)\b", t))}
        if re.search(down, t):
            return {"kind": kind, "dir": -1, "big": bool(re.search(r"\b(?:a lot|much|way)\b", t))}
    if re.search(rf"\b{panel_word}\b", t):
        if re.search(r"\b(?:hide|auto ?hide|autohide|get rid of|tuck away)\b", t):
            return {"kind": "panel", "value": True}
        if re.search(r"\b(?:show|unhide|bring back|keep)\b", t) or re.search(r"\b(?:stop|don t|dont) (?:auto ?)?hid(?:e|es|ing|den)\b", t):
            return {"kind": "panel", "value": False}
    return None


class RevertJournal:
    """The value before an unconfirmed change, so a crash can't leave it changed."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def record(self, kind: str, previous) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")  # whole or not at all: a torn file would lose the value to put back
        temp.write_text(json.dumps({"kind": kind, "previous": previous}), encoding="utf-8")
        os.replace(temp, self.path)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    def pending(self) -> dict | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if data.get("kind") in KINDS else None
        except (OSError, ValueError):
            return None


def no_usb_popup(run=subprocess.run, which=shutil.which) -> bool:
    """Plugging in a USB stick no longer opens a file window over BMO's face (2026-11-01). The stick still mounts;
    only the window goes. True when the setting took."""
    if not which("xfconf-query"):
        return False
    code, _ = _run(run, ["xfconf-query", "-c", "thunar-volman", "-p", "/autobrowse/enabled", "-n", "-t", "bool",
                         "-s", "false"])
    return code == 0
