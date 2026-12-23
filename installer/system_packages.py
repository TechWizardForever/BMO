#!/usr/bin/env python3
"""BMO's Linux packages on each kind of Linux (roadmap #2, 2026-12-23). installer/apt-packages.txt and the rest name
them as Debian, Ubuntu and Mint do; Fedora (dnf) and Arch (pacman) call some of them otherwise, or don't need them.
Every name here was checked against Fedora 44's and Arch's real package lists that night. Standard library only:
install.sh runs it before BMO's Python exists, and the updater uses it to check and install.

    python3 installer/system_packages.py manager                         apt, dnf, pacman, or nothing
    python3 installer/system_packages.py names [--manager M] NAME|FILE...   this Linux's names for Debian's
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

APT, DNF, PACMAN = "apt", "dnf", "pacman"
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


def manager(which=shutil.which) -> str:
    """This Linux's package manager, as BMO knows it: apt, dnf, pacman, or "" for none of them."""
    for name, tool in ((APT, "apt-get"), (DNF, "dnf"), (PACMAN, "pacman")):
        if which(tool):
            return name
    return ""


def names(debian_names, kind: str) -> list[str]:
    """This Linux's names for Debian's, in order, each once."""
    out: list[str] = []
    for name in debian_names:
        if kind == APT or name not in OTHER_NAMES:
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
        return ["rpm", "-q", "--qf", "%{NAME} installed\n", *packages]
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
        elif kind == DNF and len(parts) == 2 and parts[1] == "installed":  # not "package X is not installed"
            found.add(parts[0])
        elif kind == PACMAN and len(parts) == 2:
            found.add(parts[0])
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("manager")
    asked = sub.add_parser("names")
    asked.add_argument("--manager", default="")
    asked.add_argument("lists", nargs="+", help="Debian package names, or files of them")
    args = parser.parse_args(argv)
    if args.what == "manager":
        print(manager())
        return 0
    debian = []
    for item in args.lists:
        debian += read_list(item) if Path(item).is_file() else [item]
    print(" ".join(names(debian, args.manager or manager() or APT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
