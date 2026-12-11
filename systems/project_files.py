"""Files into a project (2026-12-09): dropped on BMO's window in project mode, or brought in by voice or typing ("bring
in bracket.stl from downloads", "add the newest download to the project", "import my notes from documents"). Each is
copied into the open project, checked against the original, never over another file (an identical one is already
there, so it isn't copied twice), and goes with the next message to the brain: a picture to the Vision brain, a text
or code file's words, anything else by its name. Always a copy: the original stays where it was, even when the owner
says "move".
"""
from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path
import re
import shutil
import threading
import uuid

from systems.sort_downloads import PARTIAL_TYPES

FOLDERS = {"downloads": "Downloads", "download": "Downloads", "download folder": "Downloads",
           "downloads folder": "Downloads", "desktop": "Desktop", "documents": "Documents", "document": "Documents",
           "docs": "Documents", "pictures": "Pictures", "photos": "Pictures", "videos": "Videos", "music": "Music",
           "home": "", "home folder": ""}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
TEXT_TYPES = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css", ".c", ".h", ".cpp", ".rs", ".go",
              ".java", ".sh", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".scad", ".log", ".sql", ".tsv"}
_COPY_LOCK = threading.Lock()
MANY_FILES, MANY_BYTES = 20, 1 << 30  # more than this asks first
SHOWN_CHARS = 6000  # the most of the attached files' words given to the brain with one message

_NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_VERB = r"(?P<verb>bring|add|import|copy|grab|pull|get|put|move|take|fetch|load)"
_WHAT = (r"(?:(?P<all>everything|all(?: of)?(?: the| my)?(?: files| pictures| images| photos| of it)?)"
         r"|(?:the |my )?(?:(?:newest|latest|last|most recent|new)(?: (?P<n>\d+|two|three|four|five|six|seven|eight|nine|ten))?"
         r"(?P<newest> file| files| download| downloads| thing| things| picture| pictures| image| images| photo| photos)?"
         r"(?: i (?:just )?downloaded)?|(?:thing|file|files) i (?:just )?downloaded|what i (?:just )?downloaded)"
         r"|(?P<name>.+?))")
_PROJECT = r"(?:the|this|my|our|current|open) project"
REQUEST = re.compile(
    rf"^{_VERB}(?: in| over| up)?(?: me)? {_WHAT}"
    r"(?:(?: in)? (?:from|out of|off of|off|in) (?:the |my |our )?(?P<folder>.+?)(?: folder)?)?"
    rf"(?P<project> (?:in ?to|onto|to|for|in) {_PROJECT})?$")


def _words(text: str) -> str:
    """Lower case, " dot " and punctuation as spaces: "Bracket.STL" and "bracket dot stl" read the same."""
    said = re.sub(r"\bdot\b", " ", str(text or "").lower())
    return " ".join(re.sub(r"[^a-z0-9~/]+", " ", said).split())


def request(text: str) -> dict | None:
    """"bring in bracket.stl from downloads" -> {"name": "bracket stl", "folder": "downloads", ...}; "add the newest 2
    downloads to the project" -> {"newest": 2, "folder": "downloads", ...}; "add everything from my desktop" ->
    {"all": True, ...}. Only reads the words, and only when they name a folder or the project: find() looks."""
    said = re.sub(r"^(?:please |can you |could you |hey bmo |hey bemo )+", "", _words(text))
    said = re.sub(r"\bdown load(s|ed)?\b", r"download\1", said)  # Whisper's "down load"
    found = REQUEST.match(said)
    # "Bring in the newest download" names Downloads by itself (live 2026-12-10: it went to the brain as a question).
    downloaded = bool(found and not (found.group("all") or found.group("name"))
                      and re.search(r"\bdownload(?:s|ed)?\b", said))
    if not found or not (found.group("folder") or found.group("project") or downloaded):
        return None
    out = {"move": found.group("verb") == "move", "folder": found.group("folder"), "all": False, "newest": 0,
           "name": "", "pictures": False, "to_project": bool(found.group("project"))}
    if out["folder"] in ("project", "current project", "open project"):
        out["folder"], out["to_project"] = None, True  # "put it in the project" names no folder
    if found.group("all"):
        out["all"] = True
        out["pictures"] = bool(re.search(r"\b(?:pictures|images|photos)\b", found.group("all")))
    elif found.group("name"):
        name = re.sub(r"^(?:the |my )?(?:file |files |folder )?(?:called |named )?", "", found.group("name")).strip()
        name = re.sub(r" (?:file|folder)$", "", name)
        if not name or name in ("it", "that", "this", "them", "those", "these"):
            return None
        out["name"] = name
    else:
        n = found.group("n")
        out["newest"] = int(n) if n and n.isdigit() else _NUMBERS.get(n or "", 1)
        out["pictures"] = bool(re.search(r"\b(?:pictures?|images?|photos?)\b", found.group("newest") or ""))
        if out["folder"] is None:
            out["folder"] = "downloads"  # "add the newest download to the project"
    return out


