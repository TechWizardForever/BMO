"""A project file's history from BMO's own snapshots (2026-12-12):
"what changed in plan.md today?", "show the history of notes.md", and "put back yesterday's plan.md", which takes a
spoken yes and first saves the file as it is, so putting it back can be undone too. Local git only."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
import re


def find_file(projects, slug: str, said: str) -> str | None:
    """The project file `said` names, by its name or Whisper's version of it ("plan dot md", "the notes")."""
    from systems import name_match
    workspace = projects._workspace(slug)
    files = {}
    for path in workspace.rglob("*"):
        if path.is_file() and ".git" not in path.relative_to(workspace).parts:
            relative = path.relative_to(workspace).as_posix()
            files[relative] = path.stem.replace("_", " ").replace("-", " ")
    said = re.sub(r" (?:file|document|doc)$", "", said.lower().replace(" dot ", ".").strip())  # "the notes file"
    exact = [rel for rel in files if Path(rel).name.lower() == said or rel.lower() == said]
    if len(exact) == 1:
        return exact[0]
    found = name_match.best(said.rsplit(".", 1)[0], files, cutoff=0.8)
    if found:
        return found
    # "dot md" as Whisper writes it (BMO's own voice, 2026-12-12): "plan die indeed", "planned on in tea", "plan down
    # empty", "nosedi and d". The name is what's left with that ending taken off.
    stem = _SPOKEN_ENDING.sub("", said.rsplit(".", 1)[0].replace("-", " ")).strip()
    return name_match.best(stem, files, cutoff=0.8) if stem and stem != said else None


_SPOKEN_ENDING = re.compile(r"(?: (?:dot|die|down|done|on|and|an|i am|in))*(?: (?:md|m d|em dee|empty|indeed|indee|deep|dee|d|"
                            r"in tea|in t|nt|n t|txt|text|csv|see us v))+$")


def versions(projects, slug: str, relative: str, limit: int | None = 50) -> list[dict]:
    """[{"commit", "when", "message"}] newest first: the snapshots that changed this file (all of them with no limit:
    a day's version may be older than the newest 50, review 2026-12-12)."""
    if not projects.ensure_git(slug):
        return []
    out = projects._git(slug, "log", *([f"-{limit}"] if limit else []), "--follow", "--pretty=%h%x1f%aI%x1f%s", "--",
                        relative, check=False).stdout
    rows = []
    for line in out.splitlines():
        commit, when, message = (line.split("\x1f") + ["", "", ""])[:3]
        try:
            rows.append({"commit": commit, "when": datetime.fromisoformat(when), "message": message})
        except ValueError:
            continue
    return rows


def restore_day(when: str, today: date) -> date:
    """The day whose start a spoken "put back yesterday's / this morning's / last week's X" goes back to: yesterday's
    file is the one as it was at the end of yesterday, the newest from before today (it used to be the one from before
    yesterday; the owner's OK, 12-12); last week's is the newest from before this Monday."""
    return today - timedelta(days=today.weekday()) if when == "last week" else today


def _version_before(rows: list[dict], day: date) -> dict | None:
    return next((row for row in rows if row["when"].astimezone().date() < day), None)


def changes_since(projects, slug: str, relative: str, day: date, until: date | None = None) -> dict:
    """What changed in the file from the start of `day` (to the start of `until`, else to now): {"added", "removed",
    "lines": a few changed lines, "new"}. "Yesterday" ends where today starts, so today's edits aren't in it (review
    2026-12-12)."""
    rows = versions(projects, slug, relative, limit=None)
    before = _version_before(rows, day)
    if before is None:
        return {"new": True, "added": 0, "removed": 0, "lines": []}
    after = []
    if until is not None:
        last = _version_before(rows, until)
        after = [last["commit"]] if last else []
    diff = projects._git(slug, "diff", "--unified=0", before["commit"], *after, "--", relative, check=False).stdout
    added = [line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
    removed = [line[1:] for line in diff.splitlines() if line.startswith("-") and not line.startswith("---")]
    shown = [f"added: {line.strip()}" for line in added if line.strip()][:3]
    shown += [f"removed: {line.strip()}" for line in removed if line.strip()][:2]
    return {"new": False, "added": len(added), "removed": len(removed), "lines": shown}


def spoken_changes(relative: str, when: str, changes: dict) -> str:
    name = Path(relative).name
    if changes["new"]:
        return f"{name} is new {when}, or has no snapshot from before."
    if not changes["added"] and not changes["removed"]:
        return f"Nothing changed in {name} {when}."
    head = f"{name} {when}: {changes['added']} line{'s' if changes['added'] != 1 else ''} added and " \
           f"{changes['removed']} removed."
    return head + (" " + "; ".join(changes["lines"]) + "." if changes["lines"] else "")


def spoken_history(relative: str, rows: list[dict], now: datetime) -> str:
    from systems.spoken_dates import ordinal
    name = Path(relative).name
    if not rows:
        return f"I have no snapshots of {name} yet."
    def when(row):  # the days only; BMO's save notes and their dates aren't for saying (the owner's OK, 12-12)
        day = row["when"].astimezone().date()
        return ("today" if day == now.date() else "yesterday" if day == now.date() - timedelta(days=1)
                else f"{day.strftime('%B')} {ordinal(day.day)}")
    days = list(dict.fromkeys(when(row) for row in rows))
    shown = ", ".join(days[:-1][:3]) + (" and " if len(days[:4]) > 1 else "") + days[:4][-1]
    more = f", and {len(days) - 4} more days" if len(days) > 4 else ""
    return f"{name} has {len(rows)} saved version{'s' if len(rows) != 1 else ''}, from {shown}{more}."


def _contents(projects, slug: str, commit: str, relative: str) -> bytes | None:
    """The file's bytes in `commit`, a picture as well as text (review 2026-12-12: a PNG broke the text reader)."""
    import subprocess
    done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "show",
                           f"{commit}:{relative}"], cwd=projects._workspace(slug), capture_output=True, check=False)
    return done.stdout if done.returncode == 0 else None


def restore(projects, slug: str, relative: str, day: date) -> dict:
    """The file as it was before `day`, put back after saving it as it is now, so this can be undone. If either save
    doesn't work, the file is left as it was: undo is promised, so it must be there (review 2026-12-12)."""
    rows = versions(projects, slug, relative, limit=None)
    before = _version_before(rows, day)
    if before is None:
        return {"ok": False, "reason": "no-earlier-version"}
    old = _contents(projects, slug, before["commit"], relative)
    if old is None:
        return {"ok": False, "reason": "not-in-that-version"}
    path = projects._workspace(slug) / relative
    saved = projects.snapshot(f"Bemo: {relative} before putting back the version from {before['when'].date()}",
                              slug=slug)
    if not saved.get("ok"):
        return {"ok": False, "reason": "snapshot", "detail": saved.get("reason")}
    now = path.read_bytes() if path.exists() else None
    from systems.projects import _atomic_write_bytes
    _atomic_write_bytes(path, old)
    put_back = projects.snapshot(f"Bemo: put back {relative} from {before['when'].date()}", slug=slug)
    if not put_back.get("ok") or not put_back.get("committed", True):
        if now is not None:
            _atomic_write_bytes(path, now)  # as it was: without that save, undo couldn't bring it back
        return {"ok": False, "reason": "snapshot", "detail": put_back.get("reason")}
    projects.index_project(slug, now=True)
    return {"ok": True, "from": before["when"]}
