"""Sound settings on Windows (2026-12-23): volume, mute, and which output plays, through Windows' own Core Audio
(the MMDevice API) by ctypes, as systems/sound.py's PactlSound does them with pactl on Linux. Windows' volume goes up
to 100, not 150. Picking the output (or microphone) uses the interface Windows' own sound settings use
(IPolicyConfig); it isn't in Windows' documentation, so a Windows without it says so instead."""
from __future__ import annotations

import ctypes

from systems.adapters import windows_com as com

CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_ENDPOINT_VOLUME = "{5CDF2C82-841E-4546-9722-0CF74078229A}"
CLSID_POLICY_CONFIG = "{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}"
IID_POLICY_CONFIG = "{F8679F50-850A-41CF-9C72-430F290290C8}"
FRIENDLY_NAME = ("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 14)   # PKEY_Device_FriendlyName
RENDER, CAPTURE, ACTIVE, CONSOLE, ROLES = 0, 1, 1, 0, (0, 1, 2)   # eRender, eCapture, DEVICE_STATE_ACTIVE, eConsole
VT_LPWSTR = 31
# The tables' places (the Windows SDK's mmdeviceapi.h, endpointvolume.h, propsys.h)
_ENUM_ENDPOINTS, _DEFAULT_ENDPOINT = 3, 4
_COUNT, _ITEM = 3, 4
_ACTIVATE, _OPEN_PROPERTIES, _GET_ID = 3, 4, 5
_GET_VALUE = 5
_SET_SCALAR, _GET_SCALAR, _SET_MUTE, _GET_MUTE = 7, 9, 14, 15
_SET_DEFAULT = 13


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", com.GUID), ("pid", ctypes.c_ulong)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3), ("pointer", ctypes.c_void_p),
                ("more", ctypes.c_ulonglong * 2)]


