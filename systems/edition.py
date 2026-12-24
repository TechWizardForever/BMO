"""Which BMO this is (roadmap #5, 2026-12-23): the full one, or Lite, with one small brain and no project mode, for a
16 GB PC. `install.sh --lite` writes "lite" in BMO's data folder (the file "edition"); BEMO_EDITION=lite or full
decides for one run. On Windows he's always Lite (the owner, 2026-12-23: "It needs to be the lite version with all
the fun features and Only the lite brain"). Standard library only: the installer's pre-check reads it before BMO's
Python exists."""
from __future__ import annotations

import os
from pathlib import Path

FULL, LITE = "full", "lite"
EDITION_FILE = "edition"
# "28 GB" machines report about 28.2 GiB; "16 GB" laptops 13 to 15.6, as the graphics take their share: the least
# each edition's brains run in (Lite's, Bolt, takes about 6.3 GB, and Windows and the rest of BMO need room too)
MIN_RAM_GIB = {FULL: 27.5, LITE: 13.0}
SAID_RAM_GB = {FULL: 28, LITE: 16}  # the same, said as people say it


def data_root(env=None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("BEMO_DATA_DIR") or str(Path.home() / ".bemo")).expanduser()


def edition(data: Path | None = None, env=None, os_name: str = os.name) -> str:
    if os_name == "nt":
        return LITE
    env = os.environ if env is None else env
    said = str(env.get("BEMO_EDITION", "")).strip().lower()
    if not said:
        try:
            said = (Path(data or data_root(env)) / EDITION_FILE).read_text(encoding="utf-8").strip().lower()
        except (OSError, UnicodeError):
            said = ""
    return LITE if said == LITE else FULL


def is_lite(data: Path | None = None, env=None) -> bool:
    return edition(data, env) == LITE
