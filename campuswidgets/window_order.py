import ctypes
import logging
from ctypes import wintypes


class WindowsWindowOrder:
    GW_HWNDPREV = 3
    GW_HWNDNEXT = 2
    GW_OWNER = 4
    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    WS_EX_TOPMOST = 0x00000008
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    WS_CAPTION = 0x00C00000
    WS_THICKFRAME = 0x00040000
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    DWMWA_CLOAKED = 14
    HWND_TOP = 0
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOACTIVATE = 0x0010
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOOWNERZORDER = 0x0200
    EVENT_SYSTEM_FOREGROUND = 0x0003

    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.get_window = user32.GetWindow
        self.get_window.argtypes = (wintypes.HWND, wintypes.UINT)
        self.get_window.restype = wintypes.HWND
        self.get_top_window = user32.GetTopWindow
        self.get_top_window.argtypes = (wintypes.HWND,)
        self.get_top_window.restype = wintypes.HWND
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

    def platform_rectangles(self, excluded=()):
        """Return visible desktop app frame bounds in native pixels, front first."""
        excluded = set(excluded)
        seen = set()
        window = self.get_top_window(None)
        result = []
        while window and window not in seen:
            seen.add(window)
            if window not in excluded and self.is_visible(window) and not self.is_minimized(window):
                style = self.get_style(window, self.GWL_STYLE)
                extended = self.get_style(window, self.GWL_EXSTYLE)
                if (not extended & (self.WS_EX_TOOLWINDOW | self.WS_EX_TRANSPARENT)
                        and (extended & self.WS_EX_APPWINDOW or (
                            ((style & self.WS_CAPTION) == self.WS_CAPTION or style & self.WS_THICKFRAME)
                            and not self.get_window(window, self.GW_OWNER)
                        ))):
                    cloaked = wintypes.DWORD()
                    self.dwm_attribute(window, self.DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
                    if not cloaked.value:
                        rect = wintypes.RECT()
                        visible = self.dwm_attribute(window, self.DWMWA_EXTENDED_FRAME_BOUNDS,
                                                     ctypes.byref(rect), ctypes.sizeof(rect)) == 0
                        if visible or self.get_rect(window, ctypes.byref(rect)):
                            if rect.right - rect.left >= 64 and rect.bottom - rect.top >= 48:
                                result.append((rect.left, rect.top, rect.right, rect.bottom))
            window = self.get_window(window, self.GW_HWNDNEXT)
        return result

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

    def covered_by_ordinary_window(self, window, own_windows):
        bounds = wintypes.RECT()
        if not self.get_rect(window, ctypes.byref(bounds)):
            return False
        return any(above not in own_windows and not self.is_topmost(above) and self.overlaps(above, bounds)
                   for above in self.windows_above(window))

    def keep_below_topmost(self, window, own_windows=(), *, force=False):
        if self.is_topmost(window):
            self.raise_without_focus(window, after=self.HWND_NOTOPMOST)
        elif force or self.covered_by_ordinary_window(window, own_windows):
            self.raise_without_focus(window, after=self.HWND_TOP)
        if self.covered_by_ordinary_window(window, own_windows):
            # HWND_TOP can leave the order unchanged. Moving out of the topmost group
            # explicitly puts this window at the front of the normal group without focus.
            self.raise_without_focus(window)
            self.raise_without_focus(window, after=self.HWND_NOTOPMOST)

    def is_topmost(self, window):
        return bool(self.get_style(window, self.GWL_EXSTYLE) & self.WS_EX_TOPMOST)

    def raise_without_focus(self, window, after=HWND_TOPMOST):
        flags = self.SWP_NOACTIVATE | self.SWP_NOMOVE | self.SWP_NOSIZE | self.SWP_NOOWNERZORDER
        if not self.set_window_pos(window, after, 0, 0, 0, 0, flags):
            logging.debug("Could not update topmost window order: %s", ctypes.get_last_error())
