"""Facts written in the owner's own Markdown (2026-12-12): a line
"Blade gap:: 20.5 mm", an inline "[Fan speed:: 1200 rpm]", or a "key: value" line in front matter between "---"
lines becomes a project fact with its file as the source. When the file's value changes, the fact is superseded the
usual way, so the old value stays in its history; a field taken out of the file leaves its fact alone."""
from __future__ import annotations

import os
from pathlib import Path
import re

SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
MAX_FILE_BYTES = 512 * 1024
SOURCE = "file"
READ_FILE = "inline-fields.json"  # in the project's folder: what each field said when last read

_LINE = re.compile(r"^\s*(?:[-*+]\s+)?(?P<key>[A-Za-z][^:\[\]\n]{0,60}?)\s*::\s*(?P<value>\S[^\n]*?)\s*$")
_INLINE = re.compile(r"[\[(](?P<key>[A-Za-z][^:\[\]()\n]{0,60}?)\s*::\s*(?P<value>[^\s\])][^\])\n]*?)\s*[\])]")
_FRONT = re.compile(r"\A---\s*\n(?P<body>.*?)\n---\s*(?:\n|\Z)", re.S)
_FRONT_LINE = re.compile(r"^(?P<key>[A-Za-z][\w .-]{0,60}?)\s*:\s*(?P<value>\S[^\n]*?)\s*$")
_VALUE_UNIT = re.compile(r"^(?P<value>[-+]?\d+(?:[.,]\d+)*)\s*(?P<units>[^\d\s][^\n]{0,15})?$")
# Front matter keys that Markdown editors use for the note itself, not for the project.
_NOT_FACTS = {"tags", "tag", "aliases", "alias", "cssclass", "cssclasses", "publish", "date", "created", "updated",
              "modified", "title", "type", "status"}


def split_value(raw: str) -> tuple[str, str]:
    """"20.5 mm" -> ("20.5", "mm"); anything else is the value as written, with no units."""
    raw = raw.strip().strip('"').strip("'")
    found = _VALUE_UNIT.match(raw)
    if found and found.group("units"):
        return found.group("value"), found.group("units").strip()
    return raw, ""


def fields(text: str) -> list[tuple[str, str, int]]:
    """(key, raw value, line number) for every field in a Markdown text, in order."""
    out = []
    front = _FRONT.match(text)
    if front:
        for number, line in enumerate(front.group("body").splitlines(), start=1):
            hit = _FRONT_LINE.match(line)
            value = hit.group("value") if hit else ""
            # Not a list ("- item", "[a, b]") or a map, but a negative number is a value (review 2026-12-12: "-5 °C"
            # was dropped).
            if hit and hit.group("key").strip().lower() not in _NOT_FACTS and not value.startswith(("[", "{")) \
                    and not re.match(r"-(?!\d)", value):
                out.append((hit.group("key").strip(), hit.group("value"), number))
    start = front.end() if front else 0
    in_code = False
    for number, line in enumerate(text[start:].splitlines(), start=text[:start].count("\n")):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        found = False
        for hit in _INLINE.finditer(line):
            out.append((hit.group("key").strip(), hit.group("value"), number))
            found = True
        if not found:
            hit = _LINE.match(line)
            if hit:
                out.append((hit.group("key").strip(), hit.group("value"), number))
    return out


def sync(projects, slug: str) -> list[str]:
    """Brings the project's facts up to date with its files' fields. A field changes a fact only when the file's value
    is new since the last time it was read, so a fact said aloud later isn't put back by an old file. What was saved
    or changed, as "key: value units"."""
    import json
    from systems.projects import _atomic_write_json
    workspace = projects._workspace(slug)
    memory_path = projects.project_dir(slug) / READ_FILE
    try:
        last = json.loads(memory_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    current = {str(f.get("key", "")).lower(): f for f in projects.project_facts(slug)}
    changed, seen, now = [], set(), {}
    for root, dirs, names in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in sorted(names):
            if not name.lower().endswith(".md"):
                continue
            path = Path(root) / name
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            relative = path.relative_to(workspace).as_posix()
            for key, raw, _line in fields(text):
                if key.lower() in seen:
                    continue  # the first file (A to Z) that names it wins
                seen.add(key.lower())
                value, units = split_value(raw)
                stamp = f"{relative}\x1f{value}\x1f{units}"
                now[key.lower()] = stamp
                if last.get(key.lower()) == stamp:
                    continue  # the file hasn't changed it since last time
                old = current.get(key.lower())
                if old and str(old.get("value")) == value and str(old.get("units") or "") == units:
                    continue
                projects.set_project_fact(key, value, slug=slug, source=SOURCE, units=units,
                                          evidence={"path": relative}, category="decision")
                changed.append(f"{key}: {value}{' ' + units if units else ''}")
    if now != last:
        _atomic_write_json(memory_path, now)
    return changed
