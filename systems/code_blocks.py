"""Coding writes programs as code blocks; BMO saves them (roadmap: "Coding saves code blocks itself").

Live 2026-10-18 the coder put a whole snake game inside one write tool call and
Ollama's tool parser failed after 82 s. Plain fenced code blocks don't have that
problem; this module finds which file each block is meant to be, checks the
name is safe, and leaves the writing to the caller (project workspace or
~/BMO-code), which asks before replacing an existing file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

EXTENSIONS = {
    "python": ".py", "py": ".py", "javascript": ".js", "js": ".js", "typescript": ".ts", "ts": ".ts",
    "html": ".html", "css": ".css", "bash": ".sh", "sh": ".sh", "shell": ".sh", "c": ".c", "cpp": ".cpp",
    "c++": ".cpp", "java": ".java", "rust": ".rs", "go": ".go", "json": ".json", "yaml": ".yaml", "yml": ".yaml",
    "arduino": ".ino", "ino": ".ino", "ini": ".ini", "toml": ".toml", "sql": ".sql", "lua": ".lua", "ruby": ".rb", "php": ".php", "markdown": ".md", "md": ".md",
}
MAX_BYTES = 400_000
_NAME = r"[\w.\-/]+\.[A-Za-z0-9]{1,8}"
# The closing fence may have junk after it: live 2026-10-19 Coding ended its block with
# "```<tool_call>", and a stricter pattern found no file at all.
_FENCE = re.compile(r"^```[ \t]*([^\n`]*)\n(.*?)^```[^\n]*$", re.S | re.M)
_OPEN = re.compile(r"^(?P<ticks>`{3,})[ \t]*(?P<info>[^\n`]*)$")


@dataclass(frozen=True)
class _Block:
    start: int  # where its opening fence starts in the text
    info: str
    body: str
    end: int = 0  # just after its closing fence


def _fence(line: str) -> tuple[int, str]:
    """(backticks it starts with, what follows them)."""
    ticks = len(line) - len(line.lstrip("`"))
    return ticks, line[ticks:].strip()


def _close(lines: list[str], n: int, size: int, bare_examples: bool):
    """(line of the fence that closes the block opened at line n, its body lines), or None when it never closes."""
    depth, body = 0, []
    for m in range(n + 1, len(lines)):
        line = lines[m]
        ticks, rest = _fence(line)
        if ticks >= 3 and size > 3 and ticks < size:
            body.append(line)  # a shorter fence inside a longer one is the block's own text
            continue
        if ticks >= 3 and rest and re.fullmatch(r"[\w+#.-]+", rest):
            depth += 1  # an example's opening fence, with its language
        elif ticks >= 3 and depth:
            depth -= 1  # the example's closing fence
        elif ticks >= size and not rest and bare_examples:
            # In a Markdown file a bare fence opens an example when the file's text just before it introduces one
            # ("Run it:"), the next fence is bare too (its closing one), and one more comes after that to close the
            # file; else it's the file's own closing fence ("# Tool" then a closing fence, then "Then run:").
            fences = [_fence(lines[k]) for k in range(m + 1, len(lines)) if _fence(lines[k])[0] >= 3][:2]
            said = next((lines[k].strip() for k in range(m - 1, n, -1) if lines[k].strip()), "")
            if len(fences) == 2 and not fences[0][1] and said.endswith(":"):
                depth += 1
            else:
                return m, body
        elif ticks >= size:
            return m, body
        body.append(line)
    return None


def _blocks(text: str) -> list[_Block]:
    """The fenced blocks, each whole. A block may hold fenced examples of its own (2026-12-13: a README with a
    ```bash example was saved cut off at it, and a ````markdown block wasn't found at all): inside a block, a fence with
    a language opens an example, a bare one closes the innermost, and only a fence as long as the block's own closes it.
    In a Markdown file a bare example fence counts too, unless the file then never closes. The closing fence may have
    junk after it (live 2026-10-19: "```<tool_call>")."""
    found, lines, at, i = [], text.split("\n"), [], 0
    for line in lines:
        at.append(i)
        i += len(line) + 1
    at.append(i)
    n = 0
    while n < len(lines):
        opened = _OPEN.match(lines[n])
        if not opened:
            n += 1
            continue
        info, size = opened["info"].strip(), len(opened["ticks"])
        markdown = (info.split()[:1] or [""])[0].lower() in ("markdown", "md") or (
            n > 0 and re.search(r"\.md\b", lines[n - 1], re.I))
        closed = (markdown and _close(lines, n, size, True)) or _close(lines, n, size, False)
        if not closed:
            break  # never closed: cut off, not a file
        m, body = closed
        found.append(_Block(at[n], info, "\n".join(body) + ("\n" if body else ""), min(len(text), at[m + 1])))
        n = m + 1
    return found


STRAY_TAGS = re.compile(r"</?tool_call>|<tool_\s*$")
_BEFORE = re.compile(rf"(?:^|\n)[ \t]*(?:[*_#>\-\s]*)(?:(?:file(?:name)?|path|save (?:as|to)|create)\s*[:=]\s*)?"
                     rf"[*_`\"']*(?P<name>{_NAME})[*_`\"']*\s*:?[ \t]*$", re.I)
_FIRST_LINE = re.compile(rf"^\s*(?:#|//|<!--|--|/\*)\s*(?:file(?:name)?\s*:\s*)?(?P<name>{_NAME})\s*(?:-->|\*/)?\s*$", re.I)
# "File: counter_app.py" as the block's own first line, not code (voice test 2026-12-13: it was saved as code, under a
# made-up name, and the program stopped at its first line).
# Only "File:" and "Filename:" (2026-12-13: a config block starting "path: data.csv" was saved as data.csv without that
# line).
_LABEL_LINE = re.compile(rf"^\s*file(?:name)?\s*:\s*[*_`\"']*(?P<name>[\w.\-/~]+\.[A-Za-z0-9]{{1,8}})[*_`\"']*\s*$", re.I)
# "File: my game.py" before a block: the whole name, spaces and all (2026-12-13: it was saved as game.py).
_FILE_LINE = re.compile(r"^[ \t]*[*_#>\-\s]*file(?:name)?\s*[:=]\s*[*_`\"']*(?P<name>[^\n*`\"']*?[^\s*`\"'/]\.[A-Za-z0-9]{1,8})"
                        r"[*_`\"']*\s*:?[ \t]*$", re.I)
# "Here's the fixed `app.py`:" (2026-12-13: a fix introduced this way was never saved). Only with a colon, and only for
# a block in the language the name says.
_ENDS_WITH_NAME = re.compile(rf"[`*](?P<name>{_NAME})[`*]+\s*:\s*$")


# Files are saved only when the owner asked for code to be written or changed. Live
# 2026-10-19 (headless bench of the same turn): "where's the file for the game?" made Coding
# write the whole game again, and BMO asked to replace the file in answer to a question.
_WANTS_FILES = re.compile(r"\b(write|make|build|create|generate|rewrite|redo|fix|change|update|add|edit|improve|"
                          r"refactor|modify|implement|save|convert|port|rename|remove|delete|put|give|insert|include|"
                          r"append|apply|replace|swap|move|split|merge|clean up|tidy up)\b"
                          r"|\b(?:do|try) (?:it|that|this|the (?:fix|change|changes|edit|edits))\b|\bgo ahead\b"
                          # Whisper heard "Bright a Python Program for a Snake Game." (live 2026-10-19)
                          r"|\b(?:a|an)\s+(?:[\w+#-]+\s+){0,3}(?:program|script|game|app|tool|function|class|module)\b",
                          re.I)
_QUESTION = re.compile(r"^\W*(?:(?:hey |okay |ok |so |and |also )?(?:bmo|bemo)\W+)?(?:hey |okay |ok |so |and |also )?"
                       r"(?:where|did|was|were|is|are|does|do (?:you|we|i|they)\b|why|how come|what did)\b", re.I)


# Asking for a program again makes a new one; only these words mean "change the one you made".
_CHANGES_EXISTING = re.compile(r"\b(fix|change|update|edit|improve|modify|add|remove|rename|refactor|rewrite|redo|"
                               r"replace|convert|port|overwrite|tweak|adjust)\b", re.I)


def changes_existing(request: str) -> bool:
    """'fix the snake game' replaces the file; 'write a snake game' again makes snake_game_2.py
    (live 2026-10-19: the repeat asked to overwrite the earlier game)."""
    return bool(_CHANGES_EXISTING.search(request or ""))


def wants_files(request: str) -> bool:
    """True when the request asks for code to be written or changed (not a question about it). Sentence by sentence:
    "Why does the Add button crash? Fix it." asks for a fix (2026-12-13: a question first hid it, and the fixed file
    was never saved)."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", str(request or ""))
    return any(_WANTS_FILES.search(s) and not _QUESTION.search(s) for s in sentences if s.strip())


@dataclass(frozen=True)
class CodeFile:
    path: str        # relative, forward slashes, e.g. "snake_game.py" or "src/app.js"; or a full path to check
    language: str
    content: str


def safe_relative(name: str) -> str | None:
    """A relative path inside the destination, or None (absolute, '..', odd characters)."""
    name = name.strip().strip("`'\"").replace("\\", "/")
    if not name or name.startswith(("/", "~")) or ":" in name:
        return None
    parts = PurePosixPath(name).parts
    if not parts or any(p in ("..", ".") or p.startswith(".") and len(parts) == 1 and p != ".gitignore" for p in parts):
        return None
    if not re.fullmatch(r"[\w.\-/ ]+", name) or len(name) > 120 or any(p != p.strip() for p in name.split("/")):
        return None
    return "/".join(parts)


def name_from_request(request: str, language: str) -> str:
    """'write a python program for a snake game' -> 'snake_game.py'."""
    ext = EXTENSIONS.get(language.lower(), ".txt")
    words = re.findall(r"[a-z0-9]+", request.lower())
    stop = {"write", "make", "build", "create", "generate", "me", "a", "an", "the", "for", "of", "that", "which",
            "python", "javascript", "program", "script", "code", "app", "simple", "small", "little", "please",
            "can", "you", "could", "would", "hey", "bemo", "bmo", "in", "with", "to", "and", "my", "new", "quick"}
    useful = [w for w in words if w not in stop][:3]
    return ("_".join(useful) or "program") + ext


def extract_files(text: str, request: str = "") -> list[CodeFile]:
    """The files Coding wrote in its answer, in order; unnamed snippets are left alone,
    except a single program when the owner asked for one."""
    found, unnamed = [], []
    for block in _blocks(text or ""):
        info, body = block.info, block.body
        language = info.split()[0].lower() if info else ""
        name = None
        title = re.search(rf"(?:title|file(?:name)?)\s*=\s*[\"']?({_NAME})", info) or (
            re.fullmatch(rf"\S+\s+({_NAME})", info))
        if title:
            name = title.group(1)
        if not name:
            before = text[max(0, block.start - 200):block.start].rstrip("\n")
            last_line = before.rsplit("\n", 1)[-1]
            hit = _FILE_LINE.match(last_line) or _BEFORE.search("\n" + last_line)
            if hit:
                name = hit.group("name").strip()
            else:
                ending = _ENDS_WITH_NAME.search(last_line)
                ext = PurePosixPath(ending.group("name")).suffix.lower() if ending else ""
                if ending and (not language or EXTENSIONS.get(language) == ext):
                    name = ending.group("name")
        if not name:
            first = body.split("\n", 1)[0]
            label = _LABEL_LINE.match(first)
            hit = _FIRST_LINE.match(first)
            if label:
                name = label.group("name")
                body = body.split("\n", 1)[1] if "\n" in body else ""
            elif hit:
                name = hit.group("name")
        if not language and name and "." in name:
            language = next((k for k, v in EXTENSIONS.items() if name.endswith(v)), "")
        if len(body.encode("utf-8")) > MAX_BYTES:
            continue
        path = safe_relative(name) if name else None
        if not path and name and name.strip("`'\"").startswith(("/", "~")):
            # A full path (coding benchmark 2026-12-12: "File: /home/bemo/task_manager.py" was dropped without a
            # word): kept, and the caller saves it only if it's inside the project, and says so if it isn't.
            path = name.strip("`'\"")
        if path:
            found.append(CodeFile(path, language, body if body.endswith("\n") else body + "\n"))
        elif not name and body.count("\n") >= 4:
            unnamed.append(CodeFile("", language, body if body.endswith("\n") else body + "\n"))
    asked_for_program = re.search(r"\b(write|make|build|create|generate|code)\b.*\b(program|script|game|app|tool|code)\b",
                                  request or "", re.I)
    if not found and len(unnamed) == 1 and asked_for_program:
        block = unnamed[0]
        found.append(CodeFile(name_from_request(request, block.language or "python"), block.language, block.content))
    # The same file written twice: the last version wins.
    latest = {}
    for item in found:
        latest[item.path] = item
    return list(latest.values())


def same_file_content(path, content: str) -> bool:
    payload = content.encode("utf-8")
    try:
        return path.is_file() and path.stat().st_size == len(payload) and path.read_bytes() == payload
    except OSError:
        return False


def platformio_bundle_paths(files: list[CodeFile], target) -> list[CodeFile]:
    """Keep a new PlatformIO revision in one directory, with its manifest name intact."""
    if len(files) < 2 or not any(item.path == "platformio.ini" for item in files):
        return files

    def matches(bundle):
        try:
            return all(same_file_content(target(item.path), item.content) for item in bundle)
        except ValueError:
            return False

    if matches(files):
        return files

    def in_folder(folder):
        return [CodeFile(f"{folder}/{item.path}", item.language, item.content) for item in files]

    try:
        revisions = {entry.name for entry in target(".").iterdir() if re.fullmatch(r"firmware_[0-9]+", entry.name)}
    except FileNotFoundError:
        return files
    for folder in sorted(revisions):
        bundle = in_folder(folder)
        if matches(bundle):
            return bundle

    # A pre-existing source can conflict even if the project has no manifest yet.
    if not any(target(item.path).exists() for item in files):
        return files
    number = 2
    while f"firmware_{number}" in revisions:
        number += 1
    return in_folder(f"firmware_{number}")


def alternative_name(path: str, exists) -> str:
    """'snake_game.py' -> 'snake_game_2.py' (the first free one)."""
    requested = PurePosixPath(path)
    n = 2
    while True:
        candidate = requested.with_name(f"{requested.stem}_{n}{requested.suffix}").as_posix()
        if not exists(candidate):
            return candidate
        n += 1


def versioned_destination(relative, content, target):
    """Return (name, already_saved) for a new file or a retry of any numbered revision."""
    original = target(relative)
    if same_file_content(original, content):
        return relative, True
    requested = PurePosixPath(relative)
    numbered = re.compile(re.escape(requested.stem) + r"_[0-9]+" + re.escape(requested.suffix))
    try:
        siblings = {entry.name for entry in target(requested.parent.as_posix()).iterdir()
                    if numbered.fullmatch(entry.name)}
    except FileNotFoundError:
        return relative, False
    for name in sorted(siblings):
        candidate = requested.with_name(name).as_posix()
        try:
            if same_file_content(target(candidate), content):
                return candidate, True
        except ValueError:
            continue
    if not original.exists():
        return relative, False
    return alternative_name(relative, lambda rel: PurePosixPath(rel).name in siblings), False
