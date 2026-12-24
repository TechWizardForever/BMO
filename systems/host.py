"""What computer BMO is on, and what he can do there (portability plan P1).

Read once at startup from the OS, environment and installed tools; everything
that needs to know asks here instead of probing on its own. The capability
report says plainly what works, what doesn't and why (with the package to
install), so BMO never claims or attempts something the computer can't do.
Linux (decided 2026-10-19), and Windows Lite since 2026-12-23 (its own short list).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from systems.desktop_settings import gsettings_desktop
from systems.quiet_failures import noted

from systems import edition as _edition

# "28 GB" machines report ~28.2 GiB; BMO's models need it (a deliberate minimum). Lite's one small brain needs 12.
MIN_RAM_GIB = _edition.MIN_RAM_GIB[_edition.edition()]
SAID_RAM_GB = _edition.SAID_RAM_GB[_edition.edition()]

# Tool -> Debian/Ubuntu package that provides it (named in "install X" advice).
PACKAGES = {
    "wmctrl": "wmctrl", "xdotool": "xdotool", "xrandr": "x11-xserver-utils", "pactl": "pulseaudio-utils",
    "xfconf-query": "xfconf", "gsettings": "libglib2.0-bin", "nmcli": "network-manager",
    "xprintidle": "xprintidle", "gtk-launch": "libgtk-3-bin", "pkexec": "pkexec", "ollama": "ollama",
    "pyatspi": "python3-pyatspi at-spi2-core", "systemctl": "systemd", "lightdm": "lightdm",
}
TOOLS = ("wmctrl", "xdotool", "xrandr", "pactl", "xfconf-query", "gsettings", "nmcli", "xprintidle",
         "gtk-launch", "pkexec", "systemctl", "ollama", "lightdm", "openscad")
KDE_TOOLS = ("kwriteconfig6", "kwriteconfig5")  # looked for on KDE only, so other desktops don't list them as missing
WINDOWS_TOOLS = ("powershell", "mpv", "ffplay", "dolphin", "git")  # Windows: Windows' own, and his installer's


@dataclass(frozen=True)
class Host:
    os_name: str = "Linux"
    distro: str = ""            # PRETTY_NAME, e.g. "Linux Mint 22.3"
    distro_family: str = ""     # ID + ID_LIKE, e.g. "linuxmint ubuntu debian"
    session: str = ""           # x11 / wayland / tty / ""
    desktop: str = ""           # e.g. "XFCE", "GNOME", "KDE"
    init: str = ""              # systemd or ""
    package_manager: str = ""   # apt / dnf / pacman / zypper / ""
    tools: dict = field(default_factory=dict)  # name -> bool
    ram_gib: float = 0.0
    cpu: str = ""

    @property
    def x11(self) -> bool:
        return self.session == "x11"

    @property
    def wayland(self) -> bool:
        return self.session == "wayland"

    def has(self, tool: str) -> bool:
        return bool(self.tools.get(tool))

    @property
    def desktop_name(self) -> str:
        names = {"xfce": "Xfce", "gnome": "GNOME", "kde": "KDE Plasma", "x-cinnamon": "Cinnamon",
                 "cinnamon": "Cinnamon", "mate": "MATE", "lxqt": "LXQt", "budgie": "Budgie", "windows": "Windows"}
        first = self.desktop.split(":")[0].lower()
        return names.get(first, self.desktop.split(":")[0] or "no desktop")

    def describe(self) -> str:
        if self.os_name == "Windows":   # "Windows 11", not "Windows 11 with Windows"
            return self.distro or self.os_name
        where = f"{self.distro or self.os_name} with {self.desktop_name}"
        return where + (f" on {self.session.upper() if self.session == 'x11' else self.session.capitalize()}"
                        if self.session in ("x11", "wayland") else "")


def _os_release(text: str | None = None) -> dict:
    if text is None:
        try:
            text = Path("/etc/os-release").read_text(encoding="utf-8")
        except OSError:
            text = ""
    values = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"')
    return values


def _pyatspi_available(python: str = "/usr/bin/python3") -> bool:
    if not (shutil.which(python) or os.path.exists(python)):
        return False
    try:
        return subprocess.run([python, "-c", "import pyatspi"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect_host(env=None, os_release_text=None, which=shutil.which, pyatspi=None, systemd_dir="/run/systemd/system",
                ram_gib=None, cpu=None, os_name=os.name, windows_release=None) -> Host:
    """The running computer. Every input can be replaced for tests (fake hosts)."""
    env = os.environ if env is None else env
    if os_name == "nt":   # Windows Lite (2026-12-23): none of the Linux tools or files
        import platform
        ram_gib, cpu = _ram_and_cpu(ram_gib, cpu)
        release = platform.release() if windows_release is None else windows_release
        return Host(os_name="Windows", distro=f"Windows {release}".strip(), session="windows", desktop="Windows",
                    tools={name: bool(which(name)) for name in WINDOWS_TOOLS}, ram_gib=ram_gib, cpu=cpu)
    release = _os_release(os_release_text)
    session = str(env.get("XDG_SESSION_TYPE") or "").lower()
    if not session:
        session = "wayland" if env.get("WAYLAND_DISPLAY") else "x11" if env.get("DISPLAY") else ""
    tools = {name: bool(which(name)) for name in TOOLS}
    if "kde" in str(env.get("XDG_CURRENT_DESKTOP") or "").lower().split(":"):
        tools.update({name: bool(which(name)) for name in KDE_TOOLS})
    tools["pyatspi"] = _pyatspi_available() if pyatspi is None else bool(pyatspi)
    manager = next((m for m in ("apt-get", "dnf", "pacman", "zypper") if which(m)), "")
    ram_gib, cpu = _ram_and_cpu(ram_gib, cpu)
    return Host(
        os_name="Linux", distro=release.get("PRETTY_NAME", ""),
        distro_family=" ".join(x for x in (release.get("ID", ""), release.get("ID_LIKE", "")) if x),
        session=session, desktop=str(env.get("XDG_CURRENT_DESKTOP") or env.get("DESKTOP_SESSION") or ""),
        init="systemd" if os.path.isdir(systemd_dir) else "", package_manager=manager.replace("-get", ""),
        tools=tools, ram_gib=float(ram_gib or 0.0), cpu=str(cpu or ""))


def _ram_and_cpu(ram_gib, cpu) -> tuple[float, str]:
    if ram_gib is None or cpu is None:
        try:
            from hardware import detect_hardware
            profile = detect_hardware()
            ram_gib = profile.ram_gb if ram_gib is None else ram_gib
            cpu = profile.cpu_name if cpu is None else cpu
        except Exception:
            noted("host.detect_host")
            ram_gib, cpu = ram_gib or 0.0, cpu or ""
    return float(ram_gib or 0.0), str(cpu or "")


@dataclass(frozen=True)
class Capability:
    key: str
    spoken: str        # "open and close apps"
    ok: bool
    why_not: str = ""  # "it needs X11 (this desktop runs Wayland)" / "install wmctrl"
    partial: str = ""  # works, with a limit worth saying


def _install(host: Host, *tools: str) -> str:
    missing = [t for t in tools if not host.has(t)]
    if not missing:
        return ""
    packages = " ".join(dict.fromkeys(PACKAGES.get(t, t) for t in missing))
    return f"install {packages}" if host.package_manager == "apt" else f"it needs {', '.join(missing)}"


def capabilities(host: Host, *, vision_files: bool | None = None, engine_ready: bool | None = None) -> list[Capability]:
    """What BMO can do here, in the order he'd say it."""
    if host.os_name == "Windows":
        return _windows_capabilities(host, engine_ready)
    caps = []

    def add(key, spoken, ok, why="", partial=""):
        caps.append(Capability(key, spoken, bool(ok), "" if ok else why, partial if ok else ""))

    enough_ram = host.ram_gib >= MIN_RAM_GIB
    add("models", "run my brain models", enough_ram and host.has("ollama"),
        (f"this computer has {host.ram_gib:.0f} GB of memory and I need {SAID_RAM_GB}" if not enough_ram
         else _install(host, "ollama")))
    gui = host.x11 or host.wayland
    no_x11 = "it needs an X11 desktop session" + (" (this one runs Wayland)" if host.wayland else "")
    # Launching works on Wayland too (gtk-launch); seeing windows needs X11 (P4, 2026-10-19).
    add("apps", "open, switch and close apps", (host.x11 and host.has("wmctrl")) or host.wayland,
        no_x11 if not host.x11 else _install(host, "wmctrl"),
        partial="but I can't see app windows here, so I can't check, switch or close them" if host.wayland else "")
    add("app_controls", "use buttons, menus and tabs in apps", gui and host.has("pyatspi"),
        "it needs a desktop session" if not gui else _install(host, "pyatspi"),
        partial="only in the window list I can see" if host.wayland else "")
    vision_ram = host.ram_gib >= MIN_RAM_GIB
    vision_ok = host.x11 and host.has("xdotool") and vision_ram and vision_files is not False
    add("click_by_sight", "click things by looking at the screen", vision_ok,
        no_x11 if not host.x11 else _install(host, "xdotool") or
        ("the vision helper's files aren't installed" if vision_files is False else "it needs 28 GB of memory"))
    add("screen", "change the screen resolution and fit it to the TV", host.x11 and host.has("xrandr"),
        "on Wayland the desktop's own display settings own the screen" if host.wayland else
        no_x11 if not host.x11 else _install(host, "xrandr"))
    add("sound", "change the volume and sound output", host.has("pactl"), _install(host, "pactl"))
    desktop = host.desktop.lower()
    xfce = "xfce" in desktop and host.has("xfconf-query")
    gnome = bool(gsettings_desktop(desktop)) and host.has("gsettings")  # GNOME-style, Cinnamon, MATE
    kde = "kde" in desktop.split(":") and (host.has("kwriteconfig6") or host.has("kwriteconfig5"))
    add("readability", "change text and pointer size", xfce or gnome or kde,
        f"I don't know how to change that on {host.desktop_name} yet",
        partial="" if xfce else "but only from your next login, and not hide the panel" if kde and not gnome
        else "but not hide the panel")
    # Without xprintidle the screensaver still works, timed from BMO's own window only.
    whole_desktop_idle = host.x11 and host.has("xprintidle")
    add("idle", "start the screensaver when nobody is using the computer", True,
        partial="" if whole_desktop_idle else
        "but I only notice activity in my own window" + (f"; {_install(host, 'xprintidle')} to fix that"
                                                          if host.x11 and _install(host, "xprintidle") else ""))
    add("appliance", "start by myself when the computer turns on", host.init == "systemd",
        "it needs systemd")
    add("cad", "make 3D-printable models", host.has("openscad"), _install(host, "openscad"))
    # Only what BMO can really do now: Wi-Fi by voice is planned (first boot), so it isn't listed yet.
    return caps


