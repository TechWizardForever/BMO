"""Completions for the typing box (2026-12-12): BMO's own commands, what was
sent before, and after "switch to", "open project", "for the" or "changed in", the projects, facts and files by name.
Shown grey after the cursor; Tab (or Right at the end) takes it."""
from __future__ import annotations

import re
from systems.quiet_failures import noted

MIN_TYPED = 3  # letters before anything is suggested


def command_phrases() -> list[str]:
    """BMO's commands as they'd be typed: "Hey Bemo, " left off, "[name]" places cut at the place."""
    try:
        import voice_commands
    except Exception:
        noted("autocomplete.command_phrases")
        return []
    out = []
    for command in getattr(voice_commands, "VOICE_COMMANDS", ()) or ():
        syntax = re.sub(r"^hey bemo\b,?\s*", "", str(command.syntax), flags=re.I)
        for said in re.split(r"\s+/\s+|\|", syntax):  # "a / b" and "a|b" are either one
            said = re.split(r"\s*[\[<]", said.strip(), maxsplit=1)[0].strip().rstrip("?.!,")
            if len(said) >= 4 and said.lower() not in (known.lower() for known in out):
                out.append(said)
    return out


_SLOTS = (
    (re.compile(r"^(?P<lead>(?:switch to|open project|open|go to|show project|delete project|rename the project to) )"
                r"(?P<part>.*)$", re.I), "projects"),
    (re.compile(r"^(?P<lead>.*\b(?:for|of) the )(?P<part>[^ ]*(?: [^ ]+)?)$", re.I), "facts"),
    (re.compile(r"^(?P<lead>.*\b(?:changed in|history of|put back yesterday s|put back yesterday's) )(?P<part>.*)$", re.I),
     "files"),
)


def suggest(text: str, *, commands: list[str], history: list[str] = (), names: dict | None = None) -> str:
    """The whole line `text` most likely becomes, or "" for no suggestion. `names`: {"projects": [...], "facts":
    [...], "files": [...]}."""
    if len(text.strip()) < MIN_TYPED:
        return ""
    lowered = text.lower()
    names = names or {}
    for pattern, kind in _SLOTS:
        found = pattern.match(text)
        if found and len(found.group("part")) >= 1:
            part = found.group("part").lower()
            for name in names.get(kind, []):
                if name.lower().startswith(part) and name.lower() != part:
                    return found.group("lead") + name
    for source in (list(reversed(list(history))), commands):  # the newest of what was sent, then BMO's commands
        for line in source:
            if line.lower().startswith(lowered) and len(line) > len(text):
                return text + line[len(text):]
    return ""
