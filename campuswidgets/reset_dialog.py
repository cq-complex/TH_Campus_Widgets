from math import ceil

from PySide6.QtCore import QElapsedTimer, Qt, QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from .theme_engine import text


class ResetWarningDialog(QDialog):
    WAIT_MS = 5000

    def __init__(self, parent, tone, step):
        super().__init__(parent)
        self.setWindowTitle(f"清除全部数据 · {step + 1}/3")
        self.setMinimumWidth(410)
        layout = QVBoxLayout(self)
        warning = QLabel("\n\n".join(filter(None, (
            text("default", f"reset_warning.{step}"), text(tone, f"reset_note.{step}"),
        ))))
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.cancel.setText("取消")
        self.cancel.setDefault(True)
        self.confirm.setAutoDefault(False)
        self.confirm.setEnabled(False)
        self.confirm.setText("确定（5 秒）")
        self.confirm.setStyleSheet("QPushButton:disabled { color: gray; }")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.elapsed = QElapsedTimer()
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.update_confirmation)
        self.finished.connect(self.timer.stop)

    def showEvent(self, event):
        super().showEvent(event)
        self.elapsed.start()
        self.update_confirmation()
        self.timer.start()
        self.cancel.setFocus()

    def update_confirmation(self):
        remaining = ceil((self.WAIT_MS - self.elapsed.elapsed()) / 1000)
        self.confirm.setEnabled(remaining <= 0)
        self.confirm.setText(f"确定（{remaining} 秒）" if remaining > 0 else "确定")
        if remaining <= 0:
            self.timer.stop()

    def accept(self):
        if self.elapsed.isValid() and self.elapsed.elapsed() >= self.WAIT_MS:
            super().accept()
