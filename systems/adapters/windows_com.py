"""The few Windows COM objects BMO uses (2026-12-23), through ctypes: no pywin32 or comtypes to install. A COM object
is a pointer to a table of functions; `method` calls one by its place in that table, as the Windows SDK's headers
list them. The installer's Start menu shortcuts (IShellLinkW) use this. Only for Windows; importable anywhere."""
from __future__ import annotations

import ctypes

CLSCTX_INPROC_SERVER = 1
_PROTOTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_HRESULT = getattr(ctypes, "HRESULT", ctypes.c_long)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


def guid(text: str) -> GUID:
    """'{00021401-0000-0000-C000-000000000046}' as a GUID."""
    digits = text.strip("{}").replace("-", "")
    raw = bytes.fromhex(digits)
    found = GUID(int.from_bytes(raw[0:4], "big"), int.from_bytes(raw[4:6], "big"), int.from_bytes(raw[6:8], "big"))
    found.Data4[:] = list(raw[8:16])
    return found


def method(pointer, index: int, *argtypes, restype=_HRESULT):
    """The object's function at that place in its table, to call with the arguments after `this`. A failing HRESULT
    raises OSError (ctypes does that for HRESULT results)."""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    function = _PROTOTYPE(restype, ctypes.c_void_p, *argtypes)(table[index])
    return lambda *args: function(pointer, *args)


def release(pointer) -> None:
    if pointer:
        method(pointer, 2, restype=ctypes.c_ulong)()


def create(clsid: str, iid: str, ole32=None) -> ctypes.c_void_p:
    """A new object of that class, as that interface. COM is started on this thread first."""
    # COM may be started on this thread already (S_FALSE), or as the other threading kind (SDL's sound does that):
    # either way objects can be made, so its answer isn't checked.
    (ole32 or ctypes.windll.ole32).CoInitialize(None)
    pointer = ctypes.c_void_p()
    (ole32 or ctypes.oledll.ole32).CoCreateInstance(ctypes.byref(guid(clsid)), None, CLSCTX_INPROC_SERVER,
                                                    ctypes.byref(guid(iid)), ctypes.byref(pointer))
    return pointer


def query(pointer, iid: str) -> ctypes.c_void_p:
    """The same object as another of its interfaces (IUnknown::QueryInterface)."""
    other = ctypes.c_void_p()
    method(pointer, 0, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(guid(iid)),
                                                                            ctypes.byref(other))
    return other


CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
IID_SHELL_LINK_W = "{000214F9-0000-0000-C000-000000000046}"
IID_PERSIST_FILE = "{0000010B-0000-0000-C000-000000000046}"
# IShellLinkW's table: IUnknown's three, then GetPath 3 ... SetDescription 7, SetWorkingDirectory 9, SetArguments 11,
# SetIconLocation 17, SetPath 20. IPersistFile's Save is 6.
_SET_DESCRIPTION, _SET_FOLDER, _SET_ARGUMENTS, _SET_ICON, _SET_PATH, _SAVE = 7, 9, 11, 17, 20, 6


def make_shortcut(link, target, arguments: str = "", folder: str = "", icon: str = "", description: str = "",
                  make=create) -> None:
    """A .lnk file at `link` that starts `target` with those arguments (Windows' own shortcut format)."""
    shell_link = make(CLSID_SHELL_LINK, IID_SHELL_LINK_W)
    persist = None
    try:
        text = ctypes.c_wchar_p
        method(shell_link, _SET_PATH, text)(str(target))
        method(shell_link, _SET_ARGUMENTS, text)(arguments)
        method(shell_link, _SET_FOLDER, text)(str(folder))
        if icon:
            method(shell_link, _SET_ICON, text, ctypes.c_int)(str(icon), 0)
        method(shell_link, _SET_DESCRIPTION, text)(description)
        persist = query(shell_link, IID_PERSIST_FILE)
        method(persist, _SAVE, text, ctypes.c_int)(str(link), 1)
    finally:
        release(persist)
        release(shell_link)
