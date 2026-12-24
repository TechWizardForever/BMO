"""'Hey BMO, eject the USB' (2026-11-01): unmounts the stick and powers it off, then checks it really let go, so
it's safe to pull out. Live, the brain said "USB ejected." with nothing behind it."""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

_STICK = r"(?:usb(?: (?:stick|drive|key))?|thumb ?drive|flash ?drive|memory stick|stick|external drive)"
_ASK = re.compile(r"^(?:eject|unmount|dismount|safely (?:eject|remove|unmount)|remove|unplug|disconnect|take out)"
                  r"(?: (?:the|my|this|that|your))? " + _STICK + r"(?: safely)?$"
                  r"|^eject$"
                  r"|^(?:make|get) (?:the |my )?" + _STICK + r" (?:safe|ready) to (?:remove|unplug|pull out)$"
                  # "Is it safe to remove the USB?" (hunt 2026-12-22: Main, which could say yes with it still mounted)
                  r"|^(?:is it|its) (?:safe|ok|okay) to (?:remove|unplug|pull out|take out) (?:the |my |this |that )?" + _STICK
                  + r"(?: now)?$")


def is_request(text: str) -> bool:
    """'eject the USB' / 'unmount my USB stick' / 'safely remove the USB drive' / 'eject'."""
    from systems.media_phrases import clean
    return bool(_ASK.match(clean(text)))


def _mounted() -> dict[str, str]:
    """Mount point -> block device."""
    import psutil
    return {str(part.mountpoint): str(part.device) for part in psutil.disk_partitions(all=False)}


def _whole_disk(device: str, run) -> str:
    """/dev/sdb1 -> /dev/sdb: powering off works on the whole stick."""
    done = run(["lsblk", "-no", "PKNAME", device], capture_output=True, text=True, timeout=10)
    parent = (done.stdout or "").strip().splitlines()
    return f"/dev/{parent[0].strip()}" if done.returncode == 0 and parent and parent[0].strip() else device


def eject(root: str | Path, *, run=subprocess.run, mounted=_mounted) -> dict:
    """{'ok': True} once `root` is really unmounted, else {'ok': False, 'why': 'busy' | 'failed'}. Never asks for a
    password: udisks either allows it for the person at the computer or it fails."""
    if os.name == "nt" and run is subprocess.run:   # a made-up udisks (tests) gets the Linux steps
        return eject_windows(root)
    root = str(root)
    device = mounted().get(root)
    if not device:
        return {"ok": False, "why": "failed"}
    try:
        done = run(["udisksctl", "unmount", "--no-user-interaction", "-b", device],
                   capture_output=True, text=True, timeout=120)  # writes still in memory go to the stick first
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "why": "failed"}
    if done.returncode != 0:
        busy = "busy" in f"{done.stderr} {done.stdout}".lower()
        return {"ok": False, "why": "busy" if busy else "failed"}
    if root in mounted():
        return {"ok": False, "why": "failed"}
    try:  # the light goes out on most sticks; unmounted is already safe, so a failure here changes nothing
        run(["udisksctl", "power-off", "--no-user-interaction", "-b", _whole_disk(device, run)],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass
    return {"ok": True}


# Windows (2026-12-23): the drive let go of the way Windows' own "Eject" does it (Microsoft's KB 165721), with no
# administrator for a removable drive: locked (refused while a program has a file open on it: "busy"), dismounted
# (writes still in memory go to the stick first), then ejected.
GENERIC_READ, GENERIC_WRITE, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING = 0x80000000, 0x40000000, 1, 2, 3
FSCTL_LOCK_VOLUME, FSCTL_DISMOUNT_VOLUME = 0x00090018, 0x00090020
IOCTL_STORAGE_MEDIA_REMOVAL, IOCTL_STORAGE_EJECT_MEDIA = 0x002D4804, 0x002D4808


def eject_windows(root: str | Path, kernel32=None, sleep=time.sleep) -> dict:
    import ctypes
    from ctypes import wintypes
    letter = str(root)[:2]
    if len(letter) != 2 or not letter[0].isalpha() or letter[1] != ":":
        return {"ok": False, "why": "failed"}
    if kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                             wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                             wintypes.LPVOID]
    handle = kernel32.CreateFileW(f"\\\\.\\{letter.upper()}", GENERIC_READ | GENERIC_WRITE,
                                  FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
    if not handle or handle == ctypes.c_void_p(-1).value:
        return {"ok": False, "why": "failed"}
    returned = wintypes.DWORD()

    def control(code, data=None, size=0) -> bool:
        return bool(kernel32.DeviceIoControl(handle, code, data, size, None, 0, ctypes.byref(returned), None))

    try:
        for _ in range(20):   # two seconds for a program that's just closing its file there
            if control(FSCTL_LOCK_VOLUME):
                break
            sleep(0.1)
        else:
            return {"ok": False, "why": "busy"}
        if not control(FSCTL_DISMOUNT_VOLUME):
            return {"ok": False, "why": "failed"}
        allow = ctypes.c_ubyte(0)   # PREVENT_MEDIA_REMOVAL with PreventMediaRemoval false
        control(IOCTL_STORAGE_MEDIA_REMOVAL, ctypes.byref(allow), 1)
        control(IOCTL_STORAGE_EJECT_MEDIA)   # dismounted is safe to pull out already; this turns most sticks off
        return {"ok": True}
    finally:
        kernel32.CloseHandle(handle)

