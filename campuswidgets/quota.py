import ctypes
import json
import logging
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
QUOTA_RESET_LABELS = ("5 小时", "每周")
QUOTA_WINDOW_SECONDS = {"5 小时": 5 * 3600, "每周": 7 * 86400}
QUOTA_RESET_LEADS = {"5 小时": 180, "每周": 10800}
QUOTA_NOT_STARTED = "未开始使用"
INITIALIZE_TIMEOUT_MS = 20000
REQUEST_TIMEOUT_MS = 30000
RETRY_DELAY_MS = 1500
AUTOMATIC_RETRIES = 5


def quota_percent(value):
    """Keep compact labels without turning a partial balance into 0% or 100%."""
    if 0 < value < 0.01:
        return "<0.01%"
    if 99.99 < value < 100:
        return ">99.99%"
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def quota_not_started(label, reset, now, *, full_balance):
    duration = QUOTA_WINDOW_SECONDS.get(label)
    if not full_balance or duration is None or reset is None:
        return False
    # Match whole countdown seconds at receipt, before any UI rounding.
    seconds = math.ceil(reset.timestamp() - now.timestamp())
    return duration - 2 <= seconds <= duration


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
    not_started: bool = False
    provider: str = "Codex"
    # Optional API duration for nonstandard windows. Never infer it from time left.
    period_seconds: int = 0

    @property
    def window_key(self):
        return self.label.rsplit(" · ", 1)[-1] if self.provider == "Antigravity" else self.label

    @property
    def cycle_seconds(self):
        return self.period_seconds or QUOTA_WINDOW_SECONDS.get(self.window_key, 86400 if self.window_key == "每日" else 0)

    @property
    def status_label(self):
        return QUOTA_LEVELS[quota_level(self.remaining)]

    def text(self):
        suffix = f" · {self.reset:%m-%d %H:%M:%S} 重置" if self.reset else (
            f" · {QUOTA_NOT_STARTED}" if self.not_started else "")
        # Additional model groups do not have rings of their own.
        detail = "" if self.label in QUOTA_RESET_LABELS else f" · {quota_percent(self.remaining)}"
        return f"{self.label} · 状态：{self.status_label}{detail}{suffix}"

    @property
    def reset_lead(self):
        return QUOTA_RESET_LEADS.get(self.window_key, 0)

    def ahead_of_pace(self, now, lead, percent):
        duration = QUOTA_WINDOW_SECONDS.get(self.window_key)
        if not duration or not self.reset or self.not_started or self.remaining <= 0:
            return False
        seconds = (self.reset - now).total_seconds()
        return lead < seconds <= duration and self.remaining * duration < percent * seconds

    def nearing_reset(self, now, lead=None):
        if lead is None:
            lead = self.reset_lead
        return bool(not self.not_started and self.reset and 0 < (self.reset - now).total_seconds() <= lead)


def due_quota_resets(windows, now, attempted):
    due = {}
    for window in windows:
        if (window.label in QUOTA_RESET_LABELS and window.reset is not None and window.reset <= now
                and window.reset > attempted.get(window.label, datetime.min)):
            due[window.label] = max(window.reset, due.get(window.label, datetime.min))
    return due


def quota_pet_notices(state, now, windows=(), *, fresh=True, near_leads=None):
    """Track only confirmed active windows, keyed by their reported reset timestamp."""
    near_leads = QUOTA_RESET_LEADS if near_leads is None else near_leads
    state = {label: dict(entry) for label, entry in state.items()}
    cues = []
    timestamp = now.timestamp()
    for label in QUOTA_RESET_LABELS:
        entry = state.get(label, {})
        if (deadline := entry.get("active")) is not None and deadline <= timestamp:
            entry.pop("active")
            if deadline > entry.get("reset_notified", 0):
                cues.append(("quota_reset", {"window": label}))
                entry["reset_notified"] = deadline
    for window in windows:
        if window.label not in QUOTA_RESET_LABELS:
            continue
        if window.not_started:
            if fresh:
                state.get(window.label, {}).pop("active", None)
            continue
        if not window.reset:
            continue
        deadline = window.reset.timestamp()
        if deadline <= timestamp:
            continue
        entry = state.get(window.label, {})
        if deadline <= entry.get("reset_notified", 0):
            continue
        values = {"window": window.label, "remaining": quota_percent(window.remaining)}
        if fresh:
            state[window.label] = entry
            entry["active"] = deadline
            if quota_level(window.remaining) >= 3 and deadline > entry.get("red_notified", 0):
                cues.append(("quota_red", values))
                entry["red_notified"] = deadline
        if (entry.get("active") == deadline and window.nearing_reset(now, near_leads.get(window.label, 0))
                and deadline > entry.get("near_notified", 0)):
            cues.append(("quota_near_reset", dict(values, status=window.status_label, time=f"{window.reset:%H:%M:%S}")))
            entry["near_notified"] = deadline
    return state, cues


