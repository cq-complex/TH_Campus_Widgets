"""Google Antigravity quota queries via the official local `agy` CLI."""
import ctypes
import json
import logging
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from shutil import which

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from .quota import QUOTA_WINDOW_SECONDS, QuotaWindow

INITIALIZE_TIMEOUT_MS = 30000
RETRY_DELAY_MS = 1500
AUTOMATIC_RETRIES = 3
_EPOCH_CUTOFF = datetime(1970, 1, 2, tzinfo=timezone.utc)


def _group_prefix(name):
    lower = name.lower()
    if "claude" in lower and "gpt" in lower:
        return "Claude/GPT"
    if "gemini" in lower:
        return "Gemini"
    return name.strip() or "模型"


def _window_label(bucket):
    window = str(bucket.get("window") or "").strip().lower()
    bucket_id = str(bucket.get("id") or "").strip().lower()
    name = str(bucket.get("name") or "").strip().lower()
    if window == "5h" or bucket_id.endswith("-5h") or "five hour" in name or "5 hour" in name:
        return "5 小时"
    if window == "weekly" or bucket_id.endswith("-weekly") or "weekly" in name:
        return "每周"
    if window == "daily" or bucket_id.endswith("-daily") or "daily" in name:
        return "每日"
    return str(bucket.get("name") or bucket.get("window") or bucket.get("id") or "额度").strip()