def _windows_capabilities(host: Host, engine_ready: bool | None = None) -> list[Capability]:
    """Windows Lite (2026-12-23), in the same words as on Linux. Nothing that clicks or types on the screen is listed:
    BMO doesn't do that on Windows. Nor the screen's resolution (Windows' own Settings change it), nor starting "when
    the computer turns on" (there he starts when the person signs in)."""
    if engine_ready is None:
        import config
        engine_ready = config.ENGINE_READY

    def cap(key, spoken, ok, why=""):
        return Capability(key, spoken, bool(ok), "" if ok else why)

    enough_ram = host.ram_gib >= _edition.MIN_RAM_GIB[_edition.LITE]   # Windows is always Lite
    return [
        cap("models", "run my brain models", enough_ram and engine_ready,
            f"this computer has {host.ram_gib:.0f} GB of memory and I need {_edition.SAID_RAM_GB[_edition.LITE]}"
            if not enough_ram
            else "it needs llama.cpp"),
        cap("apps", "open, switch and close apps", host.has("powershell"), "it needs powershell"),
        cap("sound", "change the volume and sound output", True),   # Windows' own Core Audio
        cap("readability", "change text and pointer size", False,
            f"I don't know how to change that on {host.desktop_name} yet"),
        cap("idle", "start the screensaver when nobody is using the computer", True),
    ]


