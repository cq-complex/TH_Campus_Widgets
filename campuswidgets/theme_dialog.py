from PySide6.QtCore import QTimer, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from .theme_engine import ACCENTS, ENGINE, PRESETS, RETRAVELLER_THEMES, THEME_GROUPS, phrasing
from .theme_engine import DIALECTS


ORIGINAL_THEMES = {retraveller: original for original, retraveller in RETRAVELLER_THEMES.items()}


class ThemeDialog(QDialog):
    theme_selected = Signal(str)

    def __init__(self, window, parent, *, selected=None):
        super().__init__(parent)
        self.setWindowTitle("选择随机主题范围" if selected is not None else "主题")
        self.selected = selected
        self.window_owner = window
        self.tabs = QTabWidget()
        self.tabs.tabBar().setUsesScrollButtons(True)
        self.tabs.tabBar().setElideMode(Qt.TextElideMode.ElideNone)
        self.cards, self.avatars, self.buttons = {}, {}, {}
        self.previews, self.effects = {}, {}
        self.theme_pages, self.jump_buttons = {}, {}
        outer = QVBoxLayout(self)
        outer.addWidget(self.tabs)
        for label, keys in THEME_GROUPS.items():
            if not keys:
                placeholder = QLabel("敬请期待", alignment=Qt.AlignmentFlag.AlignCenter)
                self.tabs.addTab(placeholder, label)
                continue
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
                self.theme_pages[key] = scroll
            grid.setRowStretch((len(keys) + 1) // 2, 1)
            scroll.setWidget(root)
            self.tabs.addTab(scroll, label)
        if selected is None:
            controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            controls.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
            self.refresh_selection()
            window.appearance_changed.connect(self.refresh_selection)
        else:
            controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            controls.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
            controls.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
            controls.addButton("全选", QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(
                lambda: self.set_all(True))
            controls.addButton("清空", QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(
                lambda: self.set_all(False))
            controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        outer.addWidget(controls)
        for index, keys in enumerate(THEME_GROUPS.values()):
            if window.tone in keys:
                self.tabs.setCurrentIndex(index)
                break
        screen = parent.screen().availableGeometry()
        self.resize(min(1080, screen.width() - 40), min(640, screen.height() - 40))

    def showEvent(self, event):
        super().showEvent(event)
        key = self.window_owner.tone
        page = self.theme_pages.get(key)
        if self.selected is None and page is not None:
            self.tabs.setCurrentWidget(page)
            QTimer.singleShot(0, self, lambda: page.ensureWidgetVisible(self.cards[key], 12, 12))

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
        path = ENGINE.avatar_path(key)
        if path:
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
        preview = QLabel(phrasing(self.window_owner.text_tone(tone), "test_message"))
        preview.setProperty("tone_dynamic", True)
        self.previews[key] = preview
        preview.setWordWrap(True)
        preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        preview.setMinimumWidth(112)
        details.addWidget(preview, 1)
        if self.selected is None:
            button = QPushButton()
            button.setAutoDefault(False)
            button.clicked.connect(lambda: self.theme_selected.emit(key))
            button.setAccessibleName(f"应用{name}")
        else:
            button = QCheckBox("加入随机范围")
            button.setChecked(key in self.selected)
            button.setAccessibleName(f"将{name}加入随机范围")
        button.setToolTip(ACCENTS[color].label)
        self.buttons[key] = button
        details.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        target = RETRAVELLER_THEMES.get(key) or ORIGINAL_THEMES.get(key)
        if self.selected is None and target:
            action = "跳转并应用再旅者" if key in RETRAVELLER_THEMES else "跳转并应用原型干员"
            jump = QPushButton(action, autoDefault=False)
            jump.setToolTip(PRESETS[target][0])
            jump.setAccessibleName(f"{action} · {PRESETS[target][0]}")
            jump.clicked.connect(lambda: self.jump_and_apply(target))
            details.addWidget(jump, alignment=Qt.AlignmentFlag.AlignLeft)
            self.jump_buttons[key] = jump
        dialect = DIALECTS.get(tone)
        if self.selected is None and dialect is not None:
            effect = QCheckBox(f"切换干员文本（{dialect.name}）")
            effect.setToolTip(dialect.classification)
            effect.setAccessibleName(f"{name} · {effect.text()}")
            effect.toggled.connect(lambda enabled: self.window_owner.set_dialect_enabled(tone, enabled))
            details.addWidget(effect, alignment=Qt.AlignmentFlag.AlignLeft)
            self.effects[key] = effect
        layout.addLayout(details, 1)
        return card

    def jump_and_apply(self, target):
        page = self.theme_pages[target]
        self.tabs.setCurrentWidget(page)
        self.theme_selected.emit(target)
        page.ensureWidgetVisible(self.cards[target], 12, 12)

    def refresh_selection(self):
        window = self.window_owner
        for key, (_, color, tone) in PRESETS.items():
            selected = (color, tone) == (window.theme_color, window.tone)
            self.buttons[key].setText("当前主题" if selected else "应用主题")
            self.buttons[key].setEnabled(not selected)
            self.previews[key].setText(phrasing(window.text_tone(tone), "test_message"))
            effect = self.effects.get(key)
            if effect is not None:
                with QSignalBlocker(effect):
                    effect.setChecked(window.dialect_enabled(tone))
            colors = window.colors
            border = colors["accent" if selected else "border"]
            self.cards[key].setStyleSheet(
                f"QFrame#themeCard {{background: {colors['field']}; border: 1px solid {border}; border-radius: 9px;}}"
            )

    def set_all(self, checked):
        for checkbox in self.buttons.values():
            checkbox.setChecked(checked)

    def selected_keys(self):
        return tuple(key for key, checkbox in self.buttons.items() if checkbox.isChecked())
