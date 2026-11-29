from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta

from PySide6.QtCore import QProcess, QTimer, Qt, Signal
from PySide6.QtWidgets import QGroupBox, QLabel, QPushButton, QVBoxLayout, QWidget

from .theme_engine import ACCENTS, ENGINE, text
from .countdown import QUOTA_CARD_ID, SLEEP_CARD_ID, QuotaCountdownDisplay, QuotaRings, remaining_text, seconds_left
from .quota import QuotaReader, quota_level
from .pomodoro import PomodoroPanel
from .routine import next_bedtime, pending_bedtime_reminder


@dataclass(frozen=True)
class WidgetOptions:
    sleep_enabled: bool = False
    bedtime: str = "23:00:00"
    sleep_lead: int = 1800
    sleep_alert: bool = True
    sleep_overlay: bool = True
    quota_enabled: bool = False
    quota_overlay: bool = False
    quota_interval: int = 60
    codex_path: str = ""
    pomodoro_enabled: bool = True

    @classmethod
    def load(cls, settings):
        values = {key: settings.value(f"widgets/{key}", default, type=type(default))
                  for key, default in asdict(cls()).items()}
        try:
            values["bedtime"] = time.fromisoformat(values["bedtime"]).strftime("%H:%M:%S")
        except ValueError:
            values["bedtime"] = cls.bedtime
        values["sleep_lead"] = min(86399, max(0, values["sleep_lead"]))
        values["quota_interval"] = min(3600, max(30, values["quota_interval"]))
        return cls(**values)


