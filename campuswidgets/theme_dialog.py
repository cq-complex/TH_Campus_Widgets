from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from .appearance import ACCENTS, AVATAR_DIRECTORY, AVATAR_FILES, PRESETS, THEME_GROUPS, phrasing


class ThemeDialog(QDialog):
    theme_selected = Signal(str)

    def __init__(self, window, parent):
        super().__init__(parent)
        self.setWindowTitle("主题")
        self.window_owner = window
        self.tabs = QTabWidget()
        self.cards, self.avatars, self.buttons = {}, {}, {}
        outer = QVBoxLayout(self)
        outer.addWidget(self.tabs)
        for label, keys in THEME_GROUPS.items():
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            grid = QGridLayout()
            grid.setContentsMargins(6, 10, 6, 6)
            grid.setSpacing(9)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            root = QWidget()
            root.setLayout(grid)
            for index, key in enumerate(keys):
                grid.addWidget(self.make_card(key), index // 2, index % 2)
            grid.setRowStretch((len(keys) + 1) // 2, 1)
            scroll.setWidget(root)
            self.tabs.addTab(scroll, label)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        controls.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        controls.rejected.connect(self.reject)
        outer.addWidget(controls)
        self.refresh_selection()
        for index, keys in enumerate(THEME_GROUPS.values()):
            if window.tone in keys:
                self.tabs.setCurrentIndex(index)
                break
        screen = parent.screen().availableGeometry()
        self.resize(min(780, screen.width() - 40), min(640, screen.height() - 40))

    def make_card(self, key):
        name, color, tone = PRESETS[key]
        card = QFrame(objectName="themeCard")
        self.cards[key] = card
        layout = QHBoxLayout(card)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        avatar = QLabel()
        avatar.setFixedSize(68, 68)
        self.avatars[key] = avatar
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ratio = self.devicePixelRatioF()
        pixels = round(68 * ratio)
        filename = AVATAR_FILES.get(key)
        if filename:
            path = Path(__file__).resolve().parent.parent / AVATAR_DIRECTORY / filename
            pixmap = QPixmap(str(path)).scaled(pixels, pixels, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation)
        else:
            pixmap = self.window_owner.windowIcon().pixmap(pixels, pixels)
        pixmap.setDevicePixelRatio(ratio)
        avatar.setPixmap(pixmap)
        layout.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignTop)
        details = QVBoxLayout()
        label = QLabel(name)
        label.setWordWrap(True)
        font = QFont(label.font())
        font.setBold(True)
        label.setFont(font)
        details.addWidget(label)
        preview = QLabel(phrasing(tone, "test_message"))
        preview.setWordWrap(True)
        preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        preview.setMinimumWidth(112)
        details.addWidget(preview, 1)
        button = QPushButton()
        button.setAutoDefault(False)
        button.clicked.connect(lambda: self.theme_selected.emit(key))
        button.setAccessibleName(f"应用{name}")
        button.setToolTip(ACCENTS[color].label)
        self.buttons[key] = button
        details.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(details, 1)
        return card

    def refresh_selection(self):
        window = self.window_owner
        for key, (_, color, tone) in PRESETS.items():
            selected = (color, tone) == (window.theme_color, window.tone)
            self.buttons[key].setText("当前主题" if selected else "应用主题")
            self.buttons[key].setEnabled(not selected)
            colors = window.colors
            border = colors["accent" if selected else "border"]
            self.cards[key].setStyleSheet(
                f"QFrame#themeCard {{background: {colors['field']}; border: 1px solid {border}; border-radius: 9px;}}"
            )
