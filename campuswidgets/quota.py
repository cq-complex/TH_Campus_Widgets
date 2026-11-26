import ctypes
import json
import math
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from shutil import which

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import __version__

QUOTA_LEVELS = ("充足", "足够", "告急", "即将用尽", "耗尽")
QUOTA_LEVEL_COLORS = ("#40b777", "#d6aa28", "#eb873a", "#e9474b", "#e9474b")


def quota_level(remaining):
    for index, floor in enumerate((75, 40, 15)):
        if remaining >= floor:
            return index
    return 3 if remaining > 0 else 4


@dataclass(frozen=True)
class QuotaWindow:
    label: str
    remaining: float
    reset: datetime | None

    def text(self):
        suffix = f" · {self.reset:%m-%d %H:%M:%S} 重置" if self.reset else ""
        level = QUOTA_LEVELS[quota_level(self.remaining)]
        return f"{self.label} · 状态：{level}{suffix}"

    @property
    def reset_lead(self):
        return {"5 小时": 180, "每周": 10800}.get(self.label, 0)

    def nearing_reset(self, now):
        return bool(self.reset and 0 < (self.reset - now).total_seconds() <= self.reset_lead)


def parse_quota(result):
    buckets = result.get("rateLimitsByLimitId")
    snapshot = buckets.get("codex") if isinstance(buckets, dict) else None
    snapshot = snapshot or result.get("rateLimits")
    if not isinstance(snapshot, dict):
        return []
    windows = []
    for key, fallback in (("primary", "主要时段"), ("secondary", "次要时段"), ("individualLimit", "个人上限")):
        raw = snapshot.get(key)
        if not isinstance(raw, dict):
            continue
        value = raw.get("remainingPercent" if key == "individualLimit" else "usedPercent")
        if type(value) not in (int, float) or not 0 <= value <= 100:
            continue
        minutes = raw.get("windowDurationMins")
        label = {300: "5 小时", 10080: "每周", 1440: "每日"}.get(minutes, fallback) if type(minutes) is int else fallback
        if type(minutes) is int and minutes > 0 and label == fallback:
            label = f"{minutes // 60} 小时" if minutes % 60 == 0 else f"{minutes} 分钟"
        reset = None
        timestamp = raw.get("resetsAt")
        if type(timestamp) in (int, float) and 0 < timestamp < 253402300799 and math.isfinite(timestamp):
            try:
                reset = datetime.fromtimestamp(timestamp)
            except (OverflowError, OSError, ValueError):
                pass
        remaining = value if key == "individualLimit" else 100 - value
        windows.append(QuotaWindow(label, remaining, reset))
    return windows


def codex_executable(configured):
    if configured:
        path = Path(configured)
        return str(path) if path.is_file() else ""
    executable = which("codex.exe" if os.name == "nt" else "codex")
    if executable:
        return executable
    if os.name == "nt" and "LOCALAPPDATA" in os.environ:
        local = Path(os.environ["LOCALAPPDATA"])
        path = local / "Microsoft" / "WindowsApps" / "codex.exe"
        if path.is_file():
            return str(path)
        folder = local / "OpenAI" / "Codex" / "bin"
        for path in (folder / "codex.exe", *sorted(folder.glob("*/codex.exe"), reverse=True)):
            if path.is_file():
                return str(path)
    return ""


class QuotaReader(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.started.connect(self.initialize)
        self.process.readyReadStandardOutput.connect(self.read_available)
        self.process.errorOccurred.connect(self.process_failed)
        self.process.finished.connect(self.process_finished)
        self.timeout = QTimer(self, singleShot=True, interval=18000)
        self.timeout.timeout.connect(lambda: self.finish("查询超时，请检查网络或 Codex 登录状态。"))
        self.windows = []
        self.updated = None
        self.status = ""
        self.restricted = False
        self.pending = False

    def clear(self):
        self.pending = False
        self.timeout.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
        self.windows, self.updated, self.status, self.restricted = [], None, "", False
        self.changed.emit()

    def refresh(self, configured=""):
        if self.pending or self.process.state() != QProcess.ProcessState.NotRunning:
            return
        executable = codex_executable(configured)
        if not executable:
            self.finish("找不到 Codex。请安装并登录，或在设置中选择 codex.exe。")
            return
        self.pending = True
        self.status = "正在查询额度…"
        self.changed.emit()
        self.timeout.start()
        arguments = ["app-server", "--listen", "stdio://"]
        extracted = getattr(sys, "_MEIPASS", None)
        if os.name == "nt" and extracted:
            # The external executable should resolve its own DLLs, outside the PyInstaller bundle.
            set_directory = ctypes.windll.kernel32.SetDllDirectoryW
            set_directory.argtypes = (ctypes.c_wchar_p,)
            set_directory(None)
            try:
                self.process.start(executable, arguments)
            finally:
                set_directory(extracted)
        else:
            self.process.start(executable, arguments)

    def send(self, message):
        self.process.write(json.dumps(message).encode("utf-8") + b"\n")

    def initialize(self):
        self.send({"id": 1, "method": "initialize",
                   "params": {"clientInfo": {"name": "campuswidgets", "title": "CampusWidgets", "version": __version__}}})

    def read_available(self):
        while self.pending and self.process.canReadLine():
            try:
                message = json.loads(bytes(self.process.readLine()))
            except (ValueError, UnicodeError):
                continue
            if not isinstance(message, dict):
                continue
            result = message.get("result")
            if message.get("id") == 1:
                if isinstance(result, dict):
                    self.send({"method": "initialized"})
                    self.send({"id": 2, "method": "account/rateLimits/read", "params": {}})
                else:
                    self.finish("Codex 不支持所需的额度接口，请更新 Codex。")
            elif message.get("id") == 2:
                if not isinstance(result, dict):
                    self.finish("无法读取额度，请确认 Codex 已登录 ChatGPT、联网且有额度查询权限。")
                    continue
                windows = parse_quota(result)
                if not windows:
                    self.finish("当前 Codex 账户没有返回可显示的额度窗口。")
                    continue
                self.windows = windows
                self.restricted = result.get("ordinaryUsageAllowed") is False
                self.updated = datetime.now()
                self.finish("")

    def process_failed(self, error):
        if self.pending and error != QProcess.ProcessError.Crashed:
            self.finish("无法运行 Codex，请检查可执行文件设置。")

    def process_finished(self, *_):
        self.read_available()
        if self.pending:
            self.finish("Codex 未返回额度，请确认登录状态和网络。")

    def finish(self, status):
        self.pending = False
        self.timeout.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
        self.status = status
        self.changed.emit()
