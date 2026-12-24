"""Verified full-system Bemo backups to removable storage."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_text(path: Path, text: str) -> None:
    from systems import safe_files
    safe_files.write_text(path, text, errors="surrogateescape")


class FullBackupManager:
    MANIFEST = "SHA256SUMS.txt"
    SEAL = "SHA256SUMS.digest"
    REQUIRED_FILES = {"RESTORE_README.txt", "data/memory/conversation.sqlite3"}
    SEALED_FORMAT = "Manifest format: sealed SHA256SUMS.txt\n"

    def __init__(self, *, data_root: str | Path, app_root: str | Path, removable_provider):
        self.data_root = Path(data_root).expanduser()
        self.app_root = Path(app_root).resolve()
        self.removable_provider = removable_provider

    # Left out of a backup because BMO downloads or rebuilds them (2026-10-23: a backup to a USB stick was
    # heading for 4 GB and an hour, mostly the screensavers' Wine layer: 1.3 GB in 1,700 small files).
    REBUILT_OR_DOWNLOADED = {
        "install-cache",           # installer downloads
        "wine-screensavers",       # the screensavers' Windows layer: Wine makes it again on the first saver
        "cache",                   # shapes-menu pictures and the like, drawn again
        "source-upgrade-backups",  # copies of older BMO code kept by updates
        "python",                  # BMO's own Python (164 MB): installer/own_python.sh gets it again (2026-12-23)
    }

    def _data_copy_ignore(self, directory: str, names: list[str]):
        top = self.data_root
        here = Path(directory)
        if here == top:
            return self.REBUILT_OR_DOWNLOADED | {"runtime", "__pycache__", ".pytest_cache"}
        if here == top / "memory":
            return {"conversation.sqlite3", "conversation.sqlite3-wal", "conversation.sqlite3-shm"}
        if here.parent == top / "projects" and "project.json" in names:
            return {"index.sqlite3", "index.sqlite3-wal", "index.sqlite3-shm"}
        if here == top / "games":
            return {"roms", "artwork", "bin"}
        if here == top / "models":
            return {"gui"}
        if here == top / "engine":
            return {"saved-chats"}  # the brains' saved readings, 5 GB of them: made again as they read (2026-12-13)
        return set()

    @staticmethod
    def _app_copy_ignore(directory: str, names: list[str]):
        # Keep the complete Bemo source/config/policies/sprites/audio, but skip
        # machine-local caches, virtual environments, Git internals, and build
        # products that can be recreated. Model weights live outside this tree.
        ignored = set()
        for name in names:
            if name in {
                "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                ".git", ".venv", "venv", "env", "build", "dist",
                # The move to BMO's own Python (2026-12-23): the old folder kept a week (4 GB here), the one being built
                ".venv.system", ".venv.next", ".venv.own-python",
            }:
                ignored.add(name)
            if name.endswith(".pyc") or name.endswith(".pyo"):
                ignored.add(name)
        return ignored

    def _write_manifest(self, root: Path) -> dict[str, str]:
        manifest = root / self.MANIFEST
        hashes: dict[str, str] = {}
        lines = []
        for path in sorted(root.rglob("*")):
            if path != manifest and path.is_file():
                rel = path.relative_to(root).as_posix()
                digest = hashes[rel] = _sha256(path)
                # Use sha256sum's escaped filename format for line breaks and backslashes.
                escaped = rel.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
                marker = "\\" if escaped != rel else ""
                lines.append(f"{marker}{digest}  {escaped}\n")
        _atomic_text(manifest, "".join(lines))
        _atomic_text(root / self.SEAL, _sha256(manifest) + "\n")
        return hashes

    @staticmethod
    def _verify(root: Path, hashes: dict[str, str]) -> bool:
        return all((root / rel).is_file() and _sha256(root / rel) == digest for rel, digest in hashes.items())

    @staticmethod
    def verify_folder(folder: str | Path) -> dict:
        folder = Path(folder)
        manifest = folder / FullBackupManager.MANIFEST
        if not manifest.is_file():
            return {"ok": False, "reason": "missing-manifest"}
        hashes = {}
        try:
            seal = folder / FullBackupManager.SEAL
            paths = list(folder.rglob("*"))
            if any(path.is_symlink() for path in paths):
                return {"ok": False, "reason": "unexpected-symlink"}
            readme = folder / "RESTORE_README.txt"
            sealed = readme.is_file() and readme.read_bytes().startswith(FullBackupManager.SEALED_FORMAT.encode("ascii"))
            if (sealed or seal.exists()) and (not seal.is_file() or seal.read_text(encoding="ascii").strip() != _sha256(manifest)):
                return {"ok": False, "reason": "manifest-checksum"}
            content = manifest.read_bytes().decode("utf-8", errors="surrogateescape")
            for line in content.removesuffix("\n").split("\n"):
                line = line.removesuffix("\r")
                escaped = line.startswith("\\")
                digest, rel = line.removeprefix("\\").split("  ", 1)
                if escaped:
                    endings = {"n": "\n", "r": "\r", "\\": "\\"}
                    rel = re.sub(r"\\([\\nr])|\\", lambda match: endings[match[1]], rel)
                path = Path(rel)
                if (not re.fullmatch(r"[0-9a-f]{64}", digest) or not rel or path.as_posix() != rel
                        or path.is_absolute() or ".." in path.parts or rel in hashes):
                    raise ValueError("Invalid manifest path")
                hashes[rel] = digest
            files = {path.relative_to(folder).as_posix() for path in paths if path.is_file() and path not in (manifest, seal)}
            if (files != hashes.keys() or not FullBackupManager.REQUIRED_FILES <= files
                    or not (folder / "app").is_dir() or not (folder / "data").is_dir()):
                return {"ok": False, "reason": "incomplete-backup"}
            return {"ok": FullBackupManager._verify(folder, hashes), "files": len(hashes)}
        except (OSError, ValueError, KeyError):
            return {"ok": False, "reason": "invalid-manifest"}

    @staticmethod
    def restore_data_to(folder: str | Path, destination: str | Path) -> dict:
        """Restore backup data into an empty destination for recovery/testing.

        The live Bemo data directory should only be replaced while Bemo is
        stopped. Requiring an empty destination avoids accidental in-place merge
        corruption; the CLI/user can rename the old data root first.
        """
        return FullBackupManager._restore_tree(folder, destination, "data")

    @staticmethod
    def restore_app_to(folder: str | Path, destination: str | Path) -> dict:
        """Restore the backed-up Bemo application tree into an empty directory."""
        return FullBackupManager._restore_tree(folder, destination, "app")

    @staticmethod
    def _restore_tree(folder: str | Path, destination: str | Path, tree: str) -> dict:
        folder = Path(folder)
        if not FullBackupManager.verify_folder(folder).get("ok"):
            return {"ok": False, "reason": "verification-failed"}
        destination = Path(destination)
        try:
            if destination.resolve().is_relative_to(folder.resolve()):
                return {"ok": False, "reason": "destination-inside-backup"}
            if destination.is_symlink() or (destination.exists() and
                                             (not destination.is_dir() or any(destination.iterdir()))):
                return {"ok": False, "reason": "destination-not-empty"}
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".bemo-restore-", dir=destination.parent) as temp:
                staged = Path(temp) / tree
                shutil.copytree(folder / tree, staged, symlinks=False)
                if destination.is_dir():  # empty (checked above); Windows can't put a folder over one, even empty
                    destination.rmdir()
                os.replace(staged, destination)
        except OSError as exc:
            return {"ok": False, "reason": "restore-failed", "error": str(exc)}
        return {"ok": True, "destination": str(destination)}

    def create(self, *, memory_store, create_zip: bool = True) -> dict:
        drives = list(self.removable_provider() or [])
        if not drives:
            return {"ok": False, "reason": "no-removable-drive"}
        drive = Path(drives[0])
        if not drive.exists() or not os.access(drive, os.W_OK):
            return {"ok": False, "reason": "drive-not-writable"}

        root = drive / "Bemo Backups"
        try:
            root.resolve().relative_to(self.data_root.resolve())
            return {"ok": False, "reason": "backup-destination-inside-data-root"}
        except ValueError:
            pass
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        partial = Path(tempfile.mkdtemp(prefix=f"bemo_{stamp}_", suffix=".partial", dir=root))
        final = partial.with_suffix("")

        data_target = partial / "data"

        if self.data_root.exists():
            shutil.copytree(
                self.data_root,
                data_target,
                symlinks=False,
                ignore=self._data_copy_ignore,
                dirs_exist_ok=True,
            )
        else:
            data_target.mkdir(parents=True, exist_ok=True)

        # Always create a transactionally consistent live conversation DB rather
        # than copying SQLite + WAL files while Bemo is using them.
        memory_store.backup_to(data_target / "memory" / "conversation.sqlite3")

        app_target = partial / "app"
        if self.app_root.is_dir():
            shutil.copytree(
                self.app_root,
                app_target,
                symlinks=False,
                ignore=self._app_copy_ignore,
                dirs_exist_ok=True,
            )
        else:
            app_target.mkdir(parents=True, exist_ok=True)

        _atomic_text(
            partial / "RESTORE_README.txt",
            self.SEALED_FORMAT + "This is a verified full Bemo backup. data/ contains BEMO_DATA_DIR and app/ contains the Bemo application tree.\n"
            "Restore only while Bemo is stopped. Restore data/ to the desired BEMO_DATA_DIR and app/ to a new/empty\n"
            "application directory, then reinstall/update the Python environment if needed. Model weights are intentionally\n"
            "not duplicated (Ollama's store and data/models/): reinstall them with model_installer.py and\n"
            "tools/gui_vision/setup_gui_vision.sh.\n",
        )
        hashes = self._write_manifest(partial)
        if self.verify_folder(partial) != {"ok": True, "files": len(hashes)}:
            shutil.rmtree(partial, ignore_errors=True)
            return {"ok": False, "reason": "verification-failed"}
        os.replace(partial, final)

        zip_path = None
        if create_zip:
            zip_path = Path(shutil.make_archive(str(final), "zip", root_dir=final))
            _atomic_text(
                zip_path.with_suffix(zip_path.suffix + ".sha256"),
                f"{_sha256(zip_path)}  {zip_path.name}\n",
            )
        return {
            "ok": True,
            "drive": str(drive),
            "folder": str(final),
            "zip": str(zip_path) if zip_path else None,
            "files": len(hashes),
        }
