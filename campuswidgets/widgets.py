from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta
import logging
import sqlite3

from PySide6.QtCore import QProcess, QTimer, Qt, Signal
from PySide6.QtWidgets import QGroupBox, QLabel, QPushButton, QVBoxLayout, QWidget

from .theme_engine import ACCENTS, ENGINE, text
from .attendance import ATTENDANCE, DEFAULT_ATTENDANCE
from .countdown import QUOTA_CARD_ID, SLEEP_CARD_ID, BalanceDisplay, QuotaCountdownDisplay, QuotaRings, remaining_text, seconds_left
from .online_quota import BEIJING, HOLIDAYS, BalanceReader, PlanReader, balance_progress, tariff, tariff_clock
from .quota import QUOTA_NOT_STARTED, QUOTA_RESET_LEADS, QUOTA_WINDOW_SECONDS, QuotaReader, due_quota_resets, quota_level
from .pomodoro import PROGRESS_MODES, PomodoroPanel
from .routine import bedtime_schedule_day, next_bedtime, pending_bedtime_reminder, pending_wake_greeting
from .timetable import week_number

DEFAULT_QUOTA_PROVIDER = "codex"
QUOTA_PROVIDERS = {
    "codex": ("ChatGPT 套餐额度", QuotaReader),
    "deepseek": ("DeepSeek API / Harness", BalanceReader),
    "zcode": ("ZCode · 智谱 Coding Plan", PlanReader),
}


@dataclass(frozen=True)
class WidgetOptions:
    sleep_enabled: bool = False
    bedtime: str = "23:00:00"
    sleep_lead: int = 1800
    sleep_alert: bool = True
    sleep_overlay: bool = True
    wake_greeting: bool = False
    wake_time: str = "07:00:00"
    quota_enabled: bool = False
    deepseek_low_fen: int = 1000
    deepseek_fun: bool = False
    deepseek_progress: bool = True
    deepseek_lead: int = 600
    quota_pace_enabled: bool = True
    quota_pace_percent: int = 75
    quota_provider: str = DEFAULT_QUOTA_PROVIDER
    quota_overlay: bool = False
    quota_interval: int = 60
    quota_color_short: int = QUOTA_RESET_LEADS["5 小时"]
    quota_color_weekly: int = QUOTA_RESET_LEADS["每周"]
    quota_pet_short: int = QUOTA_RESET_LEADS["5 小时"]
    quota_pet_weekly: int = QUOTA_RESET_LEADS["每周"]
    codex_path: str = ""
    pomodoro_enabled: bool = True
    pomodoro_overlay: bool = True
    pomodoro_summary_seconds: int = 5
    pomodoro_progress_mode: str = "increase"

    def quota_leads(self, *, pet=False):
        short, weekly = (self.quota_pet_short, self.quota_pet_weekly) if pet else (
            self.quota_color_short, self.quota_color_weekly)
        return {"5 小时": short, "每周": weekly}

    @classmethod
    def load(cls, settings):
        values = {key: settings.value(f"widgets/{key}", default, type=type(default))
                  for key, default in asdict(cls()).items()}
        for key in ("bedtime", "wake_time"):
            try:
                values[key] = time.fromisoformat(values[key]).strftime("%H:%M:%S")
            except ValueError:
                values[key] = getattr(cls, key)
        values["sleep_lead"] = min(86399, max(0, values["sleep_lead"]))
        values["quota_interval"] = min(3600, max(30, values["quota_interval"]))
        values["deepseek_low_fen"] = min(100000000, max(0, values["deepseek_low_fen"]))
        values["deepseek_lead"] = min(86400, max(0, values["deepseek_lead"]))
        values["quota_pace_percent"] = min(100, max(1, values["quota_pace_percent"]))
        if values["quota_provider"] not in QUOTA_PROVIDERS:
            values["quota_provider"] = DEFAULT_QUOTA_PROVIDER
        for key in ("color", "pet"):
            for suffix, limit in (("short", QUOTA_WINDOW_SECONDS["5 小时"]), ("weekly", QUOTA_WINDOW_SECONDS["每周"])):
                field = f"quota_{key}_{suffix}"
                values[field] = min(limit, max(0, values[field]))
        values["pomodoro_summary_seconds"] = min(60, max(0, values["pomodoro_summary_seconds"]))
        if values["pomodoro_progress_mode"] not in PROGRESS_MODES:
            values["pomodoro_progress_mode"] = cls.pomodoro_progress_mode
        return cls(**values)


