"""A project's plan (workbench W2, 2026-12-06): PLAN.md in the project's files, a plain text file the owner can open and
edit, which BMO reads and changes line by line, so anything written by hand stays as it was.

    # Plan: Build a garage shelf

    ## Steps
    1. [x] Measure the wall space - Main
    2. [ ] Design the bracket - Engineering
    3. [ ] Write the cut list script - Coding

    ## Decisions
    - PLA for the brackets

A step is "[ ]" to do, "[x]" done, "[-]" skipped, "[~]" being worked on. The brain after the dash is who does it.

The owner's approval covers the plan's goal, steps and assigned brains. Step progress does not require a new approval.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import json
from pathlib import Path
import shutil
import tempfile
import re

FILE_NAME = "PLAN.md"
APPROVAL_FILE = "plan-approval.json"  # in the project's folder, beside worklog.jsonl
BRAINS = ("Main", "Coding", "Engineering", "Deep Vision", "Vision", "Heavy Coding", "Fast Coding")
BRAIN_PROFILES = {"Main": "normal", "Coding": "coding", "Engineering": "engineering", "Deep Vision": "deep-vision",
                  "Vision": "deep-vision", "Heavy Coding": "heavy-coding", "Fast Coding": "coding"}
_BRAIN_NAMED = {name.lower(): name for name in BRAINS}  # "- coding" typed by hand is Coding (2026-12-13)
STATUS = {" ": "todo", "x": "done", "X": "done", "-": "skipped", "~": "working"}
MARK = {"todo": " ", "done": "x", "skipped": "-", "working": "~"}

# The brain's name in any capitals, longest first ("Heavy Coding" before "Coding"). The note in brackets is only BMO's
# own "(checked: ...)": "Buy screws (M3 x 10)" typed by hand keeps its brackets (2026-12-13: they were dropped, and
# reopening the step deleted them from the file).
_STEP = re.compile(r"^(?P<indent>\s*)(?P<number>\d+)[.)]\s*\[(?P<mark>[ xX~-])\]\s*(?P<text>.*?)"
                   r"(?:\s+[-–—]\s+(?P<brain>(?i:" + "|".join(sorted(BRAINS, key=len, reverse=True)) + r")))?"
                   r"(?P<note>\s+\(checked:[^)]*\))?\s*$")


@dataclass
class Step:
    number: int
    text: str
    brain: str
    status: str
    line: int  # where it is in the file


@dataclass
class Plan:
    path: Path
    goal: str = ""
    steps: list[Step] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    @property
    def next_step(self) -> Step | None:
        return next((s for s in self.steps if s.status in ("todo", "working")), None)

    def step(self, number: int) -> Step | None:
        return next((s for s in self.steps if s.number == number), None)

    def counts(self) -> tuple[int, int]:
        """(finished, all): skipped steps count as finished."""
        return sum(1 for s in self.steps if s.status in ("done", "skipped")), len(self.steps)


def path_for(workspace: Path) -> Path:
    return Path(workspace) / FILE_NAME


def load(workspace: Path) -> Plan | None:
    path = path_for(workspace)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    return _parse(path, lines)


def _parse(path: Path, lines: list[str]) -> Plan:
    plan = Plan(path)
    section = ""
    for n, line in enumerate(lines):
        heading = re.match(r"^\s*#+\s*(.*?)\s*$", line)
        if heading:
            title = heading.group(1)
            goal = re.match(r"(?i)^plan\s*:\s*(.+)$", title)
            if goal and not plan.goal:
                plan.goal = goal.group(1).strip()
            section = title.lower()
            continue
        step = _STEP.match(line)
        if step and "step" in section:
            brain = _BRAIN_NAMED[step.group("brain").lower()] if step.group("brain") else "Main"
            plan.steps.append(Step(int(step.group("number")), step.group("text").strip(), brain,
                                   STATUS[step.group("mark")], n))
            continue
        bullet = re.match(r"^\s*[-*]\s+(.+?)\s*$", line)
        if bullet and "decision" in section:
            plan.decisions.append(bullet.group(1))
        elif bullet and "question" in section:
            plan.questions.append(bullet.group(1))
    if len({s.number for s in plan.steps}) != len(plan.steps):
        # Markdown lets every step be "1."; they're counted in order instead, so "step 2" is the second one and a
        # finished step 1 is never picked up again (2026-12-13). The file keeps its own numbers.
        for n, s in enumerate(plan.steps, 1):
            s.number = n
    return plan


def write_new(workspace: Path, goal: str, steps: list[tuple[str, str]], today: date | None = None) -> Path:
    """A fresh PLAN.md; an earlier one is kept beside it as PLAN-<date>.md."""
    path = path_for(workspace)
    lines = [f"# Plan: {goal}", "",
             "BMO reads this file back and ticks steps off. You can edit it in any text editor.", "", "## Steps"]
    lines += [f"{n}. [ ] {text} - {brain}" for n, (text, brain) in enumerate(steps, 1)]
    lines += ["", "## Decisions", "", "## Open questions", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".bemo-plan-", dir=path.parent) as staged:
        new = Path(staged) / FILE_NAME
        new.write_text("\n".join(lines), encoding="utf-8")
        archive = None
        if path.exists():
            stamp = (today or date.today()).isoformat()
            keep = path.with_name(f"PLAN-{stamp}.md")
            n = 2
            while keep.exists():
                keep = path.with_name(f"PLAN-{stamp}-{n}.md")
                n += 1
            old = Path(staged) / keep.name
            shutil.copy2(path, old)
            old.replace(keep)
            archive = keep
        try:
            new.replace(path)
        except OSError:
            if archive is not None:
                archive.unlink(missing_ok=True)
            raise
    return path


def _save_lines(path: Path, lines: list[str]) -> None:
    try:
        newline = "\r\n" if b"\r\n" in path.read_bytes() else "\n"  # a Windows-edited plan keeps its line endings
    except OSError:
        newline = "\n"
    tmp = path.with_name(FILE_NAME + ".tmp")
    tmp.write_bytes((newline.join(lines) + newline).encode("utf-8"))
    tmp.replace(path)


def set_status(plan: Plan, number: int, status: str, note: str = "") -> Step | None:
    """Update the same step even if the owner has inserted lines during a model switch."""
    step = plan.step(number)
    if step is None:
        return None
    try:
        lines = plan.path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    current = _parse(plan.path, lines)
    target = current.step(number)
    if (current.goal != plan.goal or target is None or target.text != step.text
            or target.brain != step.brain or target.status != step.status):
        return None
    line = lines[target.line]
    found = _STEP.match(line)
    # Retain the owner's spacing, separators and indentation.
    line = line[:found.start("mark")] + MARK[status] + line[found.end("mark"):]
    if note or status == "todo":
        if found.group("note"):
            line = line[:found.start("note")]
        if note:
            line = f"{line.rstrip()} ({note})"
    lines[target.line] = line
    _save_lines(plan.path, lines)
    step.status = status
    return step


def add_step(plan: Plan, text: str, brain: str = "Main") -> int:
    """Append to the steps currently on disk, creating the section for a handwritten plan."""
    lines = plan.path.read_text(encoding="utf-8").splitlines()
    current = _parse(plan.path, lines)
    number = max((s.number for s in current.steps), default=0) + 1
    new = f"{number}. [ ] {text.strip().rstrip('.')} - {brain if brain in BRAINS else 'Main'}"
    if current.steps:
        at = current.steps[-1].line
    else:
        at = next((i for i, line in enumerate(lines) if re.match(r"^\s*#+\s*steps\b", line, re.I)), None)
        if at is None:
            lines.extend(["", "## Steps"])
            at = len(lines) - 1
    lines.insert(at + 1, new)
    _save_lines(plan.path, lines)
    return number


def specialists(plan: Plan) -> list[str]:
    """The brains other than Main that the plan's steps use, in order."""
    found = []
    for s in plan.steps:
        if s.brain != "Main" and s.brain not in found:
            found.append(s.brain)
    return found


