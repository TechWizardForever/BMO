"""A project's work log (workbench W1, 2026-12-06): after every brain turn in an open project, BMO writes one entry
from what he saw for himself, not from what a brain chose to report: which brains worked on it, which tools and
checks ran and whether they worked, which project files were written, and the start of the request and the answer.

Before this, the brains' own checkpoint tool was the only record, and it was used in 4 of 412 tasks. The log lives in
the project folder (worklog.jsonl), so it goes wherever the project goes. Read back with "what did we do on this
project?", and given to a specialist brain when it takes over.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import threading

FILE_NAME = "worklog.jsonl"
KEEP = 1000           # entries kept once the file grows past MAX_BYTES
MAX_BYTES = 1_000_000
_WRITE_LOCK = threading.Lock()  # a turn and its follow-up plan check can finish on different threads

BRAIN_NAMES = {"normal": "Main", "coding": "Coding", "engineering": "Engineering", "deep-vision": "Deep Vision",
               "fast-vision": "Vision", "emergency": "Emergency", "heavy-coding": "Heavy Coding"}


def first_sentence(text: str, limit: int, min_words: int = 1) -> str:
    """The start of a request or answer, cut at the first sentence or `limit` characters, whichever comes first.
    Sentences are taken until there are `min_words` words: a request "Okay. Write a snake game." was kept as "Okay."
    (2026-12-13), so requests take 3."""
    text = " ".join(str(text or "").split())
    taken = ""
    for found in re.finditer(r"(.+?[.!?])(?:\s|$)", text):
        taken = text[:found.end(1)]
        if len(taken.split()) >= min_words:
            break
    else:
        taken = text if len(taken.split()) < min_words else taken  # short all the way through: all of it
    text = taken
    return text if len(text) <= limit else text[:limit - 3].rsplit(" ", 1)[0] + "..."


def tool_worked(output) -> bool:
    """Whether a tool's answer reads as done, not as an error or a refusal."""
    text = str(output or "").strip().lower()
    if re.match(r"^(?:tool error|not done|not run|error|unknown|unsupported|no active project|no current|"
                r"refuse|refused|refusing|failed|could not|couldn't)\b", text):
        return False
    # Only a tool's own result says "ok": false; a file it read may say it too (2026-12-13).
    return not (text.startswith("{") and ('"ok": false' in text or "'ok': false" in text))


def check_result(output) -> bool | None:
    """A run_project_check answer: True passed, False failed, None when it didn't run."""
    text = str(output or "")
    found = re.match(r"exit=(-?\d+)", text)
    if found:
        return found.group(1) == "0"
    return False if text.startswith("Check timed out") else None


class WorkLog:
    def __init__(self, project_dir: str | Path):
        self.path = Path(project_dir) / FILE_NAME

    def add(self, entry: dict) -> None:
        with _WRITE_LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, sort_keys=True) + "\n")
            if self.path.stat().st_size > MAX_BYTES:
                lines = [json.dumps(e, sort_keys=True) + "\n" for e in self.recent(KEEP)]
                # Under three quarters of the limit, however long the entries: with big ones it stayed over, and the
                # whole file was written again every turn (2026-12-13).
                size = sum(len(line.encode("utf-8")) for line in lines)
                while len(lines) > 1 and size > MAX_BYTES * 3 // 4:
                    size -= len(lines.pop(0).encode("utf-8"))
                tmp = self.path.with_name(FILE_NAME + ".tmp")
                tmp.write_text("".join(lines), encoding="utf-8")
                tmp.replace(self.path)

    def recent(self, count: int = 5) -> list[dict]:
        """The last valid entries, oldest first. Read only the tail needed by the workbench."""
        if count <= 0:
            return []
        entries = []
        try:
            with self.path.open("rb") as handle:
                end = handle.seek(0, 2)
                tail = b""
                while end and len(entries) < count:
                    length = min(end, 8192)
                    end -= length
                    handle.seek(end)
                    lines = (handle.read(length) + tail).split(b"\n")
                    tail = lines.pop(0) if end else b""
                    for line in reversed(lines):
                        if not line:
                            continue
                        try:
                            entry = json.loads(line.lstrip(b"\x00"))
                        except ValueError:
                            continue
                        if isinstance(entry, dict):
                            entries.append(entry)
                            if len(entries) == count:
                                break
        except OSError:
            return []
        entries.reverse()
        return entries