def parse_quota(result, now=None):
    # Classify once at receipt, never from a subsequent UI tick.
    now = now or datetime.now()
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
        not_started = quota_not_started(label, reset, now, full_balance=key != "individualLimit" and value == 0)
        duration = minutes * 60 if type(minutes) is int and 0 < minutes <= 2_147_483_647 // 60 else 0
        windows.append(QuotaWindow(label, remaining, None if not_started else reset, not_started,
                                   period_seconds=duration))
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
        self.timeout = QTimer(self, singleShot=True)
        self.timeout.timeout.connect(self.timed_out)
        self.retry = QTimer(self, singleShot=True, interval=RETRY_DELAY_MS)
        self.retry.timeout.connect(self.launch)
        self.windows = []
        self.updated = None
        self.status = ""
        self.restricted = False
        self.phase = "idle"
        self.automatic = False
        self.retries_left = 0
        self.configured = ""

    @property
    def pending(self):
        return self.phase != "idle"

    def cancel(self):
        self.status = ""
        self.phase = "idle"
        self.timeout.stop()
        self.retry.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()

    def clear(self):
        self.cancel()
        self.windows, self.updated, self.status, self.restricted = [], None, "", False
        self.changed.emit()

    def refresh(self, configured="", *, automatic=False):
        if self.pending:
            return
        self.configured = configured
        self.automatic = automatic
        self.retries_left = AUTOMATIC_RETRIES if automatic else 1
        self.phase = "waiting"
        self.status = "正在查询额度…"
        self.changed.emit()
        self.launch()

    def launch(self):
        if self.phase not in ("waiting", "retry") or self.process.state() != QProcess.ProcessState.NotRunning:
            return
        executable = codex_executable(self.configured)
        if not executable:
            self.read_failed("找不到 Codex。请安装并登录，或在设置中选择 codex.exe。", "executable missing")
            return
        self.phase = "initialize"
        self.timeout.start(INITIALIZE_TIMEOUT_MS)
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
        if self.phase == "initialize":
            self.send({"id": 1, "method": "initialize",
                       "params": {"clientInfo": {"name": "campuswidgets", "title": "CampusWidgets",
                                                 "version": __version__}}})

    def read_available(self):
        while self.phase in ("initialize", "read") and self.process.canReadLine():
            try:
                message = json.loads(bytes(self.process.readLine()))
            except (ValueError, UnicodeError):
                continue
            if not isinstance(message, dict):
                continue
            result = message.get("result")
            if self.phase == "initialize" and message.get("id") == 1:
                if isinstance(result, dict):
                    self.phase = "read"
                    self.timeout.start(REQUEST_TIMEOUT_MS)
                    self.send({"method": "initialized"})
                    self.send({"id": 2, "method": "account/rateLimits/read"})
                else:
                    self.read_failed("Codex 不支持所需的额度接口，请更新 Codex。", "initialization failed")
            elif self.phase == "read" and message.get("id") == 2:
                if not isinstance(result, dict):
                    self.read_failed("无法读取额度，请确认 Codex 已登录 ChatGPT、联网且有额度查询权限。",
                                     "read request failed")
                    continue
                received = datetime.now()
                windows = parse_quota(result, received)
                if not windows:
                    self.read_failed("当前 Codex 账户没有返回可显示的额度窗口。", "empty quota windows")
                    continue
                self.windows = windows
                self.restricted = result.get("ordinaryUsageAllowed") is False
                self.updated = received
                self.finish("")

    def process_failed(self, error):
        if self.phase == "initialize" and error == QProcess.ProcessError.FailedToStart:
            self.read_failed("无法运行 Codex，请检查可执行文件设置。", "failed to start")

    def process_finished(self, *_):
        self.read_available()
        if self.phase == "waiting":
            self.launch()
        elif self.phase == "retry":
            if not self.retry.isActive():
                self.schedule_retry()
        elif self.pending:
            self.retry_or_finish("Codex 未返回额度，请确认登录状态和网络。", "process exited")

    def timed_out(self):
        status = ("Codex 启动或初始化超时，请检查程序路径。" if self.phase == "initialize"
                  else "额度请求超时，请检查网络或 Codex 登录状态。")
        self.retry_or_finish(status, "timeout")

    def read_failed(self, status, reason):
        if self.automatic:
            self.retry_or_finish(status, reason)
        else:
            self.finish(status)

    def schedule_retry(self):
        self.retry.start(0 if self.automatic else RETRY_DELAY_MS)

    def retry_or_finish(self, status, reason):
        logging.warning("Codex quota %s during %s (%s retries left)", reason, self.phase, self.retries_left)
        if not self.retries_left:
            self.finish(status)
            return
        self.retries_left -= 1
        self.phase = "retry"
        self.timeout.stop()
        self.status = "额度查询中断，正在重试…"
        if self.process.state() == QProcess.ProcessState.NotRunning:
            self.schedule_retry()
        else:
            self.process.kill()
        self.changed.emit()

    def finish(self, status):
        self.phase = "idle"
        self.timeout.stop()
        self.retry.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
        self.status = status
        self.changed.emit()
