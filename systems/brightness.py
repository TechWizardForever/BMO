"""Screen brightness by voice (2026-12-22: "can you turn down your screen brightness?" went to Main). Software dimming
through xrandr's --brightness, so it works on any screen, the CRT TV too; never below 30%, so the picture can't go black.
Kept in a small file and put back when BMO starts (xrandr forgets it at a reboot)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

LOWEST, STEP, BIG_STEP, SMALL_STEP = 0.3, 0.2, 0.3, 0.1

_SCREEN = r"(?:(?:the|your|my) )?(?:screen|screens|display|picture|tv|monitor)"
_BRIGHTNESS = r"(?:(?:the|your|my) )?(?:(?:screen|display|picture|tv|monitor) )?brightness"


def parse(text: str) -> dict | None:
    """{"kind": "change", "delta": -0.2} / {"kind": "set", "level": 0.5} / {"kind": "query"}, or None."""
    from systems.reminders import _words_to_numbers
    said = re.sub(r"\s+", " ", re.sub(r"[^\w\s%]", " ", str(text or "").lower())).strip()
    said = re.sub(r"^(?:(?:can|could|would) you |please |hey |ok |okay )+", "", said)
    said = re.sub(r" (?:please|for me|a bit more)$", "", said)
    said = _words_to_numbers(said)
    size = (BIG_STEP if re.search(r"\b(?:a lot|way|much)\b", said) else
            SMALL_STEP if re.search(r"\b(?:a little|a bit|slightly|a tad)\b", said) else STEP)
    said = re.sub(r" (?:a little|a bit|a lot|a tad|slightly|way|much)(?: more)?$", "", said)
    level = re.fullmatch(rf"(?:set |put |change |turn )?{_BRIGHTNESS} (?:to |at )?(\d{{1,3}})(?: ?%| percent)?", said)
    if level:
        return {"kind": "set", "level": int(level.group(1)) / 100}
    verb = r"(?:(?:turn|put|set|bring|change) )?"  # "turn the brightness all the way up" (hunt 2026-12-22)
    if re.fullmatch(rf"{verb}(?:full|max|maximum|normal) {_BRIGHTNESS}|{verb}{_BRIGHTNESS} (?:all the way up|back to normal|"
                    rf"(?:up )?to (?:full|max|maximum|normal))|(?:make )?{_SCREEN} (?:as bright as (?:it can be|possible)|"
                    rf"normal brightness)", said):
        return {"kind": "set", "level": 1.0}
    if re.fullmatch(rf"{verb}(?:lowest|minimum|min) {_BRIGHTNESS}|{verb}{_BRIGHTNESS} (?:all the way down|(?:down )?to (?:the )?"
                    rf"(?:lowest|minimum|min))|(?:make )?{_SCREEN} as (?:dim|dark) as (?:it can be|possible|it goes)", said):
        return {"kind": "set", "level": LOWEST}
    # "It's too bright" / "it's too dark", with no screen named (hunt 2026-12-22): the handler leaves these to the
    # project in project mode, where they may be about the project's own colors.
    vague = re.fullmatch(r"(?:it s|it is|its|this is) (?:way |much |a (?:little|bit) )?too (bright|dark|dim)", said)
    if vague:
        return {"kind": "change", "delta": -size if vague.group(1) == "bright" else size, "vague": True}
    down = (rf"(?:turn|bring) down {_BRIGHTNESS}|(?:turn|bring) {_BRIGHTNESS} down|(?:lower|decrease|reduce|dim) {_BRIGHTNESS}|"
            rf"dim {_SCREEN}(?: down)?|{_SCREEN} (?:is )?too bright|make {_SCREEN} (?:a (?:little|bit) )?(?:darker|dimmer|less bright)|"
            rf"{_BRIGHTNESS} down|darker {_SCREEN}")
    up = (rf"(?:turn|bring) up {_BRIGHTNESS}|(?:turn|bring) {_BRIGHTNESS} up|(?:raise|increase|boost) {_BRIGHTNESS}|"
          rf"brighten {_SCREEN}(?: up)?|{_SCREEN} (?:is )?too (?:dark|dim)|make {_SCREEN} (?:a (?:little|bit) )?brighter|"
          rf"{_BRIGHTNESS} up|brighter {_SCREEN}")
    if re.fullmatch(down, said):
        return {"kind": "change", "delta": -size}
    if re.fullmatch(up, said):
        return {"kind": "change", "delta": size}
    if re.fullmatch(rf"(?:what(?: s| is) |how bright is ){_BRIGHTNESS}|how bright is {_SCREEN}", said):
        return {"kind": "query"}
    return None


class Brightness:
    def __init__(self, path: Path, run=None):
        from systems.adapters.xrandr import XrandrBackend
        self.path, self._screens = Path(path), XrandrBackend(runner=run)

    def saved(self) -> float:
        try:
            return float(json.loads(self.path.read_text(encoding="utf-8")).get("level", 1.0))
        except (OSError, ValueError, TypeError, AttributeError):
            return 1.0

    def apply(self, level: float) -> float | None:
        """Every connected screen at `level` (kept between LOWEST and 1); the level set, or None when it couldn't be."""
        level = round(min(1.0, max(LOWEST, float(level))), 2)
        outputs = self._screens.connected_outputs()
        if not outputs or not all(self._screens.set_brightness(output, level) for output in outputs):
            return None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps({"level": level}), encoding="utf-8")
            os.replace(tmp, self.path)  # whole or not at all, as BMO's other small files
        except OSError:
            pass
        return level

    def restore(self) -> None:
        """At BMO's start: a dimmed screen stays dimmed after a reboot."""
        if self.saved() < 1.0:
            self.apply(self.saved())


def spoken(level: float) -> str:
    return f"Screen brightness {round(level * 100)} percent."