class WidgetsPanel(QWidget):
    changed = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.options = WidgetOptions.load(settings)
        self.tone = "default"
        self.quota_green = ACCENTS["green"].light
        self.last_check = None
        self.hidden_bedtime = None
        self.reader = QuotaReader(self)
        self.reader.changed.connect(self.update_quota)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_quota)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.empty = QLabel("在「设置 → 小部件」启用番茄钟、作息或额度查询。", wordWrap=True,
                            alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.pomodoro = PomodoroPanel(settings)
        layout.addWidget(self.pomodoro)
        self.sleep_box = QGroupBox("作息")
        sleep_layout = QVBoxLayout(self.sleep_box)
        self.sleep_status = self.description()
        sleep_layout.addWidget(self.sleep_status)
        layout.addWidget(self.sleep_box)
        self.quota_box = QGroupBox("Codex / ChatGPT Work 共享额度")
        quota_layout = QVBoxLayout(self.quota_box)
        self.quota_status = self.description()
        self.quota_rings = QuotaRings()
        quota_layout.addWidget(self.quota_rings)
        quota_layout.addWidget(self.quota_status)
        self.quota_countdowns = QuotaCountdownDisplay()
        quota_layout.addWidget(self.quota_countdowns)
        self.refresh_button = QPushButton("立即查询")
        self.refresh_button.clicked.connect(self.refresh_quota_once)
        quota_layout.addWidget(self.refresh_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.quota_box)
        layout.addStretch()
        self.refresh_visibility()
        self.render(datetime.now())

    @staticmethod
    def description():
        label = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        label.setProperty("tone_dynamic", True)
        return label

    def refresh_visibility(self):
        self.sleep_box.setVisible(self.options.sleep_enabled)
        self.quota_box.setVisible(self.options.quota_enabled)
        self.pomodoro.setVisible(self.options.pomodoro_enabled)
        self.empty.setVisible(not (self.options.sleep_enabled or self.options.quota_enabled
                                   or self.options.pomodoro_enabled))

    def configure(self, options):
        previous = self.options
        self.options = options
        for key, value in asdict(options).items():
            self.settings.setValue(f"widgets/{key}", value)
        self.settings.sync()
        if previous.bedtime != options.bedtime or (options.sleep_overlay and not previous.sleep_overlay):
            self.hidden_bedtime = None
        self.last_check = None
        if previous.pomodoro_enabled and not options.pomodoro_enabled:
            self.pomodoro.reset()
        if not options.quota_enabled or previous.codex_path != options.codex_path:
            self.reader.clear()
        self.refresh_visibility()
        self.start()
        self.render(datetime.now())
        self.changed.emit()

    def start(self):
        if self.options.quota_enabled:
            self.timer.start(self.options.quota_interval * 1000)
            if self.reader.updated is None:
                self.refresh_quota()
        else:
            self.timer.stop()

    def stop(self):
        self.timer.stop()
        self.reader.blockSignals(True)
        self.reader.clear()
        if self.reader.process.state() != QProcess.ProcessState.NotRunning:
            self.reader.process.waitForFinished(1000)

    def refresh_quota(self):
        if self.options.quota_enabled:
            self.refresh_quota_once()

    def refresh_quota_once(self):
        self.reader.refresh(self.options.codex_path)

    def quota_result(self):
        if self.reader.status:
            return self.reader.status
        if self.reader.windows:
            return "\n".join(window.text() for window in self.reader.windows)
        return "尚未查询额度。"

    def update_quota(self):
        self.refresh_button.setEnabled(not self.reader.pending)
        self.render_quota(datetime.now())
        self.changed.emit()

    def quota_text(self, now):
        reader = self.reader
        unavailable = self.sleep_copy()[2]
        if not reader.windows:
            return "\n".join(filter(None, (reader.status, unavailable)))
        stamp = f"{reader.updated:%m-%d %H:%M:%S}"
        level = max(quota_level(window.remaining) for window in reader.windows)
        near = [window.label for window in reader.windows if window.nearing_reset(now) and window.remaining > 0]
        reset_note = ""
        if near and not reader.restricted:
            note = text(self.tone, "quota_reset")
            reset_note = f"{'、'.join(near)}即将重置。{note}"
        messages = tuple(text(self.tone, f"quota.{i}") for i in range(5))
        return "\n".join(filter(None, (
            *(window.text() for window in reader.windows),
            "当前账户暂不能使用包含额度。" if reader.restricted else "",
            f"上次成功查询 {stamp}",
            reader.status,
            unavailable if reader.status and not reader.pending else messages[level],
            reset_note,
        )))

    def quota_countdown_rows(self, now):
        return [(window.label, seconds_left(now, window.reset), window.reset_lead, now >= window.reset)
                for window in self.reader.windows if window.reset is not None]

    def quota_remaining(self):
        return {window.label: window.remaining for window in self.reader.windows}

    def render_quota(self, now):
        self.quota_rings.update_values(self.quota_remaining())
        self.quota_status.setText(self.quota_text(now))
        self.quota_countdowns.update_rows(self.quota_countdown_rows(now), self.quota_green)

    def set_tone(self, tone, dark):
        self.tone = tone
        self.pomodoro.set_tone(tone)
        self.quota_green = ACCENTS["green"].dark if dark else ACCENTS["green"].light
        self.render(datetime.now())

    def sleep_copy(self):
        return tuple(next(ENGINE.candidates(self.tone, f"widget.{i}")) for i in range(3))

    def render(self, now):
        if self.options.sleep_enabled:
            target = self.target(now)
            left, _ = remaining_text(now, target)
            self.sleep_status.setText(f"下次休息 {target:%m-%d %H:%M:%S} · 还有 {left}\n{self.sleep_copy()[1]}")
        self.render_quota(now)

    def target(self, now):
        return next_bedtime(now, time.fromisoformat(self.options.bedtime))

    def tick(self, now):
        second = now.replace(microsecond=0)
        if self.last_check == second:
            return None
        self.last_check = second
        self.render(now)
        options = self.options
        if not (options.sleep_enabled and options.sleep_alert):
            return None
        target = pending_bedtime_reminder(now, time.fromisoformat(options.bedtime), options.sleep_lead)
        sent = self.settings.value("widgets/last_bedtime_alert", "", type=str)
        if target and target.isoformat(timespec="seconds") > sent:
            self.settings.setValue("widgets/last_bedtime_alert", target.isoformat(timespec="seconds"))
            self.settings.sync()
            return self.sleep_copy()[0].format(time=f"{target:%H:%M:%S}")
        return None

    def overlay_cards(self, now):
        options = self.options
        cards = []
        if options.sleep_enabled and options.sleep_overlay:
            target = self.target(now)
            due = target.isoformat(timespec="seconds")
            if due != self.hidden_bedtime and target - now <= timedelta(seconds=options.sleep_lead or 60):
                cards.append(dict(id=SLEEP_CARD_ID, name="睡眠倒计时", due=due, note=self.sleep_copy()[1]))
        if options.quota_enabled and options.quota_overlay:
            resets = [window.reset for window in self.reader.windows if window.reset and window.reset > now]
            next_reset = min(resets).isoformat(timespec="seconds") if resets else ""
            cards.append(dict(id=QUOTA_CARD_ID, name="Codex / ChatGPT Work 共享额度", due="",
                              sort_due=next_reset, quota_text=self.quota_text(now), quota_green=self.quota_green,
                              quota_countdown=self.quota_countdown_rows(now), quota_remaining=self.quota_remaining(),
                              quota_pending=self.reader.pending))
        return cards

    def dismiss(self, card_id, due):
        if card_id == QUOTA_CARD_ID:
            self.configure(replace(self.options, quota_overlay=False))
        else:
            self.hidden_bedtime = due
            self.changed.emit()