def folder_for(said: str | None, home: Path) -> Path | None:
    """Where "from downloads", "from my documents", "from ~/cad" or "from the shelf plans folder" means."""
    if said is None:
        return None
    said = said.strip()
    if said in FOLDERS:
        return home / FOLDERS[said] if FOLDERS[said] else home
    if said.startswith(("~", "/")):
        path = Path(said).expanduser()
        return path if path.is_dir() else None
    wanted = said.replace(" ", "")
    for base in (home, home / "Documents", home / "Desktop", home / "Downloads"):
        try:
            for child in sorted(base.iterdir()):
                if child.is_dir() and not child.name.startswith(".") and _words(child.name).replace(" ", "") == wanted:
                    return child
        except OSError:
            continue
    return None


def _candidates(folder: Path) -> list[Path]:
    try:
        items = [p for p in folder.iterdir() if not p.name.startswith(".") and not p.is_symlink()
                 and p.suffix.lower() not in PARTIAL_TYPES]
    except OSError:
        return []
    return sorted(items, key=lambda p: p.stat().st_mtime, reverse=True)


def find(asked: dict, folder: Path) -> list[Path]:
    """The files in `folder` that `asked` (from request()) means, newest first; [] when none fit."""
    items = _candidates(folder)
    if asked["pictures"]:
        items = [p for p in items if p.suffix.lower() in IMAGE_TYPES]
    if asked["all"]:
        return [p for p in items if p.is_file()]
    if asked["newest"]:
        return [p for p in items if p.is_file()][:asked["newest"]]
    wanted = asked["name"].replace(" ", "")
    names = {p: _words(p.name).replace(" ", "") for p in items}
    stems = {p: _words(p.stem).replace(" ", "") for p in items}
    for table in (names, stems):
        exact = [p for p in items if table[p] == wanted]
        if exact:
            return exact[:1]
    inside = [p for p in items if wanted and wanted in names[p]]
    if inside:
        return inside[:1]  # the newest with those words in its name
    close = difflib.get_close_matches(wanted, list(stems.values()), n=1, cutoff=0.7)
    return [p for p in items if stems[p] == close[0]][:1] if close else []


def size_of(paths: list[Path]) -> tuple[int, int]:
    """(files, bytes) in `paths`, folders counted file by file."""
    files = total = 0
    for path in paths:
        walk = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file() and not p.is_symlink()]
        for item in walk:
            files += 1
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return files, total


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _free_name(path: Path) -> Path:
    stem, suffix, n = path.stem, path.suffix, 2
    while path.exists() or path.is_symlink():
        path = path.with_name(f"{stem} ({n}){suffix}")
        n += 1
    return path


