#!/usr/bin/env python3
"""BMO's Linux packages on each kind of Linux (roadmap #2, 2026-12-23). installer/apt-packages.txt and the rest name
them as Debian, Ubuntu and Mint do; Fedora (dnf), Arch (pacman) and openSUSE (zypper) call some of them otherwise, or
don't need them. Every name here was checked against Fedora 44's, Arch's and openSUSE Tumbleweed's real package lists
that night. Standard library only: install.sh runs it before BMO's Python exists, and the updater uses it to check and
install.

    python3 installer/system_packages.py manager                         apt, dnf, pacman, zypper, or nothing
    python3 installer/system_packages.py names [--manager M] NAME|FILE...   this Linux's names for Debian's
    python3 installer/system_packages.py names --missing NAME|FILE...       only those not installed yet
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

APT, DNF, PACMAN, ZYPPER = "apt", "dnf", "pacman", "zypper"
# Debian's name: (Fedora's names, Arch's names); () where that Linux needs nothing for it. A name not here is the
# same everywhere (git, curl, cmake, ...).
OTHER_NAMES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "python3-venv": ((), ()),  # BMO brings his own Python (installer/own_python.sh)
    "python3-dev": (("python3-devel",), ()),
    "portaudio19-dev": (("portaudio-devel",), ("portaudio",)),
    "libsndfile1": (("libsndfile",), ("libsndfile",)),
    "tesseract-ocr": (("tesseract", "tesseract-langpack-eng"), ("tesseract", "tesseract-data-eng")),
    "lm-sensors": (("lm_sensors",), ("lm_sensors",)),
    "pkexec": (("polkit",), ("polkit",)),  # pkexec comes with polkit there
    "polkitd": ((), ()),
    "python3-pyatspi": (("python3-pyatspi",), ("python-atspi",)),
    "python3-gi": (("python3-gobject",), ("python-gobject",)),
    "gir1.2-gtk-3.0": (("gtk3",), ("gtk3",)),
    "x11-xserver-utils": (("xset", "xrandr", "xrdb", "xmodmap"), ("xorg-xset", "xorg-xrandr", "xorg-xrdb", "xorg-xmodmap")),
    "dbus-x11": (("dbus-x11",), ()),  # Arch's dbus has dbus-launch
    "ffmpeg": (("ffmpeg-free",), ("ffmpeg",)),
    "build-essential": (("gcc", "gcc-c++", "make"), ("base-devel",)),
    "xvfb": (("xorg-x11-server-Xvfb",), ("xorg-server-xvfb",)),
    "python3-tk": (("python3-tkinter",), ("tk",)),
    "xprintidle": ((), ("xprintidle",)),  # Fedora hasn't got it: BMO's own idle check then (optional)
    "libfuse2t64": (("fuse-libs",), ("fuse2",)),
    "libfuse2": (("fuse-libs",), ("fuse2",)),
    # Coding jobs only (never required)
    "nodejs": (("nodejs24", "nodejs24-bin"), ("nodejs",)),
    "npm": (("nodejs24-npm-bin",), ("npm",)),
    "golang-go": (("golang",), ("go",)),
    "rustc-1.97": (("rust",), ("rust",)),
    "cargo-1.97": (("cargo",), ()),  # Arch's rust has cargo
    "default-jdk-headless": (("java-25-openjdk-headless",), ("jdk-openjdk",)),
}


# openSUSE (2026-12-23): Debian's name: openSUSE Tumbleweed's names, () where it needs nothing; a name not here is the
# same there. The python3- ones are names Tumbleweed's Python packages provide (python3-atspi is python313-atspi's),
# so they hold when its Python moves on; the rest are its real package names.
SUSE_NAMES: dict[str, tuple[str, ...]] = {
    "python3-venv": (),  # BMO brings his own Python (installer/own_python.sh)
    "python3-dev": ("python3-devel",),
    "portaudio19-dev": ("portaudio-devel",),
    "tesseract-ocr": ("tesseract-ocr", "tesseract-ocr-traineddata-eng"),
    "lm-sensors": ("sensors",),
    "pkexec": ("polkit",),  # pkexec comes with polkit there
    "polkitd": (),
    "python3-pyatspi": ("python3-atspi",),
    "python3-gi": ("python3-gobject",),
    "gir1.2-gtk-3.0": ("typelib-1_0-Gtk-3_0",),
    "x11-xserver-utils": ("xset", "xrandr", "xrdb", "xmodmap"),
    "dbus-x11": ("dbus-1-daemon",),  # dbus-launch is in it there
    "build-essential": ("gcc", "gcc-c++", "make"),
    "xvfb": ("xorg-x11-server-Xvfb",),
    "libfuse2t64": ("libfuse2",),
    # Coding jobs only (never required)
    "nodejs": ("nodejs-default",),
    "npm": ("npm-default",),
    "golang-go": ("go",),
    "rustc-1.97": ("rust",),
    "cargo-1.97": ("cargo",),
    "default-jdk-headless": ("java-25-openjdk-headless",),
}


# A package another one does the job of (2026-12-23): RPM Fusion's full ffmpeg replaces Fedora's ffmpeg-free, and the
# two conflict. A PC that has it already has what BMO needs, and asking dnf for ffmpeg-free there failed the whole
# install (one dnf call for every package), and every update after it.
STANDS_IN: dict[str, dict[str, tuple[str, ...]]] = {DNF: {"ffmpeg-free": ("ffmpeg",)}}


def manager(which=shutil.which) -> str:
    """This Linux's package manager, as BMO knows it: apt, dnf, pacman, zypper, or "" for none of them."""
    for name, tool in ((APT, "apt-get"), (DNF, "dnf"), (PACMAN, "pacman"), (ZYPPER, "zypper")):
        if which(tool):
            return name
    return ""


