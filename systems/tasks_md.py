"""Checkbox tasks with due dates in a project's own Markdown (2026-12-12): a line like
"- [ ] order filament 📅 2026-12-18" or "- [ ] order filament due 2026-12-18", optionally "🔁 every week". BMO reads
them from every project's files (not PLAN.md, which has its own steps), answers "what's due?" without a brain, adds
them to TASKS.md, and ticks them off; ticking a repeating one adds the next. Only plain text files are read."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import calendar
import os
from pathlib import Path
import re

FILE_NAME = "TASKS.md"
SKIP_FILES = {"PLAN.md"}
SKIP_DIRS = {".git", ".bemo", "node_modules", "__pycache__", ".venv"}
MAX_FILE_BYTES = 512 * 1024
SPOKEN_EACH = 4  # tasks read out of each kind (overdue, today, coming up); the rest are counted

_TASK = re.compile(r"^(?P<indent>\s*)[-*+] \[(?P<mark>[ xX-])\] (?P<body>.+?)\s*$")
_DUE = re.compile(r"(?:📅|\bdue:?)\s*(?P<due>\d{4}-\d{2}-\d{2})", re.IGNORECASE)
_EVERY = re.compile(r"(?:🔁|\brepeats?:?)\s*every (?P<count>\d+ )?(?P<unit>day|week|month|year)s?\b", re.IGNORECASE)
_DONE = re.compile(r"✅\s*\d{4}-\d{2}-\d{2}")


@dataclass
class Task:
    project: str
    path: Path
    line: int  # 0-based
    text: str  # the task without its dates and marks
    due: date | None
    every: tuple[int, str] | None
    done: bool


def parse_line(line: str) -> tuple[str, date | None, tuple[int, str] | None, bool] | None:
    found = _TASK.match(line)
    if not found:
        return None
    body = found.group("body")
    due = _DUE.search(body)
    every = _EVERY.search(body)
    try:
        when = date.fromisoformat(due.group("due")) if due else None
    except ValueError:
        when = None
    text = _DONE.sub("", _EVERY.sub("", _DUE.sub("", body)))
    text = re.sub(r"\s+", " ", text).strip(" -")
    repeat = (int(every.group("count") or 1), every.group("unit").lower()) if every else None
    return text, when, repeat, found.group("mark") in "xX-"


def scan(projects) -> list[Task]:
    """Every task in every project's Markdown and text files."""
    tasks = []
    for project in projects.list_projects():
        slug = str(project["slug"])
        workspace = projects._workspace(slug)
        for root, dirs, files in os.walk(workspace):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                if name in SKIP_FILES or not name.lower().endswith((".md", ".txt")):
                    continue
                path = Path(root) / name
                try:
                    if path.stat().st_size > MAX_FILE_BYTES:
                        continue
                    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                for number, line in enumerate(lines):
                    parsed = parse_line(line)
                    if parsed:
                        text, due, every, done = parsed
                        tasks.append(Task(slug, path, number, text, due, every, done))
    return tasks


def next_due(due: date, every: tuple[int, str]) -> date:
    count, unit = every
    if unit == "day":
        return due + timedelta(days=count)
    if unit == "week":
        return due + timedelta(weeks=count)
    months = count * (12 if unit == "year" else 1)
    year, month = divmod(due.month - 1 + months, 12)
    year, month = due.year + year, month + 1
    return date(year, month, min(due.day, calendar.monthrange(year, month)[1]))


def add(workspace: Path, text: str, due: date | None = None) -> Path:
    """"- [ ] text 📅 date" at the end of the project's TASKS.md (made if missing)."""
    path = Path(workspace) / FILE_NAME
    line = f"- [ ] {text.strip()}" + (f" 📅 {due.isoformat()}" if due else "")
    existing = path.read_text(encoding="utf-8") if path.is_file() else "# Tasks\n\n"
    if not existing.endswith("\n"):
        existing += "\n"
    _write(path, existing + line + "\n")
    return path