def _same_already_there(source: Path, destination: Path) -> Path | None:
    """`destination`, or one of its numbered names ("notes (2).txt"), when it holds the same file as `source`."""
    size, digest = source.stat().st_size, None
    candidates = [destination] + sorted(destination.parent.glob(f"{glob_escape(destination.stem)} (*){glob_escape(destination.suffix)}"))
    for there in candidates:
        if not there.is_symlink() and there.is_file() and there.stat().st_size == size:
            digest = digest or _sha256(source)
            if _sha256(there) == digest:
                return there
    return None


def glob_escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


def _copy_file(source: Path, destination: Path) -> Path:
    """`source` into `destination`, checked; the one already there when it's the same file. Where it is now."""
    first_free = _free_name(destination)
    there = _same_already_there(source, destination) if destination.parent.is_dir() else None
    if there is not None:
        return there
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + f".bemo-partial-{uuid.uuid4().hex}")
    try:
        shutil.copy2(source, partial)
        if _sha256(source) != _sha256(partial):
            raise OSError(f"the copy of {source.name} didn't match the original")
        # Another drop worker may publish the same name while this copy is being verified.
        with _COPY_LOCK:
            if first_free.exists() or first_free.is_symlink():
                there = _same_already_there(source, destination)
                if there is not None:
                    return there
                first_free = _free_name(destination)
            os.replace(partial, first_free)
            return first_free
    finally:
        partial.unlink(missing_ok=True)


def copy_in(sources: list[Path], workspace: Path) -> list[Path]:
    """Copies files and folders into the project's top folder. Where each one is in the project now."""
    placed = []
    for source in sources:
        source = Path(source)
        if source.is_dir():
            if workspace.resolve().is_relative_to(source.resolve()):
                raise ValueError("The destination project is inside the folder being imported")
            target = workspace / source.name
            if target.is_symlink() or (target.exists() and not target.is_dir()):
                target = _free_name(target)
            for directory, dirs, files in os.walk(source):
                dirs[:] = [d for d in dirs if not d.startswith(".") and not (Path(directory) / d).is_symlink()]
                into = target / Path(directory).relative_to(source)
                if into.is_symlink():
                    raise ValueError("A destination folder is a symbolic link")
                into.mkdir(parents=True, exist_ok=True)
                for name in sorted(files):
                    item = Path(directory) / name
                    if not name.startswith(".") and not item.is_symlink() and item.is_file():
                        _copy_file(item, into / name)
            placed.append(target)
        elif source.is_file():
            placed.append(_copy_file(source, workspace / source.name))
    return placed


def _size(n: int) -> str:
    return f"{n} bytes" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1 << 20 else f"{n / (1 << 20):.1f} MB"


def brief(paths: list[Path], workspace: Path, *, sees_pictures: bool, room: int = SHOWN_CHARS) -> str:
    """What the brain is told about the files that came with this message: each by its place in the project, a text
    file's words (up to `room` in all), a picture as given to it, or for the Vision brain."""
    lines = ["The owner attached these files to this message; each is saved in the project:"]
    for path in paths:
        try:
            where = path.relative_to(workspace).as_posix()
        except ValueError:
            where = path.name
        if path.is_dir():
            count, total = size_of([path])
            lines.append(f"- {where}/ (a folder, {count} files, {_size(total)})")
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        kind = path.suffix.lower()
        if kind in IMAGE_TYPES:
            lines.append(f"- {where} ({_size(size)}, a picture" + (", given to you with this message)" if sees_pictures
                                                                    else " you can't see; the Vision brain can look "
                                                                         "at it)"))
            continue
        words = ""
        if kind in TEXT_TYPES and room > 200:
            try:
                with path.open(encoding="utf-8") as handle:
                    words = handle.read(room + 1)  # one extra character tells us whether to mark a cut
            except (OSError, UnicodeDecodeError):
                words = ""
        if not words:
            lines.append(f"- {where} ({_size(size)}; not text, so not shown here)")
            continue
        shown = words[:room]
        room -= len(shown)
        cut = "" if len(shown) == len(words) else "\n[... the rest is in the project's copy]"
        lines.append(f"- {where} ({_size(size)}):\n```\n{shown}{cut}\n```")
    return "\n".join(lines)
