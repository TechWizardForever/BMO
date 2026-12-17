"""Persistent project workspaces, retrieval, local Git snapshots, and USB export."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# python-unittest with Python's own report of where every thread is, printed shortly before the check's time runs out
# (2026-12-16): unittest prints nothing for a test that never finishes, so a silent hang showed only the dots before it.
_UNITTEST_WITH_DUMP = ("import faulthandler, sys; faulthandler.dump_traceback_later(float(sys.argv.pop(1))); "
                       "from unittest.main import main; main(module=None)")

def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Written whole or not at all, like _atomic_write_text: a picture put back from a project's history."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".bemo-write-{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


_LIST_SKIP_DIRS = {"__pycache__", "dist", "build", ".pytest_cache", ".mypy_cache"}

# The python-import check (2026-12-15): each of the project's modules imported inside the project, the way its own
# code imports them, and each failure's last line said. Tests, build output and environments are left out.
_IMPORT_CHECK = r"""
import importlib, os, sys, traceback
root = os.path.abspath(sys.argv[1])
sys.path.insert(0, root)
skip = {".git", "__pycache__", ".venv", "venv", "build", "dist", "node_modules", "tests", "test"}
names = []
for folder, dirs, files in os.walk(root):
    dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
    rel = os.path.relpath(folder, root)
    parts = [] if rel == "." else rel.split(os.sep)
    if parts and not all(os.path.isfile(os.path.join(root, *parts[:i + 1], "__init__.py")) for i in range(len(parts))):
        continue  # a plain folder, not a package: its files aren't importable by these names
    for name in sorted(files):
        # Never __main__.py (2026-12-16): importing it starts the app, and the check sat until its time ran out.
        if name.endswith(".py") and not name.startswith(("test_", "setup")) and name != "__main__.py":
            stem = name[:-3]
            names.append(".".join(parts + ([] if stem == "__init__" else [stem])) or None)
failed = 0
for module in [n for n in names if n]:
    try:
        importlib.import_module(module)
        print("ok      " + module, flush=True)
    except BaseException as exc:
        failed += 1
        print("FAILED  " + module + ": " + "".join(traceback.format_exception_only(type(exc), exc)).strip()[-300:],
              flush=True)  # out as it happens, so a hang shows which module
print(f"{len([n for n in names if n]) - failed} imported, {failed} failed")
sys.stdout.flush()
os._exit(1 if failed else 0)
"""


def _atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".bemo-write-{uuid.uuid4().hex}.tmp")
    handle = tmp.open("x", encoding="utf-8", newline="\n")
    try:
        with handle:
            handle.write(text)
            handle.flush()
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    # On POSIX, fsync the directory entry too so a sudden power loss is less
    # likely to lose the rename after the file contents themselves were synced.
    try:
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except (AttributeError, OSError):
        pass


def _atomic_write_json(path: Path, value: dict) -> None:
    _atomic_write_text(path, json.dumps(value, indent=2, sort_keys=True) + "\n")


def _has_words(part: str, whole: str) -> bool:
    """`part` as whole words of `whole`: a project called Art isn't in "start the timer"."""
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(part)}(?![a-z0-9])", whole))