def names(debian_names, kind: str) -> list[str]:
    """This Linux's names for Debian's, in order, each once."""
    out: list[str] = []
    for name in debian_names:
        if kind == ZYPPER:
            mapped = SUSE_NAMES.get(name, (name,))
        elif kind == APT or name not in OTHER_NAMES:
            mapped = (name,)
        else:
            mapped = OTHER_NAMES[name][0 if kind == DNF else 1]
        out += [n for n in mapped if n not in out]
    return out


def read_list(path) -> list[str]:
    """The names in one of installer/'s lists (comments left out)."""
    text = Path(path).read_text(encoding="utf-8")
    return [word for line in text.splitlines() for word in line.split("#")[0].split()]


def installed_check(kind: str, packages: list[str]) -> list[str]:
    """The command that prints what's installed of `packages` (see installed_from)."""
    if kind == DNF:
        others = [other for name in packages for other in STANDS_IN[DNF].get(name, ())]
        return ["rpm", "-q", "--qf", "%{NAME} installed\n", *packages, *others]
    if kind == ZYPPER:  # by what provides each one, as python3-atspi is no package's own name there
        return ["sh", "-c", 'for p in "$@"; do rpm -q --whatprovides "$p" >/dev/null 2>&1 && echo "$p installed"; done',
                "sh", *packages]
    if kind == PACMAN:
        return ["pacman", "-Q", *packages]
    return ["dpkg-query", "-W", "-f=${Package} ${Status}\n", *packages]


def installed_from(kind: str, output: str) -> set[str]:
    """The installed names in installed_check's output."""
    found = set()
    for line in str(output or "").splitlines():
        parts = line.split()
        if not parts:
            continue
        if kind == APT and line.strip().endswith("install ok installed"):
            found.add(parts[0].split(":")[0])
        elif kind in (DNF, ZYPPER) and len(parts) == 2 and parts[1] == "installed":  # not "package X is not installed"
            found.add(parts[0])
        elif kind == PACMAN and len(parts) == 2:
            found.add(parts[0])
    found |= {name for name, others in STANDS_IN.get(kind, {}).items() if any(other in found for other in others)}
    return found


def missing(own: list[str], kind: str, run=subprocess.run) -> list[str]:
    """Of this Linux's names, those not installed (or done by what stands in for them); all of them when that can't
    be checked."""
    if not own:
        return []
    try:
        done = run(installed_check(kind, own), capture_output=True, text=True, timeout=120, check=False,
                   env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError):
        return list(own)
    have = installed_from(kind, done.stdout)
    return [name for name in own if name not in have]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("manager")
    asked = sub.add_parser("names")
    asked.add_argument("--manager", default="")
    asked.add_argument("--missing", action="store_true", help="only the ones not installed yet")
    asked.add_argument("lists", nargs="+", help="Debian package names, or files of them")
    args = parser.parse_args(argv)
    if args.what == "manager":
        print(manager())
        return 0
    debian = []
    for item in args.lists:
        debian += read_list(item) if Path(item).is_file() else [item]
    kind = args.manager or manager() or APT
    own = names(debian, kind)
    print(" ".join(missing(own, kind) if args.missing else own))
    return 0


if __name__ == "__main__":
    sys.exit(main())
