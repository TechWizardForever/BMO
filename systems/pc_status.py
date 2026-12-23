"""How hot the processor is and how much disk space is left, read from this PC (2026-12-15: "how hot is the CPU" and
"how much disk space is left" went to Main, who can only guess)."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from systems.quiet_failures import noted

_TEMPERATURE = re.compile(
    r"^(?:so |okay |ok )?(?:how (?:hot|warm) (?:is|are) (?:the |your |my |this )?(?:cpu|processor|computer|pc|machine|you)"
    r"|what(?:'s|s| s| is) (?:the |your |my )?(?:cpu|processor|computer|pc|chip)(?:'s| s)? (?:temp|temperature)"
    r"|what(?:'s|s| s| is) your temperature|(?:cpu|processor) (?:temp|temperature)"
    r"|are you (?:overheating|running hot|too hot)|is (?:the |my |this )?(?:cpu|processor|computer|pc) (?:overheating|too hot|running hot))\b")
_DISK = re.compile(
    r"^(?:so |okay |ok )?(?:how much (?:(?:disk|hard drive|drive) space|storage)(?: is| do (?:i|you|we) have)?(?: (?:left|free|available))?"
    r"(?: on (?:the |my |this )?(?:disk|drive|computer|pc))?$"
    r"|how much space (?:is |do (?:i|you|we) have )?(?:left|free|available)(?: on (?:the |my |this )?(?:disk|drive|computer|pc))?$"
    r"|how (?:full|much space) is (?:the |my |your )?(?:disk|drive|hard drive|storage)"
    r"|(?:is|am) (?:the |my )?(?:disk|drive|hard drive|storage|i) (?:running out of space|full|almost full))\b")


def asked(normalized: str) -> str | None:
    """'temperature' or 'disk' for a question about either, else None."""
    said = str(normalized or "").strip(" ?.!")
    if _TEMPERATURE.search(said):
        return "temperature"
    if _DISK.search(said):
        return "disk"
    return None


def processor_celsius(read=None) -> float | None:
    """The processor's own sensor (AMD's k10temp Tctl, Intel's coretemp Package), else None."""
    try:
        import psutil
        sensors = (read or psutil.sensors_temperatures)()
    except Exception:
        noted("pc_status.processor_celsius")
        return None
    for chip in ("k10temp", "coretemp", "zenpower", "cpu_thermal", "acpitz"):
        readings = sensors.get(chip) or []
        preferred = [r for r in readings if str(getattr(r, "label", "")).lower() in ("tctl", "tdie", "package id 0")]
        for reading in preferred or readings:
            if getattr(reading, "current", None):
                return float(reading.current)
    return None


def temperature_reply(read=None) -> str:
    celsius = processor_celsius(read)
    if celsius is None:
        return "I can't read the processor's temperature on this computer."
    note = (" That's hot, but it's within what this processor allows." if celsius >= 85
            else " That's normal while I'm thinking." if celsius >= 70 else " That's comfortable.")
    return f"The processor is at {round(celsius)} degrees Celsius.{note}"


def disk_reply(path: Path | None = None, usage=shutil.disk_usage) -> str:
    try:
        total, _used, free = usage(path or Path.home())
    except OSError:
        return "I can't read the disk space right now."
    gigabytes = 1000 ** 3
    return (f"There are {round(free / gigabytes)} gigabytes free of {round(total / gigabytes)} on the main drive, "
            f"{round(100 * free / total)} percent.")
