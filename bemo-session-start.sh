#!/usr/bin/env bash
# Starts the Bemo systemd user service *from inside the desktop session* (any desktop).
# This is intentionally an XDG-autostart bridge: it imports the real X11/audio
# session environment before systemd launches the long-lived Supervisor.
set -u
cd "$(dirname "$0")"

if ! command -v systemctl >/dev/null 2>&1; then
  exec ./start.sh
fi

# The folder's Python gone, or another version standing in its place (Linux Mint 27 upgrades python3 to 3.14,
# 2026-12-22): its packages are for the one in pyvenv.cfg.
venv_python_broken() {
  [ -e .venv/pyvenv.cfg ] || return 1
  want="$(sed -n 's/^version *= *\([0-9]*\.[0-9]*\).*/\1/p' .venv/pyvenv.cfg | head -n 1)"
  have="$(.venv/bin/python -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)" || return 0
  [ -n "$want" ] && [ "$want" != "$have" ]
}

# A system upgrade can take away the Python BMO's folder runs on (Linux Mint 27 has 3.14 only, 2026-12-22): say so on
# the desktop, instead of a BMO that silently never starts.
if { [ -L .venv/bin/python ] && [ ! -e .venv/bin/python ]; } || venv_python_broken; then
  message="BMO can't start: the Python his folder runs on was removed, probably by a system upgrade. His files are safe."
  if command -v notify-send >/dev/null 2>&1; then
    notify-send -u critical "BMO" "$message" || true
  elif command -v zenity >/dev/null 2>&1; then
    zenity --warning --title="BMO" --text="$message" >/dev/null 2>&1 &
  fi
  exit 1
fi

VARS=()
for var in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR XDG_SESSION_TYPE XDG_CURRENT_DESKTOP PULSE_SERVER WAYLAND_DISPLAY; do
  if [ -n "${!var:-}" ]; then
    VARS+=("$var")
  fi
done
if [ "${#VARS[@]}" -gt 0 ]; then
  systemctl --user import-environment "${VARS[@]}" >/dev/null 2>&1 || true
  if command -v dbus-update-activation-environment >/dev/null 2>&1; then
    dbus-update-activation-environment --systemd "${VARS[@]}" >/dev/null 2>&1 || true
  fi
fi

# Bemo owns CRT idle protection. Do not let the X server blank/power down the
# display underneath the Windows-95 saver/fullscreen UI.
if [ -n "${DISPLAY:-}" ] && command -v xset >/dev/null 2>&1; then
  xset s off >/dev/null 2>&1 || true
  xset s noblank >/dev/null 2>&1 || true
  xset -dpms >/dev/null 2>&1 || true
fi

systemctl --user daemon-reload >/dev/null 2>&1 || true
systemctl --user reset-failed bemo.service >/dev/null 2>&1 || true
exec systemctl --user start bemo.service
