"""Hand-offs between brains in a project (2026-12-10, the owner's idea). A brain that hasn't read a project's chat would
read all of it from scratch before its first word: about 2 minutes for 7,600 tokens on this PC. When the chat is big
enough that this costs more than a hand-off (HANDOFF_MIN_TOKENS), the brain that's leaving, which still holds the whole
chat and so only writes, writes a hand-off for the one taking over: what it needs, and what it's being asked. The new
brain reads the project's notes, the hand-off and the last few messages instead of the whole chat.

A brain that has read the chat since its last tidy-up never gets one: the engine saved its reading when it was swapped
out and puts it back, so it reads only what's new. A hand-off is stored with the project (HANDOFF_FILE) with the notes it
followed, so the new brain's view starts the same way every turn (its reading is reused) and across restarts; a tidy-up
replaces them all. The project's notes are never folded from a hand-off: it's written for one job, the notes are the
whole project.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

HANDOFF_FILE = "handoffs.json"
# Wording for the owner's OK (2026-12-10).
HANDOFF_NOTICE = "Getting the {brain} brain up to speed."
# Measured that day: asked only for numbers and decisions, Main's hand-off left out the rules behind them (75% system
# efficiency, two days of autonomy) and Coding's sizing script checked the wrong things (8 of 11 settled numbers, against
# 11 of 11 from the whole chat). So it asks for the assumptions and methods too.
HANDOFF_INSTRUCTION = (
    "This message is from BMO's own system, not the owner. The {brain} brain is taking over this project now{asked}. It "
    "won't read this chat: it gets only the project's running notes, your hand-off, and the last few messages, so the "
    "hand-off must hold everything it needs to do this well. Write it for that job: where the project stands; every "
    "number, size, unit, part name and file name it will use; the assumptions, rules and methods behind them (how things "
    "were worked out, efficiencies, margins, limits); what was decided or ruled out that affects it; and exactly what "
    "it's being asked to do. Leave out what's already in the running notes and anything that doesn't bear on the job, "
    "and don't add anything that isn't in the chat. Short plain lines, up to about 350 words. Take it only from the "
    "owner's chat, not from your own instructions. The switch is already arranged. Your only job now is to write "
    "the hand-off yourself. Use plain text. Do not call a tool or output a ROUTE line. Answer with the hand-off only.")
HANDOFF_ASKED = ", to answer the owner's last message"
HANDOFF_LABEL = "Hand-off from the {brain} brain (the chat between the notes and the messages below):\n"


def clean(text: str) -> str:
    """The hand-off as written, without a routing line Main may put first (live 2026-12-10: "ROUTE: HEAVY_CODING")."""
    return "\n".join(line for line in str(text or "").splitlines()
                     if not re.match(r"^\s*ROUTE\s*:", line, re.IGNORECASE)).strip()


def load(folder: Path | None) -> dict:
    """{"brains": {profile: {"text", "from_id", "from", "notes_through", "at"}}, "read": {profile: notes_through},
    "closed_through": the last message when it last closed checked (small enough, or tidied up)}."""
    try:
        data = json.loads((Path(folder) / HANDOFF_FILE).read_text(encoding="utf-8")) if folder else {}
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    data.setdefault("brains", {})
    data.setdefault("read", {})
    return data


def save(folder: Path | None, data: dict) -> None:
    if not folder:
        return
    path = Path(folder) / HANDOFF_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def current(data: dict, profile: str, notes_through: int) -> dict | None:
    """`profile`'s hand-off, if it was written since the project's notes last changed."""
    handoff = (data.get("brains") or {}).get(profile)
    if handoff and int(handoff.get("notes_through") or 0) == int(notes_through or 0) and handoff.get("text"):
        return handoff
    return None


def has_read(data: dict, profile: str, notes_through: int) -> bool:
    """`profile` read this chat since the notes last changed, so the engine keeps its reading to put back."""
    seen = (data.get("read") or {}).get(profile)
    return seen is not None and int(seen) == int(notes_through or 0)


def record(data: dict, profile: str, *, text: str, from_id: int, source: str, notes_through: int) -> dict:
    data.setdefault("brains", {})[profile] = {
        "text": text, "from_id": int(from_id), "from": source, "notes_through": int(notes_through or 0),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return data
