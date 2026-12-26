"""BMO Lite's own folder on Windows (2026-12-23) and what his installer fetches into it. It's all one folder,
%LOCALAPPDATA%\\BMO: his code ("bemo", a copy from GitHub), his Python ("python"), llama.cpp and the Lite brain
("engines"), and the programs he uses ("tools": ffmpeg for music, mpv for movies, Dolphin for games, git and uv for
updates, OpenSSH to check an update's signature, 7-Zip's unpacker). His voice goes in his data folder, as on Linux.
Each download is pinned to one version, its size and its SHA-256, and checked before it's used; one that stopped part
way goes on from where it stopped. installer/windows_setup.py installs with this, and BMO's own downloader
(systems/downloads.py) fetches a piece again when it's missing. Standard library only: the installer runs it before
BMO's packages are in."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
HOME = CODE.parent   # %LOCALAPPDATA%\BMO
ENGINES, TOOLS, DOWNLOADS = HOME / "engines", HOME / "tools", HOME / "downloads"
TOOL_FOLDERS = (TOOLS / "ffmpeg" / "bin", TOOLS / "mpv", TOOLS / "dolphin", TOOLS / "git" / "cmd", TOOLS / "uv")
SEVEN_ZIP = TOOLS / "7zr.exe"
SSH_KEYGEN = TOOLS / "openssh" / "ssh-keygen.exe"   # checks release signatures: MinGit has none
RECORD = HOME / "installed.json"   # each piece's SHA-256 once it's in place, so a check needn't read 6 GB again
CHUNK = 1 << 20
VOICE = "en_US-bemo-best-v3.onnx"


def data_root() -> Path:
    """config.DATA_ROOT, worked out the same way: this runs before config's packages are in."""
    return Path(os.environ.get("BEMO_DATA_DIR", str(Path.home() / ".bemo"))).expanduser()


def hugging_face_home(home: Path | None = None) -> Path | None:
    """Where Whisper's model goes: in BMO's folder, so uninstalling leaves nothing outside it (the Windows test,
    2026-12-24: it went in %USERPROFILE%\\.cache\\huggingface). None where Hugging Face's own place has it already
    and his doesn't, from a BMO before this: it's used there, so he can still hear with no internet."""
    ours = DOWNLOADS / "huggingface"
    if ours.exists() or not (Path(home or Path.home()) / ".cache" / "huggingface").exists():
        return ours
    return None


def tool_path(path: str, folders=TOOL_FOLDERS) -> str:
    """PATH with BMO's own tools first, each once."""
    have = path.split(os.pathsep) if path else []
    mine = [str(folder) for folder in folders if Path(folder).is_dir() and str(folder) not in have]
    return os.pathsep.join(mine + have)


class DownloadError(RuntimeError):
    pass


@dataclass(frozen=True)
class Piece:
    name: str
    what: str           # for the installer's lines: "llama.cpp (the brain's engine)"
    url: str
    size: int
    sha256: str
    place: Path         # the file itself, or the folder an archive is unpacked into
    unpack: str = ""    # "zip" or "7z"; "" for a file used as it is
    inside: str = ""    # the archive's own top folder, left out

    @property
    def file_name(self) -> str:
        return self.url.rsplit("/", 1)[-1]


GITHUB = "https://github.com"