class CoreAudio:
    """The calls WindowsSound needs; tests use a made-up one."""

    def __init__(self, ole32=None):
        self._ole32 = ole32

    @property
    def ole32(self):
        if self._ole32 is None:
            self._ole32 = ctypes.oledll.ole32
        return self._ole32

    def _enumerator(self):
        return com.create(CLSID_ENUMERATOR, IID_ENUMERATOR, self._ole32)

    def devices(self, flow: int) -> list[dict]:
        """Each working device of that kind: {"id", "name", "volume" 0..1, "muted", "default"}."""
        enumerator = self._enumerator()
        try:
            default = self._default_id(enumerator, flow)
            found = ctypes.c_void_p()
            com.method(enumerator, _ENUM_ENDPOINTS, ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p))(
                flow, ACTIVE, ctypes.byref(found))
            try:
                count = ctypes.c_uint()
                com.method(found, _COUNT, ctypes.POINTER(ctypes.c_uint))(ctypes.byref(count))
                devices = []
                for index in range(count.value):
                    device = ctypes.c_void_p()
                    com.method(found, _ITEM, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(index,
                                                                                            ctypes.byref(device))
                    try:
                        devices.append(self._describe(device, default))
                    finally:
                        com.release(device)
                return devices
            finally:
                com.release(found)
        finally:
            com.release(enumerator)

    def _default_id(self, enumerator, flow: int) -> str:
        device = ctypes.c_void_p()
        try:
            com.method(enumerator, _DEFAULT_ENDPOINT, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                flow, CONSOLE, ctypes.byref(device))
        except OSError:   # no device of that kind at all
            return ""
        try:
            return self._id(device)
        finally:
            com.release(device)

    def _id(self, device) -> str:
        text = ctypes.c_wchar_p()
        com.method(device, _GET_ID, ctypes.POINTER(ctypes.c_wchar_p))(ctypes.byref(text))
        try:
            return text.value or ""
        finally:
            ctypes.windll.ole32.CoTaskMemFree(text)

    def _describe(self, device, default: str) -> dict:
        device_id = self._id(device)
        level, muted = self._volume(device)
        return {"id": device_id, "name": self._name(device) or device_id, "volume": level, "muted": muted,
                "default": device_id == default}

    def _name(self, device) -> str:
        store = ctypes.c_void_p()
        com.method(device, _OPEN_PROPERTIES, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p))(0, ctypes.byref(store))
        try:
            key = PROPERTYKEY(com.guid(FRIENDLY_NAME[0]), FRIENDLY_NAME[1])
            value = PROPVARIANT()
            com.method(store, _GET_VALUE, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
                ctypes.byref(key), ctypes.byref(value))
            try:
                return ctypes.wstring_at(value.pointer) if value.vt == VT_LPWSTR and value.pointer else ""
            finally:
                ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
        finally:
            com.release(store)

    def _endpoint_volume(self, device):
        volume = ctypes.c_void_p()
        com.method(device, _ACTIVATE, ctypes.POINTER(com.GUID), ctypes.c_ulong, ctypes.c_void_p,
                   ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(com.guid(IID_ENDPOINT_VOLUME)),
                                                    com.CLSCTX_INPROC_SERVER, None, ctypes.byref(volume))
        return volume

    def _volume(self, device) -> tuple[float, bool]:
        volume = self._endpoint_volume(device)
        try:
            level, muted = ctypes.c_float(), ctypes.c_int()
            com.method(volume, _GET_SCALAR, ctypes.POINTER(ctypes.c_float))(ctypes.byref(level))
            com.method(volume, _GET_MUTE, ctypes.POINTER(ctypes.c_int))(ctypes.byref(muted))
            return float(level.value), bool(muted.value)
        finally:
            com.release(volume)

    def _default_device(self, flow: int):
        enumerator = self._enumerator()
        try:
            device = ctypes.c_void_p()
            com.method(enumerator, _DEFAULT_ENDPOINT, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                flow, CONSOLE, ctypes.byref(device))
            return device
        finally:
            com.release(enumerator)

    def set_level(self, level: float | None = None, muted: bool | None = None) -> None:
        """The main output's volume (0..1) or mute."""
        device = self._default_device(RENDER)
        try:
            volume = self._endpoint_volume(device)
            try:
                if level is not None:
                    com.method(volume, _SET_SCALAR, ctypes.c_float, ctypes.c_void_p)(max(0.0, min(1.0, level)), None)
                if muted is not None:
                    com.method(volume, _SET_MUTE, ctypes.c_int, ctypes.c_void_p)(int(bool(muted)), None)
            finally:
                com.release(volume)
        finally:
            com.release(device)

    def set_default(self, device_id: str) -> None:
        """That device plays (or hears) everything from now on, for every kind of sound."""
        try:
            policy = com.create(CLSID_POLICY_CONFIG, IID_POLICY_CONFIG, self._ole32)
        except OSError as exc:
            raise RuntimeError("this Windows doesn't let BMO pick the sound output") from exc
        try:
            for role in ROLES:
                com.method(policy, _SET_DEFAULT, ctypes.c_wchar_p, ctypes.c_int)(device_id, role)
        finally:
            com.release(policy)


class WindowsSound:
    """PactlSound's calls, on Windows."""

    def __init__(self, audio=None):
        self.audio = audio or CoreAudio()

    @staticmethod
    def available() -> bool:
        return hasattr(ctypes, "oledll")

    def _outputs(self, flow: int):
        from systems.sound import Output
        try:
            found = self.audio.devices(flow)
        except OSError as exc:
            raise RuntimeError(f"Windows didn't say what plays sound ({exc})") from exc
        return [Output(d["id"], d["name"], round(d["volume"] * 100) if flow == RENDER else 0, d["muted"], d["default"])
                for d in found]

    def outputs(self):
        return self._outputs(RENDER)

    def inputs(self):
        return self._outputs(CAPTURE)

    def current(self):
        return next((output for output in self.outputs() if output.default), None)

    def _change(self, change):
        try:
            change()
        except OSError as exc:   # as pactl's failures: a RuntimeError the caller reports
            raise RuntimeError(f"Windows didn't change it ({exc})") from exc

    def use_input(self, name: str) -> None:
        self._change(lambda: self.audio.set_default(name))

    def set_volume(self, percent: int):
        self._change(lambda: self.audio.set_level(level=max(0, min(100, int(percent))) / 100))
        return self.current()

    def set_mute(self, muted: bool):
        self._change(lambda: self.audio.set_level(muted=muted))
        return self.current()

    def use_output(self, output):
        """Windows moves what's playing to it by itself."""
        self._change(lambda: self.audio.set_default(output.name))
        return self.current()
