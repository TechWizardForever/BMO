#!/usr/bin/env bash
# BMO's own Python 3.12 (2026-12-22, the owner's OK): Astral's standalone build through uv, kept in BMO's data folder
# (~/.bemo/python), so the system's Python and its upgrades can't break BMO (Linux Mint 27 and Ubuntu 26.04 have only
# Python 3.14, and an upgrade removed the 3.12 BMO's folder ran on). uv is pinned and checked against its SHA-256; uv
# checks the Python it downloads against its own pinned checksums. Prints the Python's path on the last line.
# Tests override BEMO_DATA_DIR, BEMO_UV_URL and BEMO_UV_SHA256.
set -euo pipefail

UV_VERSION="0.13.13"
UV_URL="${BEMO_UV_URL:-https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz}"
UV_SHA256="${BEMO_UV_SHA256:-f5721ccf97321af0b405ca7d615a830a332848e3dfb293bcd93e95c829ab37a9}"
PYTHON_VERSION="${BEMO_OWN_PYTHON_VERSION:-3.12}"
DATA="${BEMO_DATA_DIR:-$HOME/.bemo}"
ROOT="$DATA/python"
UV="$ROOT/uv-$UV_VERSION/uv"
export UV_PYTHON_INSTALL_DIR="$ROOT/versions" UV_PYTHON_PREFERENCE=only-managed UV_NO_CONFIG=1 UV_CACHE_DIR="$ROOT/cache"
export UV_PYTHON_INSTALL_BIN=0 UV_PYTHON_INSTALL_REGISTRY=0   # nothing put on the system's PATH

if [ ! -x "$UV" ]; then
  mkdir -p "$ROOT/download" "$ROOT/uv-$UV_VERSION"
  archive="$ROOT/download/uv-$UV_VERSION.tar.gz"
  if [ ! -f "$archive" ] || [ "$(sha256sum "$archive" | cut -d' ' -f1)" != "$UV_SHA256" ]; then
    echo "Downloading uv $UV_VERSION (about 17 MB) for BMO's own Python..." >&2
    curl -fL --retry 5 --retry-all-errors --connect-timeout 20 -o "$archive.part" "$UV_URL"
    if [ "$(sha256sum "$archive.part" | cut -d' ' -f1)" != "$UV_SHA256" ]; then
      rm -f "$archive.part"
      echo "ERROR: uv doesn't match its published checksum, so it wasn't used." >&2
      exit 1
    fi
    mv "$archive.part" "$archive"
  fi
  tar -xzf "$archive" -C "$ROOT/uv-$UV_VERSION" --strip-components=1
fi
if ! PY="$("$UV" python find "$PYTHON_VERSION" 2>/dev/null)"; then
  echo "Downloading Python $PYTHON_VERSION (about 30 MB), kept in $ROOT..." >&2
  "$UV" python install "$PYTHON_VERSION" >&2
  PY="$("$UV" python find "$PYTHON_VERSION")"
fi
echo "$PY"
