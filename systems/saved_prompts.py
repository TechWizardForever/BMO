"""The owner's own prompts as commands (2026-12-12):
"save that as a prompt called parts list" keeps the last message typed or said; "run my parts list" sends it again,
word for word, as if it were typed. Plain Markdown files in ~/.bemo/prompts, one per prompt, editable by hand; the
file's name is the command's name. BMO adds no words of his own."""
from __future__ import annotations

from pathlib import Path
import re


def _file_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "prompt"


def load(root: Path) -> dict:
    """{name as said: the prompt} for every prompt file."""
    root = Path(root)
    prompts = {}
    if root.is_dir():
        for path in sorted(root.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if text:
                prompts[path.stem.replace("-", " ")] = text
    return prompts


def save(root: Path, name: str, text: str) -> Path:
    from systems.projects import _atomic_write_text
    path = Path(root) / f"{_file_name(name)}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, text.strip() + "\n")
    return path


def find(root: Path, said: str) -> tuple[str, str] | None:
    """(name, prompt) for the one `said` names, by sound as well ("parts lists" for "parts list"), or None."""
    from systems import name_match
    prompts = load(root)
    key = name_match.best(said, {name: name for name in prompts}, cutoff=0.8)
    return (key, prompts[key]) if key else None
