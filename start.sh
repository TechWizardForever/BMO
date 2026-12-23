#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

# The folder's Python gone, or another version standing in its place (Linux Mint 27 upgrades python3 to 3.14,
# 2026-12-22): its packages are for the one in pyvenv.cfg.
venv_python_broken() {
  [ -e .venv/pyvenv.cfg ] || return 1
  want="$(sed -n 's/^version *= *\([0-9]*\.[0-9]*\).*/\1/p' .venv/pyvenv.cfg | head -n 1)"
  have="$(.venv/bin/python -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)" || return 0
  [ -n "$want" ] && [ "$want" != "$have" ]
}

if [ -x .venv/bin/python ] && ! venv_python_broken; then
  PYTHON=.venv/bin/python
elif [ -e .venv ]; then
  # Its Python was taken away, likely by a system upgrade (Linux Mint 27 has 3.14 only, 2026-12-22): the system's
  # own Python has none of BMO's packages, so starting with it only crashed, over and over.
  echo "BMO's Python environment (.venv) is broken: the Python it runs on was removed, probably by a system upgrade." >&2
  exit 1
else
  PYTHON=python3
fi

# Never block everyday boot on multi-minute Ollama benchmark runs.
# Opt in explicitly with BEMO_AUTOTUNE_ON_STARTUP=1 when tuning hardware;
# CPU-topology fallback or previously stored hardware tuning remains active.
if [ "${BEMO_SKIP_HARDWARE_AUTOTUNE:-0}" != "1" ] && [ "${BEMO_AUTOTUNE_ON_STARTUP:-0}" = "1" ]; then
  "$PYTHON" hardware_autotune.py ensure || \
    echo "WARNING: Bemo hardware benchmark was unavailable; using topology fallback." >&2
fi

# Developer escape hatch for debugging the UI without the parent process.
if [ "${BEMO_NO_SUPERVISOR:-0}" = "1" ]; then
  exec "$PYTHON" __init__.py
fi

# Appliance mode: the permanent Supervisor and lightweight Hey-Bemo wake listener
# start at login. The full UI/LLM/STT/TTS stack starts only after "Hey Bemo".
# Set BEMO_START_FULL_ON_LOGIN=1 only for debugging/legacy behavior.
if [ "${BEMO_START_FULL_ON_LOGIN:-0}" = "1" ]; then
  exec "$PYTHON" supervisor.py run -- "$PYTHON" __init__.py
fi
exec "$PYTHON" supervisor.py run --standby -- "$PYTHON" __init__.py
