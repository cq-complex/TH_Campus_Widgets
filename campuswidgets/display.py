import ctypes
import logging
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from time import monotonic


RETRY_DISPLAY = 83
RESET_DISPLAY = 84
RESTART_DISPLAY_LABEL = "重启程序(可能修复部分DPI问题)"


def prepare_windows_display():
    if sys.platform != "win32":
        return False
    for name in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_FONT_DPI", "QT_ENABLE_HIGHDPI_SCALING",
                 "QT_SCALE_FACTOR_ROUNDING_POLICY", "QT_USE_PHYSICAL_DPI", "QT_AUTO_SCREEN_SCALE_FACTOR",
                 "QT_DEVICE_PIXEL_RATIO"):
        os.environ.pop(name, None)
    platform = os.environ.get("QT_QPA_PLATFORM", "windows").split(":", 1)[0]
    if platform != "windows":
        return False
    os.environ["QT_QPA_PLATFORM"] = "windows:dpiawareness=2"
    user32 = ctypes.windll.user32
    per_monitor_v2 = ctypes.c_void_p(-4)
    user32.SetProcessDpiAwarenessContext(per_monitor_v2)
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext(per_monitor_v2)
    return True


@dataclass(frozen=True)
class DisplaySample:
    monitor: int
    scale: int
    dpi: int
    qt_ratio: float
    widget_ratio: float | None = None

    def matches(self):
        return (self.scale > 0 and self.dpi > 0
                and abs(self.scale / 100 - self.dpi / 96) < 0.02
                and abs(self.dpi / 96 - self.qt_ratio) < 0.02
                and (self.widget_ratio is None or abs(self.dpi / 96 - self.widget_ratio) < 0.02))


def sample_display(window):
    user32 = ctypes.windll.user32
    monitor_from_window = user32.MonitorFromWindow
    monitor_from_window.argtypes = (wintypes.HWND, wintypes.DWORD)
    monitor_from_window.restype = wintypes.HMONITOR
    hwnd = int(window.winId())
    monitor = monitor_from_window(hwnd, 2)
    scale = ctypes.c_int()
    if monitor:
        get_scale = ctypes.windll.shcore.GetScaleFactorForMonitor
        get_scale.argtypes = (wintypes.HMONITOR, ctypes.POINTER(ctypes.c_int))
        if get_scale(monitor, ctypes.byref(scale)) != 0:
            scale.value = 0
    get_dpi = user32.GetDpiForWindow
    get_dpi.argtypes = (wintypes.HWND,)
    get_dpi.restype = wintypes.UINT
    return DisplaySample(monitor or 0, scale.value, get_dpi(hwnd), window.windowHandle().devicePixelRatio(),
                         window.devicePixelRatioF())


class LoginDisplayGate:
    def __init__(self):
        self.started = monotonic()
        self.sample = None
        self.stable_since = self.started

    def check(self, sample, now, already_retried=False):
        if sample != self.sample:
            self.sample = sample
            self.stable_since = now
            logging.info("Login display sample %s", sample)
        elapsed = now - self.started
        stable = now - self.stable_since >= 2
        if elapsed >= 4 and stable and sample.matches():
            return "show"
        if elapsed >= 10:
            if stable and sample.scale and sample.dpi and not sample.matches() and not already_retried:
                return "retry"
            return "show"
        return "wait"

    def check_visible(self, sample, now, can_retry):
        if sample != self.sample:
            self.sample = sample
            self.stable_since = now
            logging.info("Display sample after login %s", sample)
        if can_retry and sample.scale and sample.dpi and not sample.matches() and now - self.stable_since >= 3:
            return "retry"
        return "stop" if now - self.started >= 90 else "wait"
