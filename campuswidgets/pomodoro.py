"""A two-phase timer based on monotonic time."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
import logging
from math import ceil
import sqlite3
from time import monotonic, time as wall_clock

from PySide6.QtCore import QDate, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDateEdit, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from .theme_engine import text, theme_colors

POMODORO_CARD_ID = "pomodoro"
DEFAULT_PHASE_MINUTES = {"focus": 25, "break": 5}
PROGRESS_MODES = {
    "increase": "pomodoro.progress_increase",
    "decrease": "pomodoro.progress_decrease",
    "earn_rest": "pomodoro.progress_earn_rest",
}


def progress_value(phase, remaining, total, mode):
    remaining = min(total, max(0, remaining))
    return remaining if mode == "decrease" or (mode == "earn_rest" and phase == "break") else total - remaining


def split_elapsed(start, elapsed):
    """Allocate elapsed monotonic milliseconds to local calendar days."""
    parts = {}
    cursor, end = round(start * 1000), round(start * 1000) + round(elapsed * 1000)
    while cursor < end:
        day = datetime.fromtimestamp(cursor / 1000).date()
        next_midnight = datetime.combine(day + timedelta(days=1), time.min).timestamp()
        stop = min(end, round(next_midnight * 1000))
        parts[day] = stop - cursor
        cursor = stop
    return parts


def time_display(seconds):
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}"


def end_time_display(end, today):
    return end.strftime("%H:%M:%S" if end.date() == today else "%m-%d %H:%M:%S")


class PomodoroProgress(QProgressBar):
    def __init__(self):
        super().__init__(textVisible=False)
        self.setAccessibleName("本段番茄钟进度")
        self.setFixedHeight(6)
        self.phase = None
        self.colors = theme_colors("blue", False)

    def update_progress(self, phase, remaining, total, mode="increase"):
        if phase != self.phase:
            self.phase = phase
            self.apply_colors()
        self.setRange(0, total)
        self.setValue(progress_value(phase, remaining, total, mode))

    def set_colors(self, colors):
        self.colors = colors
        if self.phase is not None:
            self.apply_colors()

    def apply_colors(self):
        track = self.colors["border"]
        fill = self.colors["pomodoro"][self.phase]["fill"]
        self.setStyleSheet(
            f"QProgressBar {{background: {track}; border: 0; border-radius: 3px;}}"
            f"QProgressBar::chunk {{background: {fill}; border-radius: 3px;}}"
        )


class PomodoroTotals(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.cards = {}
        self.labels = {}
        for phase in DEFAULT_PHASE_MINUTES:
            card = QFrame(objectName="pomodoroTotalCard")
            self.cards[phase] = card
            column = QVBoxLayout(card)
            column.setContentsMargins(8, 6, 8, 6)
            title = QLabel(wordWrap=True)
            value = QLabel(objectName="pomodoroTotalValue")
            for label in (title, value):
                label.setProperty("tone_dynamic", True)
                column.addWidget(label)
            self.labels[phase] = title, value
            layout.addWidget(card, 1)
        self.set_colors(theme_colors("blue", False))

    def set_colors(self, colors):
        for phase, (title, value) in self.labels.items():
            shade = colors["pomodoro"][phase]
            self.cards[phase].setStyleSheet(
                f"QFrame#pomodoroTotalCard {{background: {shade['bg']}; border-radius: 6px;}}")
            for label in (title, value):
                label.setStyleSheet(f"color: {shade['text']};")

    def update_totals(self, totals, tone):
        for phase, (title, value) in self.labels.items():
            title.setText(text(tone, f"pomodoro.{phase}_total"))
            value.setText(time_display(totals.get(phase, 0)))


@dataclass
class PomodoroTimer:
    phase: str = "focus"
    deadline: float | None = None
    paused: float | None = None

    def remaining(self, now, duration):
        if self.deadline is not None:
            return ceil(max(0, self.deadline - now))
        return ceil(self.paused) if self.paused is not None else duration

    def toggle(self, now, duration):
        if self.deadline is not None:
            self.paused = max(0, self.deadline - now)
            self.deadline = None
        else:
            self.deadline = now + (self.paused if self.paused is not None else duration)
            self.paused = None

    def advance(self, now):
        if self.deadline is None or now < self.deadline:
            return None
        finished = self.phase
        self.phase = "break" if finished == "focus" else "focus"
        self.deadline = None
        return finished


class PomodoroPanel(QGroupBox):
    completed = Signal(str, str)
    break_started = Signal()
    changed = Signal()
    study_completed = Signal(str)
    study_requested = Signal(str)
    study_link_requested = Signal()

    def __init__(self, settings, store, *, progress_mode="increase"):
        super().__init__()
        self.setProperty("tone_dynamic", True)
        self.settings = settings
        self.store = store
        self.focus_override = None
        self.study_task_id = None
        self.study_task_title = ""
        self.complete_study_task = False
        self.plan_block_id = None
        try:
            saved = store.pomodoro_pause()
            if saved and saved[0] == "focus":
                self.focus_override = store.pomodoro_focus_minutes()
                self.plan_block_id = store.pomodoro_plan_block()
                linked = store.pomodoro_focus_task()
                if linked and linked["study_task_id"]:
                    task = store.todos.get(linked["study_task_id"])
                    if task:
                        self.bind_study_task(task, bool(linked["auto_complete"]))
                elif self.plan_block_id:
                    self.bind_study_task()
        except sqlite3.Error:
            logging.exception("Could not restore the paused Pomodoro")
            saved = None
        self.session = PomodoroTimer(phase=saved[0], paused=saved[1]) if saved else PomodoroTimer()
        self.segment = None
        self.pending = []
        self.ready = False
        self.progress_mode = progress_mode
        self.summary_until = None
        self.summary_timer = QTimer(self, singleShot=True)
        self.summary_timer.timeout.connect(self.dismiss_summary)
        self.tone = "default"
        self.interval = QTimer(self, interval=200)
        self.interval.timeout.connect(self.update_clock)
        form = QFormLayout(self)
        self.durations = {}
        self.labels = {}
        for phase, default in DEFAULT_PHASE_MINUTES.items():
            control = QSpinBox(minimum=1, maximum=180)
            control.setSuffix(" min")
            control.setValue(settings.value(f"pomodoro/{phase}", default, type=int))
            control.valueChanged.connect(lambda value, phase=phase: self.save_duration(phase, value))
            label = QLabel()
            label.setProperty("tone_dynamic", True)
            label.setBuddy(control)
            form.addRow(label, control)
            self.durations[phase], self.labels[phase] = control, label
        self.clock = QLabel(objectName="brand")
        self.clock.setProperty("tone_dynamic", True)
        self.end_clock = QLabel(wordWrap=True, objectName="muted")
        self.end_clock.setProperty("tone_dynamic", True)
        timing = QHBoxLayout()
        timing.addWidget(self.clock)
        timing.addWidget(self.end_clock, 1)
        form.addRow(timing)
        self.study_label = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="muted")
        self.study_button = QPushButton("查看待办", autoDefault=False)
        self.study_button.clicked.connect(lambda: self.study_requested.emit(self.study_task_id) if self.study_task_id else None)
        self.study_link_button = QPushButton("关联任务…", autoDefault=False)
        self.study_link_button.clicked.connect(self.study_link_requested)
        study_row = QHBoxLayout()
        study_row.addWidget(self.study_label, 1)
        study_row.addWidget(self.study_button)
        study_row.addWidget(self.study_link_button)
        form.addRow(study_row)
        self.progress = PomodoroProgress()
        form.addRow(self.progress)
        buttons = QHBoxLayout()
        self.toggle_button = QPushButton()
        self.toggle_button.setProperty("tone_dynamic", True)
        self.toggle_button.clicked.connect(self.toggle)
        self.reset_button = QPushButton()
        self.reset_button.setProperty("tone_dynamic", True)
        self.reset_button.clicked.connect(self.stop)
        self.defaults_button = QPushButton()
        self.defaults_button.setProperty("tone_dynamic", True)
        self.defaults_button.clicked.connect(self.restore_default_durations)
        buttons.addWidget(self.toggle_button)
        buttons.addWidget(self.reset_button)
        buttons.addWidget(self.defaults_button)
        buttons.addStretch()
        form.addRow(buttons)
        self.stats_date = QDateEdit(QDate.currentDate(), calendarPopup=True, displayFormat="yyyy-MM-dd")
        self.stats_date.dateChanged.connect(lambda: self.refresh_totals())
        self.stats_label = QLabel(wordWrap=True)
        self.stats_title = QLabel()
        self.stats_cards = PomodoroTotals()
        self.stats_label.setProperty("tone_dynamic", True)
        self.stats_title.setProperty("tone_dynamic", True)
        self.stats_title.setBuddy(self.stats_date)
        form.addRow(self.stats_title, self.stats_date)
        form.addRow(self.stats_label)
        form.addRow(self.stats_cards)
        self.set_tone(self.tone)

    def save_duration(self, phase, minutes):
        self.settings.setValue(f"pomodoro/{phase}", minutes)
        self.update_clock()
        self.changed.emit()

    def restore_default_durations(self):
        if self.state() != "start":
            return
        for phase, minutes in DEFAULT_PHASE_MINUTES.items():
            control = self.durations[phase]
            with QSignalBlocker(control):
                control.setValue(minutes)
            self.settings.setValue(f"pomodoro/{phase}", minutes)
        self.update_clock()
        self.changed.emit()

    def set_tone(self, tone):
        self.tone = tone
        self.setTitle(text(tone, "pomodoro.title"))
        for phase, label in self.labels.items():
            label.setText(text(tone, f"pomodoro.{phase}"))
        self.reset_button.setText(text(tone, "pomodoro.stop"))
        self.defaults_button.setText(text(tone, "pomodoro.restore_default_durations"))
        self.stats_title.setText(text(tone, "pomodoro.statistics"))
        self.update_clock()

    def set_colors(self, colors):
        self.progress.set_colors(colors)
        self.stats_cards.set_colors(colors)

    def duration(self):
        if self.session.phase == "focus" and self.focus_override is not None:
            return self.focus_override * 60
        return self.durations[self.session.phase].value() * 60

    def bind_study_task(self, task=None, auto_complete=False):
        self.study_task_id = task["id"] if task else None
        block = self.store.adaptive.get(self.plan_block_id) if self.plan_block_id and not task else None
        self.study_task_title = task["title"] if task else block["title"] if block else ""
        self.complete_study_task = bool(task and auto_complete)

    def set_study_link(self, key, auto_complete):
        now = monotonic()
        if self.update_clock(now) or self.session.phase != "focus" or self.plan_block_id:
            return False
        task = self.store.todos.get(key) if key else None
        if key and (not task or task["study_scope"] or task["completed_at"]):
            return False
        if key != self.study_task_id:
            self.split_link(now)
        self.bind_study_task(task, auto_complete and bool(key) and self.store.todos.single_open_task(key))
        if self.session.paused is not None or self.pending:
            self.save_progress()
        self.update_clock()
        self.changed.emit()
        return True

    def start_focus(self, minutes, *, task=None, auto_complete=False, plan_block_id=None):
        if self.state() != "start" or not 1 <= minutes <= self.durations["focus"].maximum():
            return False
        self.session.phase = "focus"
        self.focus_override = minutes
        self.plan_block_id = plan_block_id
        self.store.adaptive.active_focus_id = plan_block_id
        self.bind_study_task(task, auto_complete)
        self.toggle()
        return True

    def set_assignment_plan_link(self, key):
        now = monotonic()
        if self.update_clock(now) or self.session.phase != "focus" or self.plan_block_id:
            return False
        if not any(block["id"] == key for block in self.store.adaptive.pending_assignment_blocks(
                datetime.fromtimestamp(wall_clock()).date())):
            return False
        self.split_link(now)
        self.plan_block_id = key
        self.store.adaptive.active_focus_id = key
        self.bind_study_task()
        self.save_progress()
        self.update_clock()
        self.changed.emit()
        return True

    def toggle(self):
        # Python uses Windows QPC, which advances through sleep and hibernation.
        now = monotonic()
        if self.update_clock(now):
            return
        self.dismiss_summary(refresh=False)
        start_break = self.session.phase == "break" and self.session.deadline is None and self.session.paused is None
        if self.session.deadline is not None:
            self.finish_segment(now)
        else:
            self.segment = (now, wall_clock())
        self.session.toggle(now, self.duration())
        self.save_progress()
        self.ready = False
        if start_break and self.session.deadline is not None:
            self.break_started.emit()
        if self.session.deadline is None:
            self.interval.stop()
        else:
            self.interval.start()
        self.update_clock(now)
        self.changed.emit()

    def reset(self, *, summary_seconds=0):
        self.dismiss_summary(refresh=False)
        now = monotonic()
        self.finish_segment(now)
        self.interval.stop()
        self.session = PomodoroTimer()
        self.focus_override = None
        self.plan_block_id = None
        self.store.adaptive.active_focus_id = None
        self.bind_study_task()
        self.ready = False
        self.save_progress()
        self.update_clock()
        if summary_seconds:
            self.summary_until = now + summary_seconds
            self.summary_timer.start(summary_seconds * 1000)
        self.changed.emit()

    def stop(self):
        seconds = min(60, max(0, self.settings.value("widgets/pomodoro_summary_seconds", 5, type=int)))
        self.reset(summary_seconds=seconds)

    def dismiss_summary(self, *, refresh=True):
        self.summary_timer.stop()
        self.summary_until = None
        if refresh:
            self.changed.emit()

    def shutdown(self):
        now = monotonic()
        self.interval.stop()
        self.dismiss_summary(refresh=False)
        if self.session.deadline is not None and now >= self.session.deadline:
            self.update_clock(now)
        elif self.session.deadline is not None:
            self.finish_segment(now)
            if not self.session.advance(now):
                self.session.toggle(now, self.duration())
        self.save_progress()

    def split_link(self, now):
        if self.segment is not None:
            segment_start, wall_start = self.segment
            self.finish_segment(now)
            self.segment = now, wall_start + (now - segment_start)

    def finish_segment(self, now):
        if self.segment is not None:
            portions = self.live_portions(now)
            link = None
            if portions and self.session.phase == "focus" and self.plan_block_id:
                wall_start = self.segment[1]
                wall_end = wall_start + sum(portions.values()) / 1000
                link = (self.plan_block_id, datetime.fromtimestamp(wall_start).isoformat(),
                        datetime.fromtimestamp(wall_end).isoformat())
            task_id = self.study_task_id if self.session.phase == "focus" and not self.plan_block_id else None
            self.pending.append((self.session.phase, portions, link, task_id))
            self.segment = None

    def save_progress(self):
        try:
            self.store.save_pomodoro_progress(self.pending, self.session.phase, self.session.paused,
                                               focus_minutes=self.focus_override, study_task_id=self.study_task_id,
                                               auto_complete=self.complete_study_task, plan_block_id=self.plan_block_id)
            self.pending.clear()
        except sqlite3.Error:
            logging.exception("Could not save Pomodoro time")

    def reconcile_clock(self, now):
        started, wall_start = self.segment
        expected_wall = wall_start + (now - started)
        current_wall = wall_clock()
        if abs(current_wall - expected_wall) > 2:
            # Preserve elapsed time on the old timeline and resume attribution at the new wall time.
            self.finish_segment(now)
            self.segment = now, current_wall
            self.save_progress()
            return
        day = datetime.fromtimestamp(expected_wall).date()
        if day > datetime.fromtimestamp(wall_start).date():
            midnight = datetime.combine(day, time.min).timestamp()
            cutoff = started + (midnight - wall_start)
            self.finish_segment(cutoff)
            self.segment = cutoff, midnight
            self.save_progress()

    def live_portions(self, now):
        if self.segment is None:
            return {}
        started, wall_start = self.segment
        return split_elapsed(wall_start, max(0, min(now, self.session.deadline) - started))

    def totals_for(self, day, now):
        try:
            totals = self.store.pomodoro_totals(day)
        except sqlite3.Error:
            logging.exception("Could not read Pomodoro totals")
            return None
        for phase, portions, *_ in self.pending:
            totals[phase] = totals.get(phase, 0) + portions.get(day, 0)
        phase = self.session.phase
        totals[phase] = totals.get(phase, 0) + self.live_portions(now).get(day, 0)
        return {phase: elapsed // 1000 for phase, elapsed in totals.items()}

    def refresh_totals(self, now=None):
        day = self.stats_date.date().toPython()
        totals = self.totals_for(day, monotonic() if now is None else now)
        self.stats_label.setVisible(totals is None)
        self.stats_cards.setVisible(totals is not None)
        if totals is None:
            self.stats_label.setText(text(self.tone, "pomodoro.stats_error"))
        else:
            self.stats_cards.update_totals(totals, self.tone)

    def state(self):
        if self.session.deadline is not None:
            return "pause"
        return "resume" if self.session.paused is not None else "start"

    def end_at(self):
        if self.segment is None:
            return None
        started, wall_start = self.segment
        return datetime.fromtimestamp(wall_start + (self.session.deadline - started))

    def overlay_card(self, now):
        tick = monotonic()
        if self.summary_until is not None and tick < self.summary_until:
            totals = self.totals_for(now.date(), tick)
            if totals is not None:
                return dict(id=POMODORO_CARD_ID, name=text(self.tone, "pomodoro.today_totals"),
                            due=now.isoformat(timespec="seconds"), pomodoro_summary=totals)
        state = self.state()
        if state == "start" and not self.ready:
            return None
        phase = self.session.phase
        seconds = self.session.remaining(tick, self.duration())
        end = self.end_at()
        due = (end or now + timedelta(seconds=seconds)).isoformat(timespec="seconds")
        return dict(id=POMODORO_CARD_ID, name=text(self.tone, "pomodoro.title"), due=due,
                    pomodoro_phase=phase, pomodoro_seconds=seconds, pomodoro_state=state,
                    pomodoro_minutes=self.duration() // 60, pomodoro_total=self.duration(),
                    pomodoro_progress_mode=self.progress_mode,
                    pomodoro_study_title=self.study_task_title, pomodoro_study_id=self.study_task_id,
                    pomodoro_end=end_time_display(end, now.date()) if end else "")

    def overlay_action(self, phase, state, minutes):
        if phase != self.session.phase or state != self.state():
            return
        if state == "start" and self.ready:
            self.durations[phase].setValue(minutes)
        self.toggle()

    def update_clock(self, now=None):
        now = monotonic() if now is None else now
        if self.session.deadline is not None:
            if now >= self.session.deadline:
                self.finish_segment(now)
            else:
                self.reconcile_clock(now)
        finished = self.session.advance(now)
        if finished:
            completed_task = self.study_task_id if finished == "focus" and self.complete_study_task else None
            self.focus_override = None
            self.plan_block_id = None
            self.store.adaptive.active_focus_id = None
            self.bind_study_task()
            self.interval.stop()
            self.ready = True
            self.save_progress()
            if completed_task:
                self.study_completed.emit(completed_task)
            self.completed.emit(self.title(), text(self.tone, f"pomodoro.{finished}_done"))
        phase = text(self.tone, f"pomodoro.{self.session.phase}")
        duration = self.duration()
        seconds = self.session.remaining(now, duration)
        self.clock.setText(f"{phase} · {time_display(seconds)}")
        self.progress.update_progress(self.session.phase, seconds, duration, self.progress_mode)
        state = self.state()
        end = self.end_at()
        self.end_clock.setText(text(self.tone, "pomodoro.end_time", phase=phase,
                                    clock=end_time_display(end, datetime.fromtimestamp(wall_clock()).date())) if end else
                               text(self.tone, "pomodoro.paused") if state == "resume" else "")
        self.end_clock.setVisible(bool(self.end_clock.text()))
        self.study_label.setText(self.study_task_title)
        self.study_label.setVisible(bool(self.study_task_title))
        self.study_button.setVisible(bool(self.study_task_id))
        self.study_link_button.setVisible(self.session.phase == "focus")
        self.study_link_button.setText("更改关联…" if self.study_task_title else "关联任务…")
        self.toggle_button.setText(text(self.tone, f"pomodoro.{state}"))
        for control in self.durations.values():
            control.setEnabled(state == "start")
        self.defaults_button.setEnabled(state == "start")
        self.refresh_totals(now)
        if finished:
            self.changed.emit()
        return finished