def _parse_reset(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if parsed <= _EPOCH_CUTOFF:
        return None
    return parsed.astimezone().replace(tzinfo=None)


def _extract_groups(payload):
    if not isinstance(payload, dict):
        return []
    status = payload.get("status")
    if status is not None and str(status).upper() != "SUCCESS":
        return []
    command = payload.get("command")
    if isinstance(command, dict):
        data = command.get("data")
        if isinstance(data, dict) and isinstance(data.get("groups"), list):
            return data["groups"]
    if isinstance(payload.get("groups"), list):
        return payload["groups"]
    return []


def parse_antigravity_quota(payload, now=None):
    """Parse `agy usage --json` output into CampusWidgets `QuotaWindow` objects.

    The primary group (preferring Gemini) uses the standard `"5 小时"` / `"每周"`
    labels so the rings, countdowns, pace reminders, and pet notices work the
    same way as ChatGPT/Codex. Additional groups are kept with a short prefix.
    """
    now = now or datetime.now()
    groups = [group for group in _extract_groups(payload)
              if isinstance(group, dict) and isinstance(group.get("buckets"), list)]
    if not groups:
        return []
    primary_index = next(
        (i for i, group in enumerate(groups) if "gemini" in str(group.get("name") or "").lower()),
        0,
    )
    ordered = [groups[primary_index], *(g for i, g in enumerate(groups) if i != primary_index)]
    windows = []
    for index, group in enumerate(ordered):
        prefix = "" if index == 0 else _group_prefix(str(group.get("name") or ""))
        for bucket in group["buckets"]:
            if not isinstance(bucket, dict):
                continue
            fraction = bucket.get("remaining_fraction")
            percent = bucket.get("remaining_percent")
            if type(fraction) in (int, float) and math.isfinite(fraction) and 0 <= fraction <= 1:
                remaining = round(float(fraction) * 100, 1)
                if remaining.is_integer():
                    remaining = int(remaining)
            elif type(percent) in (int, float) and math.isfinite(percent) and 0 <= percent <= 100:
                remaining = round(float(percent), 1)
                if remaining.is_integer():
                    remaining = int(remaining)
            else:
                continue
            base_label = _window_label(bucket)
            label = base_label if not prefix else f"{prefix} · {base_label}"
            reset = _parse_reset(bucket.get("reset_time"))
            duration = QUOTA_WINDOW_SECONDS.get(base_label)
            seconds = math.ceil((reset - now).total_seconds()) if reset is not None else None
            full = (duration is not None and seconds is not None
                    and duration - 2 <= seconds <= duration and remaining >= 100)
            not_started = duration is not None and (reset is None or full)
            windows.append(QuotaWindow(
                label, remaining, None if not_started else reset,
                not_started, provider="Antigravity",
            ))
    return windows


def antigravity_executable(configured=""):
    if configured:
        path = Path(configured)
        return str(path) if path.is_file() else ""
    executable = which("agy.exe" if os.name == "nt" else "agy")
    if executable:
        return executable
    if os.name == "nt" and "LOCALAPPDATA" in os.environ:
        path = Path(os.environ["LOCALAPPDATA"]) / "agy" / "bin" / "agy.exe"
        if path.is_file():
            return str(path)
    return ""


class AntigravityQuotaReader(QObject):
    """Read-only Antigravity quota reader invoking `agy usage --json`."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.readyReadStandardOutput.connect(self.read_available)
        self.process.errorOccurred.connect(self.process_failed)
        self.process.finished.connect(self.process_finished)
        self.timeout = QTimer(self, singleShot=True)
        self.timeout.timeout.connect(self.timed_out)
        self.retry = QTimer(self, singleShot=True, interval=RETRY_DELAY_MS)
        self.retry.timeout.connect(self.launch)
        self.buffer = bytearray()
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
        self.buffer.clear()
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
        executable = antigravity_executable(self.configured)
        if not executable:
            self.read_failed("找不到 Antigravity CLI。请安装 agy 并登录，或在设置中选择 agy.exe。", "executable missing")
            return
        self.buffer.clear()
        self.phase = "read"
        self.timeout.start(INITIALIZE_TIMEOUT_MS)
        arguments = ["usage", "--json"]
        extracted = getattr(sys, "_MEIPASS", None)
        if os.name == "nt" and extracted:
            set_directory = ctypes.windll.kernel32.SetDllDirectoryW
            set_directory.argtypes = (ctypes.c_wchar_p,)
            set_directory(None)
            try:
                self.process.start(executable, arguments)
            finally:
                set_directory(extracted)
        else:
            self.process.start(executable, arguments)

    def read_available(self):
        if self.phase == "read":
            self.buffer.extend(bytes(self.process.readAllStandardOutput()))

    def process_failed(self, error):
        if self.phase == "read" and error == QProcess.ProcessError.FailedToStart:
            self.read_failed("无法运行 Antigravity CLI，请检查可执行文件设置。", "failed to start")

    def process_finished(self, exit_code, exit_status):
        self.read_available()
        if self.phase == "waiting":
            self.launch()
        elif self.phase == "retry":
            if not self.retry.isActive():
                self.schedule_retry()
        elif self.phase == "read":
            raw = bytes(self.buffer).decode("utf-8", errors="replace").strip()
            self.buffer.clear()
            if exit_status != QProcess.ExitStatus.NormalExit or exit_code != 0 or not raw:
                self.retry_or_finish("Antigravity CLI 未返回额度，请确认已登录 Google 账号且网络正常。",
                                     "process exited")
                return
            try:
                payload = json.loads(raw)
            except ValueError:
                self.retry_or_finish("无法解析 Antigravity CLI 返回的额度信息，请更新 agy。", "invalid json")
                return
            received = datetime.now()
            windows = parse_antigravity_quota(payload, received)
            if not windows:
                self.read_failed("当前 Antigravity 账户没有返回可显示的额度窗口。", "empty quota windows")
                return
            self.windows = windows
            self.restricted = False
            self.updated = received
            self.finish("")

    def timed_out(self):
        self.retry_or_finish("Antigravity 额度查询超时，请检查网络或 agy 登录状态。", "timeout")

    def read_failed(self, status, reason):
        if self.automatic:
            self.retry_or_finish(status, reason)
        else:
            self.finish(status)

    def schedule_retry(self):
        self.retry.start(0 if self.automatic else RETRY_DELAY_MS)

    def retry_or_finish(self, status, reason):
        logging.warning("Antigravity quota %s during %s (%s retries left)", reason, self.phase, self.retries_left)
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
        self.buffer.clear()
        self.timeout.stop()
        self.retry.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
        self.status = status
        self.changed.emit()
