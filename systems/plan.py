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

The owner's one "Hey BMO, yes" for a plan lets BMO load the brains its steps need without asking each time (workbench
W3, decided 2026-12-06). It's kept beside the work log, not in PLAN.md, and holds for that goal only: a new plan, or
a goal changed by hand, asks again.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import json
from pathlib import Path
import re

FILE_NAME = "PLAN.md"
APPROVAL_FILE = "plan-approval.json"  # in the project's folder, beside worklog.jsonl
BRAINS = ("Main", "Coding", "Engineering", "Deep Vision", "Vision")
BRAIN_PROFILES = {"Main": "normal", "Coding": "coding", "Engineering": "engineering", "Deep Vision": "deep-vision",
                  "Vision": "fast-vision"}
STATUS = {" ": "todo", "x": "done", "X": "done", "-": "skipped", "~": "working"}
MARK = {"todo": " ", "done": "x", "skipped": "-", "working": "~"}

_STEP = re.compile(r"^(?P<indent>\s*)(?P<number>\d+)[.)]\s*\[(?P<mark>[ xX~-])\]\s*(?P<text>.*?)"
                   r"(?:\s+[-–—]\s+(?P<brain>" + "|".join(BRAINS) + r"))?(?P<note>\s+\([^)]*\))?\s*$")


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
    except OSError:
        return None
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
            plan.steps.append(Step(int(step.group("number")), step.group("text").strip(),
                                   step.group("brain") or "Main", STATUS[step.group("mark")], n))
            continue
        bullet = re.match(r"^\s*[-*]\s+(.+?)\s*$", line)
        if bullet and "decision" in section:
            plan.decisions.append(bullet.group(1))
        elif bullet and "question" in section:
            plan.questions.append(bullet.group(1))
    return plan


def write_new(workspace: Path, goal: str, steps: list[tuple[str, str]], today: date | None = None) -> Path:
    """A fresh PLAN.md; an earlier one is kept beside it as PLAN-<date>.md."""
    path = path_for(workspace)
    if path.exists():
        stamp = (today or date.today()).isoformat()
        keep = path.with_name(f"PLAN-{stamp}.md")
        n = 2
        while keep.exists():
            keep = path.with_name(f"PLAN-{stamp}-{n}.md")
            n += 1
        path.replace(keep)
    lines = [f"# Plan: {goal}", "",
             "BMO reads this file back and ticks steps off. You can edit it in any text editor.", "", "## Steps"]
    lines += [f"{n}. [ ] {text} - {brain}" for n, (text, brain) in enumerate(steps, 1)]
    lines += ["", "## Decisions", "", "## Open questions", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(FILE_NAME + ".tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    tmp.replace(path)
    return path


def _rewrite_line(plan: Plan, line_number: int, new_line: str | None, insert_after: bool = False) -> None:
    lines = plan.path.read_text(encoding="utf-8").splitlines()
    if insert_after:
        lines.insert(line_number + 1, new_line)
    else:
        lines[line_number] = new_line
    tmp = plan.path.with_name(FILE_NAME + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(plan.path)


def set_status(plan: Plan, number: int, status: str, note: str = "") -> Step | None:
    """Tick a step off (or skip, reopen, start it), changing only its [ ] and, with `note`, what's in brackets."""
    step = plan.step(number)
    if step is None:
        return None
    line = plan.path.read_text(encoding="utf-8").splitlines()[step.line]
    found = _STEP.match(line)
    head = f"{found.group('indent')}{found.group('number')}. [{MARK[status]}] {found.group('text').strip()}"
    if found.group("brain"):
        head += f" - {found.group('brain')}"
    if note:
        head += f" ({note})"
    elif found.group("note") and status != "todo":
        head += found.group("note")
    _rewrite_line(plan, step.line, head)
    step.status = status
    return step


def add_step(plan: Plan, text: str, brain: str = "Main") -> int:
    """A new step after the last one; its number."""
    number = max((s.number for s in plan.steps), default=0) + 1
    new = f"{number}. [ ] {text.strip().rstrip('.')} - {brain if brain in BRAINS else 'Main'}"
    if plan.steps:
        _rewrite_line(plan, plan.steps[-1].line, new, insert_after=True)
    else:
        lines = plan.path.read_text(encoding="utf-8").splitlines()
        at = next((i for i, line in enumerate(lines) if re.match(r"^\s*#+\s*steps\b", line, re.I)), None)
        if at is None:
            lines += ["", "## Steps"]
            at = len(lines) - 1
        _rewrite_line(plan, at, new, insert_after=True)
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
    tmp.write_text(json.dumps({"goal": plan.goal, "on": (today or date.today()).isoformat()}), encoding="utf-8")
    tmp.replace(path)


def approved(project_dir: Path, plan: Plan) -> bool:
    try:
        saved = json.loads((Path(project_dir) / APPROVAL_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(saved, dict) and bool(plan.goal) and saved.get("goal") == plan.goal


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
    goal = f" to {plan.goal[0].lower()}{plan.goal[1:]}" if plan.goal else ""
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
                "vision": "Vision", "fast vision": "Vision"}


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
        line = line.strip().strip("*").strip()
        text_part, _, brain_part = line.partition("|")
        brain = _BRAIN_WORDS.get(brain_part.strip().strip("*").lower(), "Main") if brain_part else "Main"
        text_part = text_part.strip().rstrip(".")
        if 3 <= len(text_part) <= 140 and not text_part.lower().startswith(("step |", "steps", "goal")):
            steps.append((text_part, brain))
        if len(steps) >= limit:
            break
    return steps
