"""On Windows (2026-12-24) BMO's face and brain engine end with the Supervisor that started them. In the Windows test
his Supervisor was ended while they ran: they ran on with nothing managing them, his face answering everything with an
error, and BMO from the Start menu then started a second face and engine beside them (two faces with the microphone
open, 10 GB of engines). On Linux systemd ends everything of his service.

So the Supervisor puts them in a Windows job object of his own, which Windows closes when he's gone, ending what's in
it. Only what's put in it: what they start is left out of it (a venv's python.exe ends its own child, his face, with
it), so an app BMO opened, the desktop pet and the update launcher go on. And before a Supervisor starts, any face or
engine of his that no Supervisor started is ended, as his installer does before it installs."""
from __future__ import annotations

import ctypes
import ntpath
import os

from systems.quiet_failures import noted

KILL_ON_JOB_CLOSE, SILENT_BREAKAWAY_OK = 0x2000, 0x1000
EXTENDED_LIMITS = 9   # JobObjectExtendedLimitInformation
SET_QUOTA, TERMINATE = 0x0100, 0x0001
ENGINES = ("llama-server.exe",)


class _Basic(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32)]


class _Limits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _kernel32():
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return kernel32


class Job:
    """A job object that ends what's in it when this program ends, however it ends. Its handle is never inherited,
    so nothing it starts keeps the job open."""

    def __init__(self, kernel32=None):
        self.kernel32 = kernel32 or _kernel32()
        self.handle = self.kernel32.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _Limits()
        limits.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE | SILENT_BREAKAWAY_OK
        if not self.kernel32.SetInformationJobObject(self.handle, EXTENDED_LIMITS, ctypes.byref(limits),
                                                     ctypes.sizeof(limits)):
            error = ctypes.get_last_error()
            self.kernel32.CloseHandle(self.handle)
            raise ctypes.WinError(error)

    def add(self, pid: int) -> bool:
        process = self.kernel32.OpenProcess(SET_QUOTA | TERMINATE, False, int(pid))
        if not process:
            return False   # ended already
        try:
            return bool(self.kernel32.AssignProcessToJobObject(self.handle, process))
        finally:
            self.kernel32.CloseHandle(process)


_MINE: Job | None = None


def end_with_me(pid: int) -> bool:
    """The program `pid` ends when this one does. False off Windows, or where Windows wouldn't."""
    global _MINE
    if os.name != "nt":
        return False
    try:
        if _MINE is None:
            _MINE = Job()
        return _MINE.add(pid)
    except OSError:
        noted("windows_jobs.end_with_me")
        return False


def _names(words) -> list[str]:
    return [ntpath.basename(str(word)).lower() for word in words or ()]


def _supervisor(words) -> bool:
    return "supervisor.py" in _names(words)


def _face(words) -> bool:
    return "__init__.py" in _names(words) and not _supervisor(words)


def left_behind(home, processes=None, me=None) -> list:
    """BMO's faces and brain engines running from his folder that no running Supervisor started."""
    import psutil
    me = me or psutil.Process()
    mine = {me.pid, *(parent.pid for parent in me.parents())}
    folder = ntpath.normcase(str(home)).rstrip("\\") + "\\"
    found = []
    for process in (psutil.process_iter() if processes is None else processes):
        try:   # a program this person may not look at, or one that ended meanwhile, is passed by
            if process.pid in mine:
                continue
            words = process.cmdline()
            try:
                program = process.exe()
            except OSError:   # Wine doesn't say: the first word of its command line does
                program = (words or [""])[0]
            if not ntpath.normcase(str(program or "")).startswith(folder):
                continue
            if not (ntpath.basename(str(program)).lower() in ENGINES or _face(words)):
                continue
            if any(_supervisor(parent.cmdline()) for parent in process.parents()):
                continue   # a running Supervisor's own
        except (psutil.Error, OSError):
            continue
        found.append(process)
    return found


def end_left_behind(home, processes=None, me=None, wait=None) -> int:
    """Ends them; how many there were. Only on Windows: on Linux systemd does."""
    if os.name != "nt" and processes is None:
        return 0
    import psutil
    found = left_behind(home, processes, me)
    for process in found:
        try:
            process.terminate()
        except psutil.Error:
            pass
    (wait or psutil.wait_procs)(found, timeout=10)
    return len(found)