def spoken_report(host: Host, caps: list[Capability]) -> str:
    """Two or three short sentences for 'what can you do on this computer?'."""
    ok = {c.key for c in caps if c.ok}

    def join(items):
        return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
    can = []
    if "models" in ok:
        can.append("run my brain models")
    if {"apps", "app_controls"} <= ok:
        can.append("open and use apps")
    elif "apps" in ok:
        can.append("open and close apps")
    elif "app_controls" in ok:
        can.append("use the buttons in apps")
    if "click_by_sight" in ok:
        can.append("click by looking")
    change = [word for key, word in (("screen", "the screen"), ("sound", "sound"), ("readability", "text size"))
              if key in ok]
    if change:
        can.append("change " + join(change))
    if "appliance" in ok:
        can.append("start by myself")
    text = f"This is {host.describe()}."
    if can:
        text += " Here I can " + (join(can) if len(can) < 3 else ", ".join(can[:-1]) + ", and " + can[-1]) + "."
    apps = next((c for c in caps if c.key == "apps" and c.ok and c.partial), None)
    if apps:
        text += " " + apps.partial.replace("but ", "", 1)[0].upper() + apps.partial.replace("but ", "", 1)[1:] + "."
    cannot = [c for c in caps if not c.ok]
    for c in cannot[:2]:  # one sentence each: two reasons in one sentence ran together (P4)
        text += f" I can't {c.spoken}, because {c.why_not}."
    if len(cannot) > 2:
        text += f" {len(cannot) - 2} more things are in the full report."
    limited = [c for c in caps if c.ok and c.partial and c.key == "idle"]
    if limited and not cannot:
        text += " One limit: for the screensaver " + limited[0].partial.replace("but ", "").replace("; ", ". To fix that, ").replace(" to fix that", "") + "."
    return text


def printed_report(host: Host, caps: list[Capability]) -> str:
    lines = [f"Computer: {host.describe()}", f"CPU: {host.cpu or 'unknown'}   Memory: {host.ram_gib:.1f} GiB",
             f"Init: {host.init or 'unknown'}   Packages: {host.package_manager or 'unknown'}", ""]
    for c in caps:
        mark = "yes " if c.ok else "NO  "
        detail = f" ({c.partial})" if c.partial else f": {c.why_not}" if not c.ok else ""
        lines.append(f"{mark} {c.spoken}{detail}")
    missing = sorted(t for t, ok in host.tools.items() if not ok)
    if missing:
        lines.append("")
        lines.append("Tools not found: " + ", ".join(missing))
    return "\n".join(lines)
