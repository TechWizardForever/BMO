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

from systems import ocr_cache
import re
import shutil
import tempfile
import threading
import uuid

from systems.sort_downloads import PARTIAL_TYPES
from systems.quiet_failures import noted

FOLDERS = {"downloads": "Downloads", "download": "Downloads", "download folder": "Downloads",
           "downloads folder": "Downloads", "desktop": "Desktop", "documents": "Documents", "document": "Documents",
           "docs": "Documents", "pictures": "Pictures", "photos": "Pictures", "videos": "Videos", "music": "Music",
           "home": "", "home folder": ""}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
TEXT_TYPES = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css", ".c", ".h", ".cpp", ".ino", ".hpp", ".rs", ".go",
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
    if said.startswith("~") or Path(said).is_absolute():  # "/home/..." here, "C:\Users\..." on Windows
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
            workspace.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".bemo-drop-", dir=workspace.parent) as temp:
                stage = Path(temp) / source.name

                def unreadable(error):
                    raise error

                for directory, dirs, files in os.walk(source, onerror=unreadable):
                    dirs[:] = [d for d in dirs if not d.startswith(".") and not (Path(directory) / d).is_symlink()]
                    into = stage / Path(directory).relative_to(source)
                    into.mkdir(parents=True, exist_ok=True)
                    for name in sorted(files):
                        item = Path(directory) / name
                        if not name.startswith(".") and not item.is_symlink() and item.is_file():
                            _copy_file(item, into / name)
                # Publishing the whole folder at once also avoids collisions in its descendants.
                with _COPY_LOCK:
                    target = _free_name(workspace / source.name)
                    stage.rename(target)
                placed.append(target)
        elif source.is_file():
            placed.append(_copy_file(source, workspace / source.name))
        else:
            raise FileNotFoundError(source)
    return placed


def _size(n: int) -> str:
    return f"{n} bytes" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1 << 20 else f"{n / (1 << 20):.1f} MB"


def _cache_root(workspace: Path) -> Path | None:
    """The project's folder, where read-off words are kept (systems/ocr_cache.py)."""
    workspace = Path(workspace)
    return workspace.parent if workspace.name == "workspace" else None


def _attached_words(path: Path, limit: int, cache_root: Path | None = None) -> str:
    """Up to `limit` characters of a file's words: a text file whatever its name ends in, and a PDF's text. Live
    2026-12-12, Main was told "Pickles" (plain text with no ending) and a PDF weren't text, and couldn't answer."""
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
            pages = PdfReader(str(path)).pages
            texts, scanned = [], []
            for number, page in enumerate(pages[:20]):
                text = (page.extract_text() or "").strip()
                # A page that's only a picture is read off it, even when other pages have text (review 2026-12-12:
                # a typed cover page hid the scanned pages behind it).
                if len(text) < 10 and len(scanned) < PDF_SCANNED_PAGES and _has_pictures(page):
                    scanned.append(number)
                texts.append(text)
                if sum(map(len, texts)) >= limit and not scanned:
                    break
            if scanned:
                read = ocr_cache.cached(path, cache_root, lambda _path: _pages_read(pages, texts, scanned))
                return read[:limit]
            return "\n".join(text for text in texts if text)[:limit]
        except Exception:  # pypdf missing, or a broken or locked PDF: told it isn't text
            noted("project_files._attached_words")
            return ""
    try:
        with path.open(encoding="utf-8") as handle:
            words = handle.read(limit)
    except (OSError, UnicodeDecodeError):
        return ""
    return "" if "\x00" in words else words


PDF_SCANNED_PAGES = 5  # the most pages of a scanned PDF read off their pictures (about 2 s a page)
SCANNED_NOTE = "(read off a picture of the page, so a word may be wrong)\n"


def _has_pictures(page) -> bool:
    try:
        return bool(page.images)
    except Exception:
        noted("project_files._has_pictures")
        return False


def _pages_read(pages, texts: list[str], scanned: list[int]) -> str:
    """Every page in order: its text, or for a scanned one its words read off its picture, noted once at the top."""
    out = []
    for number, text in enumerate(texts):
        if number in scanned:
            read = _scanned_words([pages[number]])
            text = read[len(SCANNED_NOTE):] if read.startswith(SCANNED_NOTE) else read
        if text:
            out.append(text)
    words = "\n".join(out).strip()
    return SCANNED_NOTE + words if words else ""


def _scanned_words(pages) -> str:
    """A scanned PDF's words, read off its page pictures by Tesseract (part of BMO's install), each turned the right
    way up first. Live 2026-12-12: a shipping label PDF was only a picture, upside down."""
    import shutil
    if shutil.which("tesseract") is None:
        return ""
    import pytesseract  # noqa: F401 (an ImportError here if Tesseract's Python side is missing, as before)
    words = []
    for page in pages:
        for picture in sorted(page.images, key=lambda item: -item.image.width * item.image.height)[:1]:
            image = picture.image
            from systems.ocr_cache import upright_words
            words.append(upright_words(image))
    text = "\n".join(word for word in words if word)
    return SCANNED_NOTE + text if text else ""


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
            # Its words for a brain that can't see it (2026-12-12): a screenshot or
            # a label needn't wait for the Vision brain.
            seen = "" if sees_pictures or room <= 200 else ocr_cache.cached(path, _cache_root(workspace),
                                                                             ocr_cache.image_words)[:room]
            if seen:
                room -= len(seen)
                lines.append(f"- {where} ({_size(size)}, a picture you can't see; the Vision brain can look at it. "
                             f"Text read from it by OCR; a word may be wrong):\n```\n{seen}\n```")
                continue
            lines.append(f"- {where} ({_size(size)}, a picture" + (", given to you with this message)" if sees_pictures
                                                                    else " you can't see; the Vision brain can look "
                                                                         "at it)"))
            continue
        words = _attached_words(path, room + 1, _cache_root(workspace)) if room > 200 else ""  # +1 marks a cut
        if not words:
            lines.append(f"- {where} ({_size(size)}; not text, so not shown here)")
            continue
        shown = words[:room]
        room -= len(shown)
        cut = "" if len(shown) == len(words) else "\n[... the rest is in the project's copy]"
        # Live 2026-12-12 Main had a PDF's words here and still said it couldn't read a PDF.
        what = "its words, already read for you" if kind == ".pdf" else "its words"
        lines.append(f"- {where} ({_size(size)}; {what}):\n```\n{shown}{cut}\n```")
    return "\n".join(lines)
