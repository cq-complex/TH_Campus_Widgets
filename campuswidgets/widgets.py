from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta
import logging
import sqlite3

from PySide6.QtCore import QProcess, QSignalBlocker, QTimer, Qt, Signal
from PySide6.QtWidgets import QGroupBox, QLabel, QPushButton, QVBoxLayout, QWidget

from .theme_engine import ACCENTS, ENGINE, text
from .attendance import ATTENDANCE, DEFAULT_ATTENDANCE
from .countdown import QUOTA_CARD_ID, SLEEP_CARD_ID, BalanceDisplay, QuotaCountdownDisplay, QuotaRings, remaining_text, seconds_left
from .antigravity_quota import AntigravityQuotaReader
from .online_quota import BEIJING, HOLIDAYS, BalanceReader, PlanReader, balance_progress, tariff, tariff_clock
from .quota import QUOTA_NOT_STARTED, QUOTA_RESET_LEADS, QUOTA_WINDOW_SECONDS, QuotaReader, due_quota_resets, quota_level
from .pomodoro import PROGRESS_MODES, PomodoroPanel
from .routine import bedtime_schedule_day, next_bedtime, pending_bedtime_reminder, pending_wake_greeting
from .timetable import week_number

DEFAULT_QUOTA_PROVIDER = "codex"
QUOTA_PROVIDERS = {
    "codex": ("ChatGPT 套餐额度", QuotaReader),
    "antigravity": ("Google Antigravity 额度", AntigravityQuotaReader),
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
    wake_log: bool = True
    wake_time: str = "07:00:00"
    quota_enabled: bool = False
    deepseek_low_fen: int = 1000
    deepseek_fun: bool = False
    deepseek_progress: bool = True
    deepseek_lead: int = 600
    quota_cycle_progress: bool = True
    quota_pace_enabled: bool = True
    quota_pace_percent: int = 75
    quota_provider: str = DEFAULT_QUOTA_PROVIDER
    quota_extra: str = ""
    quota_hidden: str = ""
    quota_paused: str = ""
    quota_overlay: bool = False
    quota_interval: int = 60
    quota_color_short: int = QUOTA_RESET_LEADS["5 小时"]
    quota_color_weekly: int = QUOTA_RESET_LEADS["每周"]
    quota_pet_short: int = QUOTA_RESET_LEADS["5 小时"]
    quota_pet_weekly: int = QUOTA_RESET_LEADS["每周"]
    codex_path: str = ""
    antigravity_path: str = ""
    pomodoro_enabled: bool = True
    pomodoro_overlay: bool = True
    pomodoro_summary_seconds: int = 5
    pomodoro_progress_mode: str = "increase"

    @property
    def providers(self):
        # Keep the existing selection first, including on upgrades from single-provider settings.
        extra = self.quota_extra.split(",")
        return (self.quota_provider, *(key for key in QUOTA_PROVIDERS
                                      if key != self.quota_provider and key in extra))

    @property
    def overlay_providers(self):
        if not self.quota_enabled or not self.quota_overlay:
            return ()
        hidden = self.quota_hidden.split(",")
        return tuple(key for key in self.providers if key not in hidden)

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


class QuotaPanel(QGroupBox):
    """One provider owns its reader, retry/reset state, timer and both card views."""
    quota_changed = Signal(str)

    def __init__(self, provider, options):
        super().__init__(f"Agent 额度 · {QUOTA_PROVIDERS[provider][0]}")
        self.options = replace(options, quota_provider=provider)
        self.card_id = QUOTA_CARD_ID if provider == DEFAULT_QUOTA_PROVIDER else f"{QUOTA_CARD_ID}:{provider}"
        self.tone = "default"
        self.dark = False
        self.quota_green = ACCENTS["green"].light
        self.reader = QUOTA_PROVIDERS[self.options.quota_provider][1](self)
        self.attempted_quota_resets = {}
        self.reader.changed.connect(self.update_quota)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_quota)

        quota_layout = QVBoxLayout(self)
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

    @staticmethod
    def description():
        label = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        label.setProperty("tone_dynamic", True)
        return label

    @property
    def auto_query(self):
        return self.options.quota_enabled and self.options.quota_provider not in self.options.quota_paused.split(",")

    def start(self):
        if self.auto_query:
            resume = not self.timer.isActive()
            self.timer.start(self.options.quota_interval * 1000)
            if resume or self.reader.updated is None:
                self.refresh_quota()
        else:
            self.timer.stop()
            if self.reader.pending and self.reader.automatic:
                with QSignalBlocker(self.reader):
                    self.reader.cancel()
                self.refresh_button.setEnabled(True)
        self.setTitle(self.quota_title() + ("（自动查询已关闭）" if not self.auto_query else ""))

    def stop(self):
        self.timer.stop()
        self.reader.blockSignals(True)
        self.reader.clear()
        if isinstance(self.reader, (QuotaReader, AntigravityQuotaReader)) and self.reader.process.state() != QProcess.ProcessState.NotRunning:
            self.reader.process.waitForFinished(1000)

    def refresh_quota(self):
        if self.auto_query:
            self.refresh_quota_once(automatic=True)

    def refresh_quota_once(self, *, at_reset=None, automatic=False):
        if self.reader.pending or (automatic and not self.auto_query):
            return
        if self.auto_query:
            due = at_reset if at_reset is not None else due_quota_resets(
                self.reader.windows, datetime.now(), self.attempted_quota_resets)
            if due:
                self.attempted_quota_resets.update(due)
                self.timer.start(self.options.quota_interval * 1000)
        configured = (self.options.antigravity_path if self.options.quota_provider == "antigravity"
                      else self.options.codex_path)
        self.reader.refresh(configured, automatic=automatic)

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
        self.quota_changed.emit(self.options.quota_provider)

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
        unavailable = next(ENGINE.candidates(self.tone, "widget.2"))
        if not reader.windows:
            return "\n".join(filter(None, (reader.status, unavailable)))
        stamp = f"{reader.updated:%m-%d %H:%M:%S}"
        level = max(quota_level(window.remaining) for window in reader.windows)
        leads = self.options.quota_leads()
        near = [window.label for window in reader.windows
                if window.nearing_reset(now, leads.get(window.window_key, 0)) and window.remaining > 0]
        reset_note = ""
        if near and not reader.restricted:
            note = text(self.tone, "quota_reset")
            reset_note = f"{'、'.join(near)}即将重置。{note}"
        pace = ""
        if self.options.quota_provider in ("codex", "antigravity") and self.options.quota_pace_enabled and not reader.restricted:
            slow = [w.label for w in reader.windows
                    if w.ahead_of_pace(now, leads.get(w.window_key, 0), self.options.quota_pace_percent)]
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
                rows.append((window.label, seconds_left(now, window.reset), leads.get(window.window_key, 0), now >= window.reset))
            elif window.not_started and window.cycle_seconds:
                rows.append((window.label, window.cycle_seconds, 0, QUOTA_NOT_STARTED))
        return rows

    def quota_periods(self):
        if not self.options.quota_cycle_progress:
            return ()
        # Same order as the clock rows, even if two API windows share a label.
        return tuple(w.cycle_seconds for w in self.reader.windows
                     if w.reset is not None or (w.not_started and w.cycle_seconds))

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
        self.quota_rings.update_values({} if isinstance(self.reader, BalanceReader) else self.quota_remaining())
        self.quota_status.setText(self.quota_text(now, compact=True))
        self.quota_countdowns.update_rows(self.quota_countdown_rows(now), self.quota_green, self.quota_periods())

    def set_tone(self, tone, dark, colors):
        self.dark = dark
        self.tone = tone
        self.quota_rings.set_colors(colors)
        self.quota_countdowns.set_colors(colors)
        self.quota_green = ACCENTS["green"].dark if dark else ACCENTS["green"].light

    def tick(self, now):
        if self.auto_query and not self.reader.pending:
            due = due_quota_resets(self.reader.windows, now, self.attempted_quota_resets)
            if due:
                self.refresh_quota_once(at_reset=due, automatic=True)

    def sort_due(self, now):
        if isinstance(self.reader, BalanceReader):
            if balance_progress(self.reader.amounts.get("CNY"), self.options.deepseek_low_fen) is not None:
                return datetime.min.isoformat()
            remaining = tariff_clock(now, self.options.deepseek_lead)["remaining"]
            return (now + timedelta(seconds=remaining)).isoformat(timespec="seconds")
        resets = [w.reset for w in self.reader.windows if w.reset and w.reset > now]
        return min(resets).isoformat(timespec="seconds") if resets else datetime.max.isoformat()

    def overlay_card(self, now):
        return dict(id=self.card_id, name=self.quota_title(), due="", quota_provider=self.options.quota_provider,
                    balance_display=self.balance_state(now), sort_due=self.sort_due(now),
                    quota_text=self.quota_text(now, compact=True), quota_green=self.quota_green,
                    quota_countdown=self.quota_countdown_rows(now), quota_periods=self.quota_periods(),
                    quota_remaining=self.quota_remaining(),
                    show_rings=not isinstance(self.reader, BalanceReader), quota_pending=self.reader.pending)


