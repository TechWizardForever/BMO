#!/usr/bin/env python3
"""Write THIRD_PARTY_NOTICES.md: what BMO is built from and under which licence (installer plan I6).

The brains, voice and tools are listed by hand below; the Python packages come from the exact package list
(installer/requirements.lock) and each package's own metadata in BMO's environment. --check compares.
"""
from __future__ import annotations

import argparse
import importlib.metadata as md
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "THIRD_PARTY_NOTICES.md"

BY_HAND = """# Third-party notices

BMO's own code is licensed under the GNU General Public License, version 3 (`LICENSE`). BMO is a free,
non-commercial fan project; it is not affiliated with or endorsed by the owners of Adventure Time. BMO's
name and look belong to them.

## Brains, voice and speech (downloaded or bundled)

| Part | Where it comes from | Licence |
|---|---|---|
| Main, Engineering, Coding brains (Qwen3 30B-A3B, Qwen3-Coder 30B-A3B) | Alibaba Qwen, via Ollama | Apache-2.0 |
| Emergency brain (Qwen3 4B) | Alibaba Qwen, via Ollama | Apache-2.0 |
| Heavy Coding brain (Qwen3.6 35B-A3B, bartowski's Q4_K_M build; on PCs with 27 GiB of memory or more) | Alibaba Qwen, via Hugging Face (`bartowski/Qwen_Qwen3.6-35B-A3B-GGUF`) | Apache-2.0 |
| Vision brain (Gemma 4 26B-A4B, Google's 4-bit build) | Google, via Hugging Face (`google/gemma-4-26B-A4B-it-qat-q4_0-gguf`) | Apache-2.0 |
| BMO's engine (ik_llama.cpp, built on each PC) | ikawrakow/ik_llama.cpp on GitHub | MIT |
| Ollama 0.40.5 | ollama/ollama on GitHub | MIT |
| Whisper base.en / tiny.en / small.en (faster-whisper conversions; small.en for memos) | OpenAI; Systran | MIT |
| Silero VAD (shipped inside faster-whisper) | Silero | MIT |
| Piper 1.8 (`piper-tts`) | OHF-Voice/piper1-gpl | GPL-3.0; source: https://github.com/OHF-Voice/piper1-gpl |
| BMO's Piper voice (`en_US-bemo-best-v3`, release voice-1) | fan-made by BMO's maker for this non-commercial project | see the note above about the character |
| openWakeWord and its feature models | dscripka/openWakeWord | Apache-2.0 |
| BMO's "Hey BMO" detector (`assets/wakeword/hey_bmo.onnx`) | trained for this project with openWakeWord from synthetic voices; the training data includes ACAV100M features | CC BY-NC-SA 4.0 (non-commercial, credit, same licence for changes) |

## Lettering

| Part | Where it comes from | Licence |
|---|---|---|
| Silkscreen pixel font (`assets/fonts/Silkscreen-Regular.ttf`, `assets/fonts/Silkscreen-Bold.ttf`), on BMO's screens | The Silkscreen Project Authors, via Google Fonts | SIL Open Font License 1.1 (`assets/fonts/Silkscreen-OFL.txt`) |
| Jersey 10 pixel font (`assets/fonts/Jersey10-Regular.ttf`), in the frame editor | The Soft Type Project Authors (Sarah Cadigan-Fried), via Google Fonts | SIL Open Font License 1.1 (`assets/fonts/Jersey10-OFL.txt`) |

## Weather, sky and radio information (fetched when asked, or while alerts are on)

| What | Where it comes from | Terms | What it's told |
|---|---|---|---|
| Forecasts and looking up towns | Open-Meteo | CC BY 4.0 | Your saved town's coordinates, rounded to about a kilometer, or the name of a town you ask about |
| Severe weather alerts | US National Weather Service | Public domain | The same rounded coordinates |
| Rain radar | US National Weather Service, through the Iowa Environmental Mesonet | Public domain | Which map squares to send, each about 150 miles wide |
| Map under the radar | OpenStreetMap contributors | ODbL; credited on the radar screen | The same map squares |
| Space station orbit | CelesTrak | Free to use | Nothing about you |
| Solar storm forecast | NOAA Space Weather Prediction Center | Public domain | Nothing about you |
| Radio stations | Radio Browser (radio-browser.info), a free and open station directory | Free to use | The style or station name you ask for; the stream then comes from the station itself |

The moon, planets, space station passes, eclipses and meteor showers are worked out on your own computer.

## Python packages (exact versions from installer/requirements.lock, for coding jobs installer/coding-packages.lock, and on Windows installer/windows.lock)

| Package | Version | Licence (from the package's metadata) |
|---|---|---|
"""


# installer/windows.lock's packages aren't installed on Linux, so their licences are kept here (from their metadata on
# Windows Python, 2026-12-23)
WINDOWS_ONLY = {"colorama": "BSD License", "pefile": "MIT", "pywin32-ctypes": "BSD-3-Clause", "win32-setctime": "MIT"}


def licence(name: str) -> str:
    if name in WINDOWS_ONLY:
        return WINDOWS_ONLY[name]
    meta = md.metadata(name)
    text = (meta.get("License-Expression") or "").strip()
    if not text:
        classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
        text = ", ".join(c for c in classifiers if c != "OSI Approved")
    if not text:
        raw = (meta.get("License") or "").strip().splitlines()
        text = raw[0][:60] if raw else ""
    return (text or "see the package").replace("|", "/")


def render() -> str:
    rows = []
    lines = (ROOT / "installer" / "requirements.lock").read_text().splitlines()
    for extra in ("coding-packages.lock", "windows.lock"):
        path = ROOT / "installer" / extra
        lines += path.read_text().splitlines() if path.is_file() else []
    for line in sorted({l for l in lines if l and not l.startswith("#") and "==" in l}, key=str.lower):
        name, version = line.split("==", 1)  # a package in two lists at one version is listed once
        rows.append(f"| {name} | {version} | {licence(name)} |")
    return BY_HAND + "\n".join(rows) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = render()
    if args.check:
        same = OUT.is_file() and OUT.read_text() == text
        print("THIRD_PARTY_NOTICES.md is up to date." if same else "THIRD_PARTY_NOTICES.md is out of date.")
        return 0 if same else 1
    OUT.write_text(text)
    print(f"Wrote {OUT.name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