def approve(project_dir: Path, plan: Plan, today: date | None = None) -> None:
    """The owner's yes covers this plan's brain switches."""
    path = Path(project_dir) / APPROVAL_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(APPROVAL_FILE + ".tmp")
    tmp.write_text(json.dumps({"goal": plan.goal, "steps": _approval_steps(plan),
                               "on": (today or date.today()).isoformat()}), encoding="utf-8")
    tmp.replace(path)


def _approval_steps(plan: Plan) -> list[list]:
    return [[step.number, step.text, step.brain] for step in plan.steps]


def approved(project_dir: Path, plan: Plan) -> bool:
    try:
        saved = json.loads((Path(project_dir) / APPROVAL_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (isinstance(saved, dict) and saved.get("goal") == plan.goal
            and saved.get("steps") == _approval_steps(plan))


# --- What BMO says ---------------------------------------------------------------------------------------------

def _step_words(step: Step) -> str:
    who = "" if step.brain == "Main" else f", for {step.brain}"
    return f"step {step.number}, {step.text.rstrip('.')}{who}"


def spoken_next(plan: Plan, project: str) -> str:
    step = plan.next_step
    if step is None:
        return f"Every step of the {project} plan is done. Say add a step if there's more to do."
    working = "We're on" if step.status == "working" else "Next is"
    return f"{working} {_step_words(step)}."


def spoken_status(plan: Plan, project: str) -> str:
    finished, total = plan.counts()
    # "Build a shelf" is said "build a shelf"; "PCB layout" stays as it is (2026-12-13: "pCB").
    lowered = plan.goal[:1].lower() + plan.goal[1:] if not plan.goal[1:2].isupper() else plan.goal
    goal = f" to {lowered}" if plan.goal else ""
    head = f"The {project} plan{goal} has {total} step{'s' if total != 1 else ''}, {finished} done."
    if not plan.steps:
        return f"The {project} plan has no steps yet. Say add a step, and what it is."
    return f"{head} {spoken_next(plan, project)}"


def spoken_steps(plan: Plan, limit: int = 8) -> str:
    """The steps read out, as when BMO offers a new plan."""
    words = {"done": " (done)", "skipped": " (skipped)", "working": " (being worked on)", "todo": ""}
    parts = [f"{s.number}: {s.text.rstrip('.')}{'' if s.brain == 'Main' else ', ' + s.brain}{words[s.status]}."
             for s in plan.steps[:limit]]
    more = f" And {len(plan.steps) - limit} more." if len(plan.steps) > limit else ""
    return " ".join(parts) + more


def for_brain(plan: Plan, cap: int = 600) -> str:
    """The plan in a few short lines for a brain's context, at most `cap` characters: the goal, where it stands, the
    current step and the next two, and the latest decisions."""
    finished, total = plan.counts()
    lines = [f"Goal: {plan.goal or '(none written)'} ({finished} of {total} steps done)"]
    upcoming = [s for s in plan.steps if s.status in ("todo", "working")][:3]
    for s in upcoming:
        state = "now" if s is upcoming[0] else "then"
        lines.append(f"{state}: step {s.number} [{s.brain}] {s.text}")
    for decision in plan.decisions[-3:]:
        lines.append(f"decided: {decision}")
    text = "\n".join(lines)
    return text if len(text) <= cap else text[:cap - 3].rsplit("\n", 1)[0] + "\n..."


# --- Reading a brain's draft -----------------------------------------------------------------------------------

_BRAIN_WORDS = {"main": "Main", "coding": "Coding", "coder": "Coding", "code": "Coding", "programming": "Coding",
                "engineering": "Engineering", "engineer": "Engineering", "deep vision": "Deep Vision",
                "vision": "Vision", "fast vision": "Vision", "heavy coding": "Heavy Coding", "fast coding": "Coding"}


def parse_draft(text: str, limit: int = 12) -> list[tuple[str, str]]:
    """Steps from a brain's draft, one per numbered or bulleted line as "<text> | <brain>". Lines that aren't
    numbered, bulleted or split by "|" are its chatter and are left out; an unknown brain becomes Main; at most
    `limit` steps are kept."""
    steps = []
    for line in str(text or "").splitlines():
        listed = re.match(r"^\s*(?:\d+[.)]|[-*])\s*", line)
        if not listed and "|" not in line:
            continue
        line = line[listed.end():] if listed else line
        line = re.sub(r"\*\*|__|`", "", line).strip().strip("*").strip()  # "**Measure the wall**" (2026-12-13)
        text_part, _, brain_part = line.partition("|")
        brain = _BRAIN_WORDS.get(brain_part.strip().strip("*").lower(), "Main") if brain_part else "Main"
        text_part = text_part.strip().rstrip(".")
        if 3 <= len(text_part) <= 140 and not text_part.lower().startswith(("step |", "steps", "goal")):
            steps.append((text_part, brain))
        if len(steps) >= limit:
            break
    return steps
