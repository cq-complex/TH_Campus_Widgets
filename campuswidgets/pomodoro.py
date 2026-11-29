"""A two-phase timer based on monotonic time."""

from dataclasses import dataclass
from math import ceil
from time import monotonic

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSpinBox

from .theme_engine import text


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

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.session = PomodoroTimer()
        self.tone = "default"
        self.interval = QTimer(self, interval=200)
        self.interval.timeout.connect(self.update_clock)
        form = QFormLayout(self)
        self.durations = {}
        self.labels = {}
        for phase, default in (("focus", 25), ("break", 5)):
            control = QSpinBox(minimum=1, maximum=180)
            control.setSuffix(" min")
            control.setValue(settings.value(f"pomodoro/{phase}", default, type=int))
            control.valueChanged.connect(lambda value, phase=phase: self.save_duration(phase, value))
            label = QLabel()
            label.setBuddy(control)
            form.addRow(label, control)
            self.durations[phase], self.labels[phase] = control, label
        self.clock = QLabel(objectName="brand")
        self.clock.setProperty("tone_dynamic", True)
        form.addRow(self.clock)
        buttons = QHBoxLayout()
        self.toggle_button = QPushButton()
        self.toggle_button.clicked.connect(self.toggle)
        self.reset_button = QPushButton()
        self.reset_button.clicked.connect(self.reset)
        buttons.addWidget(self.toggle_button)
        buttons.addWidget(self.reset_button)
        buttons.addStretch()
        form.addRow(buttons)
        self.set_tone(self.tone)

    def save_duration(self, phase, minutes):
        self.settings.setValue(f"pomodoro/{phase}", minutes)
        self.update_clock()

    def set_tone(self, tone):
        self.tone = tone
        self.setTitle(text(tone, "pomodoro.title"))
        for phase, label in self.labels.items():
            label.setText(text(tone, f"pomodoro.{phase}"))
        self.reset_button.setText(text(tone, "pomodoro.reset"))
        self.update_clock()

    def duration(self):
        return self.durations[self.session.phase].value() * 60

    def toggle(self):
        now = monotonic()
        self.update_clock(now)
        self.session.toggle(now, self.duration())
        if self.session.deadline is None:
            self.interval.stop()
        else:
            self.interval.start()
        self.update_clock(now)

    def reset(self):
        self.interval.stop()
        self.session = PomodoroTimer()
        self.update_clock()

    def update_clock(self, now=None):
        now = monotonic() if now is None else now
        finished = self.session.advance(now)
        if finished:
            self.interval.stop()
            self.completed.emit(self.title(), text(self.tone, f"pomodoro.{finished}_done"))
        phase = text(self.tone, f"pomodoro.{self.session.phase}")
        minutes, seconds = divmod(self.session.remaining(now, self.duration()), 60)
        self.clock.setText(f"{phase} · {minutes:02d}:{seconds:02d}")
        running = self.session.deadline is not None
        state = "pause" if running else "resume" if self.session.paused is not None else "start"
        self.toggle_button.setText(text(self.tone, f"pomodoro.{state}"))
        for control in self.durations.values():
            control.setEnabled(not running and self.session.paused is None)
