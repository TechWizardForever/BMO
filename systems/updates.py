"""BMO's updates from the public Git repository.

Releases are Git tags ("v1.29.0") signed with the owner's SSH release key. BMO installs only a tag whose
signature matches a key in installer/allowed_signers *of the version he is running*, so a taken-over
repository account can't put code on people's computers. Nothing is automatic: "Hey BMO, check for
updates" says what is new, and installing needs "Hey BMO, yes".

Installing, in BMO's own folder (the previous version is simply the previous commit, so going back is one
checkout and the start-at-login service never moves):
  1. refuse if the folder has changes that aren't committed (a developer's copy, like the owner's);
  2. a small backup of BMO's data (~/.bemo/update-backups, the last three are kept);
  3. check out the tag; install missing Linux packages after one desktop authorization, then refresh Python packages;
  4. run the self-test; if it fails, go back at once;
  5. restart BMO. If the new version crashes before it is ready, the Supervisor goes back to the previous
     version and says so. There's no time limit: the first start can sit in the setup screen for hours
     (2026-10-27: give it all the time it needs).
State: ~/.bemo/install/update.json.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

LOG = logging.getLogger("bemo-updates")
WINDOWS = os.name == "nt"
KEEP_BACKUPS = 3
BACKUP_SKIP = {"models", "wine-screensavers", "screensavers", "games", "install-cache", "runtime", "logs",
               "update-backups", "source-upgrade-backups", "cache",
               "python"}  # BMO's own Python, 164 MB in each backup (2026-12-23); installer/own_python.sh gets it again
# The brains' saved readings (engine/saved-chats, 5 GB here): made again as they read, so not backed up (2026-12-13).
BACKUP_SKIP_INSIDE = {"engine": ("saved-chats",)}
DONE_MARK = ".complete"
VERIFYING, STARTED, OK, ROLLED_BACK, FAILED = "verifying", "started", "ok", "rolled_back", "failed"
# The new version is checked out and its packages and self-test haven't finished: saved before those steps, so an
# update that stalls, or is cut off by a crash or the power, is put back (2026-12-13: it was left on the untested
# version with nothing saved to go back with).
INSTALLING = "installing"
UPDATE_ROWS = (("signature", "Verify release signature"), ("backup", "Back up BMO data"),
               ("checkout", "Install signed release"),
               ("system", "Linux packages"), ("python", "Python packages"),
               ("test", "Run self-test"), ("restart", "Restart and verify"), ("downloads", "Queue new downloads"))
_APT_INSTALL = (
    '/usr/bin/apt-get -o DPkg::Lock::Timeout=120 -o APT::Update::Error-Mode=any update && '
    'DEBIAN_FRONTEND=noninteractive /usr/bin/apt-get -y --no-remove -o DPkg::Lock::Timeout=120 '
    '-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install -- "$@"'
)


# The coding jobs' extras (hunt 2026-12-16): installed after an update has worked, in the background, never required, so
# an update can't fail or roll back over them. Each package on its own when they don't all install together.
CODING_APT, CODING_LOCK = "installer/apt-packages-coding.txt", "installer/coding-packages.lock"
_APT_INSTALL_EACH = (
    '/usr/bin/apt-get -o DPkg::Lock::Timeout=120 -o APT::Update::Error-Mode=any update; '
    'install() { DEBIAN_FRONTEND=noninteractive /usr/bin/apt-get -y --no-remove -o DPkg::Lock::Timeout=120 '
    '-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install -- "$@"; }; '
    'install "$@" || for p in "$@"; do install "$p" || case "$p" in rustc-*|cargo-*) install "${p%%-*}" || true;; esac; done'
)  # the plain rustc and cargo where there's no versioned Rust (Debian, 2026-12-23)
# Fedora, Arch and openSUSE (2026-12-23): the same, with their own tools and their own names
# (installer/system_packages.py)
_OTHER_INSTALL = {"dnf": '/usr/bin/dnf install -y "$@"', "pacman": '/usr/bin/pacman -S --needed --noconfirm "$@"',
                  "zypper": '/usr/bin/zypper --non-interactive install "$@"'}
_OTHER_INSTALL_EACH = {kind: f'install() {{ {line}; }}; install "$@" || for p in "$@"; do install "$p" || true; done'
                       for kind, line in _OTHER_INSTALL.items()}
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]*")  # Fedora's names have capitals (Xvfb) and _ (lm_sensors)


def _ignore_progress(key, status, detail=""):
    pass


def _windows_keygen() -> str:
    """Microsoft's OpenSSH in BMO's tools; on a copy of BMO that wasn't installed, one on the PATH."""
    from systems.windows_install import SSH_KEYGEN
    return str(SSH_KEYGEN) if SSH_KEYGEN.is_file() else shutil.which("ssh-keygen") or str(SSH_KEYGEN)