def entry(*, at: datetime, brains: list[str], asked: str, answer: str, tools: list[dict], files: list[str],
          checks: list[dict], outcome: str, step: int | None = None, goal: str = "", step_text: str = "") -> dict:
    """One turn. `step`, `goal` and `step_text` say which plan step it worked on (workbench W3), when it was one."""
    distinct = []
    for brain in brains:
        if brain and brain not in distinct:
            distinct.append(brain)
    item = {"at": at.isoformat(timespec="seconds"), "brains": distinct, "asked": first_sentence(asked, 120, 3),
            "answer": first_sentence(answer, 160), "tools": tools[:30], "files": sorted(set(files))[:20],
            "checks": checks[:10], "outcome": outcome}
    if step is not None:
        item.update(step=int(step), goal=str(goal)[:80])
        if step_text:
            item["step_text"] = str(step_text)[:120]
    return item


def step_files(entries: list[dict], step: int, goal: str, text: str = "") -> list[str]:
    """The files written while working on a plan's step before, newest last. The step's words must match too, when
    both are known: a new plan with the same goal was given the old plan's step-1 files (2026-12-13). Entries from
    before then don't have them, and match on the number and goal as they did."""
    found = []
    for item in entries:
        if (item.get("step") == step and item.get("goal") == str(goal)[:80]
                and not (text and item.get("step_text") and item["step_text"] != str(text)[:120])):
            for name in item.get("files") or []:
                if name in found:
                    found.remove(name)
                found.append(name)
    return found


def _when(at: str, now: datetime) -> str:
    try:
        then = datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return "Some time ago"
    clock = then.strftime("%I:%M %p").lstrip("0")
    days = (now.date() - then.date()).days
    if days == 0:
        return f"Today at {clock}"
    if days == 1:
        return f"Yesterday at {clock}"
    if 1 < days < 7:
        return f"On {then.strftime('%A')}"
    return f"On {then.strftime('%B')} {then.day}"


def _names(files: list[str]) -> str:
    names = [Path(f).name for f in files]
    if len(names) <= 3:
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"{', '.join(names[:2])} and {len(names) - 2} more"


def describe(item: dict, now: datetime) -> str:
    """One entry as a sentence BMO can say."""
    brains = " then ".join(BRAIN_NAMES.get(b, str(b).replace("-", " ").title()) for b in item.get("brains") or []) or "I"
    when = _when(item.get("at", ""), now)
    asked = item.get("asked") or ""
    about = f", for \"{first_sentence(asked, 70, 3).rstrip('.!?')}\"," if asked else ""
    if item.get("outcome") == "error":
        did = "ran into a problem and stopped"
    elif item.get("outcome") == "stopped":
        did = "was stopped before finishing"
    else:
        pieces = []
        if item.get("files"):
            pieces.append("changed " + _names(item["files"]))
        for check in item.get("checks") or []:
            pieces.append(f"the {check.get('kind', 'check')} check " + ("passed" if check.get("passed") else "failed"))
        if not pieces:
            answer = first_sentence(item.get("answer", ""), 90).rstrip(".!?")
            pieces.append(f"answered: {answer}" if answer else "answered")
        if item.get("outcome") == "incomplete":
            pieces.append("left the task open")
        did = ", and ".join(pieces)
    return f"{when}{about} {brains} {did}."


def spoken(entries: list[dict], project_name: str, now: datetime | None = None, count: int = 3) -> str:
    """The latest entries, newest first, for "what did we do on this project?"."""
    now = now or datetime.now()
    if not entries:
        return f"Nothing's logged for {project_name} yet. I keep track from now on, whenever a brain works on it."
    latest = list(reversed(entries))[:count]
    return f"Here's the latest on {project_name}. " + " ".join(describe(item, now) for item in latest)


def for_brain(entries: list[dict], count: int = 3) -> str:
    """The last few entries as short lines for a brain taking over (no times: what matters is what was done)."""
    lines = []
    for item in entries[-count:]:
        brains = "+".join(BRAIN_NAMES.get(b, b) for b in item.get("brains") or [])
        bits = [f"asked: {item.get('asked', '')}"]
        if item.get("files"):
            bits.append("files: " + ", ".join(item["files"][:8]))
        for check in item.get("checks") or []:
            bits.append(f"{check.get('kind')}: {'passed' if check.get('passed') else 'failed'}")
        if item.get("outcome") != "done":
            bits.append(str(item.get("outcome")))
        elif item.get("answer"):
            bits.append(f"answer: {item['answer']}")
        lines.append(f"- [{brains}] " + "; ".join(bits))
    return "\n".join(lines)