class WidgetsPanel(QWidget):
    changed = Signal()
    quota_changed = Signal()
    quota_sample = Signal(str)
    overlay_changed = Signal()
    routine_changed = Signal(str)
    routine_visibility_changed = Signal(bool)

    def __init__(self, settings, parent=None, *, store):
        super().__init__(parent)
        self.settings = settings
        self.store = store
        self.options = WidgetOptions.load(settings)
        self.tone = "default"
        self.dark = False
        self.last_check = None
        self.last_wake_greeting = None
        self.hidden_bedtime = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.empty = QLabel("在「设置 → 小部件」启用番茄钟或额度查询。", wordWrap=True,
                            alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.pomodoro = PomodoroPanel(settings, store, progress_mode=self.options.pomodoro_progress_mode)
        self.pomodoro.changed.connect(self.changed)
        layout.addWidget(self.pomodoro)
        self.quotas = {}
        self.refreshing_all = False
        self.colors = None
        self.sync_quotas()
        layout.addStretch()
        self.refresh_visibility()
        self.render(datetime.now())

    def refresh_visibility(self):
        self.routine_visibility_changed.emit(self.options.sleep_enabled)
        for panel in self.quotas.values():
            panel.setVisible(self.options.quota_enabled)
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
        self.sync_quotas()
        self.refresh_visibility()
        self.start()
        self.render(datetime.now())
        self.quota_changed.emit()
        self.changed.emit()

    def sync_quotas(self):
        previous, self.quotas = self.quotas, {}
        for key in self.options.providers:
            panel = previous.pop(key, None)
            if panel is None:
                panel = QuotaPanel(key, self.options)
                panel.quota_changed.connect(self.on_quota_changed)
                if self.colors is not None:
                    panel.set_tone(self.tone, self.dark, self.colors)
            elif not self.options.quota_enabled or (
                    key == "codex" and panel.options.codex_path != self.options.codex_path) or (
                    key == "antigravity" and panel.options.antigravity_path != self.options.antigravity_path):
                with QSignalBlocker(panel.reader):
                    panel.reader.clear()
                panel.attempted_quota_resets.clear()
                panel.refresh_button.setEnabled(True)
            panel.options = replace(self.options, quota_provider=key)
            self.quotas[key] = panel
        for panel in previous.values():
            panel.stop()
            self.layout().removeWidget(panel)
            panel.hide()
            panel.deleteLater()
        self.order_quotas(datetime.now())

    def order_quotas(self, now):
        first = self.layout().indexOf(self.pomodoro) + 1
        for index, panel in enumerate(sorted(self.quotas.values(), key=lambda p: p.sort_due(now)), first):
            if self.layout().indexOf(panel) != index:
                self.layout().insertWidget(index, panel)

    def on_quota_changed(self, provider):
        self.order_quotas(datetime.now())
        self.quota_sample.emit(provider)
        self.quota_changed.emit()
        self.changed.emit()

    def start(self):
        for panel in self.quotas.values():
            panel.start()

    def stop(self):
        self.pomodoro.shutdown()
        for panel in self.quotas.values():
            panel.stop()

    def refresh_provider(self, provider):
        if provider in self.quotas:
            self.quotas[provider].refresh_quota_once()

    def refresh_quota_once(self):
        # Missing keys/executables can emit a result synchronously within the batch.
        self.refreshing_all = True
        try:
            for panel in self.quotas.values():
                panel.refresh_quota_once()
        finally:
            self.refreshing_all = False
        self.quota_changed.emit()

    def quota_title(self):
        if len(self.quotas) == 1:
            return next(iter(self.quotas.values())).quota_title()
        return "Agent 额度"

    def quota_result(self):
        if len(self.quotas) == 1:
            return next(iter(self.quotas.values())).quota_result()
        return "\n\n".join(f"{QUOTA_PROVIDERS[key][0]}\n{panel.quota_result()}"
                           for key, panel in self.quotas.items())

    def set_tone(self, tone, dark, colors):
        self.dark = dark
        self.tone = tone
        self.pomodoro.set_colors(colors)
        self.pomodoro.set_tone(tone)
        self.colors = colors
        for panel in self.quotas.values():
            panel.set_tone(tone, dark, colors)
        self.render(datetime.now())

    def sleep_copy(self):
        return tuple(next(ENGINE.candidates(self.tone, f"widget.{i}")) for i in range(3))

    def render(self, now):
        if self.options.sleep_enabled:
            target = self.target(now)
            left, _ = remaining_text(now, target)
            self.routine_changed.emit(f"下次休息 {target:%m-%d %H:%M:%S} · 还有 {left}\n{self.sleep_copy()[1]}")
        if self.options.quota_enabled:
            for panel in self.quotas.values():
                panel.render_quota(now)
            self.order_quotas(now)

    def target(self, now):
        return next_bedtime(now, time.fromisoformat(self.options.bedtime))

    def tick(self, now):
        for panel in self.quotas.values():
            panel.tick(now)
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

    def sleep_log_reminder(self, now):
        options = self.options
        if not (options.sleep_enabled and options.wake_log):
            return None
        wake = pending_wake_greeting(now, time.fromisoformat(options.bedtime), time.fromisoformat(options.wake_time))
        if not wake:
            return None
        day = wake.date()
        key = "routine/last_sleep_log_prompt"
        if self.settings.value(key, "") == day.isoformat():
            return None
        try:
            records = self.store.sleep.records(first=day, last=day)
        except sqlite3.Error:
            logging.exception("Could not check overnight sleep records")
            return None
        self.settings.setValue(key, day.isoformat())
        self.settings.sync()
        if not any(row["type"] == "long" for row in records.values()):
            return "趁还记得昨晚的作息，到「睡眠健康」记下入睡、醒来时间和醒后感受吧。"
        return None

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
        for key in options.overlay_providers:
            cards.append(self.quotas[key].overlay_card(now))
        return cards

    def dismiss(self, card_id, due):
        if card_id in {p.card_id for p in self.quotas.values()}:
            hidden = [k for k, p in self.quotas.items() if p.card_id == card_id or
                      k not in self.options.overlay_providers]
            active = len(hidden) < len(self.quotas)
            key = next(k for k, panel in self.quotas.items() if panel.card_id == card_id)
            paused = set(self.options.quota_paused.split(",")) | {key}
            self.options = replace(self.options, quota_overlay=active,
                                   quota_paused=",".join(k for k in self.quotas if k in paused),
                                   quota_hidden=",".join(hidden) if active else "")
            panel = self.quotas[key]
            panel.options = replace(self.options, quota_provider=key)
            panel.start()
            panel.render_quota(datetime.now())
            self.settings.setValue("widgets/quota_paused", self.options.quota_paused)
            self.settings.setValue("widgets/quota_overlay", active)
            self.settings.setValue("widgets/quota_hidden", self.options.quota_hidden)
            self.settings.sync()
            self.overlay_changed.emit()
            self.changed.emit()
        else:
            self.hidden_bedtime = due
            self.changed.emit()
