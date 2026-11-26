import ctypes
import logging
from ctypes import wintypes


class WindowsWindowOrder:
    GW_HWNDPREV = 3
    GWL_EXSTYLE = -20
    WS_EX_TOPMOST = 0x00000008
    DWMWA_CLOAKED = 14
    HWND_TOPMOST = -1
    SWP_NOACTIVATE = 0x0010
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    EVENT_SYSTEM_FOREGROUND = 0x0003

    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.get_window = user32.GetWindow
        self.get_window.argtypes = (wintypes.HWND, wintypes.UINT)
        self.get_window.restype = wintypes.HWND
        self.get_style = user32.GetWindowLongW
        self.get_style.argtypes = (wintypes.HWND, ctypes.c_int)
        self.get_style.restype = wintypes.LONG
        self.get_rect = user32.GetWindowRect
        self.get_rect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        self.get_rect.restype = wintypes.BOOL
        self.is_visible = user32.IsWindowVisible
        self.is_visible.argtypes = (wintypes.HWND,)
        self.is_visible.restype = wintypes.BOOL
        self.is_minimized = user32.IsIconic
        self.is_minimized.argtypes = (wintypes.HWND,)
        self.is_minimized.restype = wintypes.BOOL
        self.set_window_pos = user32.SetWindowPos
        self.set_window_pos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.UINT)
        self.set_window_pos.restype = wintypes.BOOL
        self.dwm_attribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
        self.dwm_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        self.dwm_attribute.restype = ctypes.c_long
        self.event_callback_type = ctypes.WINFUNCTYPE(
            None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG,
            wintypes.DWORD, wintypes.DWORD,
        )
        self.set_event_hook = user32.SetWinEventHook
        self.set_event_hook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, self.event_callback_type,
                                        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
        self.set_event_hook.restype = wintypes.HANDLE
        self.unhook_event = user32.UnhookWinEvent
        self.unhook_event.argtypes = (wintypes.HANDLE,)
        self.unhook_event.restype = wintypes.BOOL
        self.foreground_hook = None
        self.foreground_callback = None

    def watch_foreground(self, callback):
        if self.foreground_hook:
            return
        self.foreground_callback = self.event_callback_type(lambda *_: callback())
        event = self.EVENT_SYSTEM_FOREGROUND
        self.foreground_hook = self.set_event_hook(event, event, None, self.foreground_callback, 0, 0, 0)

    def stop_watching(self):
        if self.foreground_hook:
            self.unhook_event(self.foreground_hook)
            self.foreground_hook = None
        self.foreground_callback = None

    def needs_raise(self, window, ignored):
        if not self.get_style(window, self.GWL_EXSTYLE) & self.WS_EX_TOPMOST:
            return True
        bounds = wintypes.RECT()
        if not self.get_rect(window, ctypes.byref(bounds)):
            return False
        return any(previous not in ignored and self.overlaps(previous, bounds)
                   for previous in self.windows_above(window))

    def windows_above(self, window):
        seen = {window}
        previous = self.get_window(window, self.GW_HWNDPREV)
        while previous and previous not in seen:
            seen.add(previous)
            yield previous
            previous = self.get_window(previous, self.GW_HWNDPREV)

    def overlaps(self, window, bounds):
        if not self.is_visible(window) or self.is_minimized(window):
            return False
        rect = wintypes.RECT()
        if not self.get_rect(window, ctypes.byref(rect)):
            return False
        if (max(rect.left, bounds.left) >= min(rect.right, bounds.right)
                or max(rect.top, bounds.top) >= min(rect.bottom, bounds.bottom)):
            return False
        cloaked = wintypes.DWORD()
        self.dwm_attribute(window, self.DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return not cloaked.value

    def raise_without_focus(self, window):
        flags = self.SWP_NOACTIVATE | self.SWP_NOMOVE | self.SWP_NOSIZE
        if not self.set_window_pos(window, self.HWND_TOPMOST, 0, 0, 0, 0, flags):
            logging.debug("Could not restore the topmost window: %s", ctypes.get_last_error())
