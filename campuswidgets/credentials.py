"""Generic credentials scoped to the current Windows user."""
import ctypes as c
from ctypes import wintypes as w
import sys


class Credential(c.Structure):
    _fields_ = [("flags", w.DWORD), ("type", w.DWORD), ("target", w.LPWSTR),
                ("comment", w.LPWSTR), ("written", w.FILETIME), ("size", w.DWORD),
                ("blob", c.c_void_p), ("persist", w.DWORD), ("count", w.DWORD),
                ("attributes", c.c_void_p), ("alias", w.LPWSTR), ("user", w.LPWSTR)]


def credential(variable, value=None):
    if sys.platform != "win32":
        if value is None:
            return ""
        raise OSError("Windows only")
    api = c.WinDLL("advapi32", use_last_error=True)
    target = "CampusWidgets/" + variable
    if value is None:
        ptr = c.POINTER(Credential)()
        if not api.CredReadW(target, 1, 0, c.byref(ptr)):
            return ""
        try:
            return c.string_at(ptr.contents.blob, ptr.contents.size).decode("ascii", errors="replace")
        finally:
            api.CredFree(ptr)
    if not value:
        if not api.CredDeleteW(target, 1, 0) and c.get_last_error() != 1168:
            raise c.WinError(c.get_last_error())
        return
    if not value.isascii() or not value.isprintable() or " " in value:
        raise ValueError
    buf = c.create_string_buffer(value.encode("ascii"))
    item = Credential(type=1, target=target, size=len(value), blob=c.addressof(buf), persist=2, user=variable)
    if not api.CredWriteW(c.byref(item), 0):
        raise c.WinError(c.get_last_error())