def _system_packages():
    """installer/system_packages.py: each Linux's names for BMO's packages, and how to check and install them."""
    from installer import system_packages
    return system_packages


def version_of(text: str) -> tuple[int, ...] | None:
    found = re.search(r"v?(\d+)\.(\d+)\.(\d+)", str(text or ""))
    return tuple(int(x) for x in found.groups()) if found else None


def spoken_version(version: tuple[int, ...]) -> str:
    return ".".join(str(x) for x in version)


@dataclass(frozen=True)
class Update:
    tag: str
    version: tuple[int, ...]
    subject: str


@dataclass(frozen=True)
class Check:
    status: str          # available | current | local_changes | no_remote | offline | no_release_key | unsigned
    update: Update | None = None
    detail: str = ""


class Updater:
    def __init__(self, app_root: Path, data_root: Path, *, remote: str = "origin", run=subprocess.run,
                 python: str = sys.executable, clock=time.time):
        self.app, self.data, self.remote = Path(app_root), Path(data_root), remote
        self._run, self.python, self.clock = run, python, clock
        self.package_manager = None  # apt, dnf, pacman or zypper; found on first use (tests set it)
        self.state_path = self.data / "install" / "update.json"

    # --- git ---
    def git(self, *args: str, timeout: float = 120):
        return self._run(["git", "-C", str(self.app), *args], capture_output=True, text=True, timeout=timeout,
                         check=False, env=dict(os.environ, LC_ALL="C", GIT_TERMINAL_PROMPT="0"))

    def current_version(self) -> tuple[int, ...] | None:
        try:
            text = (self.app / "config.py").read_text(encoding="utf-8")
        except OSError:
            return None
        found = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.M)
        return version_of(found.group(1)) if found else None

    def verified(self, tag: str) -> bool:
        signers = self.app / "installer" / "allowed_signers"
        # On Windows (2026-12-23) the check is Microsoft's OpenSSH from BMO's tools: MinGit has no ssh-keygen, and
        # the one some Windows have is too old to check signatures.
        keygen = ["-c", f"gpg.ssh.program={_windows_keygen()}"] if WINDOWS else []
        done = self.git("-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={signers}", *keygen,
                        "verify-tag", tag)
        return done.returncode == 0

    # --- checking ---
    def check(self) -> Check:
        if self.git("status", "--porcelain", "--untracked-files=no").stdout.strip():
            return Check("local_changes", detail="BMO's folder has changes that aren't committed")
        if self.git("remote", "get-url", self.remote).returncode != 0:
            return Check("no_remote")
        signers = self.app / "installer" / "allowed_signers"
        if not signers.is_file() or not any(l.strip() and not l.startswith("#") for l in signers.read_text().splitlines()):
            return Check("no_release_key")
        fetched = self.git("fetch", "--quiet", "--tags", "--force", self.remote, timeout=300)
        if fetched.returncode != 0:
            return Check("offline", detail=(fetched.stderr or "").strip()[:200])
        current = self.current_version() or (0, 0, 0)
        tags = self.git("tag", "--list", "v*", "--sort=-v:refname").stdout.split()
        newer = [t for t in tags if (version_of(t) or (0,)) > current]
        if not newer:
            return Check("current")
        for tag in newer:  # newest signed one
            if self.verified(tag):
                subject = self.git("tag", "--list", tag, "--format=%(contents:subject)").stdout.strip()
                return Check("available", Update(tag, version_of(tag), subject))
        return Check("unsigned", detail=newer[0])

    # --- saved state ---
    def state(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, data: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                handle.write(json.dumps(data, indent=2) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.state_path)
            if hasattr(os, "O_DIRECTORY"):   # Windows has no folder to open and sync (2026-12-23: every save failed)
                directory = os.open(self.state_path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            tmp.unlink(missing_ok=True)

    # --- installing ---
    def backup(self, label: str) -> Path:
        """BMO's data without the big downloadable parts; the conversation database copied safely."""
        root = self.data / "update-backups"
        if root.is_dir():  # a backup that failed part way (a full disk): it never finished, so it goes (2026-12-13)
            for unfinished in (p for p in root.iterdir() if p.is_dir() and not (p / DONE_MARK).exists()):
                shutil.rmtree(unfinished, ignore_errors=True)
        target = root / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}"
        target.mkdir(parents=True, exist_ok=True)
        try:
            for item in sorted(self.data.iterdir()):
                if item.name in BACKUP_SKIP:
                    continue
                destination = target / item.name
                if item.is_dir():
                    inside = BACKUP_SKIP_INSIDE.get(item.name, ())
                    shutil.copytree(item, destination, symlinks=True,
                                    ignore=shutil.ignore_patterns("*.sqlite3", "*.sqlite3-wal", "*.sqlite3-shm", *inside))
                elif item.is_file() and not item.name.endswith((".sqlite3-wal", ".sqlite3-shm")):
                    shutil.copy2(item, destination)
            for database in self.data.rglob("*.sqlite3"):
                relative = database.relative_to(self.data)
                if (relative.parts[0] in BACKUP_SKIP
                        or (len(relative.parts) > 1 and relative.parts[1] in BACKUP_SKIP_INSIDE.get(relative.parts[0], ()))):
                    continue
                # Never write into a directory represented by a symlink in the backup.
                if any((self.data.joinpath(*relative.parts[:n])).is_symlink() for n in range(1, len(relative.parts))):
                    continue
                copy = target / relative
                copy.parent.mkdir(parents=True, exist_ok=True)
                if database.is_symlink():
                    copy.symlink_to(database.readlink())
                    continue
                try:
                    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as source:
                        with closing(sqlite3.connect(copy)) as dest:
                            source.backup(dest)
                except sqlite3.DatabaseError as exc:
                    if (len(relative.parts) < 4 or relative.parts[0] != "projects" or relative.parts[2] != "workspace"
                            or (getattr(exc, "sqlite_errorcode", 0) & 0xff) not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)):
                        raise OSError(f"Could not back up {relative}") from exc
                    LOG.warning("Preserving unreadable project database as raw files: %s", relative)
                    for suffix in ("", "-wal", "-shm"):
                        original = database.with_name(database.name + suffix)
                        if original.is_file():
                            shutil.copy2(original, copy.with_name(copy.name + suffix), follow_symlinks=False)
            (target / DONE_MARK).write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n", encoding="utf-8")
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)  # never left half made, to pile up on each try
            raise
        for old in sorted(p for p in root.iterdir() if p.is_dir())[:-KEEP_BACKUPS]:
            shutil.rmtree(old, ignore_errors=True)
        return target

    def _packages(self, before: str, after: str) -> bool:
        """Install the package list of `after` if it differs from `before`'s. True when fine."""
        locks = (("installer/build-tools.lock", []), ("installer/requirements.lock", ["--no-deps"]),
                 *((("installer/windows.lock", ["--no-deps"]),) if WINDOWS else ()))
        if self.git("diff", "--quiet", before, after, "--", *(lock for lock, _ in locks)).returncode == 0:
            return True
        for lock, extra in locks:
            done = self._run([self.python, "-m", "pip", "install", "--quiet", *extra, "-r", str(self.app / lock)],
                             capture_output=True, text=True, timeout=3600, check=False)
            if done.returncode != 0:
                return False
        return True

    def _self_test(self) -> bool:
        with tempfile.TemporaryDirectory(prefix="bemo-update-test-") as temp:
            done = self._run([self.python, "self_test.py"], cwd=self.app, capture_output=True, text=True,
                             timeout=600, check=False, env=dict(os.environ, BEMO_DATA_DIR=temp))
        return done.returncode == 0

    def install(self, update: Update, progress=_ignore_progress) -> dict:
        """Steps 1-4. On success the caller restarts BMO; the Supervisor watches the first start."""
        if self.git("status", "--porcelain", "--untracked-files=no").stdout.strip():
            return {"ok": False, "reason": "local_changes"}
        progress("signature", "running")
        tag = self.git("rev-parse", "--verify", f"refs/tags/{update.tag}").stdout.strip()
        if not tag or not self.verified(tag):
            progress("signature", "failed")
            return {"ok": False, "reason": "unsigned"}
        progress("signature", "done")
        previous = self.git("rev-parse", "HEAD").stdout.strip()
        previous_version = self.current_version()
        progress("backup", "running")
        try:
            backup = self.backup(f"before-{update.tag}")
        except OSError:
            progress("backup", "failed")
            return {"ok": False, "reason": "backup"}  # nothing changed yet
        progress("backup", "done")
        record = {"status": INSTALLING, "from": previous, "from_version": list(previous_version or ()), "to_ref": tag,
                  "to": update.tag, "to_version": list(update.version), "started_at": self.clock(),
                  "backup": str(backup)}
        progress("checkout", "running")
        try:
            self.save(record)  # Persist the way back before touching the checkout.
        except OSError:
            progress("checkout", "failed", "Could not save recovery state")
            return {"ok": False, "reason": "update-state"}
        step = "checkout"
        try:
            if self.git("checkout", "--quiet", "--detach", tag).returncode != 0:
                progress(step, "failed")
                back = self.roll_back(record, "the release checkout failed")
                return {"ok": False, "reason": "checkout failed", "rolled_back": back}
            progress(step, "done")
            if WINDOWS:
                # Windows keeps a running program's files locked (2026-12-23), so his packages, his downloads and
                # the self-test wait for the restart, when nothing of his runs (systems/windows_update.py, from
                # bmo_windows.pyw). Until then the record says "installing": a stop on the way puts the old one back.
                record["finish_at_start"] = True
                self.save(record)
                for row in ("system", "python", "test"):
                    progress(row, "skipped", "At the restart")
                return {"ok": True, "tag": update.tag, "finish_at_start": True}
            step = "system"
            error = self._install_system_packages(progress)
            if error:
                back = self.roll_back(record, error)
                return {"ok": False, "reason": "system-packages", "detail": error, "rolled_back": back}
            record["system_packages_checked"] = True
            step = "python"
            progress(step, "running")
            if not self._packages(previous, tag):
                progress(step, "failed")
                back = self.roll_back(record, "the new package list didn't install")
                return {"ok": False, "reason": "packages", "rolled_back": back}
            progress(step, "done")
            step = "test"
            progress(step, "running")
            if not self._self_test():
                progress(step, "failed")
                back = self.roll_back(record, "the new version failed its self-test")
                return {"ok": False, "reason": "self-test", "rolled_back": back}
            progress(step, "done")
        except (subprocess.TimeoutExpired, OSError):
            progress(step, "failed")
            back = self.roll_back(record, "a step of it stopped answering")
            return {"ok": False, "reason": "stalled", "rolled_back": back}
        record["status"] = VERIFYING
        try:
            self.save(record)
        except OSError:
            progress("restart", "failed", "Could not save verification state")
            back = self.roll_back(record, "I couldn't save the update's verification state")
            return {"ok": False, "reason": "update-state", "rolled_back": back}
        return {"ok": True, "tag": update.tag}

    def roll_back(self, record: dict | None = None, reason: str = "") -> bool:
        record = record or self.state()
        previous = record.get("from")
        if not previous:
            return False
        # HEAD may already be the old release if recovery stopped after checkout. Compare against the
        # attempted release to decide which packages must be restored, even on a later recovery attempt.
        attempted = record.get("to_ref") or record.get("to") or self.git("rev-parse", "HEAD").stdout.strip()
        checked_out = False
        # Both steps are checked (2026-10-31): a rollback that didn't happen must not be announced as one.
        try:
            checked_out = self.git("checkout", "--quiet", "--detach", previous).returncode == 0
            restored = checked_out and self._packages(attempted, previous)
        except (subprocess.TimeoutExpired, OSError):  # going back stalled too: said as failed, never left hanging
            restored = False
        if not restored:
            step = "packages" if checked_out else "checkout"
            record.update(status=FAILED, reason=reason, rollback_failed=step, failed_at=self.clock(), announced=False)
        else:
            record.update(status=ROLLED_BACK, reason=reason, rolled_back_at=self.clock(), announced=False)
        try:
            self.save(record)
        except OSError:
            LOG.exception("Could not record the rollback result. The recovery record remains pending.")
        return restored

    def mark_started(self) -> None:
        """The new version is up. Supervisors from 1.31.0 and before put back a version still "verifying"
        after 15 minutes, which a setup with downloads easily takes, so the status moves on now."""
        record = self.state()
        if record.get("status") == VERIFYING:
            record.update(status=STARTED, up_at=self.clock())
            self.save(record)

    def roll_back_after_crash(self) -> bool:
        """For the Supervisor: a new version that crashed before it was ready is put back, and one whose install
        never finished."""
        record = self.state()
        if record.get("status") == INSTALLING:
            return self.roll_back(record, "the update stopped before it finished")
        if record.get("status") not in (VERIFYING, STARTED):
            return False
        return self.roll_back(record, "the new version crashed")

    def roll_back_unfinished(self) -> bool:
        """For the Supervisor's start: an install cut off part way (a stall, a crash, the power) is put back."""
        record = self.state()
        if record.get("status") != INSTALLING:
            return False
        return self.roll_back(record, "the update stopped before it finished")

    def missing_system_packages(self, listed: str = "installer/apt-packages.txt") -> list[str]:
        """Return the declared Linux packages that dpkg does not report as installed."""
        text = (self.app / listed).read_text(encoding="utf-8")
        return self._not_installed([name for line in text.splitlines() for name in line.split("#")[0].split()])

    def _manager(self) -> str:
        if self.package_manager is None:
            self.package_manager = _system_packages().manager() or "apt"
        return self.package_manager

    def _not_installed(self, wanted: list[str]) -> list[str]:
        """Of these Debian names, the ones not installed here; on Fedora and Arch each is checked by its own names."""
        if not wanted:
            return []
        packages, kind = _system_packages(), self._manager()
        own = packages.names(wanted, kind)
        if not own:
            return []
        done = self._run(packages.installed_check(kind, own), capture_output=True, text=True, timeout=60, check=False,
                         env=dict(os.environ, LC_ALL="C"))
        have = packages.installed_from(kind, done.stdout)
        return [name for name in wanted if any(n not in have for n in packages.names([name], kind))]

    def _install_command(self, missing: list[str], each: bool = False) -> list[str] | None:
        """The fixed shell line that installs `missing` (Debian names) with this Linux's tool, and its names after it;
        None when a name isn't a plain package name."""
        kind = self._manager()
        own = _system_packages().names(missing, kind)
        if not own or any(not _SAFE_NAME.fullmatch(name) for name in own):
            return None
        line = (_APT_INSTALL_EACH if each else _APT_INSTALL) if kind == "apt" else \
            (_OTHER_INSTALL_EACH if each else _OTHER_INSTALL)[kind]
        return ["/usr/bin/pkexec", "--disable-internal-agent", "/bin/sh", "-c", line,
                "BMO coding languages" if each else "BMO system dependencies", *own]

    def _apt_has(self, name: str) -> bool:
        """APT has a version of this package to install."""
        try:
            done = self._run(["apt-cache", "policy", name], capture_output=True, text=True, timeout=60, check=False,
                             env=dict(os.environ, LC_ALL="C"))
        except (OSError, subprocess.TimeoutExpired):
            return True  # can't tell: still missing, as before
        out = str(done.stdout or "")
        return "Candidate:" in out and "Candidate: (none)" not in out

    def _install_system_packages(self, progress) -> str:
        """One desktop authorization for APT refresh and install. Only package names cross into the fixed command."""
        if WINDOWS:   # no Linux packages there: his programs are the installer's pinned downloads
            progress("system", "skipped", "Windows")
            return ""
        progress("system", "running", "Checking installed packages")
        try:
            missing = self.missing_system_packages()
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            error = "I couldn't read or check this release's Linux package list"
            progress("system", "failed", error)
            return error
        if not missing:
            progress("system", "skipped", "Already installed")
            return ""
        command = self._install_command(missing)
        if command is None:
            error = "the Linux package list contains an invalid name"
        else:
            progress("system", "running", "Approve the administrator prompt")
            try:
                done = self._run(command, cwd="/", stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 timeout=1800, check=False)
                if done.returncode in (126, 127):
                    error = "Linux package installation was not authorized"
                elif done.returncode or self.missing_system_packages():
                    error = "some required Linux packages could not be installed"
                else:
                    progress("system", "done", ", ".join(missing))
                    return ""
            except (subprocess.TimeoutExpired, OSError, UnicodeError):
                error = "Linux package installation could not complete"
        progress("system", "failed", error)
        return error

    def missing_coding_packages(self) -> tuple[list[str], list[str]]:
        """(Linux packages, Python packages) for coding jobs that aren't installed here."""
        import importlib.metadata as md
        apt = self.missing_system_packages(CODING_APT) if (self.app / CODING_APT).is_file() else []
        # Debian has no versioned Rust (2026-12-23): there its plain rustc and cargo stand in, or every update would ask
        versioned = [name for name in apt if self._manager() == "apt" and re.fullmatch(r"(?:rustc|cargo)-[0-9.]+", name)
                     and not self._apt_has(name)]
        if versioned:
            plain_missing = set(self._not_installed(sorted({name.split("-")[0] for name in versioned})))
            apt = [name for name in apt if name not in versioned or name.split("-")[0] in plain_missing]
        pip = []
        lock = self.app / CODING_LOCK
        for line in (lock.read_text(encoding="utf-8").splitlines() if lock.is_file() else []):
            name, _, version = line.split("#")[0].strip().partition("==")
            if not name:
                continue
            try:
                if md.version(name) != version:
                    pip.append(line.strip())
            except md.PackageNotFoundError:
                pip.append(line.strip())
        return apt, pip

    def install_coding_packages(self) -> dict:
        """The coding extras that are missing: Linux ones behind one administrator prompt, then Python ones. What didn't
        install is returned and logged, never raised."""
        apt, pip = self.missing_coding_packages()
        command = self._install_command(apt, each=True) if apt else None
        if command:
            try:
                self._run(command, cwd="/", stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3600,
                          check=False)
            except (subprocess.TimeoutExpired, OSError):
                LOG.exception("The coding languages didn't install")
        if pip:
            args = [self.python, "-m", "pip", "install", "--quiet", "--no-deps"]
            try:
                done = self._run([*args, "-r", str(self.app / CODING_LOCK)], capture_output=True, text=True,
                                 timeout=3600, check=False)
                if done.returncode != 0:
                    for line in pip:
                        self._run([*args, line], capture_output=True, text=True, timeout=900, check=False)
            except (subprocess.TimeoutExpired, OSError):
                LOG.exception("The coding packages didn't install")
        apt_left, pip_left = self.missing_coding_packages()
        LOG.info("Coding extras: %d Linux and %d Python package(s) still missing", len(apt_left), len(pip_left))
        return {"apt": apt_left, "pip": pip_left}

    def start_coding_packages(self) -> str:
        """After an update: the missing coding extras installed on a thread of their own. The sentence to add."""
        try:
            apt, pip = self.missing_coding_packages()
        except Exception:
            LOG.exception("Could not check the coding packages")
            return ""
        if not apt and not pip:
            return ""
        import threading
        threading.Thread(target=self.install_coding_packages, name="bemo-coding-packages", daemon=True).start()
        return (" I'm adding the coding tools in the background now; approve the administrator prompt if one comes up."
                if apt else " I'm adding the coding tools in the background now.")

    def new_downloads(self) -> dict:
        """What this version added to download (the vision brain, its engine, memo hearing: 2026-12-12), put on the
        downloader's list and started in the background, if the disks have room: {"new": [...], "short_gb": GB more
        needed, 0 when it fits}. Never in the way of the update's own report."""
        new, short, what = [], 0.0, "downloads"
        try:
            from systems import downloads
            new = downloads.reopen_for_new_extras()
            state = downloads.DownloadState()
            short = downloads.space_short_gb(state) if new else 0.0
            # Named for what it is (2026-12-13: Heavy Coding's download was announced as "my new vision brain").
            what = ("vision brain" if downloads.VISION_BRAIN in new
                    else "heavy coding brain" if downloads.HEAVY_CODING in new else "downloads")
            if new and short <= 0:
                downloads.start_in_background()
            elif downloads.HEAVY_CODING in new and downloads.space_short_gb(
                    state, leave_out={downloads.HEAVY_CODING}) <= 0:
                # Only Heavy Coding's 22 GB doesn't fit: the rest go ahead, and it's the one said to need room.
                downloads.resume_if_unfinished()
                what = "heavy coding brain"
            return {"new": new, "short_gb": short, "what": what}
        except Exception:
            LOG.exception("Could not prepare or start the update's downloads")
            return {"new": new, "short_gb": short, "what": what, "error": True}

    def mark_ready(self, progress=_ignore_progress) -> str | None:
        """BMO reached "ready": confirm a verifying update, or report a switch-back once. The sentence to say."""
        record = self.state()
        if record.get("status") in (VERIFYING, STARTED):
            progress("restart", "done")
            # When coming from v1.39 or earlier, the previous updater would have skipped APT.
            if not record.get("system_packages_checked"):
                error = self._install_system_packages(progress)
                if error:
                    return (f"The update still needs its Linux packages because {error}. "
                            "I'll try again the next time I start.")
                record["system_packages_checked"] = True
            progress("downloads", "running")
            record.update(status=OK, ready_at=self.clock())
            self.save(record)
            line = f"I'm updated to version {spoken_version(tuple(record.get('to_version') or ()))}."
            line += self.start_coding_packages()
            try:  # onto BMO's own Python, quietly in the background (2026-12-22): an OS upgrade can't break him then
                from systems import own_python
                own_python.start_in_background(self.app, self.data)
            except Exception:
                LOG.exception("Could not start moving BMO onto his own Python")
            added = self.new_downloads()
            what = added.get("what") or "vision brain"
            if added.get("error"):
                line += (" I couldn't start the new downloads. I'll retry when I start again." if added["new"]
                         else " I couldn't check for new downloads. I'll try again when I start.")
                progress("downloads", "failed", "Could not start" if added["new"] else "Could not check")
                return line
            if added["new"] and added["short_gb"] > 0:
                line += (f" My new {what} needs about {added['short_gb']:.0f} more gigabytes of free disk space. "
                         "Please free some space, and I'll try again.")
            elif added["new"]:
                line += (f" I'm also downloading my new {what} in the background. It takes a while, and you can "
                         "use me meanwhile.")
            progress("downloads", "done" if added["new"] else "skipped",
                     "Waiting for disk space" if added["short_gb"] > 0 else
                     "Continues in background" if added["new"] else "No new downloads")
            return line
        if record.get("status") == FAILED and record.get("rollback_failed") and not record.get("announced"):
            record["announced"] = True
            self.save(record)
            step = ("my folder couldn't be switched back" if record["rollback_failed"] == "checkout"
                    else "the old package list didn't install again")
            return (f"The update to version {spoken_version(tuple(record.get('to_version') or ()))} didn't work, "
                    f"because {record.get('reason') or 'something went wrong'}, and going back to the version before "
                    f"failed too: {step}. I may not work properly until that's sorted out.")
        if record.get("status") == ROLLED_BACK and not record.get("announced"):
            record["announced"] = True
            self.save(record)
            return (f"The update to version {spoken_version(tuple(record.get('to_version') or ()))} didn't work, "
                    f"because {record.get('reason') or 'something went wrong'}, so I went back to the version before.")
        return None


