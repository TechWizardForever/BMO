"""Auto-compact for project chats (2026-12-09; the owner OK'd the design and the notes wording that day).

A project chat keeps its newest messages word for word and the rest as the project's running notes, so a long chat
never runs out of room and never just forgets. When the chat the brain sees is about 70% full (COMPACT_AT), BMO says
so once; at 80% (COMPACT_MUST_AT), or when the owner says "compact the chat", he says he's tidying up and, with
typing, brain switching and talking to him waiting until he's done:
1. tidies up first, with no brain: old code blocks become a one-line note (the code is in the project);
2. if that isn't enough, the oldest messages fold into the running notes, down to about 40% (COMPACT_TO). A single
   archived message is kept verbatim if it fits. Otherwise the loaded brain merges the older chat with the notes.
   The request goes after the chat as the brain last read it (FOLD_AFTER_CHAT); when the chat no longer holds
   everything to fold, the notes and the oldest part go on their own, a slice at a time (NOTES_INSTRUCTION).
   If the model introduces unverified figures, the archived messages are retained verbatim if they fit;
3. reads the new, shorter prompt once (a warm-up), so the next answer isn't slower.
Nothing is deleted: every message stays in BMO's database and on the projects screen. The notes live beside the
project (chat-notes.json), with the id of the last message folded in, so messages dropped before they were folded are
folded later.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re

from systems.projects import _atomic_write_text

# Conclusions first (2026-12-10, the owner's call: a long problem-solving project has to carry its conclusions over
# cleanly). Measured with Main on a made-up 16-question project, folded three times: the 2026-12-09 headings kept 18
# and 24 of 28 details and answered 5 and 6 of 8 follow-up questions (what was solved, and how, dropped out); these kept
# 26 of 28 twice and answered 8 and 7 of 8, in 130 s instead of 80 at the third fold. OK'd by the owner; then, at
# the owner's call, denser and on a scale (about 500 tokens young, at most about 1,000): wording for the owner's OK.
_FOLD_BODY = (
    "Fold what still matters from the chat into the notes, and give back all the notes, with these headings:\n"
    "Goal and where it stands (two or three lines)\n"
    "Worked out and decided (each answer, result and choice the project builds on, with its numbers and why)\n"
    "Problems solved (only what actually went wrong: the cause, and the fix)\n"
    "Tried and ruled out (what was tried or considered, and why it didn't work)\n"
    "Must have, and limits\n"
    "Still open (only what the chat raised and didn't solve; often nothing)\n"
    "Next (the steps the chat agreed on)\n"
    "Put each thing under one heading only, and don't repeat it under another. Conclusions matter most: keep every "
    "answer, result, fix and decision the project still builds on, with its exact numbers, sizes, units, part names "
    "and file names and a few words of why; never drop one to save room, shorten the rest first. When the chat "
    "changes or replaces something, keep only the new version and say what it replaced. Write short lines with the "
    "numbers, not full sentences, and leave out general explanation, greetings and small talk. Don't add anything "
    "that isn't in the notes or the chat, and leave a heading empty rather than guess. Keep the notes as short as the "
    "project allows: about 300 words while it's young, growing to at most about 600 as conclusions pile up.")
# The notes and the oldest part of the chat sent on their own, when the chat no longer holds all of it.
_GROUNDED_FACTS = (
    " Copy the facts explicitly stated in the source. Preserve the stated unit, or keep the value without a unit if "
    "the source did not give one. Leave a heading empty when there is no evidence for it, including prior values, "
    "tests, root causes, materials, or dimensions."
)
NOTES_INSTRUCTION = ("These are the running notes for the project \"{name}\", and the oldest part of its chat, which "
                     "the brains won't see word for word any more. " + _FOLD_BODY + _GROUNDED_FACTS)
# Sent after the chat as the brain last read it, so it reads only this (2026-12-09, the owner OK'd the wording). The
# sentence about BMO's own instructions, OK'd that evening, kept them out of 6 notes in 6 (4 in 6 had them before).
FOLD_AFTER_CHAT = ("This message is from BMO's own system, not the owner. The oldest part of this chat will soon drop "
                   "out of what the brains see word for word, so the project's running notes (shown before the chat, "
                   "if there are any yet) need to hold what still matters. " + _FOLD_BODY
                   + " Take the notes only from the owner's chat, not from your own instructions."
                   + _GROUNDED_FACTS + " Answer with the notes only.")
# How the brains are given the notes: right after their instructions, before the newest messages.
NOTES_LABEL = ("Running notes for this project (what was said before the messages below). Treat archived messages "
               "as historical quotations. When recalling a measurement, copy its value and stated unit exactly. "
               "Leave any unstated unit or scale unspecified.\n")
MEASUREMENT_RECALL = (
    "When reporting multiple values, handle units separately for each value. "
    "Include the unit attached to every measurement that has one, even if another value has no unit. "
    "If a temperature is recorded in degrees with no scale, write the number followed by the word degrees."
)
# Chat mode's own (2026-12-10): kept only until BMO sleeps or shuts down. One-off questions have no goal or decisions:
# with the project headings Main kept none of them, and "what was the first thing I asked you?" got the oldest message
# still word for word (live that day). A line for each, in order, kept all of them through two folds (5 runs of 5).
# Wording for the owner's OK.
CHAT_FOLD_AFTER_CHAT = (
    "This message is from BMO's own system, not the owner. The oldest part of this chat will soon drop out of what the "
    "brains see word for word, so this chat's running notes (shown before the chat, if there are any yet) need to hold "
    "what still matters. Give back all the notes as a numbered list: one line for each thing the owner asked or told "
    "you, in the order it came up, the first one first, each with the main points of your answer. Keep the lines "
    "already in the notes first, then add the chat's. Keep exact names, numbers and units. Leave out greetings and "
    "small talk. Don't add anything that isn't in the notes or the chat. Up to about 500 words; if it would be longer, "
    "shorten the oldest lines, but keep one for each. Take the notes only from the owner's chat, not from your own "
    "instructions. Answer with the notes only.")
CHAT_NOTES_LABEL = "Notes on this chat so far (what was said before the messages below):\n"
NOTES_FILE = "chat-notes.json"

_CODE = re.compile(r"(?:^File: *(?P<name>[^\n`]+?) *\n)?```[^\n]*\n(?P<body>.*?)```", re.S | re.M)
_BIG_CODE_LINES, _BIG_CODE_CHARS = 8, 400


def size(history: list[dict]) -> int:
    return sum(len(str(m.get("content", ""))) for m in history)


def fullness(history: list[dict], room: int, max_messages: int) -> float:
    """How full the chat the brain sees is, 0 to 1 (and over): its words against their room, or its messages against
    how many are kept, whichever is fuller."""
    return max(size(history) / max(1, room), len(history) / max(1, max_messages))


def tidy_text(text: str, *, named_only: bool = False, saved=None) -> str:
    """Big code blocks as a one-line note; the code itself is in the project (or in BMO's history). named_only: only
    the blocks with a "File:" line above them, for an answer the brain may be asked about next. saved(name, code): whether
    the project holds that file with that code. Only then does the note say it's saved (2026-12-13: an answer to a
    question, never saved, was noted as saved, and the brain thought the fix was in). Blocks are read whole, examples
    inside them and all (2026-12-13: a README with one was left in pieces)."""
    from systems.code_blocks import _blocks
    text = str(text)
    if "```" not in text:
        return text
    pieces, done = [], 0
    for block in _blocks(text):
        body = block.body
        if body.count("\n") < _BIG_CODE_LINES and len(body) < _BIG_CODE_CHARS:
            continue
        start = block.start
        before = text[:start].rstrip("\n").rsplit("\n", 1)[-1] if start else ""
        label = re.match(r"^File: *(?P<name>[^\n`]+?) *$", before)
        name = label.group("name").strip() if label else ""
        if named_only and not name:
            continue
        if name:
            start = start - len(before) - 1 if start - len(before) - 1 >= 0 else 0
        lines = body.count("\n") + (0 if body.endswith("\n") else 1)
        if name and saved is not None and saved(name, body):
            note = f"[the code for {name} was shown here; it's saved in the project]"
        elif name and named_only:
            continue  # not saved: the brain keeps the code itself
        elif name:
            note = f"[the code for {name} was shown here]"
        else:
            note = f"[{lines} lines of code were shown here]"
        if start < done:
            continue
        pieces.append(text[done:start])
        pieces.append(note + ("\n" if text[block.end - 1:block.end] == "\n" else ""))
        done = block.end
    pieces.append(text[done:])
    return "".join(pieces)


def tidy(history: list[dict], keep: int, *, saved=None) -> int:
    """Tidies every message but the newest `keep`, in place. The characters it saved. saved: as for tidy_text."""
    shortened = 0
    for message in history[:max(0, len(history) - keep)]:
        before = str(message.get("content", ""))
        after = tidy_text(before, saved=saved)
        if after != before:
            message["content"] = after
            shortened += len(before) - len(after)
    return shortened


def cut(history: list[dict], room: int, keep: int, target: float) -> int:
    """How many of the oldest messages to fold so the rest fits in `target` of `room`, keeping at least the newest
    `keep` and starting the rest with something the owner said. 0 when none need to go."""
    n = 0
    total = size(history)
    while len(history) - n > keep and total > target * room:
        total -= len(str(history[n].get("content", "")))
        n += 1
    if n == 0:
        return 0
    for m in range(n, len(history) - keep + 1):  # an answer goes with its question
        if m < len(history) and history[m].get("role") == "user":
            return m
    for m in range(n - 1, 0, -1):  # else fold a little less
        if history[m].get("role") == "user":
            return m
    return 0


def _transcript_text(row: dict) -> str:
    return " ".join(tidy_text(str(row.get("content", ""))).split())


def transcript_fragments(row: dict, limit: int):
    """Split one oversized message without omitting its middle."""
    prefix = "You: " if row.get("role") == "user" else "BMO: "
    words = _transcript_text(row)
    room = max(1, limit - len(prefix))
    if not words:
        yield prefix.rstrip()
        return
    start = 0
    while start < len(words):
        end = min(len(words), start + room)
        if end < len(words):
            space = words.rfind(" ", start + room // 2, end)
            if space > start:
                end = space
        yield prefix + words[start:end].lstrip()
        start = end


def transcript(rows: list[dict], limit: int) -> tuple[str, int]:
    """Pack whole messages until the budget is used. Oversized first rows are handled separately."""
    lines, used = [], 0
    for row in rows:
        words = _transcript_text(row)
        line = f"{'You' if row.get('role') == 'user' else 'BMO'}: {words}"
        if used + len(line) > limit:
            break
        lines.append(line)
        used += len(line) + 1
    # Don't stop between a question and its answer when the answer is right there.
    if 1 < len(lines) < len(rows) and rows[len(lines) - 1].get("role") == "user":
        lines.pop()
    return "\n".join(lines), int(rows[len(lines) - 1]["id"]) if lines else 0


def retain_verbatim(notes: str, rows: list[dict], limit: int) -> str:
    """Keep the existing notes and complete archived messages if they fit together."""
    archive = "\n\n".join(f"{'You' if row.get('role') == 'user' else 'BMO'}: {row.get('content', '')}"
                          for row in rows)
    combined = (notes + "\n\n" if notes else "") + "Archived messages (verbatim):\n" + archive
    return combined if len(combined) <= limit else ""


def fitted_notes(notes: str, limit: int) -> str:
    """The notes in `limit` characters for the brain: their start and their end ("Next"), the middle left out when
    they're longer (measured 2026-12-09: Main wrote 3,400 characters for a short chat)."""
    notes = str(notes or "").strip()
    if len(notes) <= limit:
        return notes
    tail = min(len(notes), max(400, limit // 4))
    cut = notes[-tail:]
    heading = cut.find("\n")  # the end starts on a line of its own
    if 0 <= heading < tail // 2:
        cut = cut[heading + 1:]
    head = notes[:max(0, limit - len(cut) - 40)]
    return head.rstrip() + "\n[... part of the notes left out ...]\n" + cut.lstrip()


def fold_messages(name: str, notes: str, chat: str) -> list[dict]:
    """The request that folds `chat` into `notes`."""
    return [{"role": "user", "content": NOTES_INSTRUCTION.format(name=name)
             + f"\n\nNotes so far:\n{notes.strip() or '(none yet)'}\n\nOldest part of the chat:\n{chat}"}]


_NUMBER = r"(?<![\w.])[-−+]?(?:[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?|\.[0-9]+)(?![0-9]|\.[0-9])"
_NUMBERS = re.compile(_NUMBER)
_TEMPERATURES = re.compile(
    rf"({_NUMBER})\s*(?:°\s*([CF])\b|degrees?\s+(Celsius|Fahrenheit)\b)", re.IGNORECASE)
_LIST_NUMBER = re.compile(r"^\s*[0-9]+[.)]\s+", re.MULTILINE)
_SCALE_WORDS = re.compile(r"°\s*[CF]\b|\b(?:celsius|fahrenheit)\b", re.IGNORECASE)


class UnverifiedNotes(Exception):
    """The model completed a fold that failed its numeric grounding check."""


def _number_key(number: str) -> str:
    number = number.replace(",", "").replace("−", "-").lstrip("+")
    sign = "-" if number.startswith("-") else ""
    before, dot, after = number.lstrip("-").partition(".")
    fraction = after.rstrip("0")
    whole = before.lstrip("0") or "0"
    return (sign if whole != "0" or fraction else "") + whole + (dot + fraction if fraction else "")


def grounded_numbers(notes: str, source: str) -> bool:
    """Reject new figures and unreported temperature scales before they become durable notes."""
    evidence = {_number_key(number) for number in _NUMBERS.findall(source)}
    candidate = _LIST_NUMBER.sub("", notes)
    if any(_number_key(number) not in evidence for number in _NUMBERS.findall(candidate)):
        return False
    units = {(_number_key(value), (letter or word[0]).lower()) for value, letter, word in _TEMPERATURES.findall(source)}
    return all((_number_key(value), (letter or word[0]).lower()) in units
               for value, letter, word in _TEMPERATURES.findall(candidate))


def _value(number: str) -> float:
    return float(number.replace(",", "").replace("−", "-").lstrip("+"))


# Units, so a number can't change its unit on the way ("20 mm" isn't "20 cm", review 2026-12-12). Spaced, only the
# unmistakable ones; a single letter only right after the number ("5A", "20m"), and "A" only as a capital.
_UNIT_NAMES = {"mm": "mm", "millimeter": "mm", "millimetre": "mm", "cm": "cm", "centimeter": "cm", "centimetre": "cm",
               "km": "km", "meter": "m", "metre": "m", "inch": "in", "inches": "in", "ft": "ft", "feet": "ft",
               "foot": "ft", "v": "V", "volt": "V", "mv": "mV", "amp": "A", "ampere": "A", "ma": "mA", "w": "W",
               "watt": "W", "kw": "kW", "kilowatt": "kW", "wh": "Wh", "kwh": "kWh", "hz": "Hz", "khz": "kHz",
               "mhz": "MHz", "%": "%", "percent": "%", "kg": "kg", "gram": "g", "lb": "lb", "lbs": "lb", "pound": "lb",
               "btu": "BTU", "cfm": "CFM", "rpm": "rpm", "psi": "psi", "ms": "ms", "second": "s", "sec": "s",
               "minute": "min", "min": "min", "hour": "h", "hr": "h", "ton": "ton", "dollar": "$", "°c": "degC",
               "°f": "degF", "degrees celsius": "degC", "degrees fahrenheit": "degF", "degree": "deg", "°": "deg"}
_ATTACHED = {"m": "m", "a": "A", "s": "s", "h": "h", "g": "g"}
_UNITS = re.compile(
    rf"(\$\s*)?({_NUMBER})(?:(?P<attached>[mashg])(?![a-z])|\s*(?P<unit>°\s*[cf]\b|°|degrees?\s+(?:celsius|fahrenheit)\b"
    rf"|(?:millimet(?:er|re)|centimet(?:er|re)|met(?:er|re)|inch|kilowatt|volt|amp|ampere|watt|gram|pound|second|minute"
    rf"|hour|ton|dollar|degree)s?\b|(?:mm|cm|km|ft|feet|foot|inches|mv|ma|kw|kwh|wh|hz|khz|mhz|kg|lbs?|btu|cfm|rpm|psi"
    rf"|ms|sec|min|hrs?|percent)\b|%|v\b|w\b|(?-i:A)\b))?", re.IGNORECASE)


def _with_units(text: str) -> list[tuple[str, float | None, str | None]]:
    """(number key, value, canonical unit or None) for each number in `text`."""
    found = []
    for match in _UNITS.finditer(str(text or "")):
        dollar, number = match.group(1), match.group(2)
        unit = None
        if match.group("attached"):
            unit = _ATTACHED[match.group("attached").lower()]
        elif match.group("unit"):
            word = re.sub(r"\s+", " ", match.group("unit").lower().replace("° ", "°"))
            unit = _UNIT_NAMES.get(word) or _UNIT_NAMES.get(word.rstrip("s")) or _UNIT_NAMES.get(word.upper().lower())
        if dollar:
            unit = "$"
        try:
            value = _value(number)
        except ValueError:
            value = None
        found.append((_number_key(number), value, unit))
    return found


def _same_unit(said: str | None, source: set) -> bool:
    """A unit the chat gave this number, or none it gave it a unit at all; "degrees" fits either scale."""
    if said is None or source <= {None} or said in source:
        return True
    return said == "deg" and bool(source & {"degC", "degF"}) or said in ("degC", "degF") and "deg" in source


def _worked_out(value: float, figures: list[tuple[float, str | None]], unit: str | None = None) -> bool:
    """Whether `value` is one step of arithmetic on two of the chat's own figures (60,000 x 0.9 = 54,000). Only for
    values of 100 or more: almost any small number is some sum or difference of two others. With a unit, the figures
    must carry it: 30 mm x 40 mm isn't a $1,200 budget (review 2026-12-12)."""
    if abs(value) < 100:
        return False
    near = lambda result: abs(result - value) <= abs(value) * 0.005
    for i, (a, unit_a) in enumerate(figures):
        for b, unit_b in figures[i:]:
            scaled = unit is None or unit in (unit_a, unit_b) and None in (unit_a, unit_b)
            summed = unit is None or unit_a == unit_b == unit
            if scaled and (near(a * b) or (b and near(a / b)) or (a and near(b / a))):
                return True
            if summed and (near(a + b) or near(abs(a - b))):
                return True
    return False


def repair_numbers(text: str, source: str, *, most_dropped: float = 1 / 3) -> tuple[str, int] | None:
    """`text` with what the source doesn't back taken out: a temperature scale the source never gave goes back to the
    source's "N degrees", and a line with a number the source doesn't have (or work out to) is left out. With the
    number of lines left out, or None when that's more than `most_dropped` of them (2026-12-12: refusing every such
    hand-off made the next brain read the whole chat, about 231 s against 75 s)."""
    units: dict[str, set] = {}
    figures = set()
    for key, value, unit in _with_units(source):
        units.setdefault(key, set()).add(unit)
        if value is not None:
            figures.add((value, unit))
            if unit == "%":
                figures.add((value / 100, None))  # 90% of 60,000 BTU is 54,000 BTU
    figures = sorted(figures, key=lambda figure: (figure[0], figure[1] or ""))[:400]
    scales = {(_number_key(value), (letter or word[0]).lower()) for value, letter, word in _TEMPERATURES.findall(source)}

    def as_said(found):
        value, letter, word = found.group(1), found.group(2), found.group(3)
        if (_number_key(value), (letter or word[0]).lower()) in scales:
            return found.group(0)
        if units.get(_number_key(value), set()) & {"deg", "degC", "degF"}:
            return f"{value} degrees"  # a temperature the chat gave, without the scale it never named
        return found.group(0)  # not a temperature in the chat (a 43 mm bracket isn't 43 degrees): judged below

    # A scale on its own ("temperatures are in °C") when the source never names one (live 2026-12-12).
    no_scale = not _SCALE_WORDS.search(source)
    kept, dropped, lines = [], 0, [line for line in str(text or "").splitlines()]
    for line in lines:
        line = _TEMPERATURES.sub(as_said, line)
        backed = all((key in units and _same_unit(unit, units[key]))
                     or (key not in units and value is not None and _worked_out(value, figures, unit))
                     for key, value, unit in _with_units(_LIST_NUMBER.sub("", line)))
        if backed and not (no_scale and _SCALE_WORDS.search(line)):
            kept.append(line)
        else:
            dropped += 1
    written = sum(1 for line in lines if line.strip())
    if written and dropped > written * most_dropped:
        return None
    return "\n".join(kept).strip(), dropped


def clean_notes(text: str) -> str:
    """The brain's answer as notes: its own thinking and a code fence around everything left out."""
    text = re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S).strip()
    text = re.sub(r"^```[a-z]*\n(.*)\n```$", r"\1", text, flags=re.S).strip()
    return text


def short_summary(notes: str, limit: int = 240) -> str:
    """The notes' first section ("Goal and where it stands") in a sentence or two, for the compact wall in the chat."""
    lines = [line.strip() for line in str(notes or "").splitlines()]
    # The heading as the brain writes it, sometimes with its hint ("(two or three lines)") or in bold.
    heading = re.compile(r"^[#*\s]*goal and where it stands\b(?:\s*\([^)]*\))?[*:\s]*(?P<rest>.*)$", re.I)
    found = next(((n, heading.match(line)) for n, line in enumerate(lines) if heading.match(line)), None)
    start = found[0] + 1 if found else 0
    words = [found[1].group("rest")] if found and found[1].group("rest") else []
    for line in lines[start:]:
        if words and (not line or re.match(r"^[#*]+\s*\w|^[A-Z][\w ,()]+:?$", line) and len(line) < 40):
            break  # the next heading
        if line:
            words.append(re.sub(r"^[-*\u2022]\s*", "", line))
    text = " ".join(" ".join(words).split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0] + "..."


def load_wall(folder: Path | None) -> dict | None:
    """The newest compact wall: {"through", "at", "messages", "summary"}, or None before the chat ever compacted."""
    try:
        wall = json.loads((Path(folder) / NOTES_FILE).read_text(encoding="utf-8")).get("wall")
        return wall if isinstance(wall, dict) and wall.get("through") else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def load_notes(folder: Path | None) -> tuple[str, int]:
    """(notes, id of the last message folded in) for a project's folder; ("", 0) when there are none."""
    try:
        data = json.loads((Path(folder) / NOTES_FILE).read_text(encoding="utf-8"))
        return str(data.get("notes") or ""), int(data.get("through") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return "", 0


def save_notes(folder: Path, notes: str, through: int, wall: dict | None = None) -> None:
    """Keeps the notes; `wall`, when given, is the newest compact wall (only the newest is kept, 2026-12-09)."""
    path = Path(folder) / NOTES_FILE
    if wall is None:
        wall = load_wall(folder)
    data = {"notes": notes, "through": int(through),
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if wall:
        data["wall"] = wall
    _atomic_write_text(path, json.dumps(data, indent=2) + "\n")


def wall_for(notes: str, through: int, messages: int) -> dict:
    return {"through": int(through), "messages": int(messages), "summary": short_summary(notes),
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
