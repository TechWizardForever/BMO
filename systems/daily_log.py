"""A day's work on the projects, put together from what BMO already keeps (2026-12-12):
the work log, facts saved or changed that day, and the files changed. "What did we do yesterday?",
"what did I work on this week?" and "what did we do on Friday on the heat pump?" are answered without a brain, and
"write today's log" saves the same as Markdown in the project's folder (daily/2026-12-12.md)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re

from systems.worklog import BRAIN_NAMES, FILE_NAME as WORKLOG_FILE

SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def days_asked(text: str, today: date) -> tuple[date, date, str] | None:
    """(first day, last day, how to say it) for "today", "yesterday", "this week", "last week", "on Friday",
    "in the last 3 days", or None."""
    text = str(text or "").lower()
    if re.search(r"\btoday\b", text):
        return today, today, "today"
    if re.search(r"\byesterday\b", text):
        return today - timedelta(days=1), today - timedelta(days=1), "yesterday"
    if re.search(r"\bthis week\b", text):
        return today - timedelta(days=today.weekday()), today, "this week"
    if re.search(r"\blast week\b", text):
        monday = today - timedelta(days=today.weekday())
        return monday - timedelta(days=7), monday - timedelta(days=1), "last week"
    found = re.search(r"\b(?:in )?the (?:last|past) (\d+) days\b", text)
    if found:
        return today - timedelta(days=int(found.group(1)) - 1), today, f"in the last {found.group(1)} days"
    found = re.search(r"\bon (" + "|".join(_WEEKDAYS) + r")\b", text)
    if found:
        back = (today.weekday() - _WEEKDAYS.index(found.group(1))) % 7 or 7
        day = today - timedelta(days=back)
        return day, day, f"on {found.group(1).capitalize()}"
    return None


def _entries(project_dir: Path) -> list[dict]:
    try:
        lines = (Path(project_dir) / WORKLOG_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def _day_of(stamp) -> date | None:
    try:
        when = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return (when.astimezone() if when.tzinfo else when).date()


def gather(projects, slug: str, first: date, last: date) -> dict:
    """What happened on one project between `first` and `last` (both included)."""
    inside = lambda day: day is not None and first <= day <= last
    entries = [e for e in _entries(projects.project_dir(slug)) if inside(_day_of(e.get("at")))]
    brains, files, checks, asked = [], set(), [], []
    for entry in entries:
        for brain in entry.get("brains") or []:
            name = BRAIN_NAMES.get(brain, str(brain).replace("-", " ").title())
            if name not in brains:
                brains.append(name)
        files.update(entry.get("files") or [])
        checks.extend(entry.get("checks") or [])
        if entry.get("asked"):
            asked.append(str(entry["asked"]).rstrip(".!?"))
    facts = [f for f in projects.project_facts(slug, include_superseded=True)
             if inside(_day_of(f.get("updated_at") or f.get("created_at")))]
    workspace = projects._workspace(slug)
    for root, dirs, names in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            path = Path(root) / name
            try:
                day = datetime.fromtimestamp(path.stat().st_mtime).date()
            except OSError:
                continue
            if inside(day):
                files.add(path.relative_to(workspace).as_posix())
    return {"slug": slug, "turns": len(entries), "brains": brains, "asked": asked, "files": sorted(files),
            "checks": checks, "facts": facts}


def _list(items: list[str], most: int = 3) -> str:
    items = list(items)
    if len(items) > most:
        return ", ".join(items[:most]) + f" and {len(items) - most} more"
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def spoken(day: dict, name: str, opening: str | None = None) -> str:
    """One project's day in a sentence or two, as said (the owner's OK, 12-12): "Yesterday on Bench Fan, you talked
    with Main 3 times, about "Size the blade gap". You changed plan.md and saved Blade gap, 20.5 mm." """
    opening = opening or f"On {name}"
    sentences = []
    if day["turns"]:
        times = {1: "once", 2: "twice"}.get(day["turns"], f"{day['turns']} times")
        talk = f"you talked with {_list(day['brains']) if day['brains'] else 'me'} {times}"
        if day["asked"]:
            talk += ", about " + _list([f'"{a[:60]}"' for a in day["asked"]], 2)
        sentences.append(f"{opening}, {talk}.")
    changes = []
    if day["files"]:
        changes.append("changed " + _list([Path(f).name for f in day["files"]]))
    saved = [(f["key"], f"{f['value']} {f.get('units') or ''}".strip()) for f in day["facts"]
             if f.get("status") != "superseded"]
    if saved:
        changes.append("saved " + (f"{saved[0][0]}, {saved[0][1]}" if len(saved) == 1
                                   else _list([f"{key} {value}" for key, value in saved])))
    if changes:
        sentences.append(f"You {' and '.join(changes)}." if sentences else f"{opening}, you {' and '.join(changes)}.")
    if day["checks"] and sentences:
        passed = sum(1 for c in day["checks"] if c.get("passed"))
        sentences.append(f"{passed} of {len(day['checks'])} checks passed.")
    return " ".join(sentences)


def answer(projects, said: str, today: date | None = None, *, slug: str | None = None) -> str | None:
    """The spoken answer for a day question, over one project or all of them; None when no day is named."""
    today = today or date.today()
    asked = days_asked(said, today)
    if not asked:
        return None
    first, last, when = asked
    chosen = [p for p in projects.list_projects() if slug is None or p["slug"] == slug]
    days = [(gather(projects, str(p["slug"]), first, last), str(p.get("name") or p["slug"])) for p in chosen]
    days = [(day, name) for day, name in days if spoken(day, name)]
    if not days:
        where = f" on {chosen[0].get('name') or chosen[0]['slug']}" if slug and chosen else " on any project"
        return f"Nothing{where} {when}."
    lines = [spoken(day, name, f"{when[0].upper()}{when[1:]} on {name}" if i == 0 else None)
             for i, (day, name) in enumerate(days[:4])]
    return " ".join(lines) + (f" And {len(days) - 4} more projects." if len(days) > 4 else "")


def markdown(projects, slug: str, day: date) -> str:
    """The day as a Markdown note, everything listed."""
    info = gather(projects, slug, day, day)
    name = (projects._read_metadata(slug) or {}).get("name") or slug
    out = [f"# {name}: {day.isoformat()}", ""]
    out += [f"- Exchanges: {info['turns']}" + (f" ({', '.join(info['brains'])})" if info["brains"] else "")]
    if info["asked"]:
        out += ["", "## Asked", ""] + [f"- {a}" for a in info["asked"]]
    if info["facts"]:
        out += ["", "## Facts", ""] + [f"- {f['key']}: {f['value']} {f.get('units') or ''}".rstrip()
                                       + (" (replaced)" if f.get("status") == "superseded" else "") for f in info["facts"]]
    if info["files"]:
        out += ["", "## Files changed", ""] + [f"- {f}" for f in info["files"]]
    if info["checks"]:
        out += ["", "## Checks", ""] + [f"- {c.get('kind', 'check')}: {'passed' if c.get('passed') else 'failed'}"
                                        for c in info["checks"]]
    return "\n".join(out) + "\n"


def write(projects, slug: str, day: date) -> Path:
    from systems.projects import _atomic_write_text
    path = projects.project_dir(slug) / "daily" / f"{day.isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, markdown(projects, slug, day))
    return path
