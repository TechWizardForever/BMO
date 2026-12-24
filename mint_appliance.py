#!/usr/bin/env python3
"""Linux Mint 22.3 Xfce appliance setup/status helpers for Bemo.

The Bemo installer calls this as a normal user for target validation and through
sudo only for the small LightDM autologin config write.  It intentionally does
not touch firmware/UEFI settings; autologin begins only after Linux/LightDM.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

TARGET_ID = "linuxmint"
TARGET_VERSION = "22.3"
TARGET_CODENAME = "zena"
TARGET_DESKTOP = "xfce"
LIGHTDM_CONFIG_DIR = Path("/etc/lightdm")
LIGHTDM_BEMO_CONFIG = LIGHTDM_CONFIG_DIR / "lightdm.conf"
LIGHTDM_BEMO_BACKUP = LIGHTDM_CONFIG_DIR / "lightdm.conf.pre-bemo"
LIGHTDM_DROPIN_DIR = Path("/etc/systemd/system/lightdm.service.d")
GRAPHICS_WAIT_DROPIN = LIGHTDM_DROPIN_DIR / "wait-for-graphics.conf"
GRAPHICS_WAIT_SCRIPT = Path("/usr/local/libexec/bemo-wait-for-graphics")

# The login screen can start on the firmware's stand-in display before the real graphics driver
# has loaded. When the driver arrives (7 s later on a Ryzen 5700U), Xorg aborts, the autologin
# session dies with it, and LightDM shows the password screen, because it autologins only once
# per boot. LightDM therefore waits until each display device's screen is ready. Waiting only for
# the driver to attach was not enough: on 2026-11-24 LightDM started 0.07 s before the screen.
# The script is root-owned under /usr/local: code in the user's home must never run as root.
GRAPHICS_WAIT_SCRIPT_TEXT = """#!/bin/sh
# Written by BMO's installer (mint_appliance.py). LightDM runs this before it starts.
# Waits up to 20 s until every PCI display device with an installed driver has its screen device
# (drm/card*), then lets udev finish handling it: Xorg also aborts on a card added while it starts.
sys="${BEMO_SYSFS:-/sys}"
tries="${BEMO_GRAPHICS_WAIT_TRIES:-100}"
grep -qw nomodeset "${BEMO_CMDLINE:-/proc/cmdline}" 2>/dev/null && exit 0
i=0
while [ "$i" -lt "$tries" ]; do
  waiting=""
  for dev in "$sys"/bus/pci/devices/*; do
    case "$(cat "$dev/class" 2>/dev/null)" in
      0x03*)
        [ -e "$dev/driver" ] && ls -d "$dev"/drm/card* >/dev/null 2>&1 && continue
        # No installed driver for it (or blacklisted): nothing will arrive, so don't wait.
        [ -n "$(${BEMO_MODPROBE:-modprobe} -R "$(cat "$dev/modalias" 2>/dev/null)" 2>/dev/null)" ] && waiting=1 ;;
    esac
  done
  [ -z "$waiting" ] && break
  i=$((i + 1))
  sleep 0.2
done
${BEMO_UDEVADM:-udevadm} settle --timeout=10 2>/dev/null
exit 0
"""
GRAPHICS_WAIT_DROPIN_TEXT = f"""[Service]
# Written by BMO's installer: wait for the graphics driver so autologin isn't lost to an Xorg abort.
ExecStartPre=-{GRAPHICS_WAIT_SCRIPT}
"""


def parse_key_value_file(path: str | Path) -> dict[str, str]:
    result: dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return result
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip('"').strip("'")
    return result


def os_info() -> dict[str, str]:
    info = parse_key_value_file("/etc/os-release")
    mint_info = parse_key_value_file("/etc/linuxmint/info")
    if mint_info:
        # /etc/os-release remains authoritative; Mint-specific fields fill gaps.
        info.setdefault("RELEASE", mint_info.get("RELEASE", ""))
        info.setdefault("CODENAME", mint_info.get("CODENAME", ""))
        info.setdefault("EDITION", mint_info.get("EDITION", ""))
    return info


def target_os_matches(info: dict[str, str] | None = None) -> bool:
    info = info or os_info()
    return info.get("ID", "").lower() == TARGET_ID and info.get("VERSION_ID", "") == TARGET_VERSION


def detect_xfce_session() -> str | None:
    preferred = Path("/usr/share/xsessions/xfce.desktop")
    if preferred.exists():
        return preferred.stem
    sessions = Path("/usr/share/xsessions")
    if sessions.is_dir():
        matches = sorted(sessions.glob("*xfce*.desktop"))
        if matches:
            return matches[0].stem
    return None


def lightdm_available() -> bool:
    return shutil.which("lightdm") is not None or Path("/usr/sbin/lightdm").exists()


def render_lightdm_autologin(username: str, *, session: str | None = None) -> str:
    username = str(username).strip()
    if not username or any(ch.isspace() for ch in username) or "\n" in username or "\r" in username:
        raise ValueError("invalid Linux username")
    lines = [
        "# Managed by Bemo for Linux Mint 22.3 Xfce appliance mode.",
        "[Seat:*]",
        "autologin-guest=false",
        f"autologin-user={username}",
        "autologin-user-timeout=0",
    ]
    if session:
        lines.append(f"autologin-session={session}")
    return "\n".join(lines) + "\n"


def update_lightdm_config_text(existing: str, username: str, *, session: str | None = None) -> str:
    """Set Bemo's autologin keys in [Seat:*] while preserving unrelated config."""
    desired = {
        "autologin-guest": "false",
        "autologin-user": str(username).strip(),
        "autologin-user-timeout": "0",
    }
    if session:
        desired["autologin-session"] = session
    # Validate the username using the same strict renderer.
    render_lightdm_autologin(desired["autologin-user"], session=session)

    lines = str(existing or "").splitlines()
    out: list[str] = []
    in_seat = False
    found_seat = False
    written: set[str] = set()

    def flush_missing() -> None:
        for key, value in desired.items():
            if key not in written:
                out.append(f"{key}={value}")
                written.add(key)

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_seat:
                flush_missing()
            in_seat = stripped.lower() == "[seat:*]"
            if in_seat:
                found_seat = True
            out.append(line)
            continue
        if in_seat and "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip().lower()
            if key in desired:
                if key not in written:
                    out.append(f"{key}={desired[key]}")
                    written.add(key)
                continue
        out.append(line)

    if in_seat:
        flush_missing()
    if not found_seat:
        if out and out[-1].strip():
            out.append("")
        out.extend(render_lightdm_autologin(username, session=session).rstrip("\n").splitlines())
    return "\n".join(out).rstrip() + "\n"


def check_target(*, allow_unsupported: bool = False) -> dict:
    info = os_info()
    session = detect_xfce_session()
    result = {
        "ok": True,
        "target": "Linux Mint 22.3 Xfce 64-bit",
        "os_id": info.get("ID", ""),
        "version_id": info.get("VERSION_ID", ""),
        "codename": (info.get("VERSION_CODENAME") or info.get("CODENAME") or "").lower(),
        "edition": info.get("EDITION", ""),
        "xfce_session": session or "",
        "lightdm": lightdm_available(),
    }
    problems: list[str] = []
    if not target_os_matches(info):
        problems.append(f"expected Linux Mint {TARGET_VERSION}, found {info.get('PRETTY_NAME') or info.get('NAME') or 'unknown OS'}")
    if not session:
        problems.append("Xfce X11 session was not found under /usr/share/xsessions")
    if not lightdm_available():
        problems.append("LightDM was not found")
    if sys.maxsize <= 2**32:
        problems.append("64-bit Python/OS is required")
    result["problems"] = problems
    if problems and not allow_unsupported:
        result["ok"] = False
    return result


# GDM (Ubuntu, Fedora, Debian's GNOME) and SDDM (KDE) log in by themselves too (2026-12-22, the other-Linux audit:
# only LightDM did, so Ubuntu and KDE PCs stopped at the password screen).
GDM_CONFIGS = (Path("/etc/gdm3/custom.conf"), Path("/etc/gdm/custom.conf"))
SDDM_DROPIN = Path("/etc/sddm.conf.d/bemo-autologin.conf")
DISPLAY_MANAGER_LINK = Path("/etc/systemd/system/display-manager.service")


def set_ini_keys(existing: str, section: str, values: dict) -> str:
    """`values` set in [section] (the section added when it's missing); every other line kept as it was."""
    lines, out, inside, found, written = str(existing or "").splitlines(), [], False, False, set()

    def missing():  # before the blank lines that end the section
        at = len(out)
        while at > 0 and not out[at - 1].strip():
            at -= 1
        out[at:at] = [f"{key}={value}" for key, value in values.items() if key not in written]
        written.update(values)
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if inside:
                missing()
            inside = stripped[1:-1].strip().lower() == section.lower()
            found = found or inside
            out.append(line)
            continue
        if inside and "=" in stripped and not stripped.startswith(("#", ";")):
            key = stripped.split("=", 1)[0].strip()
            if key in values:
                if key not in written:
                    out.append(f"{key}={values[key]}")
                    written.add(key)
                continue
        out.append(line)
    if inside:
        missing()
    if not found:
        if out and out[-1].strip():
            out.append("")
        out.append(f"[{section}]")
        missing()
    return "\n".join(out).rstrip() + "\n"


def login_screen(link: Path = DISPLAY_MANAGER_LINK, which=shutil.which) -> str:
    """"lightdm", "gdm" or "sddm": the login screen this PC starts ("" when it's none of those)."""
    try:
        name = Path(os.path.realpath(link)).stem.lower() if link.exists() else ""
    except OSError:
        name = ""
    for screen in ("lightdm", "gdm", "sddm"):
        if name.startswith(screen):
            return screen
    if lightdm_available():
        return "lightdm"
    if which("gdm3") or which("gdm") or Path("/usr/sbin/gdm3").exists():
        return "gdm"
    return "sddm" if which("sddm") else ""


def gdm_autologin_text(existing: str, username: str) -> str:
    render_lightdm_autologin(username)  # the same strict check of the name
    return set_ini_keys(existing, "daemon", {"AutomaticLoginEnable": "true", "AutomaticLogin": str(username).strip()})


def sddm_autologin_text(username: str) -> str:
    render_lightdm_autologin(username)
    return ("# Written by BMO's installer (mint_appliance.py): log in by itself, to the last desktop used.\n"
            f"[Autologin]\nUser={str(username).strip()}\nRelogin=false\n")


def _configure_gdm(username: str, configs=GDM_CONFIGS) -> dict:
    path = next((c for c in configs if c.parent.is_dir()), configs[0])
    try:
        existing = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        existing = ""
    backup = path.with_name(path.name + ".pre-bemo")
    if existing and not backup.exists():
        _write_root_file(backup, existing, 0o644)
    _write_root_file(path, gdm_autologin_text(existing, username), 0o644)
    return {"ok": True, "user": username, "login_screen": "gdm", "path": str(path)}


def _configure_sddm(username: str, dropin: Path = SDDM_DROPIN) -> dict:
    _write_root_file(dropin, sddm_autologin_text(username), 0o644)
    return {"ok": True, "user": username, "login_screen": "sddm", "path": str(dropin)}


def _require_known_user(username: str) -> None:
    try:
        import pwd   # here, not at the top: the text it writes is checked on Windows too (self_test.py)
        entry = pwd.getpwnam(username)
    except KeyError as exc:
        raise SystemExit(f"ERROR: Linux user {username!r} does not exist") from exc
    if entry.pw_uid == 0:
        raise SystemExit("ERROR: Bemo appliance autologin must target a normal desktop user, not root")


def configure_autologin(username: str) -> dict:
    if os.geteuid() != 0:
        raise SystemExit("ERROR: configure-autologin must be run with sudo/root (install.sh does this automatically)")
    _require_known_user(username)
    screen = login_screen()
    if screen == "gdm":
        return _configure_gdm(username)
    if screen == "sddm":
        return _configure_sddm(username)
    if not lightdm_available():
        raise SystemExit("ERROR: no LightDM, GDM or SDDM login screen here")
    # Xfce when it's there (the appliance's own); on Mint Cinnamon or MATE, LightDM logs in to the user's own
    # desktop, so no session is named (2026-12-22: it stopped the install there).
    session = detect_xfce_session()
    LIGHTDM_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        existing = LIGHTDM_BEMO_CONFIG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        existing = ""
    if existing and not LIGHTDM_BEMO_BACKUP.exists():
        LIGHTDM_BEMO_BACKUP.write_text(existing, encoding="utf-8")
        os.chmod(LIGHTDM_BEMO_BACKUP, 0o644)
    text = update_lightdm_config_text(existing, username, session=session)
    tmp = LIGHTDM_CONFIG_DIR / ".lightdm.conf.bemo.tmp"
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, LIGHTDM_BEMO_CONFIG)
    install_graphics_wait()
    return {
        "ok": True,
        "user": username,
        "session": session,
        "path": str(LIGHTDM_BEMO_CONFIG),
        "graphics_wait": str(GRAPHICS_WAIT_DROPIN),
    }


def _write_root_file(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.bemo.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def install_graphics_wait(script: Path = GRAPHICS_WAIT_SCRIPT, dropin: Path = GRAPHICS_WAIT_DROPIN) -> None:
    _write_root_file(script, GRAPHICS_WAIT_SCRIPT_TEXT, 0o755)
    _write_root_file(dropin, GRAPHICS_WAIT_DROPIN_TEXT, 0o644)
    # Only the installer (already root) reloads systemd: as a normal user this pops up a password window,
    # as the tests did on 2026-11-24. The next boot reads the new files either way.
    if os.geteuid() == 0 and shutil.which("systemctl"):
        subprocess.run(["systemctl", "daemon-reload"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def status() -> dict:
    target = check_target(allow_unsupported=True)
    configured = False
    configured_user = ""
    configured_session = ""
    try:
        text = LIGHTDM_BEMO_CONFIG.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("autologin-user="):
                configured_user = line.split("=", 1)[1].strip()
            elif line.startswith("autologin-session="):
                configured_session = line.split("=", 1)[1].strip()
        configured = bool(configured_user)
    except OSError:
        pass
    active = "unknown"
    if shutil.which("systemctl"):
        proc = subprocess.run(
            ["systemctl", "is-enabled", "lightdm.service"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        active = (proc.stdout or proc.stderr).strip() or "unknown"
    return {
        **target,
        "autologin_configured": configured,
        "autologin_user": configured_user,
        "autologin_session": configured_session,
        "autologin_config": str(LIGHTDM_BEMO_CONFIG),
        "graphics_wait_installed": GRAPHICS_WAIT_DROPIN.is_file() and GRAPHICS_WAIT_SCRIPT.is_file(),
        "lightdm_service_enabled": active,
        "current_desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Bemo Linux Mint 22.3 Xfce appliance setup")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check-target")
    check.add_argument("--allow-unsupported", action="store_true")
    cfg = sub.add_parser("configure-autologin")
    cfg.add_argument("--user", required=True)
    sub.add_parser("status")
    args = parser.parse_args()

    if args.command == "check-target":
        result = check_target(allow_unsupported=bool(args.allow_unsupported))
    elif args.command == "configure-autologin":
        result = configure_autologin(args.user)
    else:
        result = status()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("ok", False) else 2


if __name__ == "__main__":
    raise SystemExit(main())