def default_updater() -> Updater:
    import config
    return Updater(Path(config.APP_ROOT), Path(config.DATA_ROOT),
                   remote=os.environ.get("BEMO_UPDATE_REMOTE", "origin"))


def spoken_check(check: Check) -> str:
    if check.status == "available":
        u = check.update
        what = f" {u.subject.rstrip('.')}." if u.subject else ""
        return f"Version {spoken_version(u.version)} is available.{what} Say, Hey BMO, yes, to install it."
    return {
        "current": "I'm up to date.",
        "local_changes": "My folder has changes that aren't saved in Git, so I won't update over them.",
        "no_remote": "I don't know where my updates come from yet.",
        "offline": "I couldn't reach the update server. Check the internet connection.",
        "no_release_key": "I don't have the release key yet, so I can't check that an update is genuine.",
        "unsigned": f"There's a newer version, {check.detail}, but it isn't signed with the release key, "
                    "so I won't install it.",
    }.get(check.status, "I couldn't check for updates.")


_CHECK = re.compile(r"^(?:check|look|search)\s+(?:for\s+)?(?:any\s+|new\s+)?(?:updates?|upgrades?)\b|"
                    r"^(?:are there|is there|any)\s+(?:any\s+)?(?:new\s+)?(?:updates?|upgrades?)\b|"
                    r"^update yourself\b|^(?:do you have|got) (?:an |any )?updates?\b|"
                    # More ways (2026-12-22: "install updates" went to Main)
                    r"^(?:install|get|download)(?: the| any| your| new)? (?:latest )?(?:bmo |bemo )?updates?$|"
                    r"^update (?:bmo|bemo|your software|you)$|"
                    # "Are you up to date?", "is there a new version?" (hunt 2026-12-22: both went to Main)
                    r"^(?:are you|is bmo|is bemo|is your software) (?:all )?up to date$|"
                    r"^(?:are there|is there|any) (?:any )?(?:a )?(?:new|newer) versions?(?: of (?:you|bmo|bemo))?$|"
                    r"^do you need (?:an |any )?updates?$", re.I)


def is_update_request(text: str) -> bool:
    words = re.sub(r"[^a-z ]+", " ", str(text or "").lower()).strip()
    words = re.sub(r"^(?:please|can you|could you)\s+", "", words)
    return bool(_CHECK.search(words))