class WidgetsPanel(QWidget):
    changed = Signal()
    quota_changed = Signal()
    routine_changed = Signal(str)

    def __init__(self, settings, parent=None, *, store):
        super().__init__(parent)
        self.settings = settings
        self.store = store
        self.options = WidgetOptions.load(settings)
        self.tone = "default"
        self.dark = False
        self.quota_green = ACCENTS["green"].light
        self.last_check = None
        self.last_wake_greeting = None
        self.hidden_bedtime = None
        self.reader = QUOTA_PROVIDERS[self.options.quota_provider][1](self)
        self.attempted_quota_resets = {}
        self.reader.changed.connect(self.update_quota)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_quota)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.empty = QLabel("在「设置 → 小部件」启用番茄钟或额度查询。", wordWrap=True,
                            alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.pomodoro = PomodoroPanel(settings, store, progress_mode=self.options.pomodoro_progress_mode)
        self.pomodoro.changed.connect(self.changed)
        layout.addWidget(self.pomodoro)
        self.routine_box = None
        self.quota_box = QGroupBox(self.quota_title())
        quota_layout = QVBoxLayout(self.quota_box)
        self.quota_status = self.description()
        self.quota_rings = QuotaRings()
        quota_layout.addWidget(self.quota_rings)
        self.balance_display = BalanceDisplay()
        quota_layout.addWidget(self.balance_display)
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

    @property
    def sleep_box(self):
        """Deprecated in 0.24.6, remove in 0.25.0. Use SleepPage.routine_box."""
        return self.routine_box

    def refresh_visibility(self):
        if self.routine_box is not None:
            self.routine_box.setVisible(self.options.sleep_enabled)
        self.quota_box.setVisible(self.options.quota_enabled)
        self.quota_box.setTitle(self.quota_title())
        self.pomodoro.setVisible(self.options.pomodoro_enabled)
        self.empty.setVisible(not (self.options.quota_enabled
                                   or self.options.pomodoro_enabled))

    def configure(self, options):
        if options.quota_provider not in QUOTA_PROVIDERS:
            options = replace(options, quota_provider=DEFAULT_QUOTA_PROVIDER)
        previous = self.options
        self.options = options
        self.pomodoro.progress_mode = options.pomodoro_progress_mode
        for key, value in asdict(options).items():
            self.settings.setValue(f"widgets/{key}", value)
        self.settings.sync()
        if previous.bedtime != options.bedtime or (options.sleep_overlay and not previous.sleep_overlay):
            self.hidden_bedtime = None
        self.last_check = None
        if previous.pomodoro_enabled and not options.pomodoro_enabled:
            self.pomodoro.reset()
        else:
            self.pomodoro.update_clock()
        if previous.quota_provider != options.quota_provider:
            self.reader.changed.disconnect(self.update_quota)
            self.reader.clear()
            self.reader.deleteLater()
            self.reader = QUOTA_PROVIDERS[options.quota_provider][1](self)
            self.reader.changed.connect(self.update_quota)
            self.attempted_quota_resets.clear()
            self.update_quota()
        elif not options.quota_enabled or previous.codex_path != options.codex_path:
            self.attempted_quota_resets.clear()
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
        self.pomodoro.shutdown()
        self.timer.stop()
        self.reader.blockSignals(True)
        self.reader.clear()
        if isinstance(self.reader, QuotaReader) and self.reader.process.state() != QProcess.ProcessState.NotRunning:
            self.reader.process.waitForFinished(1000)

    def refresh_quota(self):
        if self.options.quota_enabled:
            self.refresh_quota_once(automatic=True)

    def refresh_quota_once(self, *, at_reset=None, automatic=False):
        if self.reader.pending:
            return
        if self.options.quota_enabled:
            due = at_reset if at_reset is not None else due_quota_resets(
                self.reader.windows, datetime.now(), self.attempted_quota_resets)
            if due:
                self.attempted_quota_resets.update(due)
                self.timer.start(self.options.quota_interval * 1000)
        self.reader.refresh(self.options.codex_path, automatic=automatic)

    def quota_result(self):
        if isinstance(self.reader, BalanceReader):
            return self.quota_text(datetime.now())
        if self.reader.status:
            return self.reader.status
        if self.reader.windows:
            return "\n".join(window.text() for window in self.reader.windows)
        return "尚未查询额度。"

    def quota_title(self):
        return f"Agent 额度 · {QUOTA_PROVIDERS[self.options.quota_provider][0]}"

    def update_quota(self):
        self.refresh_button.setEnabled(not self.reader.pending)
        self.render_quota(datetime.now())
        self.quota_changed.emit()
        self.changed.emit()

    def quota_text(self, now, *, compact=False):
        reader = self.reader
        if isinstance(reader, BalanceReader):
            peak, period = tariff(now)
            note = text(self.tone, "quota.peak" if peak else "quota.valley")
            stamp = f"上次成功查询 {reader.updated:%m-%d %H:%M:%S}" if reader.updated else ""
            if compact:
                # The large balance and coloured period are already in BalanceDisplay.
                details = reader.balance
                for currency in ("CNY", "USD"):
                    if currency in reader.amounts:
                        details = details.replace(f"余额 {reader.amounts[currency]} {currency} · ", "", 1)
                        break
                period = f"北京时间 {now.astimezone(BEIJING):%H:%M} · 周一至五（节假日除外）09–12、14–18"
                if now.astimezone(BEIJING).year not in HOLIDAYS:
                    period += "（未核对节假日）"
                return "\n".join(filter(None, (period, details, stamp, reader.status)))
            if self.options.deepseek_fun:
                period = period.replace("高峰", "梁文峰").replace("空闲（谷）", "梁文谷")
            return "\n".join(filter(None, (period, reader.balance, stamp, reader.status, note)))
        unavailable = self.sleep_copy()[2]
        if not reader.windows:
            return "\n".join(filter(None, (reader.status, unavailable)))
        stamp = f"{reader.updated:%m-%d %H:%M:%S}"
        level = max(quota_level(window.remaining) for window in reader.windows)
        leads = self.options.quota_leads()
        near = [window.label for window in reader.windows
                if window.nearing_reset(now, leads.get(window.label, 0)) and window.remaining > 0]
        reset_note = ""
        if near and not reader.restricted:
            note = text(self.tone, "quota_reset")
            reset_note = f"{'、'.join(near)}即将重置。{note}"
        pace = ""
        if self.options.quota_provider == "codex" and self.options.quota_pace_enabled and not reader.restricted:
            slow = [w.label for w in reader.windows
                    if w.ahead_of_pace(now, leads.get(w.label, 0), self.options.quota_pace_percent)]
            if slow:
                pace = "、".join(slow) + "额度消耗偏快 · " + text(self.tone, "quota.pace")
        messages = tuple(text(self.tone, f"quota.{i}") for i in range(5))
        return "\n".join(filter(None, (
            *(window.text() for window in reader.windows),
            "当前账户暂不能使用包含额度。" if reader.restricted else "",
            f"上次成功查询 {stamp}",
            reader.status,
            messages[level],
            pace,
            reset_note,
        )))

    def quota_countdown_rows(self, now):
        rows = []
        leads = self.options.quota_leads()
        for window in self.reader.windows:
            if window.reset is not None:
                rows.append((window.label, seconds_left(now, window.reset), leads.get(window.label, 0), now >= window.reset))
            elif window.not_started and window.label in QUOTA_WINDOW_SECONDS:
                rows.append((window.label, QUOTA_WINDOW_SECONDS[window.label], 0, QUOTA_NOT_STARTED))
        return rows

    def quota_remaining(self):
        return {window.label: window.remaining for window in self.reader.windows}

    def balance_state(self, now):
        if not isinstance(self.reader, BalanceReader):
            return None
        opt = self.options
        state = tariff_clock(now, opt.deepseek_lead, opt.deepseek_fun)
        for key in ("orange", "green", "red"):
            state[key] = ACCENTS[key].dark if self.dark else ACCENTS[key].light
        amounts = self.reader.amounts
        currency = "CNY" if "CNY" in amounts else "USD"
        value = amounts.get(currency)
        state["note"] = text(self.tone, "quota.peak" if state["peak"] else "quota.valley")
        state.update(amount=f"{value} {currency}" if value else "",
                     funds=balance_progress(amounts.get("CNY"), opt.deepseek_low_fen),
                     limit=f"余额提醒阈值 {opt.deepseek_low_fen / 100:.2f} 元",
                     show_clock=opt.deepseek_progress)
        return state

    def render_quota(self, now):
        self.balance_display.display(self.balance_state(now))
        self.quota_rings.setVisible(not isinstance(self.reader, BalanceReader))
        self.quota_rings.update_values(self.quota_remaining())
        self.quota_status.setText(self.quota_text(now, compact=True))
        self.quota_countdowns.update_rows(self.quota_countdown_rows(now), self.quota_green)

    def set_tone(self, tone, dark, colors):
        self.dark = dark
        self.tone = tone
        self.pomodoro.set_colors(colors)
        self.pomodoro.set_tone(tone)
        self.quota_rings.set_colors(colors)
        self.quota_green = ACCENTS["green"].dark if dark else ACCENTS["green"].light
        self.render(datetime.now())

    def sleep_copy(self):
        return tuple(next(ENGINE.candidates(self.tone, f"widget.{i}")) for i in range(3))

    def render(self, now):
        if self.options.sleep_enabled:
            target = self.target(now)
            left, _ = remaining_text(now, target)
            self.routine_changed.emit(f"下次休息 {target:%m-%d %H:%M:%S} · 还有 {left}\n{self.sleep_copy()[1]}")
        self.render_quota(now)

    def target(self, now):
        return next_bedtime(now, time.fromisoformat(self.options.bedtime))

    def tick(self, now):
        if self.options.quota_enabled and not self.reader.pending:
            due = due_quota_resets(self.reader.windows, now, self.attempted_quota_resets)
            if due:
                self.refresh_quota_once(at_reset=due, automatic=True)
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

    def sleep_schedule(self, now, term):
        target, label = bedtime_schedule_day(now)
        try:
            if term:
                rows = self.store.timetable.day_courses(term, week_number(term, target), target.weekday())
            else:
                rows = self.store.courses(target.weekday())
        except sqlite3.Error:
            logging.exception("Could not load the bedtime timetable")
            return (text(self.tone, f"sleep.schedule_{label}", day=f"{target:%m-%d}"),
                    text(self.tone, "sleep.schedule_error"), ())
        lessons = []
        for row in sorted(rows, key=lambda item: (item["start"], item["end"], item["name"])):
            attendance = ATTENDANCE[row.get("attendance", DEFAULT_ATTENDANCE)]
            lessons.append((f'{row["start"]}–{row["end"]}', row["name"], row.get("room", ""),
                            row.get("teacher", ""), attendance))
        return (text(self.tone, f"sleep.schedule_{label}", day=f"{target:%m-%d}"),
                text(self.tone, "sleep.schedule_has_classes" if lessons else "sleep.schedule_no_classes"),
                tuple(lessons))

    def wake_greeting(self, now):
        options = self.options
        if not (options.sleep_enabled and options.wake_greeting) or self.last_wake_greeting == now.date():
            return None
        wake = pending_wake_greeting(now, time.fromisoformat(options.bedtime), time.fromisoformat(options.wake_time))
        if wake is None:
            return None
        self.last_wake_greeting = wake.date()
        try:
            if self.store.claim_wake_greeting(wake.date()):
                return text(self.tone, "routine.wake_greeting", time=f"{wake:%H:%M}")
        except sqlite3.Error:
            logging.exception("Could not save wake greeting")
        return None

    def overlay_cards(self, now, term=None):
        options = self.options
        cards = []
        if options.pomodoro_enabled and options.pomodoro_overlay:
            card = self.pomodoro.overlay_card(now)
            if card:
                cards.append(card)
        if options.sleep_enabled and options.sleep_overlay:
            target = self.target(now)
            due = target.isoformat(timespec="seconds")
            if due != self.hidden_bedtime and target - now <= timedelta(seconds=options.sleep_lead or 60):
                cards.append(dict(id=SLEEP_CARD_ID, name="睡眠倒计时", due=due, note=self.sleep_copy()[1],
                                  sleep_schedule=self.sleep_schedule(now, term)))
        if options.quota_enabled and options.quota_overlay:
            resets = [window.reset for window in self.reader.windows if window.reset and window.reset > now]
            next_reset = min(resets).isoformat(timespec="seconds") if resets else ""
            cards.append(dict(id=QUOTA_CARD_ID, name=self.quota_title(), due="",
                              balance_display=self.balance_state(now),
                              sort_due=next_reset, quota_text=self.quota_text(now, compact=True), quota_green=self.quota_green,
                              quota_countdown=self.quota_countdown_rows(now), quota_remaining=self.quota_remaining(), show_rings=not isinstance(self.reader, BalanceReader),
                              quota_pending=self.reader.pending))
        return cards

    def dismiss(self, card_id, due):
        if card_id == QUOTA_CARD_ID:
            self.configure(replace(self.options, quota_overlay=False))
        else:
            self.hidden_bedtime = due
            self.changed.emit()
