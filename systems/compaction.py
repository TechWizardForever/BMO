"""Auto-compact for project chats (2026-12-09; the owner OK'd the design and the notes wording that day).

A project chat keeps its newest messages word for word and the rest as the project's running notes, so a long chat
never runs out of room and never just forgets. When the chat the brain sees is about 70% full (COMPACT_AT), BMO says
so once; at 80% (COMPACT_MUST_AT), or when the owner says "compact the chat", he says he's tidying up and, with
typing, brain switching and talking to him waiting until he's done:
1. tidies up first, with no brain: old code blocks become a one-line note (the code is in the project);
2. if that isn't enough, the brain that's loaded folds the chat into the running notes (merged with the notes so far:
   "anchored iterative summarization"), and the oldest messages leave the chat, down to about 40% (COMPACT_TO). The
   request goes after the chat as the brain last read it (FOLD_AFTER_CHAT), so it reads only the request; when the
   chat no longer holds everything to fold, the notes and the oldest part go on their own, a slice at a time
   (NOTES_INSTRUCTION);
3. reads the new, shorter prompt once (a warm-up), so the next answer isn't slower.
Nothing is deleted: every message stays in BMO's database and on the projects screen. The notes live beside the
project (chat-notes.json), with the id of the last message folded in, so messages dropped before they were folded are
folded later.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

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
NOTES_INSTRUCTION = ("These are the running notes for the project \"{name}\", and the oldest part of its chat, which "
                     "the brains won't see word for word any more. " + _FOLD_BODY)
# Sent after the chat as the brain last read it, so it reads only this (2026-12-09, the owner OK'd the wording). The
# sentence about BMO's own instructions, OK'd that evening, kept them out of 6 notes in 6 (4 in 6 had them before).
FOLD_AFTER_CHAT = ("This message is from BMO's own system, not the owner. The oldest part of this chat will soon drop "
                   "out of what the brains see word for word, so the project's running notes (shown before the chat, "
                   "if there are any yet) need to hold what still matters. " + _FOLD_BODY
                   + " Take the notes only from the owner's chat, not from your own instructions."
                   + " Answer with the notes only.")
# How the brains are given the notes: right after their instructions, before the newest messages.
NOTES_LABEL = "Running notes for this project (what was said before the messages below):\n"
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
# Per-message condensing (2026-12-10, the owner's idea): a long answer as the brains read it from then on; the owner
# still sees every word. Wording for the owner's OK (it was written while they were away).
CONDENSE_INSTRUCTION = ("This message is from BMO's own system, not the owner. From now on the brains will see your "
                        "last answer shorter (the owner still sees all of it). Condense it: keep exact names, numbers, "
                        "sizes, units, file names, steps and decisions; leave out greetings and small talk; don't add "
                        "anything that isn't in the answer; at most 120 words. Answer with the condensed version only.")
CONDENSED_FILE = "chat-condensed.json"
_CONDENSED_KEEP = 500

_CODE = re.compile(r"(?:^File: *(?P<name>[^\n`]+?) *\n)?```[^\n]*\n(?P<body>.*?)```", re.S | re.M)
_BIG_CODE_LINES, _BIG_CODE_CHARS = 8, 400


def size(history: list[dict]) -> int:
    return sum(len(str(m.get("content", ""))) for m in history)


def fullness(history: list[dict], room: int, max_messages: int) -> float:
    """How full the chat the brain sees is, 0 to 1 (and over): its words against their room, or its messages against
    how many are kept, whichever is fuller."""
    return max(size(history) / max(1, room), len(history) / max(1, max_messages))


def tidy_text(text: str, *, named_only: bool = False) -> str:
    """Big code blocks as a one-line note; the code itself is in the project (or in BMO's history). named_only: only
    the blocks saved as a project file (a "File:" line above them), for an answer the brain may be asked about next."""
    def note(found):
        body = found.group("body")
        if body.count("\n") < _BIG_CODE_LINES and len(body) < _BIG_CODE_CHARS:
            return found.group(0)
        lines = body.count("\n") + (0 if body.endswith("\n") else 1)
        name = (found.group("name") or "").strip()
        if named_only and not name:
            return found.group(0)
        return (f"[the code for {name} was shown here; it's saved in the project]" if name
                else f"[{lines} lines of code were shown here]")
    return _CODE.sub(note, str(text))


def tidy(history: list[dict], keep: int) -> int:
    """Tidies every message but the newest `keep`, in place. The characters it saved."""
    saved = 0
    for message in history[:max(0, len(history) - keep)]:
        before = str(message.get("content", ""))
        after = tidy_text(before)
        if after != before:
            message["content"] = after
            saved += len(before) - len(after)
    return saved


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


def transcript(rows: list[dict], limit: int) -> tuple[str, int]:
    """The rows (oldest first) as "You:" / "BMO:" lines, tidied, up to `limit` characters (at least one), ending with
    an answer when it can. The text and the id of the last row in it."""
    lines, used, last = [], 0, 0
    for n, row in enumerate(rows):
        words = " ".join(tidy_text(str(row.get("content", ""))).split())
        if len(words) > limit:  # one very long message still fits: its start, and its end, where answers conclude
            head = limit // 3
            words = words[:head] + " [...] " + words[-(limit - head):]
        line = f"{'You' if row.get('role') == 'user' else 'BMO'}: {words}"
        if lines and used + len(line) > limit:
            break
        lines.append(line)
        used += len(line) + 1
        last = int(row["id"])
    # Don't stop between a question and its answer when the answer is right there.
    if lines and len(lines) < len(rows) and rows[len(lines) - 1].get("role") == "user" and len(lines) > 1:
        lines.pop()
        last = int(rows[len(lines) - 1]["id"])
    return "\n".join(lines), last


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
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def wall_for(notes: str, through: int, messages: int) -> dict:
    return {"through": int(through), "messages": int(messages), "summary": short_summary(notes),
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def load_condensed(folder: Path | None) -> dict[int, str]:
    """The project's long messages as the brains read them, by message id."""
    try:
        data = json.loads((Path(folder) / CONDENSED_FILE).read_text(encoding="utf-8"))
        return {int(k): str(v) for k, v in (data.get("messages") or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def save_condensed(folder: Path, message_id: int, text: str) -> None:
    found = load_condensed(folder)
    found[int(message_id)] = str(text)
    kept = dict(sorted(found.items())[-_CONDENSED_KEEP:])
    path = Path(folder) / CONDENSED_FILE
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"messages": {str(k): v for k, v in kept.items()}}), encoding="utf-8")
    os.replace(tmp, path)