def pieces() -> dict[str, Piece]:
    """Everything his installer fetches, in the order it does. Changing a version means a new URL, size and SHA-256
    here (each from its publisher, checked against the file); the installer and the updater replace it then."""
    voice = data_root() / "voice" / "piper"
    found = [
        Piece("uv", "uv (installs BMO's Python and packages)",
              f"{GITHUB}/astral-sh/uv/releases/download/0.13.13/uv-x86_64-pc-windows-msvc.zip", 15_732_878,
              "b656d0fee47bfac6d2656743c74131b248aaadcfa7359fa0b0c05b07d8ed576a", TOOLS / "uv", "zip"),
        Piece("git", "git (for BMO's updates)",
              f"{GITHUB}/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip",
              52_686_313, "e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28", TOOLS / "git", "zip"),
        Piece("openssh", "OpenSSH (checks that an update really is BMO's)",
              f"{GITHUB}/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64.zip", 6_021_393,
              "b67ff8becd203502190ec42ac7787c24c2cd3325ed7700485fe7a1c83d2a7957", TOOLS / "openssh", "zip",
              "OpenSSH-Win64"),
        Piece("7zr", "7-Zip's unpacker", f"{GITHUB}/ip7z/7zip/releases/download/26.06/7zr.exe", 600_064,
              "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc", SEVEN_ZIP),
        Piece("engine", "llama.cpp (the brain's engine)",
              f"{GITHUB}/ggml-org/llama.cpp/releases/download/b13681/llama-b13681-bin-win-cpu-x64.zip", 27_768_959,
              "786bab26212902096b83a302f2cc6b80e45ebde00129965084f0624902338d33", ENGINES / "llama.cpp", "zip"),
        Piece("ffmpeg", "ffmpeg (music and sounds)",
              f"{GITHUB}/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip", 119_467_219,
              "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd", TOOLS / "ffmpeg", "zip",
              "ffmpeg-9.1-essentials_build"),
        Piece("mpv", "mpv (movies)", f"{GITHUB}/shinchiro/mpv-winbuild-cmake/releases/download/20261210/"
              "mpv-x86_64-20261210-git-afd386480c.7z", 34_578_079,
              "f91b579ecbbf620c7dcd4de100e5a79589fb5ea224e9d2e95c78c792d5eea63a", TOOLS / "mpv", "7z"),
        # Dolphin publishes no checksum: this is the SHA-256 of the file downloaded from dl.dolphin-emu.org.
        Piece("dolphin", "Dolphin (games)", "https://dl.dolphin-emu.org/releases/2609a/dolphin-2609a-x64.7z",
              20_037_671, "bbfd13bf9e6d2a4164a15c392b1f32a9b18150e5136746b388704608fbb60f76", TOOLS / "dolphin", "7z",
              "Dolphin-x64"),
        # ES-DE publishes an MD5 in its release list (latest_release.json): this is the SHA-256 of the file downloaded
        # from packages.es-de.org and checked against that.
        Piece("esde", "ES-DE (the game library)",
              "https://packages.es-de.org/release/3.5.0/ES-DE_3.5.0-x64_Portable.zip", 163_934_062,
              "0231edd066a36a9d22d280631cda6b6c1b2afa6dca699bef20e4956a624b7801", TOOLS / "es-de", "zip", "ES-DE"),
        Piece("voice-config", "BMO's voice (its settings)",
              f"{GITHUB}/TechWizardForever/BMO/releases/download/voice-1/{VOICE}.json", 5_036,
              "7f148fbd2f9ec7af2bb464af3229fed50acb51038d2769b0b802e98826a5b4ae", voice / f"{VOICE}.json"),
        Piece("voice", "BMO's voice", f"{GITHUB}/TechWizardForever/BMO/releases/download/voice-1/{VOICE}",
              63_516_051, "897c58bff4fdd726cd1d465bbc22caa3acca9e82b7b666bedb9d38bd2da5921f", voice / VOICE),
        # NVIDIA's own file at one commit of its page, so the file can't change under the checksum.
        Piece("brain", "the Lite brain (Nemotron 3.5 Bolt)",
              "https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Bolt-E4B-4GB/resolve/"
              "f42033d1f1cbbb6c01610ee05d33644e7a611f49/Nemotron-3.5-Bolt-E4B-Q4_K_M.gguf", 6_180_446_624,
              "813360d24b7a366bd376f6ad479d4064d33c00568a9ca69eee514832f31f6514",
              ENGINES / "models" / "nemotron-3.5-bolt-e4b" / "Nemotron-3.5-Bolt-E4B-Q4_K_M.gguf"),
    ]
    return {piece.name: piece for piece in found}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _record() -> dict:
    try:
        saved = json.loads(RECORD.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _note(name: str, sha256: str | None) -> None:
    saved = _record()
    if sha256:
        saved[name] = sha256
    else:
        saved.pop(name, None)
    RECORD.parent.mkdir(parents=True, exist_ok=True)
    part = RECORD.with_name(RECORD.name + ".part")
    part.write_text(json.dumps(saved, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(part, RECORD)


def installed(piece: Piece) -> bool:
    """In its place, from this version's download."""
    if _record().get(piece.name) != piece.sha256:
        return False
    if piece.unpack:
        return piece.place.is_dir() and any(piece.place.iterdir())
    return piece.place.is_file() and piece.place.stat().st_size == piece.size


def fetch(piece: Piece, target: Path, progress=None, opener=urllib.request.urlopen, tries: int = 3,
          sleep=time.sleep) -> Path:
    """The piece's file at target, downloaded (going on from target.part) and checked. Raises DownloadError when it
    doesn't match its SHA-256 or can't be downloaded. A try that brought more of the file doesn't count as one of the
    tries, and a file cut short keeps its .part, so the next run goes on from there."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_size == piece.size and sha256_of(target) == piece.sha256:
        return target
    part = target.with_name(target.name + ".part")
    failed = 0
    while True:
        before = part.stat().st_size if part.is_file() else 0
        try:
            _download(piece, part, progress, opener)
            break
        except (OSError, http.client.HTTPException) as exc:   # no connection, a reset, a timeout, a cut-short reply
            failed = 0 if part.is_file() and part.stat().st_size > before else failed
            failed += 1
            if failed >= tries:
                have = part.stat().st_size if part.is_file() else 0
                if have:   # kept: the next run goes on from here
                    raise DownloadError(f"{piece.what} stopped downloading at {have * 100 // piece.size}%") from exc
                raise DownloadError(f"{piece.what} didn't download: {exc}") from exc
            sleep(5 * failed)
    if part.stat().st_size != piece.size or sha256_of(part) != piece.sha256:
        part.unlink()
        raise DownloadError(f"{piece.what} didn't match its published checksum, so it wasn't used")
    os.replace(part, target)
    return target


def _download(piece: Piece, part: Path, progress, opener) -> None:
    have = part.stat().st_size if part.is_file() else 0
    if have > piece.size:
        part.unlink()
        have = 0
    if have == piece.size:
        return
    headers = {"User-Agent": "BMO-installer", **({"Range": f"bytes={have}-"} if have else {})}
    with opener(urllib.request.Request(piece.url, headers=headers), timeout=60) as reply:
        if have and getattr(reply, "status", 200) != 206:   # the server sent all of it again
            have = 0
        with open(part, "ab" if have else "wb") as out:
            while chunk := reply.read(CHUNK):
                out.write(chunk)
                have += len(chunk)
                if progress:
                    progress(piece, have)
    if have < piece.size:   # a closed connection reads as the end, with no error (the Windows test, 2026-12-24)
        raise CutShort(f"the reply ended at {have:,} of {piece.size:,} bytes")


class CutShort(ConnectionError):
    """The server's reply ended before the whole file came."""


def unpack(piece: Piece, archive: Path, run=subprocess.run) -> None:
    """The archive into the piece's folder, whole or not at all: unpacked beside it first, then swapped in."""
    piece.place.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{piece.place.name}-", dir=piece.place.parent))
    old = piece.place.with_name(piece.place.name + ".old")
    try:
        if piece.unpack == "zip":
            with zipfile.ZipFile(archive) as opened:
                opened.extractall(work)
        else:
            done = run([str(SEVEN_ZIP), "x", "-y", f"-o{work}", str(archive)], capture_output=True, text=True)
            if done.returncode != 0:
                raise DownloadError(f"{piece.what} didn't unpack: {(done.stderr or done.stdout)[-200:]}")
        top = work / piece.inside if piece.inside else work
        if not top.is_dir() or not any(top.iterdir()):
            raise DownloadError(f"{piece.what} wasn't in its download")
        shutil.rmtree(old, ignore_errors=True)
        if piece.place.exists():
            os.replace(piece.place, old)
        os.replace(top, piece.place)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)


def install(piece: Piece, progress=None, opener=urllib.request.urlopen, run=subprocess.run, tries: int = 3) -> bool:
    """The piece in its place unless it's there already: True when it was put in now."""
    if installed(piece):
        return False
    if piece.unpack:
        archive = fetch(piece, DOWNLOADS / piece.file_name, progress, opener, tries)
        unpack(piece, archive, run)
        archive.unlink()
    else:
        fetch(piece, piece.place, progress, opener, tries)
    _note(piece.name, piece.sha256)
    return True


def install_missing(skip=("brain",), install_one=None, log=None) -> list[str]:
    """Every piece not in at its pinned version, but those in `skip`; the names put in. For BMO's start on Windows
    (2026-12-23), with nothing of his running, so none is held open: what a release changed (a newer llama.cpp), or a
    download that failed before. Each is tried once; one that fails stays as it was, for the next start. The brain is
    BMO's own downloader's, which shows its progress."""
    install_one = install_one or (lambda piece: install(piece, tries=1))
    done = []
    for piece in pieces().values():
        if piece.name in skip or installed(piece):
            continue
        try:
            if install_one(piece):
                done.append(piece.name)
        except (DownloadError, OSError, zipfile.BadZipFile) as exc:   # no internet at sign-in: the next start tries
            if log:
                log(f"{piece.what} didn't install now: {exc}")
    return done


def remove(piece: Piece) -> None:
    _note(piece.name, None)
    if piece.place.is_dir():
        shutil.rmtree(piece.place, ignore_errors=True)
    elif piece.place.exists():
        piece.place.unlink()