def tick(task: Task, today: date) -> Task | None:
    """Marks it done with today's date; a repeating one gets its next copy right below. The next copy, if any."""
    lines = task.path.read_text(encoding="utf-8").splitlines()
    if task.line >= len(lines) or not _TASK.match(lines[task.line]):
        raise ValueError("That task changed since it was read.")
    original = lines[task.line]
    lines[task.line] = re.sub(r"\[ \]", "[x]", original, count=1) + f" ✅ {today.isoformat()}"
    following = None
    if task.every and task.due:
        upcoming = next_due(task.due, task.every)  # counted from its due date, not from today
        copy = _DUE.sub(f"📅 {upcoming.isoformat()}", original)
        lines.insert(task.line + 1, copy)
        following = Task(task.project, task.path, task.line + 1, task.text, upcoming, task.every, False)
    _write(task.path, "\n".join(lines) + "\n")
    return following


def _write(path: Path, text: str) -> None:
    from systems.projects import _atomic_write_text
    _atomic_write_text(path, text)


def due_report(tasks: list[Task], today: date, *, days: int = 7, names: dict | None = None, overdue_only: bool = False,
               on_day: date | None = None) -> str:
    """What's overdue, due today and due in the next `days`, said plainly; open tasks only. Or only what's overdue
    ("what's overdue?"), or only one day's ("what's due tomorrow?"): review 2026-12-12, both used to get everything."""
    names = names or {}
    open_tasks = [t for t in tasks if not t.done and t.due]
    late = sorted((t for t in open_tasks if t.due < today), key=lambda t: t.due)
    now = [t for t in open_tasks if t.due == today]
    soon = sorted((t for t in open_tasks if today < t.due <= today + timedelta(days=days)), key=lambda t: t.due)

    def say(t, when=""):
        project = names.get(t.project, t.project)
        return f"{t.text}{when}, on {project}"
    def group(label, items, when):  # said aloud: no brackets, which BMO's voice skips (the owner's OK, 12-12)
        shown = "; ".join(say(t, when(t)) for t in items[:SPOKEN_EACH])
        more = len(items) - SPOKEN_EACH
        return f"{label}: {shown}" + (f"; and {more} more." if more > 0 else ".")
    if overdue_only:
        return group("Overdue", late, lambda t: f", due {_spoken(t.due, today)}") if late else "Nothing's overdue."
    if on_day is not None:
        that_day = [t for t in open_tasks if t.due == on_day]
        spoken_day = _spoken(on_day, today)
        return group(f"Due {spoken_day}", that_day, lambda t: "") if that_day else f"Nothing's due {spoken_day}."
    parts = []
    if late:
        parts.append(group("Overdue", late, lambda t: f", due {_spoken(t.due, today)}"))
    if now:
        parts.append(group("Due today", now, lambda t: ""))
    if soon:
        parts.append(group("Coming up", soon, lambda t: f", {_spoken(t.due, today)}"))
    if not parts:
        later = sorted((t for t in open_tasks if t.due > today + timedelta(days=days)), key=lambda t: t.due)
        undated = sum(1 for t in tasks if not t.done and not t.due)
        said = f"Nothing's due in the next {days} days."
        if later:  # review 2026-12-12: a task due in 20 days was called one with no due date
            said += f" The next is {later[0].text}, due {_spoken(later[0].due, today)}."
        if undated:
            said += f" You have {undated} open task{'s' if undated != 1 else ''} with no due date."
        return said
    return " ".join(parts)


def _spoken(day: date, today: date) -> str:
    from systems.spoken_dates import ordinal
    if day == today + timedelta(days=1):
        return "tomorrow"
    if day == today - timedelta(days=1):
        return "yesterday"
    if abs((day - today).days) < 7:
        return day.strftime("%A")
    return f"{day.strftime('%B')} {ordinal(day.day)}"