def _to_trash(path: Path) -> bool:
    from systems.adapters import system
    command = system().trash_command()
    if not command:
        return False
    try:
        return subprocess.run([*command, str(path)], capture_output=True, timeout=120, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# A repo's own settings that can't run a program. Others can, even on "git status" or "git add": fsmonitor, filters,
# diff and merge drivers, pagers, editors, includes (2026-12-09).
_PLAIN_GIT_SETTING = re.compile(
    r"(?:core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks|autocrlf"
    r"|eol|safecrlf|quotepath|abbrev|compression|longpaths|checkstat|trustctime)"
    r"|user\.(name|email)|init\.defaultbranch|pull\.(rebase|ff)|push\.(default|autosetupremote)|fetch\.prune"
    r"|gc\.auto|extensions\.objectformat"
    r"|remote\..+\.(url|pushurl|fetch|tagopt|prune|mirror|skipdefaultupdate)"
    r"|branch\..+\.(remote|pushremote|merge|rebase|description|vscode-merge-base)"
    r"|submodule\..+\.(url|active|branch))\Z", re.S)


def git_settings_safe(workspace: Path) -> bool:
    """Whether the repo in `workspace` has only plain settings of its own, so git can run there without running one
    of its programs. A .git that points somewhere else isn't."""
    git_dir = Path(workspace) / ".git"
    if (not git_dir.is_dir() or git_dir.is_symlink() or (git_dir / "commondir").exists()
            or (git_dir / "config.worktree").exists()):
        return False
    try:
        listed = subprocess.run(["git", "config", "--file", str(git_dir / "config"), "--list", "--name-only", "-z"],
                                capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return listed.returncode == 0 and all(_PLAIN_GIT_SETTING.fullmatch(name)
                                          for name in listed.stdout.split("\0") if name)


def bemo_made_repo(top: Path, projects_root: Path) -> bool:
    """Whether the repo at `top` is one BMO made: a project's workspace whose .git BMO started itself (not one that
    came with an import), with only plain settings. Git anywhere else is asked first (the owner's call, 2026-12-09)."""
    try:
        top, root = Path(top).resolve(), Path(projects_root).resolve()
    except OSError:
        return False
    if top.name != "workspace" or top.parent.parent != root:
        return False
    try:
        metadata = json.loads((top.parent / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    made = metadata.get("git_made_by_bemo") if isinstance(metadata, dict) else False
    if made is None:  # projects from before 2026-12-09: BMO started the git of every project it didn't import
        made = not (metadata.get("imported_at") or metadata.get("import_source"))
    return made is True and git_settings_safe(top)


def _slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return value[:64] or "project"


CHUNK_LINES, CHUNK_OVERLAP = 30, 5
CHUNK_VERSION = 2  # the index is built again when this changes (2026-12-12: heading sections, 30-line windows)
_HEADING = re.compile(r"^#{1,6}[ \t]+\S")


def _fts_query(text: str) -> str:
    tokens = []
    seen = set()
    for token in re.findall(r"[A-Za-z0-9_\-]{2,}", text.lower()):
        if token in seen:
            continue
        seen.add(token)
        tokens.append('"' + token.replace('"', '""') + '"')
        if len(tokens) >= 12:
            break
    return " OR ".join(tokens)


def _search_words(query: str) -> list[str]:
    """The words of a question worth searching for (2026-12-12): not "the", "what" or
    "how", which every chunk has."""
    words = []
    for word in re.findall(r"[a-z0-9][a-z0-9_\-]*", query.lower()):
        if len(word) > 1 and word not in _COMMON_WORDS and word not in _QUESTION_WORDS and word not in words:
            words.append(word)
    return words[:10]


def _near(a: str, b: str) -> bool:
    """One letter off (two for long words): a typo, or Whisper's spelling."""
    if abs(len(a) - len(b)) > (2 if len(a) >= 8 else 1):
        return False
    from difflib import SequenceMatcher
    return SequenceMatcher(None, a, b).ratio() >= (0.8 if len(a) >= 8 else 0.85)


def _search_match(conn, words: list[str]) -> str:
    """An FTS5 query: each word, the words that start with it ("rebate" finds "rebates"), and the index's own words
    one letter off ("breakr" finds "breaker"). Prefixes from 4 letters on, typos from 5."""
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.chunk_words USING fts5vocab(main, chunks, row)")
        known = {row[0] for row in conn.execute("SELECT term FROM temp.chunk_words")}
    except sqlite3.OperationalError:
        known = set()
    terms = []
    for word in words:
        quoted = '"' + word.replace('"', '""') + '"'
        terms.append(quoted + "*" if len(word) >= 4 else quoted)
        if len(word) >= 5 and word not in known:
            terms.extend('"' + other + '"' for other in sorted(known) if other[:1] == word[:1] and _near(word, other))
        if word.endswith("s") and len(word) > 4:
            terms.append('"' + word[:-1] + '"*')
        if len(word) >= 6 and word not in known:  # "lineset" for "line set"
            for cut in range(3, len(word) - 2):
                if word[:cut] in known and word[cut:] in known:
                    terms.append('"' + word[:cut] + " " + word[cut:] + '"')
    return " OR ".join(dict.fromkeys(terms))


def _ranked(rows, words: list[str]):
    """Best first: BM25, then a lift for a word in the file's name or the piece's heading."""
    def score(row):
        head = (row["path"] + " " + row["content"].split("\n", 1)[0]).lower()
        lift = sum(1 for word in words if word[:5] in head)
        return row["score"] - 2.0 * lift
    return sorted(rows, key=score)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


_QUESTION_WORDS = frozenset("what whats which where when how much many does did do is are was were can could should "
                             "would get got give tell show list find we us it its our my i me you".split())
# Words every request and every file share: they say nothing about whether a request is about the project.
_COMMON_WORDS = frozenset("""
the and for are but not you your yours all any can could would should will shall may might must had has have was were
been being does did doing done with from into onto over under about after before between out off that this these
those there here then than them they their what what's whats when where which who whom whose why how many much more
most some such only own same very just also get got give gave good make made let let's tell told say said see
know think want need like please one two three four five six seven eight nine ten bmo bemo hey okay yes
""".split())

def _TKINTER_APP(text: str) -> bool:
    """A Tkinter app: it imports Tkinter and starts its loop (2026-12-13: any file with "mainloop(" counted, and a text
    game with its own mainloop() was said to have crashed)."""
    return "mainloop(" in text and bool(re.search(r"^\s*(?:import|from)\s+(?:tkinter|Tkinter|customtkinter|ttkbootstrap)\b",
                                                   text, re.M))


def _QT_APP(text: str) -> bool:
    """A PySide6 app: it imports PySide6 and starts its loop (2026-12-15). PyQt isn't installed, so it's left out."""
    return bool(re.search(r"\.exec_?\(\)", text)) and bool(re.search(r"^\s*(?:import|from)\s+PySide6\b", text, re.M))


class ProjectManager:
    def __init__(
        self,
        *,
        data_root: str | Path,
        projects_root: str | Path,
        index_extensions: tuple[str, ...],
        exclude_dirs: tuple[str, ...],
        max_file_bytes: int,
        context_char_budget: int,
        retrieval_chunks: int,
        reindex_interval_seconds: float,
        auto_git: bool = True,
        git_name: str = "Bemo",
        git_email: str = "bemo@local",
        export_root_override: str | Path | None = None,
        export_include_git: bool = True,
        export_create_zip: bool = True,
        memory_history_retain: int = 100,
    ):
        self.data_root = Path(data_root).expanduser()
        self.projects_root = Path(projects_root).expanduser()
        self.written: list[str] = []  # project files BMO wrote since the work log last took them (systems/worklog.py)
        self.cancel_check = None  # set by BMO: True when the owner stopped the turn, so a running check stops too
        self.state_path = self.data_root / "project_state.json"
        self.import_staging_root = self.data_root / "imports"
        self.projects_root.mkdir(parents=True, exist_ok=True)
        self.import_staging_root.mkdir(parents=True, exist_ok=True)
        self.index_extensions = {ext.lower() for ext in index_extensions}
        self.exclude_dirs = set(exclude_dirs)
        self.max_file_bytes = int(max_file_bytes)
        self.context_char_budget = int(context_char_budget)
        self.retrieval_chunks = int(retrieval_chunks)
        self.reindex_interval_seconds = float(reindex_interval_seconds)
        self.auto_git = bool(auto_git)
        self.git_name = git_name
        self.git_email = git_email
        self.export_root_override = (
            Path(export_root_override).expanduser()
            if export_root_override
            else None
        )
        self.export_include_git = bool(export_include_git)
        self.export_create_zip = bool(export_create_zip)
        self.memory_history_retain = max(1, int(memory_history_retain))
        self._last_index_time: dict[str, float] = {}
        self._active_slug = self._load_active_slug()
        if self._active_slug and not self._project_dir(self._active_slug).exists():
            self._active_slug = None
            self._save_state()

    # ------------------------------------------------------------------
    # Project identity / persistence
    # ------------------------------------------------------------------
    def _load_active_slug(self) -> str | None:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            slug = data.get("active_project")
            return str(slug) if slug else None
        except (OSError, ValueError, TypeError):
            return None

    def _save_state(self) -> None:
        _atomic_write_json(
            self.state_path,
            {"active_project": self._active_slug, "updated_at": _utc_now()},
        )

    def _project_dir(self, slug: str) -> Path:
        return self.projects_root / slug

    def _workspace(self, slug: str) -> Path:
        return self._project_dir(slug) / "workspace"

    def _metadata_path(self, slug: str) -> Path:
        return self._project_dir(slug) / "project.json"

    def _memory_path(self, slug: str) -> Path:
        return self._project_dir(slug) / "memory.md"

    def _index_path(self, slug: str) -> Path:
        return self._project_dir(slug) / "index.sqlite3"

    def _facts_path(self, slug: str) -> Path:
        return self._project_dir(slug) / "facts.json"

    @property
    def active_slug(self) -> str | None:
        return self._active_slug

    @property
    def active_workspace(self) -> Path | None:
        return self._workspace(self._active_slug) if self._active_slug else None

    def _read_metadata(self, slug: str) -> dict:
        try:
            metadata = json.loads(self._metadata_path(slug).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            metadata = None
        if isinstance(metadata, dict):
            return metadata
        # Damaged, or JSON that isn't an object ([] or null): this project gets its folder name, and the others still
        # list (bug hunt 2026-12-13: one "[]" stopped the whole list).
        return {"name": slug, "slug": slug, "project_summary_last_message_id": 0}

    def _write_metadata(self, slug: str, metadata: dict) -> None:
        _atomic_write_json(self._metadata_path(slug), metadata)

    def list_projects(self) -> list[dict]:
        projects = []
        for child in sorted(self.projects_root.iterdir() if self.projects_root.exists() else []):
            if not child.is_dir() or not (child / "project.json").exists():
                continue
            metadata = self._read_metadata(child.name)
            metadata["active"] = child.name == self._active_slug
            metadata.setdefault("status", "active")
            worked = self.last_worked_on(child.name, metadata)
            metadata["last_worked_at"] = worked.isoformat(timespec="seconds") if worked else None
            projects.append(metadata)
        return projects

    # A project's status (workbench W5, 2026-12-06): active, on hold or done, set by voice. Only a word in project.json;
    # nothing is closed, moved or locked by it.
    STATUSES = ("active", "on hold", "done")

    def set_project_status(self, slug: str, status: str) -> dict:
        if status not in self.STATUSES:
            raise ValueError(f"Unknown project status: {status}")
        if not self._metadata_path(slug).is_file():
            # A project in the Trash stays there (bug hunt 2026-12-13: "done" said late wrote its project.json back).
            raise FileNotFoundError("This project no longer exists.")
        metadata = self._read_metadata(slug)
        metadata["status"] = status
        metadata["updated_at"] = _utc_now()
        self._write_metadata(slug, metadata)
        return metadata

    def rename_project(self, slug: str, name: str) -> dict:
        """The name BMO says and shows; the folder keeps its first name, so nothing that points at it breaks."""
        name = " ".join(str(name).split()).strip(" .")
        if not name:
            raise ValueError("A project needs a name.")
        if not self._metadata_path(slug).is_file():
            raise FileNotFoundError("This project no longer exists.")
        other = self.resolve_project(name)
        if other and other != slug:
            raise ValueError(f"There's already a project called {name}.")
        metadata = self._read_metadata(slug)
        metadata["name"] = name
        metadata["updated_at"] = _utc_now()
        self._write_metadata(slug, metadata)
        return metadata

    def last_worked_on(self, slug: str, metadata: dict | None = None) -> datetime | None:
        """When a brain last worked on it (the work log's newest entry), else when it was last opened or made."""
        from systems.worklog import WorkLog
        # The work log's own tail reader: an entry longer than 4,096 bytes was missed, and an old date shown
        # (bug hunt 2026-12-13).
        times = [entry.get("at") for entry in WorkLog(self._project_dir(slug)).recent(1)]
        metadata = metadata if metadata is not None else self._read_metadata(slug)
        times += [metadata.get("last_opened_at"), metadata.get("created_at")]
        found = []
        for value in times:
            try:
                when = datetime.fromisoformat(str(value))
            except (TypeError, ValueError):
                continue
            found.append(when.astimezone())  # the log's times have no zone: they're this computer's
        return max(found) if found else None

    def resolve_project(self, name_or_slug: str) -> str | None:
        wanted = _slugify(name_or_slug)
        projects = self.list_projects()
        # Its folder name exactly, then its name exactly, then the forgiving matches (bug hunt 2026-12-13: "Sensor A B"
        # opened "Sensor A+B", whose folder is sensor-a-b).
        for project in projects:
            if project.get("slug") == name_or_slug.strip():
                return str(project["slug"])
        normalized = " ".join(name_or_slug.split()).lower()
        for project in projects:
            if " ".join(str(project.get("name", "")).split()).lower() == normalized:
                return str(project["slug"])
        for project in projects:
            if project.get("slug") == wanted:
                return str(project["slug"])
        # Voice recognition may alter punctuation/spaces; slug comparison is a
        # useful forgiving final pass.
        for project in projects:
            if _slugify(str(project.get("name", ""))) == wanted:
                return str(project["slug"])
        return None

    def find_project(self, said: str) -> str | None:
        """A project named aloud: exactly, or the one name Whisper's version clearly means ("pickle kings", "green
        house controller", "the kiln one"; systems/name_match.py). Never for making one."""
        slug = self.resolve_project(said)
        if slug:
            return slug
        from systems import name_match
        return name_match.best(said, {str(p["slug"]): str(p.get("name") or p["slug"]) for p in self.list_projects()})

    def create_project(self, name: str, import_from: str | Path | None = None) -> dict:
        source = Path(import_from).expanduser().resolve() if import_from is not None else None
        if source is not None and not source.is_dir():
            raise FileNotFoundError(f"Project import directory does not exist: {source}")

        base = _slugify(name)
        slug = base
        counter = 2
        while self._project_dir(slug).exists():
            slug = f"{base}-{counter}"
            counter += 1

        project_dir = self._project_dir(slug)
        workspace = self._workspace(slug)
        project_dir.mkdir(parents=True, exist_ok=False)

        previous_slug = self._active_slug
        try:
            if source is None:
                workspace.mkdir()
            else:
                shutil.copytree(source, workspace, symlinks=False)
            metadata = self._write_new_project_scaffold(
                project_dir, name=name, slug=slug,
                extra={"import_source": str(source)} if source is not None else None,
            )
            if self.auto_git:
                self.ensure_git(slug)
                self.snapshot("Initial project", slug=slug)
            self.index_project(slug, force=True)
            self._active_slug = slug
            self._save_state()
        except Exception:
            self._active_slug = previous_slug
            self._last_index_time.pop(slug, None)
            shutil.rmtree(project_dir)
            raise
        return metadata

    def open_project(self, name_or_slug: str) -> dict:
        slug = self.resolve_project(name_or_slug)
        if not slug:
            raise KeyError(f"No project named {name_or_slug!r}")
        metadata = self._read_metadata(slug)
        metadata["last_opened_at"] = _utc_now()
        metadata["updated_at"] = _utc_now()
        self._write_metadata(slug, metadata)
        self._active_slug = slug
        self._save_state()
        if self.auto_git:
            self.ensure_git(slug)
        self.index_project(slug, force=False)
        return metadata

    def close_project(self) -> None:
        self._active_slug = None
        self._save_state()

    def file_count(self, slug: str) -> int:
        count = 0
        for root, dirs, files in os.walk(self._workspace(slug)):
            # Python's own copies aren't files, nor downloaded packages or build work (2026-12-15); dist/, the
            # executable, is.
            dirs[:] = [name for name in dirs if name not in (".git", "__pycache__") and (
                name == "dist" or name not in self.BUILD_DIRS)]
            count += sum(name != ".git" and (Path(root) / name).is_file() for name in files)  # the owner counts (12-13)
        return count

    def trash_project(self, slug: str, *, trash=_to_trash) -> None:
        """To the desktop's Trash, where it can be restored, and never deleted outright: with no Trash, nothing happens.
        Raises OSError if it's still here."""
        if slug not in {str(project["slug"]) for project in self.list_projects()}:
            raise OSError(f"No project {slug}")
        was_open = slug == self._active_slug
        if was_open:
            self.close_project()
        folder = self._project_dir(slug)
        if not trash(folder) or folder.exists():
            if was_open:
                self.activate_slug(slug)
            raise OSError(f"Couldn't move {slug} to the Trash")

    def active_metadata(self) -> dict | None:
        return self._read_metadata(self._active_slug) if self._active_slug else None

    # ------------------------------------------------------------------
    # Durable project memory
    # ------------------------------------------------------------------
    def project_memory(self, slug: str | None = None) -> str:
        slug = slug or self._active_slug
        if not slug:
            return ""
        try:
            return self._memory_path(slug).read_text(encoding="utf-8")
        except OSError:
            return ""

    def set_project_memory(self, text: str, slug: str | None = None) -> None:
        slug = slug or self._active_slug
        if not slug:
            raise RuntimeError("No active project")
        path = self._memory_path(slug)
        new_text = text.rstrip() + "\n"
        try:
            old_text = path.read_text(encoding="utf-8")
        except OSError:
            old_text = ""
        if old_text and old_text != new_text:
            history = self._project_dir(slug) / "memory_history"
            history.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            _atomic_write_text(history / f"memory-{stamp}.md", old_text)
            old_versions = sorted(history.glob("memory-*.md"))
            for old in old_versions[:-self.memory_history_retain]:
                try:
                    old.unlink()
                except OSError:
                    pass
        _atomic_write_text(path, new_text)
        metadata = self._read_metadata(slug)
        metadata["updated_at"] = _utc_now()
        self._write_metadata(slug, metadata)

    def remembered_notes(self, slug: str | None = None) -> list[str]:
        """Return current note text without the list prefix or date."""
        notes = []
        for line in self.project_memory_for_context(slug).splitlines():
            line = line.strip()
            if not line.startswith(("- ", "* ")):
                continue
            text = re.sub(r"^[-*]\s+(?:\[\d{4}-\d{2}-\d{2}\]\s*)?", "", line).strip()
            if text:
                notes.append(text)
        return notes

    def append_project_note(self, note: str, slug: str | None = None) -> None:
        slug = slug or self._active_slug
        if not slug:
            raise RuntimeError("No active project")
        current = self.project_memory(slug).rstrip()
        stamp = datetime.now().strftime("%Y-%m-%d")
        bullet = f"- [{stamp}] {note.strip()}"
        # Keep explicit notes in the current portion of structured memory rather
        # than accidentally appending them after Historical/Superseded, which is
        # intentionally excluded from default retrieval.
        history = self._history_heading(current)
        current_end = history.start() if history else len(current)
        match = re.search(r"(?im)^##[^\S\n]+Current State[^\S\n]*$", current[:current_end])
        insert_at = current_end
        if match:
            next_heading = re.search(r"(?m)^##[^\S\n]+", current[match.end():current_end])
            if next_heading:
                insert_at = match.end() + next_heading.start()
        prefix = current[:insert_at].rstrip()
        suffix = current[insert_at:].lstrip("\n")
        updated = "\n\n".join(part for part in (prefix, bullet, suffix) if part)
        self.set_project_memory(updated, slug)

    def _read_facts(self, slug: str) -> dict:
        try:
            data = json.loads(self._facts_path(slug).read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("facts"), list):
                return data
        except (OSError, ValueError, TypeError):
            pass
        return {"facts": [], "updated_at": ""}

    def _write_facts(self, slug: str, data: dict) -> None:
        data["updated_at"] = _utc_now()
        _atomic_write_json(self._facts_path(slug), data)

    @staticmethod
    def _fact_key(value: str) -> str:
        value = unicodedata.normalize("NFC", str(value).lower())
        characters = (char if char.isalnum() or unicodedata.category(char).startswith("M") else " "
                      for char in value)
        return " ".join("".join(characters).split())[:160]

    def set_project_fact(
        self,
        key: str,
        value: str,
        *,
        category: str = "decision",
        slug: str | None = None,
        source: str = "model",
        units: str = "",
        evidence: dict | None = None,
        setup: str = "",
        conditions: str = "",
    ) -> dict:
        """Set one authoritative current project fact, superseding same-key facts."""
        slug = slug or self._active_slug
        if not slug:
            raise RuntimeError("No active project")
        norm = self._fact_key(key)
        if not norm:
            raise ValueError("Fact key is empty")
        value = str(value).strip()
        if not value:
            raise ValueError("Fact value is empty")
        if not self._metadata_path(slug).is_file():
            raise FileNotFoundError("This project no longer exists.")
        category = str(category or "decision").strip().lower()
        data = self._read_facts(slug)
        facts = data.setdefault("facts", [])
        now = _utc_now()
        previous_ids = []
        for fact in facts:
            if (category != "measurement" and fact.get("status") == "current"
                    and self._fact_key(fact.get("key", "")) == norm):
                fact["status"] = "superseded"
                fact["superseded_at"] = now
                previous_ids.append(str(fact.get("id", "")))
        fact_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
        new_fact = {
            "id": fact_id,
            "key": str(key).strip(),
            "value": value,
            "category": category,
            "status": "recorded" if category == "measurement" else "current",
            "source": str(source or "model"),
            "created_at": now,
            "updated_at": now,
            "supersedes": previous_ids,
        }
        for field, supplied in (("units", units), ("setup", setup), ("conditions", conditions)):
            if str(supplied or "").strip():
                new_fact[field] = str(supplied).strip()
        if evidence:
            new_fact["evidence"] = dict(evidence)
        for fact in facts:
            if str(fact.get("id")) in previous_ids:
                fact["superseded_by"] = fact_id
        facts.append(new_fact)
        self._write_facts(slug, data)
        return new_fact

    def supersede_project_fact(
        self, key: str, *, replacement: str = "", slug: str | None = None
    ) -> dict:
        slug = slug or self._active_slug
        if not slug:
            raise RuntimeError("No active project")
        norm = self._fact_key(key)
        data = self._read_facts(slug)
        changed = []
        now = _utc_now()
        for fact in data.get("facts", []):
            if self._fact_key(fact.get("key", "")) == norm and fact.get("status") == "current":
                fact["status"] = "superseded"
                fact["superseded_at"] = now
                if replacement:
                    fact["superseded_reason"] = str(replacement)
                changed.append(str(fact.get("id")))
        if changed:
            self._write_facts(slug, data)
        return {"ok": bool(changed), "superseded": changed}

    def project_facts(self, slug: str | None = None, *, include_superseded: bool = False,
                      query: str = "") -> list[dict]:
        slug = slug or self._active_slug
        if not slug:
            return []
        facts = list(self._read_facts(slug).get("facts", []))
        if not include_superseded:
            facts = [fact for fact in facts if fact.get("status") == "current"]
        terms = str(query or "").casefold().split()
        if terms:
            matches = []
            for fact in facts:
                text = json.dumps(fact, ensure_ascii=False).casefold()
                if all(term in text for term in terms):
                    matches.append(fact)
            return matches
        return facts

    def current_facts_text(self, slug: str | None = None) -> str:
        facts = self.project_facts(slug, include_superseded=False)
        if not facts:
            return ""
        lines = ["Authoritative current project facts (newer same-key facts supersede older ones):"]
        for fact in facts[-100:]:
            value = f"{fact.get('value', '')} {fact.get('units', '')}".rstrip()
            lines.append(f"- [{fact.get('category', 'fact')}] {fact.get('key')}: {value}")
        return "\n".join(lines)

    @staticmethod
    def _history_heading(text: str):
        return re.search(r"(?im)^##[^\S\n]+Historical[^\S\n]*/[^\S\n]*Superseded[^\S\n]*$", text)

    def project_memory_for_context(self, slug: str | None = None) -> str:
        """Return current structured memory without the superseded-history section."""
        text = self.project_memory(slug).strip()
        if not text:
            return ""
        marker = self._history_heading(text)
        if marker:
            text = text[: marker.start()].rstrip()
        return text

    def activate_slug(self, slug: str | None) -> dict | None:
        if slug is None:
            self.close_project()
            return None
        if not self._project_dir(slug).exists():
            raise KeyError(slug)
        metadata = self._read_metadata(slug)
        metadata["last_opened_at"] = _utc_now()
        metadata["updated_at"] = _utc_now()
        self._write_metadata(slug, metadata)
        self._active_slug = slug
        self._save_state()
        return metadata

    def classification_catalog(self, memory_chars: int = 1200) -> list[dict]:
        catalog = []
        for project in self.list_projects():
            slug = str(project.get("slug"))
            memory = self.project_memory_for_context(slug)
            facts = self.current_facts_text(slug)
            catalog.append(
                {
                    "slug": slug,
                    "name": str(project.get("name", slug)),
                    "active": bool(project.get("active")),
                    "description": (facts + "\n" + memory)[: max(0, int(memory_chars))],
                }
            )
        return catalog

    def heuristic_project_match(self, text: str) -> tuple[str | None, float, float]:
        """Return (best_slug, best_score, margin) using conservative lexical matching."""
        query = str(text).lower()
        q_tokens = set(re.findall(r"[a-z0-9][a-z0-9_-]{2,}", query))
        scored = []
        for item in self.classification_catalog(memory_chars=800):
            name = str(item["name"]).lower()
            slug = str(item["slug"]).lower()
            score = 0.0
            if name and _has_words(name, query):
                score += 6.0
            if slug and _has_words(slug, query.replace(" ", "-")):
                score += 5.0
            d_tokens = set(re.findall(r"[a-z0-9][a-z0-9_-]{2,}", (name + " " + item["description"]).lower()))
            overlap = q_tokens & d_tokens
            score += min(4.0, len(overlap) * 0.65)
            if item.get("active"):
                score += 0.5
            scored.append((score, str(item["slug"])))
        scored.sort(reverse=True)
        if not scored:
            return None, 0.0, 0.0
        best_score, best_slug = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0.0
        return best_slug, best_score, best_score - second

    def project_summary_cursor(self, slug: str | None = None) -> int:
        slug = slug or self._active_slug
        if not slug:
            return 0
        return int(self._read_metadata(slug).get("project_summary_last_message_id") or 0)

    def set_project_summary_cursor(self, message_id: int, slug: str | None = None) -> None:
        slug = slug or self._active_slug
        if not slug:
            return
        metadata = self._read_metadata(slug)
        metadata["project_summary_last_message_id"] = int(message_id)
        metadata["updated_at"] = _utc_now()
        self._write_metadata(slug, metadata)

    # ------------------------------------------------------------------
    # Fast local source index / retrieval
    # ------------------------------------------------------------------
    def _is_indexable(self, path: Path) -> bool:
        if path.suffix.lower() not in self.index_extensions:
            return False
        try:
            return path.stat().st_size <= self.max_file_bytes
        except OSError:
            return False

    def _iter_all_project_files(self, slug: str):
        workspace = self._workspace(slug)
        for root, dirs, files in os.walk(workspace):
            dirs[:] = [d for d in dirs if d not in self.exclude_dirs]
            root_path = Path(root)
            for filename in files:
                yield root_path / filename

    def _iter_project_files(self, slug: str):
        workspace = self._workspace(slug)
        for root, dirs, files in os.walk(workspace):
            dirs[:] = [d for d in dirs if d not in self.exclude_dirs]
            root_path = Path(root)
            for filename in files:
                path = root_path / filename
                if self._is_indexable(path):
                    yield path

    @staticmethod
    def _chunk_text(text: str, lines_per_chunk: int = CHUNK_LINES, overlap: int = CHUNK_OVERLAP):
        """Pieces of a file for searching (2026-12-12): a Markdown file by its
        headings, each piece starting with its heading; a long section, or any other file, in windows of
        `lines_per_chunk`. 100-line windows were cut to the prompt's budget, and a third of the answers never reached
        the brain (measured that day)."""
        lines = text.splitlines()
        if not lines:
            return []
        sections, start = [], 0
        for number, line in enumerate(lines):
            if number and _HEADING.match(line):
                sections.append((start, number))
                start = number
        sections.append((start, len(lines)))
        merged = []
        for first, last in sections:  # a heading with next to nothing under it goes with the next section
            if merged and sum(1 for line in lines[merged[-1][0] + 1:merged[-1][1]] if line.strip()) < 2:
                merged[-1] = (merged[-1][0], last)
            else:
                merged.append((first, last))
        sections = merged
        chunks = []
        step = max(1, lines_per_chunk - overlap)
        for first, last in sections:
            heading = lines[first] if _HEADING.match(lines[first]) else ""
            for begin in range(first, last, step):
                end = min(last, begin + lines_per_chunk)
                body = lines[begin:end]
                if heading and begin != first:
                    body = [heading + " (continued)"] + body
                content = "\n".join(body).strip()
                if content:
                    chunks.append((begin + 1, end, content))
                if end >= last:
                    break
        return chunks

    def _open_index(self, slug: str):
        conn = sqlite3.connect(str(self._index_path(slug)), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS files(
                path TEXT PRIMARY KEY,
                mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL,
                sha256 TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS assets(
                path TEXT PRIMARY KEY,
                extension TEXT NOT NULL,
                kind TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_kind ON assets(kind, extension)")
        fts = True
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
                    path UNINDEXED,
                    start_line UNINDEXED,
                    end_line UNINDEXED,
                    content
                )
                """
            )
        except sqlite3.OperationalError:
            fts = False
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chunks_plain(
                    path TEXT,
                    start_line INTEGER,
                    end_line INTEGER,
                    content TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_chunks_plain_path ON chunks_plain(path)"
            )
        if int(conn.execute("PRAGMA user_version").fetchone()[0]) < CHUNK_VERSION:
            # Cut differently now: every file is read again on the next indexing.
            conn.execute("DELETE FROM files")
            conn.execute("DELETE FROM chunks" if fts else "DELETE FROM chunks_plain")
            conn.execute(f"PRAGMA user_version = {CHUNK_VERSION}")
        conn.commit()
        return conn, fts

    def index_project(self, slug: str | None = None, *, force: bool = False, now: bool = False) -> dict:
        """Bring the search index up to date. force: re-read every file (the "reindex project" command, imports).
        now: right away, even if it ran a moment ago, but still skipping files whose size and time haven't changed:
        what BMO uses after writing files himself (2026-10-31: force re-read the whole project every time)."""
        slug = slug or self._active_slug
        if not slug:
            return {"changed": 0, "removed": 0, "files": 0}
        started = time.monotonic()
        if (
            not force
            and not now
            and started - self._last_index_time.get(slug, 0.0) < self.reindex_interval_seconds
        ):
            return {"changed": 0, "removed": 0, "files": 0, "skipped": True}

        conn, fts = self._open_index(slug)
        try:
            existing = {
                row["path"]: (int(row["mtime_ns"]), int(row["size"]), row["sha256"])
                for row in conn.execute("SELECT path,mtime_ns,size,sha256 FROM files")
            }
            existing_assets = {
                row["path"]: (int(row["mtime_ns"]), int(row["size"]), row["extension"], row["kind"])
                for row in conn.execute("SELECT path,mtime_ns,size,extension,kind FROM assets")
            }
            seen = set()
            seen_assets = set()
            changed = 0
            workspace = self._workspace(slug)
            image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
            cad_exts = {".step", ".stp", ".stl", ".obj", ".3mf", ".iges", ".igs", ".dxf", ".dwg", ".fcstd"}
            doc_exts = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}
            for path in self._iter_all_project_files(slug):
                rel = path.relative_to(workspace).as_posix()
                try:
                    stat = path.stat()
                except OSError:
                    continue
                seen_assets.add(rel)
                ext = path.suffix.lower()
                if ext in image_exts:
                    kind = "image"
                elif ext in cad_exts:
                    kind = "cad"
                elif ext in doc_exts:
                    kind = "document"
                elif ext in self.index_extensions:
                    kind = "text"
                else:
                    kind = "file"
                old_asset = existing_assets.get(rel)
                if force or not old_asset or old_asset[:2] != (stat.st_mtime_ns, stat.st_size) or old_asset[2:] != (ext, kind):
                    conn.execute(
                        """
                        INSERT INTO assets(path,extension,kind,mtime_ns,size) VALUES(?,?,?,?,?)
                        ON CONFLICT(path) DO UPDATE SET
                            extension=excluded.extension,
                            kind=excluded.kind,
                            mtime_ns=excluded.mtime_ns,
                            size=excluded.size
                        """,
                        (rel, ext, kind, stat.st_mtime_ns, stat.st_size),
                    )

                if not self._is_indexable(path):
                    continue
                old = existing.get(rel)
                if old and not force and old[0] == stat.st_mtime_ns and old[1] == stat.st_size:
                    seen.add(rel)
                    continue
                try:
                    raw = path.read_bytes()
                    text = raw.decode("utf-8")
                except OSError:
                    if old:
                        seen.add(rel)
                    continue
                except UnicodeDecodeError:
                    continue
                seen.add(rel)
                digest = hashlib.sha256(raw).hexdigest()
                if old and not force and old[2] == digest:
                    conn.execute(
                        "UPDATE files SET mtime_ns=?,size=? WHERE path=?",
                        (stat.st_mtime_ns, stat.st_size, rel),
                    )
                    continue

                table = "chunks" if fts else "chunks_plain"
                conn.execute(f"DELETE FROM {table} WHERE path=?", (rel,))
                for start_line, end_line, content in self._chunk_text(text):
                    conn.execute(
                        f"INSERT INTO {table}(path,start_line,end_line,content) VALUES(?,?,?,?)",
                        (rel, start_line, end_line, content),
                    )
                conn.execute(
                    """
                    INSERT INTO files(path,mtime_ns,size,sha256) VALUES(?,?,?,?)
                    ON CONFLICT(path) DO UPDATE SET
                        mtime_ns=excluded.mtime_ns,
                        size=excluded.size,
                        sha256=excluded.sha256
                    """,
                    (rel, stat.st_mtime_ns, stat.st_size, digest),
                )
                changed += 1

            removed_paths = set(existing) - seen
            table = "chunks" if fts else "chunks_plain"
            for rel in removed_paths:
                conn.execute("DELETE FROM files WHERE path=?", (rel,))
                conn.execute(f"DELETE FROM {table} WHERE path=?", (rel,))
            removed_assets = set(existing_assets) - seen_assets
            for rel in removed_assets:
                conn.execute("DELETE FROM assets WHERE path=?", (rel,))
            conn.commit()
            self._last_index_time[slug] = started
            return {
                "changed": changed,
                "removed": len(removed_paths),
                "files": len(seen),
                "assets": len(seen_assets),
                "removed_assets": len(removed_assets),
                "skipped": False,
            }
        finally:
            conn.close()

    def search_project(self, query: str, *, slug: str | None = None, limit: int | None = None) -> list[dict]:
        slug = slug or self._active_slug
        if not slug:
            return []
        self.index_project(slug, force=False)
        conn, fts = self._open_index(slug)
        limit = max(1, int(limit or self.retrieval_chunks))
        try:
            rows = []
            if fts:
                words = _search_words(query)
                match = _search_match(conn, words) if words else _fts_query(query)
                if match:
                    try:
                        rows = conn.execute(
                            """
                            SELECT path,start_line,end_line,content,bm25(chunks) AS score
                            FROM chunks WHERE chunks MATCH ?
                            ORDER BY score ASC LIMIT ?
                            """,
                            (match, limit * 4),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
                    rows = _ranked(rows, words)[:limit]
            if not rows:
                terms = re.findall(r"[A-Za-z0-9_\-]{3,}", query.lower())[:5]
                if terms:
                    table = "chunks" if fts else "chunks_plain"
                    where = " OR ".join("instr(lower(content), ?) > 0" for _ in terms)  # "_" is a letter here too
                    rows = conn.execute(
                        f"SELECT path,start_line,end_line,content,0 AS score FROM {table} WHERE {where} LIMIT ?",
                        [*terms, limit],
                    ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def list_assets(
        self,
        *,
        slug: str | None = None,
        kind: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        slug = slug or self._active_slug
        if not slug:
            return []
        self.index_project(slug, force=False)
        conn, _ = self._open_index(slug)
        try:
            params: list[object] = []
            where = ""
            if kind:
                where = "WHERE kind=?"
                params.append(str(kind).lower())
            params.append(max(1, min(1000, int(limit))))
            rows = conn.execute(
                f"SELECT path,extension,kind,mtime_ns,size FROM assets {where} ORDER BY path LIMIT ?",
                params,
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def search_assets(
        self,
        query: str,
        *,
        slug: str | None = None,
        kind: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        slug = slug or self._active_slug
        if not slug:
            return []
        self.index_project(slug, force=False)
        terms = re.findall(r"[A-Za-z0-9_.-]{2,}", str(query).lower())[:8]
        conn, _ = self._open_index(slug)
        try:
            clauses = []
            params: list[object] = []
            if terms:
                # Plain text, not LIKE: its "_" matched any letter, so log_2026.csv found logX2026.csv (bug hunt
                # 2026-12-13).
                clauses.append("(" + " OR ".join("instr(lower(path), ?) > 0" for _ in terms) + ")")
                params.extend(terms)
            if kind:
                clauses.append("kind=?")
                params.append(str(kind).lower())
            where = "WHERE " + " AND ".join(clauses) if clauses else ""
            params.append(max(1, min(100, int(limit))))
            rows = conn.execute(
                f"SELECT path,extension,kind,mtime_ns,size FROM assets {where} ORDER BY mtime_ns DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def resolve_asset_path(self, relative_path: str, *, slug: str | None = None) -> Path:
        slug = slug or self._active_slug
        if not slug:
            raise RuntimeError("No active project")
        workspace = self._workspace(slug).resolve()
        candidate = (workspace / Path(str(relative_path))).resolve()
        try:
            candidate.relative_to(workspace)
        except ValueError as exc:
            raise ValueError("Asset path escapes active project") from exc
        if not candidate.is_file():
            raise FileNotFoundError(str(candidate))
        return candidate

    def about_project(self, query: str) -> bool:
        """Does this request share a real word with the open project: its name, memory, facts, file names, or the
        text of its files? (Live 2026-11-01: with Garden's notes in front of it, Main answered "what's the capital of
        Australia?" with the cup's wall thickness, 5 times in 6.)"""
        slug = self._active_slug
        if not slug:
            return False
        words = set(re.findall(r"[a-z0-9][a-z0-9_-]{2,}", str(query).lower())) - _COMMON_WORDS
        if not words:
            return False
        metadata = self._read_metadata(slug)
        # The memory file's headings and boilerplate ("Known Issues", "Pending Work") are in every project: only its
        # entries count.
        entries = [line for line in self.project_memory_for_context(slug).splitlines() if line.startswith("- ")]
        known = " ".join([str(metadata.get("name", "")), slug, *entries, self.current_facts_text(slug)]).lower()
        known_words = set(re.findall(r"[a-z0-9][a-z0-9_-]{2,}", known))
        if words & known_words:
            return True
        for item in self.search_assets(query, slug=slug, limit=6):
            if words & set(re.findall(r"[a-z0-9][a-z0-9_-]{2,}", str(item.get("path", "")).lower())):
                return True
        for item in self.search_project(query, slug=slug, limit=self.retrieval_chunks):
            if words & set(re.findall(r"[a-z0-9][a-z0-9_-]{2,}", str(item.get("content", "")).lower())):
                return True
        return False

    def context_for_query(self, query: str) -> str:
        slug = self._active_slug
        if not slug:
            return ""
        metadata = self._read_metadata(slug)
        memory = self.project_memory_for_context(slug).strip()
        facts = self.current_facts_text(slug).strip()
        pieces = [
            f"Active project: {metadata.get('name', slug)} (slug: {slug})",
            f"Workspace: {self._workspace(slug)}",
        ]
        budget = max(1000, self.context_char_budget)
        used = sum(len(piece) for piece in pieces)

        if facts:
            fact_cap = max(800, min(len(facts), budget // 3))
            fact_piece = facts[:fact_cap]
            pieces.append(fact_piece)
            used += len(fact_piece)

        if memory:
            remaining = max(0, min(len(memory), max(800, budget // 3)))
            memory_piece = "Project memory:\n" + memory[:remaining]
            pieces.append(memory_piece)
            used += len(memory_piece)

        from systems.project_information import linked_context
        linked = linked_context(self, slug, query, limit=min(1100, budget - used - 200))
        if linked:
            pieces.append(linked)
            used += len(linked)

        matching_assets = self.search_assets(query, slug=slug, limit=6)
        if matching_assets:
            asset_lines = ["Relevant project assets:"]
            for asset in matching_assets:
                asset_lines.append(
                    f"- {asset['path']} ({asset['kind']}, {asset['size']} bytes)"
                )
            asset_piece = "\n".join(asset_lines)
            if used + len(asset_piece) < budget:
                pieces.append(asset_piece)
                used += len(asset_piece)

        for item in self.search_project(query, slug=slug, limit=self.retrieval_chunks):
            header = f"File {item['path']} lines {item['start_line']}-{item['end_line']}:\n"
            remaining = budget - used - len(header)
            if remaining <= 200:
                break
            content = str(item["content"])
            snippet = header + content[:remaining]
            pieces.append(snippet)
            used += len(snippet)
            if used >= budget:
                break

        return "\n\n".join(pieces)

    # ------------------------------------------------------------------
    # Sandboxed project file tools used by coding models
    # ------------------------------------------------------------------
    def _safe_workspace_path(self, relative_path: str, *, must_exist: bool = False, writing: bool = False) -> Path:
        slug = self._active_slug
        if not slug:
            raise RuntimeError("No active project")
        relative = Path(str(relative_path).strip() or ".").expanduser()
        workspace = self._workspace(slug).resolve()
        if relative.is_absolute():
            # Brains name a file by its full path (coding benchmark 2026-12-12: both lost work to this): fine when
            # it's in the project, refused anywhere else.
            try:
                relative = relative.resolve().relative_to(workspace)
            except ValueError as exc:
                raise ValueError("Path escapes the active project workspace") from exc
        candidate = (workspace / relative).resolve()
        if (not candidate.exists() and relative.parts[:1] == ("workspace",) and len(relative.parts) > 1
                and not (workspace / "workspace").is_dir()):
            # Brains name it from the project folder (live 2026-12-12: "workspace/DoraLabel.pdf"). Not when the
            # project has a workspace folder of its own: a new "workspace/config.py" once overwrote the project's
            # config.py (review 2026-12-12).
            candidate = (workspace / Path(*relative.parts[1:])).resolve()
        elif (not candidate.exists() and len(relative.parts) == 2 and relative.name != "__init__.py"
              and not (workspace / relative.parts[0]).exists() and self._names_project(relative.parts[0], slug)):
            # A file put in a folder named after the project itself (simulated voice test 2026-12-13: Heavy Coding
            # wrote voice_sim/counter_app.py in the Voice Sim project): the project is that folder already. A package
            # of that name (its __init__.py), or a folder that's there, is kept.
            candidate = (workspace / relative.name).resolve()
        try:
            candidate.relative_to(workspace)
        except ValueError as exc:
            raise ValueError("Path escapes the active project workspace") from exc
        if writing and ".git" in candidate.relative_to(workspace).parts:
            raise ValueError("The project's .git folder is BMO's history; it isn't written by tools")
        if must_exist and not candidate.exists():
            raise FileNotFoundError(str(relative_path))
        return candidate

    def _names_project(self, folder: str, slug: str) -> bool:
        """Whether a folder name is the project's own name or folder name, any spacing, case or dashes."""
        squash = lambda text: re.sub(r"[^0-9a-z]+", "", str(text or "").lower())
        return bool(squash(folder)) and squash(folder) in {squash(slug), squash(self._read_metadata(slug).get("name"))}

    def outside_workspace(self, path: str) -> bool:
        """A full path that isn't in the open project's workspace (one in it that's refused, like .git, isn't)."""
        raw = Path(str(path or "").strip()).expanduser()
        if not raw.is_absolute() or not self._active_slug:
            return False
        try:
            raw.resolve().relative_to(self._workspace(self._active_slug).resolve())
            return False
        except ValueError:
            return True

    def list_workspace_files(self, subpath: str = "", max_items: int = 200) -> str:
        base = self._safe_workspace_path(subpath or ".", must_exist=True)
        workspace = self._workspace(self._active_slug).resolve()
        if base.is_file():
            return base.relative_to(workspace).as_posix()
        rows = []
        for root, dirs, files in os.walk(base):
            # Without Python's caches and build output (2026-12-16: __pycache__/*.pyc, dist/ and build/ were listed among
            # the code, noise a brain could read).
            dirs[:] = [d for d in dirs if d not in self.exclude_dirs and d not in _LIST_SKIP_DIRS]
            files = [f for f in files if not f.endswith((".pyc", ".pyo"))]
            root_path = Path(root)
            if not files and not dirs and root_path != base:
                # An empty folder shows too (live 2026-12-15: Heavy made server/, heard "[no files]", made it again
                # and listed again, and BMO ended the job as stalled 4 minutes in).
                try:
                    rows.append(root_path.relative_to(workspace).as_posix() + "/ (empty folder)")
                except ValueError:
                    pass
            for filename in sorted(files):
                path = root_path / filename
                try:
                    rel = path.relative_to(workspace).as_posix()
                except ValueError:
                    continue
                rows.append(rel)
                if len(rows) >= max(1, int(max_items)):
                    return "\n".join(rows) + "\n[truncated]"
        return "\n".join(rows) if rows else "[no files or folders yet]"

    def read_workspace_file(self, relative_path: str, start_line: int = 1, end_line: int = 240, *,
                            max_chars=None, start_column: int = 1) -> str:
        path = self._safe_workspace_path(relative_path, must_exist=True)
        if not path.is_file():
            raise ValueError("Requested path is not a file")
        if path.stat().st_size > self.max_file_bytes * 2:
            raise ValueError("File is larger than the project-tool read limit")
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            # A PDF's words, a scanned one's read off its pictures (live 2026-12-12: Main called this on a PDF
            # that came with the message, and it said "not UTF-8 text").
            from systems import ocr_cache
            from systems.project_files import _attached_words
            if path.suffix.lower() == ".pdf":
                text = _attached_words(path, 400000, self.project_dir(self._active_slug))
            elif path.suffix.lower() in ocr_cache.IMAGE_TYPES:  # a picture's words (2026-12-12)
                text = ocr_cache.cached(path, self.project_dir(self._active_slug), ocr_cache.image_words)
            else:
                text = ""
            if not text:
                raise ValueError("File is not UTF-8 text") from exc
        lines = text.splitlines()
        start = max(1, int(start_line))
        end = max(start, min(int(end_line), start + 399))
        rows, used = [], 0
        for i, line in enumerate(lines[start - 1 : end], start=start):
            column = max(1, int(start_column)) if i == start else 1
            prefix = f"{i}: " if column == 1 else f"{i}:{column}: "
            content = line[column - 1:]
            if max_chars is not None and used + len(prefix) + len(content) > max_chars - 160:
                if rows:
                    rows.append(f"[More lines available. Continue with start_line={i}.]")
                else:
                    take = max(1, max_chars - 160 - len(prefix))
                    rows.append(prefix + content[:take])
                    rows.append(f"[Line {i} continues. Use start_line={i}, start_column={column + take}.]")
                break
            row = prefix + content
            rows.append(row)
            used += len(row) + 1
        return "\n".join(rows)

    def write_workspace_file(self, relative_path: str, content: str) -> str:
        path = self._safe_workspace_path(relative_path, must_exist=False, writing=True)
        if len(content.encode("utf-8")) > self.max_file_bytes * 2:
            raise ValueError("Refusing an unexpectedly large generated file")
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
        _atomic_write_text(path, content, mode=mode)
        self._last_index_time[self._active_slug] = 0.0
        relative = path.relative_to(self._workspace(self._active_slug)).as_posix()
        self.written.append(relative)
        return f"wrote {relative}"

    def delete_workspace_file(self, relative_path: str) -> str:
        """A file of the open project deleted, after a snapshot that keeps it (undo last BMO change brings it back): no
        spoken OK needed, unlike a delete on the computer (2026-12-12: Coding waited an hour for one)."""
        path = self._safe_workspace_path(relative_path, must_exist=True, writing=True)
        if not path.is_file():
            raise ValueError("Only a single file is deleted this way")
        relative = path.relative_to(self._workspace(self._active_slug)).as_posix()
        saved = self.snapshot(f"Bemo: before deleting {relative}")
        if not saved.get("ok"):
            raise RuntimeError(f"couldn't save {relative} in the project's history first, so it wasn't deleted")
        # A file the project's history leaves out (.gitignore: logs, build output, .env) isn't kept by that snapshot,
        # so deleting it couldn't be undone (follow-up 2026-12-13): not deleted this way.
        if self._git(self._active_slug, "ls-files", "--error-unmatch", "--", relative, check=False).returncode != 0:
            raise RuntimeError(f"{relative} isn't kept in the project's history (it's ignored), so it wasn't deleted")
        original = path.read_bytes()
        mode = stat.S_IMODE(path.stat().st_mode)
        path.unlink()
        try:
            deleted = self.snapshot(f"Bemo: deleted {relative}")
            if not deleted.get("committed"):
                raise RuntimeError(f"Couldn't record the deletion of {relative} in the project's history.")
        except Exception:
            if not path.exists():
                _atomic_write_bytes(path, original)
                path.chmod(mode)
                self._git(self._active_slug, "add", "--", relative, check=False)
            raise
        self._last_index_time[self._active_slug] = 0.0
        return f"deleted {relative} (kept in the project's history: say undo last BMO change to bring it back)"

    _READ_NUMBER = re.compile(r"^(\d+)(?::\d+)?: ?")

    @classmethod
    def _without_read_numbers(cls, text: str):
        """Text copied from read_workspace_file with its "12: " line numbers still on, without them; None when it isn't
        that (every line numbered, one after another). Copied numbers were among the most common failed edits in a
        published comparison of edit formats (2026-12-15)."""
        lines = str(text).split("\n")
        numbers = [cls._READ_NUMBER.match(line) for line in lines]
        if not lines or not all(numbers):
            return None
        first = int(numbers[0].group(1))
        if any(int(m.group(1)) != first + k for k, m in enumerate(numbers)):
            return None
        return "\n".join(line[m.end():] for line, m in zip(lines, numbers))

    @staticmethod
    def _numbered(lines: list[str], start: int, end: int) -> str:
        start, end = max(1, start), min(len(lines), end)
        return "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))

    def _old_text_miss(self, text: str, old_text: str) -> str:
        """Why old_text isn't in the file, with the file's real lines where it parts from them (2026-12-15: a bare "not
        found" sent Heavy back to read the file and rewrite it whole, 15 minutes each time)."""
        import difflib
        lines = text.splitlines()
        wanted = old_text.splitlines()
        first = next((w for w in wanted if w.strip()), "")
        if not lines or not first:
            return "Exact old_text was not found; read that part of the file again and copy it exactly."
        starts = [i for i, line in enumerate(lines) if line.strip() == first.strip()]
        if starts:
            best, at = -1, starts[0]
            for i in starts:  # the start where most lines go on matching
                k = 0
                skip = wanted.index(first)
                while (skip + k < len(wanted) and i + k < len(lines)
                       and lines[i + k].rstrip() == wanted[skip + k].rstrip()):
                    k += 1
                if k > best:
                    best, at = k, i
            line_no = at + best + 1  # the file's first line that differs
            if best == 0:
                return (f"Exact old_text was not found: its first line is line {at + 1} of the file, but indented "
                        "differently. The file has:\n" + self._numbered(lines, at, at + 4)
                        + "\nNothing was changed. Copy the lines with their exact indentation, or use "
                          "replace_project_lines with their numbers.")
            if wanted.index(first) + best >= len(wanted):
                return (f"Exact old_text was not found: it matches lines {at + 1}-{line_no - 1} except for spaces at the "
                        "ends of lines. Nothing was changed. Copy those lines exactly, or use replace_project_lines "
                        "with their numbers.")
            mine = wanted[wanted.index(first) + best]
            return (f"Exact old_text was not found. It matches the file from line {at + 1} to line {line_no - 1}, then "
                    f"differs at line {line_no}. Your old_text has there: {mine.strip()[:160]!r}. The file has:\n"
                    + self._numbered(lines, line_no - 2, line_no + 3)
                    + "\nNothing was changed. Fix it with old_text copied from these lines, or use "
                      "replace_project_lines with their numbers.")
        close = difflib.get_close_matches(first.strip(), [line.strip() for line in lines], n=1, cutoff=0.6)
        if close:
            at = next(i for i, line in enumerate(lines) if line.strip() == close[0])
            return ("Exact old_text was not found: its first line isn't in the file. The closest line is "
                    f"{at + 1}:\n" + self._numbered(lines, at - 1, at + 4)
                    + "\nNothing was changed. Read that part again, or use replace_project_lines with the line numbers.")
        return ("Exact old_text was not found: its first line isn't anywhere in the file. Nothing was changed. Read the "
                "part you want to change again before editing it.")

    def replace_workspace_lines(self, relative_path: str, start_line: int, end_line: int, first_line: str,
                                new_text: str) -> str:
        """Lines start_line to end_line (as read_workspace_file numbers them) replaced with new_text, after checking
        that start_line still says first_line (2026-12-15: Heavy retyped 15,000-21,000 characters of old code to
        replace it, doubling the writing, and two of those edits failed to match)."""
        path = self._safe_workspace_path(relative_path, must_exist=True, writing=True)
        with path.open(encoding="utf-8", newline="") as handle:
            text = handle.read()
            mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
        found_newline = re.search(r"\r\n|\r|\n", text)
        newline = found_newline.group() if found_newline else "\n"
        kept = text.splitlines(keepends=True)  # numbered as the read tool numbers them; every line keeps its own ending
        lines = [line.rstrip("\r\n") for line in text.splitlines()]
        start, end = int(start_line), int(end_line)
        if not (1 <= start <= end <= len(lines)):
            raise ValueError(f"Lines {start}-{end} aren't in {relative_path}, which has {len(lines)} lines. Nothing "
                             "was changed.")
        expected = str(first_line or "")
        expected = (self._without_read_numbers(expected) or expected).split("\n")[0]
        if lines[start - 1].strip() != expected.strip():
            found = [i + 1 for i, line in enumerate(lines) if expected.strip() and line.strip() == expected.strip()]
            where = f" That line is at {', '.join(map(str, found[:5]))} now." if found else ""
            raise ValueError(f"Line {start} of {relative_path} isn't first_line, so nothing was changed.{where} "
                             "The file has:\n" + self._numbered(lines, start - 2, start + 3))
        replacement = self._without_read_numbers(new_text)
        replacement = str(new_text) if replacement is None else replacement
        new_lines = replacement.split("\n")
        if replacement.endswith("\n"):
            new_lines = new_lines[:-1]  # its last line break ends its last line; it doesn't add an empty one
        if replacement == "":
            new_lines = []  # nothing in their place: the lines are deleted
        new_lines = [line.rstrip("\r") for line in new_lines]
        ends_block = kept[end - 1][len(kept[end - 1].rstrip("\r\n")):]  # the replaced block's last line ending
        block = "".join(line + newline for line in new_lines[:-1]) + (new_lines[-1] + ends_block if new_lines else "")
        updated = "".join(kept[:start - 1]) + block + "".join(kept[end:])
        if len(updated.encode("utf-8")) > self.max_file_bytes * 2:
            raise ValueError("Refusing an unexpectedly large edited file")
        _atomic_write_text(path, updated, mode=mode)
        self._last_index_time[self._active_slug] = 0.0
        self.written.append(path.relative_to(self._workspace(self._active_slug)).as_posix())
        total = len(updated.splitlines())
        moved = len(new_lines) - (end - start + 1)
        if not new_lines:
            return (f"replaced lines {start}-{end} of {relative_path} with nothing (deleted); the file has {total} lines. "
                    f"Line numbers after them moved by {moved:+d}.")
        after = updated.splitlines()
        last = start + len(new_lines) - 1
        shown = list(range(max(1, start - 1), min(total, last + 1) + 1))
        if len(shown) > 14:  # a long block: its ends, so the numbers to edit next are there without reading it back
            shown = shown[:6] + [None] + shown[-6:]
        view = "\n".join("..." if i is None else f"{i}: {after[i - 1]}" for i in shown)
        return (f"replaced lines {start}-{end} of {relative_path} with {len(new_lines)} line"
                f"{'' if len(new_lines) == 1 else 's'} (now lines {start}-{last}); the file has {total} lines. Line "
                f"numbers after them moved by {moved:+d}. Now:\n{view}")

    def replace_workspace_text(self, relative_path: str, old_text: str, new_text: str, count: int = 1) -> str:
        path = self._safe_workspace_path(relative_path, must_exist=True, writing=True)
        with path.open(encoding="utf-8", newline="") as handle:
            text = handle.read()
            mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
        newline_pattern = r"\r\n|\r|\n"
        logical_newline = r"(?:\r\n|\r(?!\n)|(?<!\r)\n)"
        first_newline = re.search(newline_pattern, text)
        default_newline = first_newline.group() if first_newline else "\n"

        def attempt(old, new):
            pattern = logical_newline.join(map(re.escape, re.split(newline_pattern, old)))

            def replacement(match):
                # The read tool presents logical lines. Keep their original endings during edits.
                original_endings = iter(re.findall(newline_pattern, match.group()))
                return re.sub(newline_pattern, lambda _: next(original_endings, default_newline), new)

            return re.subn(pattern, replacement, text, count=max(1, int(count)))

        updated, occurrences = attempt(old_text, new_text)
        plain = self._without_read_numbers(old_text) if occurrences == 0 and old_text else None
        if plain is not None:  # copied with the read's line numbers on: the same text without them (2026-12-15)
            plain_new = self._without_read_numbers(new_text)
            updated, occurrences = attempt(plain, new_text if plain_new is None else plain_new)
        if occurrences == 0:
            raise ValueError(self._old_text_miss(text, old_text if plain is None else plain))
        if len(updated.encode("utf-8")) > self.max_file_bytes * 2:
            raise ValueError("Refusing an unexpectedly large edited file")
        _atomic_write_text(path, updated, mode=mode)
        self._last_index_time[self._active_slug] = 0.0
        self.written.append(path.relative_to(self._workspace(self._active_slug)).as_posix())
        return f"replaced {occurrences} occurrence(s) in {relative_path}"

    def take_written(self) -> list[str]:
        """The project files written since the last call, and start over."""
        taken, self.written = list(getattr(self, "written", [])), []
        return taken

    def project_dir(self, slug: str | None = None) -> Path | None:
        slug = slug or self._active_slug
        return self._project_dir(slug) if slug else None

    def search_workspace_text(self, query: str, limit: int = 5) -> str:
        results = self.search_project(query, limit=max(1, min(int(limit), 10)))
        if not results:
            return "[no matching project text]"
        parts = []
        for item in results:
            content = str(item["content"])
            if len(content) > 2200:
                content = content[:2200] + "\n[truncated]"
            parts.append(
                f"{item['path']}:{item['start_line']}-{item['end_line']}\n{content}"
            )
        return "\n\n".join(parts)

    def git_diff(self, max_chars: int = 12000) -> str:
        slug = self._active_slug
        if not slug or not self.ensure_git(slug):
            return "[git unavailable]"
        diff_args = ("diff", "--no-ext-diff", "--no-textconv")
        reports = [
            ("Staged changes", self._git(slug, *diff_args, "--cached", "--", ".", check=False)),
            ("Unstaged changes", self._git(slug, *diff_args, "--", ".", check=False)),
            ("Untracked files", self._git(slug, "ls-files", "--others", "--exclude-standard", "--", ".", check=False)),
        ]
        sections = [f"[{name}]\n{result.stdout or result.stderr or 'Git could not read this section.'}"
                    for name, result in reports if result.stdout or result.stderr or result.returncode]
        text = "\n".join(sections) or "[no uncommitted diff]"
        return text[:max_chars] + ("\n[truncated]" if len(text) > max_chars else "")

    def unittest_start_directory(self) -> str:
        workspace = self.active_workspace
        if not workspace:
            return "."
        for relative in reversed(self.written):
            test = Path(relative)
            if test.match("test_*.py") and (workspace / test).is_file():
                return test.parent.as_posix()
        if any((workspace / "tests").glob("test_*.py")):
            return "tests"
        if any(workspace.glob("test_*.py")):
            return "."
        for candidate in workspace.glob("*/tests"):
            if not candidate.is_symlink() and any(candidate.glob("test_*.py")):
                return candidate.relative_to(workspace).as_posix()
        return "."

    @staticmethod
    def _dump_at(timeout_seconds) -> float:
        """When a test run prints where it is: a little before its time runs out."""
        seconds = float(timeout_seconds)
        return max(1.0, seconds - max(2.0, seconds * 0.05))

    def run_project_check(self, kind: str, timeout_seconds: int = 90, *, apps=None, path="", data=(), pattern="",
                          name="") -> str:
        """Run one of a small fixed set of local project checks, never arbitrary shell."""
        slug = self._active_slug
        if not slug:
            return "No active project."
        normalized = re.sub(r"[^a-z0-9]+", "-", kind.strip().lower()).strip("-")
        cwd = self._workspace(slug)
        options = {}
        commands = {
            "python-compile": [sys.executable, "-m", "compileall", "-q", "."],
            "pytest": [sys.executable, "-m", "pytest", "-q"],
            "npm-test": ["npm", "test"],
            "cargo-test": ["cargo", "test", "--quiet"],
            "go-test": ["go", "test", "./..."],
        }
        if normalized == "pytest":  # where a hung test is, as for python-unittest (2026-12-16)
            commands[normalized] = commands[normalized] + ["-o", f"faulthandler_timeout={int(self._dump_at(timeout_seconds))}"]
        if normalized == "npm-test":
            # --runInBand is Jest's alone: node --test, Mocha and Vitest stop at it (2026-12-15).
            package = self._read_package_json(cwd)
            if "jest" in str(((package or {}).get("scripts") or {}).get("test", "")):
                commands[normalized] = ["npm", "test", "--", "--runInBand"]
            if shutil.which("npm") and package and self._node_packages_needed(cwd, package):
                installed = self._npm_install(cwd, max(300, int(timeout_seconds)))
                if installed:
                    return installed
        if normalized == "cargo-test":
            # The newest Rust installed (2026-12-15): Mint's plain rustc is 1.75, older than many libraries need.
            newest = self._newest_rust_bin()
            if newest:
                options["env"] = dict(os.environ, PATH=os.pathsep.join((str(newest), os.environ.get("PATH", ""))))
                commands[normalized] = [str(newest / "cargo"), "test", "--quiet"]
        if normalized == "java-test":
            return self._java_test(cwd, timeout_seconds)
        if normalized == "python-unittest":
            start = Path(self.unittest_start_directory())
            if start.parent != Path("."):
                options["env"] = dict(os.environ, PYTHONPATH=os.pathsep.join(
                    value for value in (str(cwd), os.environ.get("PYTHONPATH")) if value
                ))
                cwd = cwd / start.parent
            commands[normalized] = [sys.executable, "-c", _UNITTEST_WITH_DUMP, f"{self._dump_at(timeout_seconds):.1f}",
                                    "discover", "-s", start.name or "."]
            one = Path(str(pattern or "")).name
            if one and re.fullmatch(r"[A-Za-z0-9_.*-]+\.py", one):  # one test file, not the whole suite (2026-12-15)
                commands[normalized] += ["-p", one]
        if normalized == "python-import":
            # Each of the project's own modules imported inside the project (2026-12-15: "python3 -c 'import
            # draw_chat.client'" runs outside it, isolated, so his own modules could never import).
            commands[normalized] = [sys.executable, "-c", _IMPORT_CHECK, str(cwd)]
            options["env"] = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(cwd))
        if normalized == "python-libraries":
            commands[normalized] = [sys.executable, "-m", "pip", "list", "--format=freeze", "--disable-pip-version-check"]
        if normalized == "python-gui-smoke":
            return self._gui_smoke(slug, timeout_seconds, apps=apps)
        if normalized == "python-package":
            return self._package_python_script(path, timeout_seconds, data, name=name)
        command = commands.get(normalized)
        if command is None:
            return ("Unsupported check. Use python-compile, python-unittest, python-import, python-libraries, "
                    "python-gui-smoke, python-package, pytest, npm-test, cargo-test, go-test, or java-test.")
        if shutil.which(command[0]) is None and command[0] != sys.executable:
            return f"{command[0]} is not installed."
        if normalized in {"python-unittest", "pytest", "python-import"}:
            # On a hidden screen (2026-12-16): tests and imports that build Tkinter or Qt windows opened them over BMO's
            # face, and could take the keyboard from his typing box.
            options["env"] = dict(options.get("env") or os.environ, QT_QPA_PLATFORM="offscreen")
            if shutil.which("xvfb-run"):
                command = ["xvfb-run", "-a", *command]
        # In its own process group (2026-12-15): on a timeout everything it started stops too, so a relay a test
        # started doesn't keep its port for the next run, and what it printed so far says where it hung.
        output, returncode, timed_out = self._run_in_group(command, cwd, options.get("env"), max(5, int(timeout_seconds)),
                                                           cancel=self.cancel_check)
        if returncode is None and not timed_out:
            return "Stopped: the owner stopped the turn, so the check was stopped too."
        if timed_out:
            tail = output[-3000:]
            return (f"Check timed out after {timeout_seconds} seconds; everything it started was stopped. "
                    + (f"Its output until then:\n{tail}" if tail else "It printed nothing before then."))
        result = subprocess.CompletedProcess(command, returncode, output)
        output = result.stdout.strip()
        if normalized == "python-unittest" and result.returncode in (0, 5) and re.search(r"(?m)^Ran 0 tests?\b", output):
            return "Not run: unittest discovery found no tests."
        if len(output) > 10000:
            output = output[-10000:] + "\n[output truncated to final 10000 characters]"
        return f"exit={result.returncode}\n{output or '[no output]'}"

    @staticmethod
    def _read_package_json(cwd: Path) -> dict | None:
        try:
            data = json.loads((cwd / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _node_packages_needed(cwd: Path, package: dict) -> bool:
        """The project names packages and node_modules is missing or older than its package files."""
        if not (package.get("dependencies") or package.get("devDependencies")):
            return False
        modules = cwd / "node_modules"
        if not modules.is_dir():
            return True
        newest = max((cwd / name).stat().st_mtime for name in ("package.json", "package-lock.json")
                     if (cwd / name).exists())
        return newest > modules.stat().st_mtime

    @staticmethod
    def _npm_install(cwd: Path, timeout_seconds: int) -> str:
        """Its packages, for npm test (2026-12-15: Jest itself is one, and nothing installed them). No install scripts:
        a package's own programs never run here. '' when it worked."""
        try:
            result = subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=cwd,
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=timeout_seconds, check=False)
        except subprocess.TimeoutExpired:
            return f"Installing the project's npm packages timed out after {timeout_seconds} seconds."
        if result.returncode != 0:
            return f"exit={result.returncode}\nInstalling the project's npm packages failed:\n{result.stdout.strip()[-4000:]}"
        (cwd / "node_modules").touch(exist_ok=True)
        return ""

    @staticmethod
    def _newest_rust_bin(root: Path = Path("/usr/lib")) -> Path | None:
        """Ubuntu's versioned Rust (rustc-1.97, cargo-1.97) lives in /usr/lib/rust-1.97/bin."""
        found = []
        for folder in root.glob("rust-1.*"):
            match = re.fullmatch(r"rust-1\.(\d+)", folder.name)
            if match and (folder / "bin" / "cargo").exists() and (folder / "bin" / "rustc").exists():
                found.append((int(match.group(1)), folder / "bin"))
        return max(found)[1] if found else None

    def _java_test(self, cwd: Path, timeout_seconds: int) -> str:
        """A Maven project's own tests; otherwise every .java file compiled, then each class named ...Test or
        ...Tests run (its main method, assertions on). 2026-12-15: Java was installed but no check ran it."""
        import tempfile
        timeout = max(5, int(timeout_seconds))
        if (cwd / "pom.xml").exists() and shutil.which("mvn"):
            command, run_cwd, env = ["mvn", "-q", "-B", "test"], cwd, None
        else:
            if shutil.which("javac") is None:
                return "javac is not installed."
            sources = sorted(str(p.relative_to(cwd)) for p in cwd.rglob("*.java")
                             if not set(p.relative_to(cwd).parts[:-1]) & (set(self.BUILD_DIRS) | {".git"}))
            if not sources:
                return "Not run: no .java files in the project."
            with tempfile.TemporaryDirectory(prefix="bemo-java-") as out:
                try:
                    built = subprocess.run(["javac", "-d", out, *sources], cwd=cwd, text=True, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, timeout=timeout, check=False)
                except subprocess.TimeoutExpired:
                    return f"Check timed out after {timeout_seconds} seconds."
                if built.returncode != 0:
                    return f"exit={built.returncode}\nCompiling failed:\n{built.stdout.strip()[-8000:]}"
                tests = sorted(".".join(p.relative_to(out).with_suffix("").parts) for p in Path(out).rglob("*.class")
                               if "$" not in p.name and p.stem.endswith(("Test", "Tests")))
                if not tests:
                    return "exit=0\nCompiled all .java files. Not run: no class named ...Test or ...Tests."
                lines, worst = [], 0
                for name in tests:
                    try:
                        ran = subprocess.run(["java", "-ea", "-cp", out, name], cwd=cwd, text=True,
                                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
                                             check=False)
                    except subprocess.TimeoutExpired:
                        lines.append(f"{name}: timed out after {timeout_seconds} seconds.")
                        worst = max(worst, 1)
                        continue
                    worst = max(worst, ran.returncode)
                    lines.append(f"{name}: exit={ran.returncode}\n{ran.stdout.strip()[-3000:] or '[no output]'}")
                return f"exit={worst}\n" + "\n".join(lines)
        try:
            result = subprocess.run(command, cwd=run_cwd, env=env, text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return f"Check timed out after {timeout_seconds} seconds."
        return f"exit={result.returncode}\n{result.stdout.strip()[-10000:] or '[no output]'}"

    @staticmethod
    def _python_resource_literals(source: Path) -> set[str]:
        """Recognize literal resource paths relative to Path(__file__)."""
        import ast

        try:
            tree = ast.parse(source.read_bytes(), filename=str(source))
        except SyntaxError:
            return set()  # PyInstaller reports the syntax error during the build.

        def is_entry(node):
            return (isinstance(node, ast.Call)
                    and ((isinstance(node.func, ast.Name) and node.func.id == "Path")
                         or (isinstance(node.func, ast.Attribute) and node.func.attr == "Path"))
                    and len(node.args) == 1 and isinstance(node.args[0], ast.Name)
                    and node.args[0].id == "__file__")

        def literal(node):
            return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

        def relative(node):
            if isinstance(node, ast.Attribute) and node.attr == "parent" and is_entry(node.value):
                return Path()
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "with_name" and is_entry(node.func.value) and len(node.args) == 1:
                    name = literal(node.args[0])
                    if name and Path(name).name == name and name not in (".", ".."):
                        return Path(name)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                parent, name = relative(node.left), literal(node.right)
                if parent is not None and name:
                    return parent / name
            return None

        return {path.as_posix() for node in ast.walk(tree) if (path := relative(node)) is not None and path.parts}

    def _python_package_data(self, source: Path, data) -> list[Path]:
        resources = set()
        for paths, explicit in ((self._python_resource_literals(source), False), (data, True)):
            for name in paths:
                relative = Path(name)
                path = source.parent / relative
                valid = (not relative.is_absolute() and ".." not in relative.parts and ".git" not in relative.parts
                         and path.resolve().is_relative_to(source.parent) and path.is_file())
                if not valid and explicit:
                    raise ValueError(f"Choose an existing resource file beside the script or in a subfolder. {name}")
                if valid and path.resolve() != source:
                    resources.add(path)
        return sorted(resources)

    def _package_python_script(self, path: str, timeout_seconds: int, data=(), *, name: str = "") -> str:
        """Publish the compiled executable only after PyInstaller succeeds."""
        from importlib.util import find_spec
        from tempfile import TemporaryDirectory
        from systems.code_blocks import alternative_name

        source = self._safe_workspace_path(path, must_exist=True, writing=True)
        if not source.is_file() or source.suffix.lower() != ".py":
            return "Not run: choose a saved .py file in the open project."
        if find_spec("PyInstaller") is None:
            return "Not run: PyInstaller is missing from BMO's Python environment."

        resources = self._python_package_data(source, data)
        # The project's own dist folder, whatever folder the entry point is in (2026-12-16: draw_chat/client/main.py
        # built into draw_chat/client/dist while BMO said "the project's dist folder").
        dist = self._safe_workspace_path("dist", writing=True)
        dist.mkdir(exist_ok=True)
        # The name asked for, else the entry point's (2026-12-15: main.py built an app called "main").
        asked = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(name or "").strip()).strip("-.")
        name = asked or source.stem.replace("_", "-")
        root = self._workspace(self._active_slug)
        with TemporaryDirectory(prefix=".bmo-package-", dir=dist) as temporary:
            stage = Path(temporary)
            # The project's top folder and the entry point's own on PyInstaller's path (2026-12-15): "from
            # draw_chat.client import main" in draw_chat/main.py found nothing from the entry point's folder alone.
            command = [sys.executable, "-I", "-m", "PyInstaller", "--onefile", f"--name={name}",
                       "--distpath", str(stage / "dist"), "--workpath", str(stage / "build"),
                       "--specpath", str(stage), "--paths", str(root), "--paths", str(source.parent)]
            for resource in resources:
                parent = resource.relative_to(source.parent).parent
                command.extend(["--add-data", f"{resource}:{parent.as_posix()}"])
            command.append(str(source))
            output, code = self._run_gui_smoke_program(command, source.parent, None, timeout_seconds,
                                                       cancel=self.cancel_check)
            if code:
                return f"exit={code}\nPyInstaller build failed.\n{output[-4000:]}"
            executable = stage / "dist" / name
            if not executable.is_file() or not os.access(executable, os.X_OK):
                return "exit=1\nPyInstaller did not produce a runnable file."
            started = self._launch_check(executable, window=bool(self.gui_smoke_apps(self._active_slug)))
            if started.startswith("Stopped:"):
                return f"exit=1\n{started}"
            if started:
                return f"exit=1\nThe executable was built but crashed as it started:\n{started}"
            # A rebuild replaces the last build (run 3, 2026-12-15: it left entry-point_2 beside the older entry-point the
            # README named). Replaced in one step, so a running copy keeps working until it's closed.
            destination = dist / name
            staged = dist / f".{name}.new"
            if staged.exists():
                staged.unlink()
            shutil.copy2(executable, staged)
            os.replace(staged, destination)
        return f"exit=0\nExecutable built at {destination}. It started on a hidden screen and kept running for 10 seconds."

    def gui_smoke_apps(self, slug, candidates=None, *, limit=3):
        """Return up to three Tkinter or Qt entry points, newest first, with their modification times."""
        workspace = self._workspace(slug)
        paths = self._iter_all_project_files(slug) if candidates is None else (workspace / rel for rel in candidates)
        found = {}
        for path in paths:
            try:
                rel = path.relative_to(workspace)
                if (path.suffix == ".py" and ".git" not in rel.parts and path.is_file()
                        and not path.is_symlink() and path.resolve().is_relative_to(workspace.resolve())
                        and self._window_app(path.read_text(encoding="utf-8", errors="replace"))):
                    found[rel.as_posix()] = path.stat().st_mtime_ns
            except (OSError, ValueError, RuntimeError):
                continue
        return dict(sorted(found.items(), key=lambda item: (-item[1], item[0]))[:limit])

    _MAIN_GUARD = re.compile(r"""^\s*if\s+__name__\s*==\s*['"]__main__['"]\s*:""", re.M)

    def _app_entry(self, workspace: Path, program: str) -> str:
        """The file that starts an app: the app file itself when it has an if __name__ == "__main__" block, else the
        newest project file with one that imports it (2026-12-16: the check ran draw_chat/client/ui.py, which holds the
        window's mainloop but is started by main.py, and said a working app opened no window)."""
        path = workspace / program
        try:
            if self._MAIN_GUARD.search(path.read_text(encoding="utf-8", errors="replace")):
                return program
        except OSError:
            return program
        rel = Path(program)
        package, top = [], path.parent
        while (top / "__init__.py").is_file() and top != workspace:
            package.insert(0, top.name)
            top = top.parent
        dotted = ".".join(package + [rel.stem])
        parent = ".".join(package)
        stem = re.escape(rel.stem)
        patterns = [rf"^\s*import\s+{re.escape(dotted)}\b", rf"^\s*from\s+{re.escape(dotted)}\s+import\b",
                    rf"^\s*from\s+\.{stem}\s+import\b", rf"^\s*from\s+\.\s+import\s+[^\n]*\b{stem}\b"]
        if parent:
            patterns.append(rf"^\s*from\s+{re.escape(parent)}\s+import\s+[^\n]*\b{stem}\b")
        imports = re.compile("|".join(patterns), re.M)
        same_folder = re.compile(rf"^\s*(?:import\s+{stem}\b|from\s+{stem}\s+import\b)", re.M)
        best = None
        for candidate in workspace.rglob("*.py"):
            parts = candidate.relative_to(workspace).parts
            if candidate == path or any(p in {".git", "__pycache__", ".venv", "venv", "tests", "test", "dist", "build"}
                                        or p.startswith(".") for p in parts[:-1]):
                continue
            try:
                text = candidate.read_text(encoding="utf-8", errors="replace")
                stamp = candidate.stat().st_mtime_ns
            except OSError:
                continue
            if self._MAIN_GUARD.search(text) and (imports.search(text) or (
                    candidate.parent == path.parent and same_folder.search(text))):
                if best is None or stamp > best[0]:
                    best = (stamp, candidate.relative_to(workspace).as_posix())
        return best[1] if best else program

    @staticmethod
    def _window_app(text: str) -> bool:
        return _TKINTER_APP(text) or _QT_APP(text)

    def _gui_smoke(self, slug: str, timeout_seconds: int = 90, *, apps=None) -> str:
        """The project's Tkinter apps started on a hidden screen, each button pressed once (systems/gui_smoke.py), on
        a copy of the project with its own home folder, so nothing the app saves touches the project (2026-12-13: a
        compile-only check passed an app whose Add button crashed on every computer)."""
        import tempfile
        workspace = self._workspace(slug)
        programs = self.gui_smoke_apps(slug, apps)
        qt = {p for p in programs if _QT_APP((workspace / p).read_text(encoding="utf-8", errors="replace"))}
        if not programs or set(programs) - qt:  # Qt runs off-screen and needs neither
            missing = [tool for tool in ("xvfb-run",) if shutil.which(tool) is None]
            has_tk = subprocess.run([sys.executable, "-c", "import tkinter"], capture_output=True,
                                    check=False).returncode == 0
            if missing or not has_tk:
                return ("Not run: the hidden screen needs xvfb and Python's Tkinter. "
                        "Install them with: sudo apt install xvfb python3-tk")
        if not programs:
            return "Not run: no Tkinter or Qt app (a .py file with mainloop or exec) in the project."
        lines, worst = [], 0
        with tempfile.TemporaryDirectory(prefix="bemo-smoke-") as scratch:
            copy = Path(scratch) / "project"
            # Not its virtual environments, packages or caches (2026-12-13: the whole project was copied each time).
            shutil.copytree(workspace, copy, symlinks=True, ignore=shutil.ignore_patterns(
                ".git", "__pycache__", ".venv", "venv", "node_modules", ".tox", ".mypy_cache", ".pytest_cache", "target", ".pio",
                "dist", "build"))  # built executables too (2026-12-16: over 100 MB with PySide6, copied each run)
            env = {**os.environ, "HOME": scratch, "XDG_CONFIG_HOME": scratch, "XDG_DATA_HOME": scratch, "TMPDIR": scratch,
                   # The project's top folder importable, as the app's own "from draw_chat.client import ..." needs
                   # (2026-12-15); an app file inside a package is run as that package's module (gui_smoke.py).
                   "PYTHONPATH": os.pathsep.join(v for v in (str(copy), os.environ.get("PYTHONPATH")) if v)}
            for program in programs:
                relative = Path(program)
                if (copy / relative).is_symlink() or not (copy / relative).resolve().is_relative_to(copy.resolve()):
                    worst = max(worst, 2)
                    lines.append(f"{relative}: skipped a changed entry point.")
                    continue
                entry = Path(self._app_entry(workspace, program))
                started_from = f"(Started from {entry.as_posix()}, which starts it.)\n" if entry != relative else ""
                if program in qt:
                    command = [sys.executable, str(Path(__file__).resolve().with_name("gui_smoke_qt.py")),
                               str(copy / entry)]
                else:
                    command = ["xvfb-run", "-a", sys.executable, str(Path(__file__).resolve().with_name("gui_smoke.py")),
                               str(copy / entry)]
                output, code = self._run_gui_smoke_program(command, copy / entry.parent, env, timeout_seconds,
                                                           cancel=self.cancel_check)
                worst = max(worst, 1 if code < 0 else code)
                lines.append(f"{relative}:\n{started_from}{output[-4000:] or '[no output]'}")
        return f"exit={worst}\n" + "\n\n".join(lines)

    def _launch_check(self, executable: Path, seconds: float = 10.0, *, window: bool = True) -> str:
        """The built executable started on a hidden screen for a few seconds (2026-12-15: a build that couldn't import
        its own package was reported built). '' when it's still running then or ended cleanly; else what it printed.
        A program without a window is asked for its --help, and fails only on a Python error (2026-12-16: one that needs
        arguments, or input, would have been called crashed)."""
        import tempfile
        scratch = tempfile.mkdtemp(prefix="bmo-launch-")
        env = {**os.environ, "HOME": scratch, "XDG_CONFIG_HOME": scratch, "QT_QPA_PLATFORM": "offscreen"}
        command = [str(executable)] if window else [str(executable), "--help"]
        if shutil.which("xvfb-run"):
            command = ["xvfb-run", "-a", *command]
        try:
            output, code, timed_out = self._run_in_group(command, scratch, env, seconds, cancel=self.cancel_check)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if code is None and not timed_out:  # Esc during the launch (2026-12-16)
            return "Stopped: the owner stopped the turn, so the check was stopped too."
        if not window:
            errors = re.search(r"\b(?:Traceback \(most recent call last\)|Failed to execute script\b|"
                               r"(?:ModuleNotFoundError|ImportError):)", output)
            return output[-2500:].strip() if errors else ""
        if timed_out or code == 0:
            return ""
        return (output[-2500:] or f"It exited with status {code} and printed nothing.").strip()

    @staticmethod
    def _group_members(pgid: int) -> int:
        """How many processes are still in a process group (Linux /proc)."""
        count = 0
        for stat in Path("/proc").glob("[0-9]*/stat"):
            try:
                fields = stat.read_text().rsplit(")", 1)[1].split()
            except (OSError, IndexError):
                continue
            if len(fields) > 2 and fields[2] == str(pgid) and fields[0] != "Z":
                count += 1
        return count

    @staticmethod
    def _run_in_group(command, cwd, env, timeout_seconds, cancel=None):
        """(output, exit code, timed out). The command and whatever it starts run in their own process group, stopped as
        a whole when the command ends or on a timeout. The output goes to a file, not a pipe (2026-12-16): a server a
        test started and never stopped kept a pipe open, and a run that had passed was reported as timed out. cancel:
        asked every half second; when it's true (the owner stopped the turn) the run stops too, its code None."""
        import tempfile
        with tempfile.TemporaryFile() as out:
            process = subprocess.Popen(command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, start_new_session=True)
            timed_out = cancelled = False
            deadline = time.monotonic() + float(timeout_seconds)
            while True:
                try:
                    process.wait(timeout=max(0.05, min(0.5, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if cancel is not None and cancel():
                        cancelled = True
                        break
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
            left = 0 if timed_out else ProjectManager._group_members(process.pid)
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, sig)
                except ProcessLookupError:
                    break
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and ProjectManager._group_members(process.pid):
                    time.sleep(0.05)
            process.wait()
            out.seek(0)
            output = out.read().decode("utf-8", "replace")
        if cancelled:
            return output.rstrip() + "\n[Stopped: the owner stopped the turn.]", None, False
        if left:
            output = output.rstrip() + (f"\n[It left {left} process{'es' if left != 1 else ''} running, such as a server "
                                        "a test started; stopped now.]")
        return (output.strip(), None, True) if timed_out else (output, process.returncode, False)

    @staticmethod
    def _run_gui_smoke_program(command, cwd, env, timeout_seconds, cancel=None):
        """(output, exit code) of an app check or a build, in its own process group (2026-12-16: one that stops when the
        owner stops the turn; a build could otherwise hold Esc for ten minutes)."""
        output, code, timed_out = ProjectManager._run_in_group(command, cwd, env, max(10, int(timeout_seconds)), cancel)
        if timed_out:
            return "It stopped answering (timed out).", 1
        return output.strip(), 1 if code is None else code

    def undo_last_bemo_change(self) -> dict:
        slug = self._active_slug
        if not slug or not self.ensure_git(slug):
            return {"ok": False, "reason": "git-unavailable"}
        subject = self._git(slug, "log", "-1", "--pretty=%s", check=False).stdout.strip()
        if not subject.startswith("Bemo:"):
            return {"ok": False, "reason": "latest-commit-is-not-bemo", "subject": subject}
        result = self._git(slug, "revert", "--no-edit", "HEAD", check=False)
        if result.returncode != 0:
            return {"ok": False, "reason": result.stderr.strip() or "revert-failed"}
        self.index_project(slug, force=True)
        return {"ok": True, "reverted": subject}

    # ------------------------------------------------------------------
    # Offline local Git snapshots
    # ------------------------------------------------------------------
    @staticmethod
    def git_available() -> bool:
        return shutil.which("git") is not None

    def _git(self, slug: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        # No hooks and no fsmonitor: a project's own .git (one imported from a USB stick, say) could otherwise run a
        # program at BMO's next snapshot, with no spoken yes (2026-12-09).
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
            cwd=self._workspace(slug),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
            check=check,
        )

    def ensure_git(self, slug: str | None = None) -> bool:
        slug = slug or self._active_slug
        if not slug or not self.git_available():
            return False
        workspace = self._workspace(slug)
        if not (workspace / ".git").exists():
            self._git(slug, "init")
            metadata = self._read_metadata(slug)
            metadata["git_made_by_bemo"] = True
            self._write_metadata(slug, metadata)
        if not git_settings_safe(workspace):
            # A repo with settings that run programs (one imported from a USB stick, say): BMO's own git leaves it be.
            return False
        # Python's caches from a compile check (workbench W4) stay out of snapshots and undo. In .git/info/exclude, so
        # none of the owner's files change.
        exclude = workspace / ".git" / "info" / "exclude"
        try:
            text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
            added = ""
            if "__pycache__/" not in text.splitlines():
                added += "# BMO: Python's caches\n__pycache__/\n*.pyc\n"
            if self.BUILD_EXCLUDE_MARK not in text.splitlines():
                # Builds, downloaded packages and tool caches (2026-12-15): the safety snapshot at each turn's start
                # saved them all, so every 37 MB executable rebuild stayed in the project's history for good.
                added += self.BUILD_EXCLUDE_MARK + "\n" + "".join(f"{name}/\n" for name in self.BUILD_DIRS)
                if (self._read_metadata(slug) or {}).get("git_made_by_bemo"):
                    self._untrack_build_dirs(slug)
            if added:
                exclude.parent.mkdir(parents=True, exist_ok=True)
                exclude.write_text(text + ("\n" if text and not text.endswith("\n") else "") + added, encoding="utf-8")
        except OSError:
            pass
        # Local-only identity; no GitHub or network connection is required.
        self._git(slug, "config", "user.name", self.git_name)
        self._git(slug, "config", "user.email", self.git_email)
        return True

    BUILD_EXCLUDE_MARK = "# BMO: builds, packages and caches"
    BUILD_DIRS = ("dist", "build", "node_modules", "target", ".venv", "venv", ".pytest_cache", ".mypy_cache",
                  ".ruff_cache", ".pio", ".tox", ".gradle")

    def _untrack_build_dirs(self, slug: str) -> None:
        """A history BMO made that already holds build output lets go of it (the files stay on disk)."""
        listed = self._git(slug, "ls-files", "-z", check=False)
        tracked = [p for p in (listed.stdout or "").split("\0") if p and set(Path(p).parts[:-1]) & set(self.BUILD_DIRS)]
        for start in range(0, len(tracked), 200):
            self._git(slug, "rm", "-q", "--cached", "--", *tracked[start:start + 200], check=False)

    def snapshot(self, message: str, *, slug: str | None = None) -> dict:
        slug = slug or self._active_slug
        if not slug:
            return {"ok": False, "reason": "no-active-project"}
        if not self.ensure_git(slug):
            return {"ok": False, "reason": "git-settings-unsafe" if self.git_available() else "git-not-installed"}
        self._git(slug, "add", "-A")
        diff = self._git(slug, "diff", "--cached", "--quiet", check=False)
        if diff.returncode == 0:
            return {"ok": True, "committed": False, "reason": "no-changes"}
        result = self._git(slug, "commit", "-m", message, check=False)
        if result.returncode != 0:
            return {"ok": False, "reason": result.stderr.strip() or "git-commit-failed"}
        head = self._git(slug, "rev-parse", "--short", "HEAD").stdout.strip()
        return {"ok": True, "committed": True, "commit": head}

    # ------------------------------------------------------------------
    # Verified removable-drive project/file import
    # ------------------------------------------------------------------
    _PROJECT_IMPORT_CONTAINER_NAMES = {
        "bemo exports", "bemo export", "projects", "project", "repos",
        "repositories", "repository", "source", "sources",
    }
    _PROJECT_IMPORT_SKIP_NAMES = {
        "system volume information", "$recycle.bin", "lost+found",
        "games", "gamecube", "game cube", "roms", "bemo backups", "bemo backup",
    }

    @staticmethod
    def _normalized_label(value: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", str(value).lower()).split())

    def _next_project_slug(self, name: str) -> str:
        base = _slugify(name)
        slug = base
        counter = 2
        while self._project_dir(slug).exists():
            slug = f"{base}-{counter}"
            counter += 1
        return slug

    @staticmethod
    def _tree_manifest(root: Path) -> tuple[dict[str, str], int]:
        """Hash every file/symlink under root for copy verification. Folders are in it too, as DIR, so a copy missing
        an empty folder isn't the same tree (bug hunt 2026-12-13)."""
        hashes: dict[str, str] = {}
        total_bytes = 0
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.is_dir() and not path.is_symlink():
                hashes[rel] = "DIR"
            elif path.is_symlink():
                target = os.readlink(path)
                payload = ("SYMLINK\0" + target).encode("utf-8", errors="surrogateescape")
                hashes[rel] = hashlib.sha256(payload).hexdigest()
                total_bytes += len(payload)
            elif path.is_file():
                hashes[rel] = _sha256(path)
                try:
                    total_bytes += int(path.stat().st_size)
                except OSError:
                    pass
        return hashes, total_bytes

    @classmethod
    def _copytree_verified(cls, source: Path, destination: Path) -> dict:
        before, total_bytes = cls._tree_manifest(source)
        shutil.copytree(source, destination, symlinks=True)
        after, copied_bytes = cls._tree_manifest(destination)
        verified = before == after and total_bytes == copied_bytes
        return {
            "verified": verified,
            "file_count": sum(value != "DIR" for value in before.values()),
            "bytes": total_bytes,
        }

    @staticmethod
    def _validate_export_manifest(source: Path) -> bool | None:
        manifest = source / "SHA256SUMS.txt"
        if not manifest.is_file():
            return None
        try:
            for line in manifest.read_text(encoding="utf-8").split("\n"):
                if not line.strip():
                    continue
                digest, rel = line.split("  ", 1)
                rel_path = Path(rel)
                if rel_path.is_absolute() or ".." in rel_path.parts:
                    return False
                target = source / rel_path
                if not target.is_file() or _sha256(target) != digest.strip().lower():
                    return False
            return True
        except (OSError, ValueError):
            return False

    def discover_project_candidates(self, roots: list[Path] | tuple[Path, ...]) -> list[dict]:
        """Find sensible top-level project folders without crawling the whole disk."""
        candidates: list[dict] = []
        seen: set[str] = set()

        def add_candidate(path: Path, drive: Path) -> None:
            try:
                resolved = path.resolve()
            except OSError:
                return
            key = str(resolved)
            if key in seen or not resolved.is_dir():
                return
            seen.add(key)
            bemo_bundle = (resolved / "project.json").is_file() and (resolved / "workspace").is_dir()
            name = resolved.name or drive.name or "USB Project"
            if bemo_bundle:
                try:
                    meta = json.loads((resolved / "project.json").read_text(encoding="utf-8"))
                    if isinstance(meta, dict) and str(meta.get("name") or "").strip():
                        name = str(meta["name"]).strip()
                except (OSError, ValueError, TypeError):
                    pass
            workspace = resolved / "workspace" if bemo_bundle else resolved
            candidates.append({
                "name": name,
                "source_name": resolved.name,
                "path": str(resolved),
                "drive": str(drive),
                "bemo_bundle": bemo_bundle,
                "has_git": (workspace / ".git").exists(),
            })

        for root in roots:
            try:
                drive = Path(root).expanduser().resolve()
            except OSError:
                continue
            if not drive.is_dir() or not os.access(drive, os.R_OK):
                continue
            if (drive / "project.json").is_file() and (drive / "workspace").is_dir():
                add_candidate(drive, drive)
                continue
            try:
                visible = [
                    child for child in sorted(drive.iterdir(), key=lambda p: p.name.lower())
                    if not child.name.startswith(".")
                ]
            except OSError:
                continue
            dirs = [child for child in visible if child.is_dir()]
            for child in dirs:
                label = self._normalized_label(child.name)
                if label in self._PROJECT_IMPORT_SKIP_NAMES or child.name.endswith(".partial"):
                    continue
                if label in self._PROJECT_IMPORT_CONTAINER_NAMES:
                    try:
                        nested = [
                            item for item in sorted(child.iterdir(), key=lambda p: p.name.lower())
                            if item.is_dir() and not item.name.startswith(".") and not item.name.endswith(".partial")
                        ]
                    except OSError:
                        nested = []
                    for item in nested:
                        add_candidate(item, drive)
                else:
                    add_candidate(child, drive)
            # A USB containing loose project files and no candidate directory is
            # itself a valid project source.
            if not dirs and any(child.is_file() for child in visible):
                add_candidate(drive, drive)
        return candidates

    def _select_project_candidate(self, candidates: list[dict], selection: str | None) -> tuple[dict | None, list[dict]]:
        if not selection:
            return (candidates[0], candidates) if len(candidates) == 1 else (None, candidates)
        wanted = self._normalized_label(selection)
        wanted_slug = _slugify(selection)
        exact = []
        partial = []
        for item in candidates:
            labels = {
                self._normalized_label(item.get("name", "")),
                self._normalized_label(item.get("source_name", "")),
            }
            slugs = {_slugify(item.get("name", "")), _slugify(item.get("source_name", ""))}
            if wanted in labels or wanted_slug in slugs:
                exact.append(item)
            elif any(wanted and label and (_has_words(wanted, label) or _has_words(label, wanted)) for label in labels):
                partial.append(item)
        matches = exact or partial
        return (matches[0], matches) if len(matches) == 1 else (None, matches)

    def _write_new_project_scaffold(self, project_dir: Path, *, name: str, slug: str, extra: dict | None = None) -> dict:
        metadata = {
            "name": name.strip() or slug,
            "slug": slug,
            "project_id": uuid.uuid4().hex,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "last_opened_at": _utc_now(),
            "project_summary_last_message_id": 0,
            **dict(extra or {}),
        }
        _atomic_write_json(project_dir / "project.json", metadata)
        memory_path = project_dir / "memory.md"
        if not memory_path.exists():
            _atomic_write_text(
                memory_path,
                f"# Project Memory: {metadata['name']}\n\n"
                "## Current State\n\nDurable current state will be maintained here.\n\n"
                "## Locked Decisions\n\n## Requirements and Constraints\n\n"
                "## Known Issues\n\n## Important Files and Assets\n\n"
                "## Pending Work\n\n## Historical / Superseded\n\n",
            )
        facts_path = project_dir / "facts.json"
        if not facts_path.exists():
            _atomic_write_json(facts_path, {"facts": [], "updated_at": _utc_now()})
        return metadata

    def _pin_links_for_export(self, slug: str, path: Path) -> None:
        """Each link into another project gets the passage it shows now, as a pinned copy."""
        from systems import project_information as info
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        changed = False
        for record in records if isinstance(records, list) else []:
            if not isinstance(record, dict) or "excerpt" in record or record.get("target") in (None, "", slug):
                continue
            try:
                excerpt = info.reference_content(self, record)
            except Exception:
                continue  # already gone here: nothing to keep
            if excerpt:
                record.update(excerpt=excerpt, revision=hashlib.sha256(excerpt.encode()).hexdigest(),
                              pinned_for_export=True)
                changed = True
        if changed:
            path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _repoint_self_links(path: Path, old_slug: str, slug: str, project_id: str) -> None:
        """An imported project's live links to its own files and facts point at the copy, not the project it was
        exported from (bug hunt 2026-12-13: editing the copy's note left its reference reading the original's).
        Links into other projects, and pinned passages, are kept as they are."""
        if not old_slug:
            return
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        changed = False
        for record in records if isinstance(records, list) else []:
            if isinstance(record, dict) and record.get("target") == old_slug and "excerpt" not in record:
                record.update(target=slug, target_id=project_id)
                record.pop("target_created", None)
                changed = True
        if changed:
            _atomic_write_json(path, records)

    def import_project_from_removable(
        self,
        roots: list[Path] | tuple[Path, ...],
        *,
        selection: str | None = None,
    ) -> dict:
        """Copy one removable-drive project into Bemo, verify it, and open it."""
        candidates = self.discover_project_candidates(roots)
        if not candidates:
            return {"ok": False, "reason": "no-project-candidates", "candidates": []}
        candidate, matches = self._select_project_candidate(candidates, selection)
        if candidate is None:
            reason = "selection-not-found" if selection and not matches else "multiple-candidates"
            return {
                "ok": False,
                "reason": reason,
                "candidate_count": len(matches if selection else candidates),
                "candidates": matches if selection else candidates,
            }

        source = Path(candidate["path"])
        is_bundle = bool(candidate.get("bemo_bundle"))
        source_manifest_ok = self._validate_export_manifest(source) if is_bundle else None
        if source_manifest_ok is False:
            return {"ok": False, "reason": "source-manifest-invalid", "candidate": candidate}

        imported_name = str(candidate.get("name") or source.name or "Imported Project").strip()
        slug = self._next_project_slug(imported_name)
        final_dir = self._project_dir(slug)
        stage = self.import_staging_root / f"{slug}-{uuid.uuid4().hex}.partial"
        shutil.rmtree(stage, ignore_errors=True)
        existing_git = False
        published = False
        try:
            if is_bundle:
                result = self._copytree_verified(source, stage)
                if not result["verified"]:
                    raise RuntimeError("copy-verification-failed")
                workspace = stage / "workspace"
                existing_git = (workspace / ".git").exists()
                for stale in ("index.sqlite3", "index.sqlite3-wal", "index.sqlite3-shm"):
                    try:
                        (stage / stale).unlink()
                    except FileNotFoundError:
                        pass
                try:
                    metadata = json.loads((stage / "project.json").read_text(encoding="utf-8"))
                    if not isinstance(metadata, dict):
                        metadata = {}
                except (OSError, ValueError, TypeError):
                    metadata = {}
                old_slug = str(metadata.get("slug") or "")
                # Its own ID, unless a project here has it already (the one it was exported from): two projects
                # with one ID would take each other's links.
                taken = {self._read_metadata(row["slug"]).get("project_id") for row in self.list_projects()}
                if not metadata.get("project_id") or metadata["project_id"] in taken:
                    metadata["project_id"] = uuid.uuid4().hex
                self._repoint_self_links(stage / "links.json", old_slug, slug, metadata["project_id"])
                metadata.update({
                    "name": imported_name,
                    "slug": slug,
                    "updated_at": _utc_now(),
                    "last_opened_at": _utc_now(),
                    "imported_at": _utc_now(),
                    "import_source": str(source),
                    "import_verified": True,
                    "imported_bemo_bundle": True,
                    "chat_import_key": uuid.uuid4().hex,
                    "project_summary_last_message_id": 0,
                    "git_made_by_bemo": False,  # set when BMO starts its git; never taken from the stick
                })
                metadata.setdefault("created_at", _utc_now())
                # Imported notes cover the source archive, whose message IDs do not exist locally.
                from systems import compaction, handoff
                if (stage / compaction.NOTES_FILE).is_file():
                    notes, _ = compaction.load_notes(stage)
                    wall = compaction.load_wall(stage)
                    compaction.save_notes(stage, notes, 0, {**wall, "through": 0} if wall else None)
                (stage / handoff.HANDOFF_FILE).unlink(missing_ok=True)
                self._write_new_project_scaffold(stage, name=imported_name, slug=slug, extra=metadata)
            else:
                stage.mkdir(parents=True, exist_ok=False)
                workspace = stage / "workspace"
                result = self._copytree_verified(source, workspace)
                if not result["verified"]:
                    raise RuntimeError("copy-verification-failed")
                existing_git = (workspace / ".git").exists()
                metadata = self._write_new_project_scaffold(
                    stage,
                    name=imported_name,
                    slug=slug,
                    extra={
                        "imported_at": _utc_now(),
                        "import_source": str(source),
                        "import_verified": True,
                        "imported_bemo_bundle": False,
                        "git_made_by_bemo": False,  # set when BMO starts its git
                    },
                )

            os.replace(stage, final_dir)
            published = True
            if self.auto_git:
                self.ensure_git(slug)
                # Preserve an imported repository's exact commit history. Only a
                # folder without Git gets Bemo's initial snapshot.
                if not existing_git:
                    self.snapshot("Initial imported project", slug=slug)
            self.index_project(slug, force=True)
            metadata = self._read_metadata(slug)
            previous_slug = self._active_slug
            self._active_slug = slug
            try:
                self._save_state()
            except Exception:
                self._active_slug = previous_slug
                raise
            return {
                "ok": True,
                "slug": slug,
                "name": metadata.get("name", imported_name),
                "source": str(source),
                "verified": True,
                "file_count": int(result.get("file_count") or 0),
                "bytes": int(result.get("bytes") or 0),
                "preserved_git": existing_git,
                "bemo_bundle": is_bundle,
                "source_manifest_verified": source_manifest_ok is True,
            }
        except Exception as exc:
            shutil.rmtree(stage, ignore_errors=True)
            if published:
                self._last_index_time.pop(slug, None)
                shutil.rmtree(final_dir, ignore_errors=True)
            return {"ok": False, "reason": str(exc) or "project-import-failed", "candidate": candidate}

    @staticmethod
    def _unique_import_path(path: Path) -> Path:
        if not path.exists():
            return path
        stem, suffix = path.stem, path.suffix
        counter = 2
        while True:
            candidate = path.with_name(f"{stem} (imported {counter}){suffix}")
            if not candidate.exists():
                return candidate
            counter += 1

    @staticmethod
    def _import_copies(path: Path) -> list[Path]:
        """The file at `path` and the "(imported N)" copies beside it that earlier imports made."""
        try:
            pattern = re.compile(re.escape(path.stem) + r" \(imported \d+\)" + re.escape(path.suffix))
            found = [path] if path.is_file() else []
            return found + sorted(item for item in path.parent.iterdir() if item.is_file() and pattern.fullmatch(item.name))
        except OSError:
            return []

    def import_files_from_removable(
        self,
        roots: list[Path] | tuple[Path, ...],
        *,
        slug: str | None = None,
    ) -> dict:
        """Merge removable-drive files into an existing project without overwrites."""
        slug = slug or self._active_slug
        if not slug or not self._project_dir(slug).is_dir():
            return {"ok": False, "reason": "no-active-project"}
        workspace = self._workspace(slug)
        workspace.mkdir(parents=True, exist_ok=True)
        imported = duplicates = collisions = errors = skipped_symlinks = 0
        imported_bytes = 0
        imported_names: list[str] = []  # so BMO can say which (live 2026-10-23 a brain guessed them)
        readable_root_found = False

        skip_labels = set(self._PROJECT_IMPORT_SKIP_NAMES) | {"bemo exports", "bemo export"}

        def copy_file(source_file: Path, destination: Path) -> None:
            nonlocal imported, duplicates, collisions, errors, imported_bytes, skipped_symlinks
            try:
                if source_file.is_symlink():
                    skipped_symlinks += 1
                    return
                if destination.exists():
                    digest = _sha256(source_file)
                    # The same file imported again matches the copy an earlier import made beside it: a duplicate,
                    # not "settings (imported 3).txt" (bug hunt 2026-12-13).
                    if any(_sha256(earlier) == digest for earlier in self._import_copies(destination)):
                        duplicates += 1
                        return
                    if destination.is_dir():
                        destination = destination.with_name(source_file.name)
                    destination = self._unique_import_path(destination)
                    collisions += 1
                destination.parent.mkdir(parents=True, exist_ok=True)
                partial = destination.with_name(destination.name + f".bemo-partial-{uuid.uuid4().hex}")
                try:
                    shutil.copy2(source_file, partial)
                    if _sha256(source_file) != _sha256(partial):
                        errors += 1
                        return
                    os.replace(partial, destination)
                finally:
                    partial.unlink(missing_ok=True)  # a copy that failed part way leaves nothing behind
                imported += 1
                imported_names.append(destination.relative_to(workspace).as_posix())
                try:
                    imported_bytes += int(destination.stat().st_size)
                except OSError:
                    pass
            except Exception:
                errors += 1

        def copy_tree(source_dir: Path, dest_dir: Path) -> None:
            nonlocal collisions, errors
            try:
                if dest_dir.exists() and dest_dir.is_file():
                    dest_dir = self._unique_import_path(dest_dir)
                    collisions += 1
                dest_dir.mkdir(parents=True, exist_ok=True)
                children = sorted(source_dir.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                errors += 1
                return
            for source_path in children:
                if source_path.name == ".git":
                    continue
                if source_path.name.startswith(".") and source_path.name != ".env":
                    continue
                destination = dest_dir / source_path.name
                if source_path.is_dir() and not source_path.is_symlink():
                    copy_tree(source_path, destination)
                elif source_path.is_file() or source_path.is_symlink():
                    copy_file(source_path, destination)

        for raw_root in roots:
            try:
                root = Path(raw_root).expanduser().resolve()
            except OSError:
                continue
            if not root.is_dir() or not os.access(root, os.R_OK):
                continue
            readable_root_found = True
            try:
                visible = [
                    child for child in sorted(root.iterdir(), key=lambda p: p.name.lower())
                    if not child.name.startswith(".")
                    and self._normalized_label(child.name) not in skip_labels
                ]
            except OSError:
                errors += 1  # a drive that can't be listed isn't an empty one (bug hunt 2026-12-13)
                continue
            dirs = [item for item in visible if item.is_dir()]
            files = [item for item in visible if item.is_file() or item.is_symlink()]
            # A single wrapper directory is treated as "the files on this USB"
            # and its contents land at the project root rather than adding an
            # unnecessary wrapper folder.
            if len(dirs) == 1 and not files:
                wrapper = dirs[0]
                try:
                    children = [child for child in sorted(wrapper.iterdir(), key=lambda p: p.name.lower()) if child.name != ".git"]
                except OSError:
                    errors += 1
                    continue
                for child in children:
                    if child.is_dir() and not child.is_symlink():
                        copy_tree(child, workspace / child.name)
                    else:
                        copy_file(child, workspace / child.name)
            else:
                for item in visible:
                    if item.is_dir() and not item.is_symlink():
                        copy_tree(item, workspace / item.name)
                    else:
                        copy_file(item, workspace / item.name)

        if not readable_root_found:
            return {"ok": False, "reason": "no-removable-drive"}
        self.index_project(slug, force=True)
        return {
            "ok": errors == 0,
            "reason": "partial-errors" if errors else "",
            "project_slug": slug,
            "imported_count": imported,
            "duplicate_count": duplicates,
            "collision_count": collisions,
            "error_count": errors,
            "skipped_symlink_count": skipped_symlinks,
            "bytes": imported_bytes,
            "imported_files": imported_names[:200],
        }

    # ------------------------------------------------------------------
    # Verified selected file/folder export to removable media
    # ------------------------------------------------------------------
    @staticmethod
    def _unique_export_path(path: Path) -> Path:
        if not path.exists():
            return path
        if path.is_dir():
            stem, suffix = path.name, ""
        else:
            stem, suffix = path.stem, path.suffix
        counter = 2
        while True:
            name = f"{stem} (exported {counter}){suffix}"
            candidate = path.with_name(name)
            if not candidate.exists():
                return candidate
            counter += 1

    def _resolve_workspace_export_selector(self, slug: str, selector: str) -> dict:
        workspace = self._workspace(slug).resolve()
        raw = str(selector or "").strip().strip('"').strip("'")
        if not raw:
            return {"ok": False, "reason": "empty-selector", "matches": []}
        requested = Path(raw).expanduser()
        if requested.is_absolute() or ".." in requested.parts:
            return {"ok": False, "reason": "outside-project", "matches": []}

        direct = (workspace / requested).resolve()
        try:
            direct.relative_to(workspace)
        except ValueError:
            return {"ok": False, "reason": "outside-project", "matches": []}
        if direct.exists() and direct.name != ".git" and ".git" not in direct.relative_to(workspace).parts:
            return {"ok": True, "path": direct, "relative": direct.relative_to(workspace).as_posix()}

        wanted_text = raw.replace("\\", "/").strip("/").lower()
        wanted_name = Path(wanted_text).name
        wanted_norm = self._normalized_label(wanted_name)
        exact_rel: list[Path] = []
        exact_name: list[Path] = []
        normalized_name: list[Path] = []
        try:
            paths = sorted(workspace.rglob("*"), key=lambda q: q.relative_to(workspace).as_posix().lower())
        except OSError:
            paths = []
        for candidate in paths:
            try:
                rel = candidate.relative_to(workspace)
            except ValueError:
                continue
            if ".git" in rel.parts or candidate.name.startswith(".bemo-partial-"):
                continue
            rel_text = rel.as_posix().lower()
            if rel_text == wanted_text:
                exact_rel.append(candidate)
            elif candidate.name.lower() == wanted_name:
                exact_name.append(candidate)
            elif wanted_norm and self._normalized_label(candidate.name) == wanted_norm:
                normalized_name.append(candidate)
        # A path with a folder in it means that file: "final/report.txt" never falls back to draft/report.txt
        # (bug hunt 2026-12-13). A bare name may still match by name.
        matches = exact_rel if "/" in wanted_text else (exact_rel or exact_name or normalized_name)
        if len(matches) == 1:
            chosen = matches[0].resolve()
            return {"ok": True, "path": chosen, "relative": chosen.relative_to(workspace).as_posix()}
        if len(matches) > 1:
            return {
                "ok": False,
                "reason": "multiple-matches",
                "matches": [item.relative_to(workspace).as_posix() for item in matches[:12]],
            }
        return {"ok": False, "reason": "not-found", "matches": []}

    @staticmethod
    def _tree_has_symlink(root: Path) -> bool:
        if root.is_symlink():
            return True
        try:
            return any(path.is_symlink() for path in root.rglob("*"))
        except OSError:
            return True

    def export_project_items_to_removable(
        self,
        selectors: list[str] | tuple[str, ...],
        *,
        slug: str | None = None,
        roots: list[Path] | tuple[Path, ...] | None = None,
    ) -> dict:
        """Copy selected active-project files/folders to USB and verify every byte.

        Sources are always inside the active project workspace. Originals are never
        moved or modified. Existing identical destinations are skipped; different
        name collisions get a unique ``(exported N)`` destination.
        """
        slug = slug or self._active_slug
        if not slug or not self._project_dir(slug).is_dir():
            return {"ok": False, "reason": "no-active-project"}
        selectors = [str(item).strip() for item in selectors if str(item).strip()]
        if not selectors:
            return {"ok": False, "reason": "no-selection", "matches": []}

        if roots is None:
            drives = self.removable_drives()
        else:
            drives = []
            for raw in roots:
                try:
                    path = Path(raw).expanduser().resolve()
                except OSError:
                    continue
                if path.is_dir() and os.access(path, os.W_OK):
                    drives.append(path)
        if not drives:
            return {"ok": False, "reason": "no-removable-drive"}
        drive = drives[0]
        export_root = drive / "Bemo Files"
        export_root.mkdir(parents=True, exist_ok=True)

        resolved: list[dict] = []
        unresolved: list[dict] = []
        seen_sources: set[str] = set()
        for selector in selectors:
            match = self._resolve_workspace_export_selector(slug, selector)
            if not match.get("ok"):
                unresolved.append({"selector": selector, **match})
                continue
            source = Path(match["path"])
            key = str(source)
            if key in seen_sources:
                continue
            seen_sources.add(key)
            resolved.append({"selector": selector, "source": source, "relative": str(match["relative"])})

        if unresolved:
            # Deterministic export is all-or-nothing with respect to selection
            # resolution: never silently export only part of what the user named.
            return {
                "ok": False,
                "reason": "selection-error",
                "unresolved": unresolved,
                "resolved_count": len(resolved),
            }
        if not resolved:
            return {"ok": False, "reason": "no-selection"}

        exported: list[dict] = []
        duplicates = collisions = total_files = total_bytes = 0
        for item in resolved:
            source = item["source"]
            if source.is_symlink() or (source.is_dir() and self._tree_has_symlink(source)):
                return {
                    "ok": False,
                    "reason": "symlink-not-supported",
                    "source": item["relative"],
                    "exported": exported,
                }
            destination = export_root / source.name
            duplicate = False
            if destination.exists():
                try:
                    if source.is_file() and destination.is_file():
                        duplicate = _sha256(source) == _sha256(destination)
                    elif source.is_dir() and destination.is_dir():
                        src_manifest, src_bytes = self._tree_manifest(source)
                        dst_manifest, dst_bytes = self._tree_manifest(destination)
                        duplicate = src_manifest == dst_manifest and src_bytes == dst_bytes
                except OSError:
                    duplicate = False
                if duplicate:
                    duplicates += 1
                    exported.append({
                        "source": item["relative"],
                        "destination": str(destination),
                        "verified": True,
                        "duplicate": True,
                    })
                    continue
                destination = self._unique_export_path(destination)
                collisions += 1

            token = uuid.uuid4().hex
            if source.is_file():
                partial = destination.with_name(destination.name + f".bemo-partial-{token}")
                try:
                    shutil.copy2(source, partial)
                    source_hash = _sha256(source)
                    dest_hash = _sha256(partial)
                    if source_hash != dest_hash:
                        partial.unlink(missing_ok=True)
                        return {"ok": False, "reason": "verification-failed", "source": item["relative"], "exported": exported}
                    os.replace(partial, destination)
                    size = int(source.stat().st_size)
                    total_files += 1
                    total_bytes += size
                    exported.append({
                        "source": item["relative"],
                        "destination": str(destination),
                        "verified": True,
                        "duplicate": False,
                        "sha256": source_hash,
                        "files": 1,
                        "bytes": size,
                    })
                finally:
                    try:
                        partial.unlink()
                    except FileNotFoundError:
                        pass
            elif source.is_dir():
                partial = destination.with_name(destination.name + f".bemo-partial-{token}")
                shutil.rmtree(partial, ignore_errors=True)
                try:
                    before, source_bytes = self._tree_manifest(source)
                    shutil.copytree(source, partial, symlinks=False)
                    after, copied_bytes = self._tree_manifest(partial)
                    if before != after or source_bytes != copied_bytes:
                        shutil.rmtree(partial, ignore_errors=True)
                        return {"ok": False, "reason": "verification-failed", "source": item["relative"], "exported": exported}
                    os.replace(partial, destination)
                    total_files += sum(value != "DIR" for value in before.values())
                    total_bytes += source_bytes
                    exported.append({
                        "source": item["relative"],
                        "destination": str(destination),
                        "verified": True,
                        "duplicate": False,
                        "files": sum(value != "DIR" for value in before.values()),
                        "bytes": source_bytes,
                    })
                finally:
                    shutil.rmtree(partial, ignore_errors=True)
            else:
                return {"ok": False, "reason": "unsupported-source", "source": item["relative"], "exported": exported}

        return {
            "ok": True,
            "project_slug": slug,
            "drive": str(drive),
            "export_root": str(export_root),
            "exported": exported,
            "selection_count": len(resolved),
            "new_export_count": len([item for item in exported if not item.get("duplicate")]),
            "duplicate_count": duplicates,
            "collision_count": collisions,
            "file_count": total_files,
            "bytes": total_bytes,
        }

    # ------------------------------------------------------------------
    # Removable-drive export with verification
    # ------------------------------------------------------------------
    def removable_drives(self) -> list[Path]:
        if self.export_root_override:
            self.export_root_override.mkdir(parents=True, exist_ok=True)
            return [self.export_root_override]

        found: list[Path] = []
        if os.name == "nt":
            DRIVE_REMOVABLE = 2
            for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
                root = f"{letter}:\\"
                try:
                    if ctypes.windll.kernel32.GetDriveTypeW(root) == DRIVE_REMOVABLE:
                        found.append(Path(root))
                except Exception:
                    continue
        elif sys.platform == "darwin":
            volumes = Path("/Volumes")
            if volumes.exists():
                for child in volumes.iterdir():
                    if child.is_dir():
                        found.append(child)
        elif psutil is not None:
            try:
                for part in psutil.disk_partitions(all=False):
                    mount = Path(part.mountpoint)
                    text = str(mount)
                    if text.startswith("/media/") or text.startswith("/run/media/"):
                        found.append(mount)
            except Exception:
                pass

        # Preserve order while removing aliases/duplicates.
        unique = []
        seen = set()
        for path in found:
            try:
                key = str(path.resolve())
            except OSError:
                key = str(path)
            if key not in seen and path.exists() and os.access(path, os.W_OK):
                seen.add(key)
                unique.append(path)
        return unique

    @staticmethod
    def _export_ignore(project_dir: Path, include_git: bool):
        ignored_names = {"index.sqlite3", "index.sqlite3-wal", "index.sqlite3-shm", "conversation.imported.jsonl"}

        def ignore(directory: str, names: list[str]):
            ignored = set()
            if Path(directory) == project_dir:
                ignored = ignored_names.intersection(names)
                ignored.update(name for name in names if name.startswith(".bemo-drop-"))
            if not include_git and ".git" in names:
                ignored.add(".git")
            return ignored

        return ignore

    @staticmethod
    def _write_manifest(root: Path) -> tuple[Path, dict[str, str]]:
        manifest = root / "SHA256SUMS.txt"
        hashes = {}
        for path in sorted(root.rglob("*")):
            if path != manifest and path.is_file():
                rel = path.relative_to(root).as_posix()
                hashes[rel] = _sha256(path)
        _atomic_write_text(
            manifest,
            "".join(f"{digest}  {rel}\n" for rel, digest in hashes.items()),
        )
        return manifest, hashes

    @staticmethod
    def _verify_hashes(root: Path, hashes: dict[str, str]) -> bool:
        return all((root / rel).is_file() and _sha256(root / rel) == digest for rel, digest in hashes.items())

    def export_active_project(self, conversation: list[dict] | None = None) -> dict:
        """The open project to a removable drive, verified. `conversation`: the project's talk not yet in its running
        notes, which lives in BMO's own database, so it goes along as conversation.jsonl; and a link into another
        project keeps the passage it showed, since that project doesn't go along (review 2026-12-12: both were lost
        in another BMO)."""
        slug = self._active_slug
        if not slug:
            return {"ok": False, "reason": "no-active-project"}
        drives = self.removable_drives()
        if not drives:
            return {"ok": False, "reason": "no-removable-drive"}

        self.index_project(slug, force=True)
        snapshot = self.snapshot(
            f"Export snapshot {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            slug=slug,
        ) if self.auto_git else {"ok": True, "committed": False}

        drive = drives[0]
        exports_root = drive / "Bemo Exports"
        exports_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        base_name = f"{slug}_{stamp}"
        final = exports_root / base_name
        partial = exports_root / (base_name + ".partial")
        if partial.exists():
            shutil.rmtree(partial)

        project_dir = self._project_dir(slug)
        shutil.copytree(
            project_dir,
            partial,
            symlinks=False,
            ignore=self._export_ignore(project_dir, self.export_include_git),
        )
        if conversation:
            lines = [json.dumps({"role": m.get("role"), "content": m.get("content"), "created_at": m.get("created_at")},
                                ensure_ascii=False) for m in conversation if m.get("role") in ("user", "assistant")]
            (partial / "conversation.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self._pin_links_for_export(slug, partial / "links.json")
        _, hashes = self._write_manifest(partial)
        if not self._verify_hashes(partial, hashes):
            shutil.rmtree(partial, ignore_errors=True)
            return {"ok": False, "reason": "verification-failed"}
        os.replace(partial, final)

        zip_path = None
        if self.export_create_zip:
            zip_path = Path(shutil.make_archive(str(final), "zip", root_dir=final))
            # Write a checksum next to the ZIP so corruption after copying is visible.
            _atomic_write_text(
                zip_path.with_suffix(zip_path.suffix + ".sha256"),
                f"{_sha256(zip_path)}  {zip_path.name}\n",
            )

        return {
            "ok": True,
            "drive": str(drive),
            "folder": str(final),
            "zip": str(zip_path) if zip_path else None,
            "files": len(hashes),
            "git_snapshot": snapshot,
        }
