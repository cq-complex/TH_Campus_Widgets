from collections import defaultdict

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from .theme_engine import PRESETS, THEME_GROUPS


def crop_pet_thumbnail(image):
    if image.isNull() or not image.hasAlphaChannel():
        return image
    alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
    pixels = alpha.constBits()
    width, height, stride = alpha.width(), alpha.height(), alpha.bytesPerLine()
    left, top, right, bottom = width, height, 0, -1
    for y in range(height):
        row = bytes(pixels[y * stride:y * stride + width])
        trimmed = row.lstrip(b"\0")
        if trimmed:
            left = min(left, width - len(trimmed))
            right = max(right, len(row.rstrip(b"\0")))
            top = min(top, y)
            bottom = y
    return image.copy(left, top, right - left, bottom - top + 1) if bottom >= 0 else image


class PetDialog(QDialog):
    skin_selected = Signal(str, bool)

    def __init__(self, pet, parent):
        super().__init__(parent)
        self.setWindowTitle("浏览桌宠")
        screen = parent.screen().availableGeometry()
        width = min(680, screen.width() - 36)
        columns = 2 if width >= 620 else 1
        self.setMinimumWidth(min(width, 620 if columns == 2 else 380))
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        self.cards = {}
        by_theme = defaultdict(list)
        for skin in pet.skins.values():
            by_theme[skin.theme_id].append(skin)
        packaged = set()
        for title, themes in THEME_GROUPS.items():
            forms = defaultdict(list)
            for theme in themes:
                packaged.add(theme)
                for skin in by_theme[theme]:
                    forms[(skin.id.rsplit("/", 1)[0], skin.name)].append(skin)
            if not forms:
                continue
            self.add_tab(title, forms, pet, columns)
        local = defaultdict(list)
        for character, skins in by_theme.items():
            if character not in packaged:
                for skin in skins:
                    local[(skin.id.rsplit("/", 1)[0], skin.name)].append(skin)
        if local:
            self.add_tab("本地导入", local, pet, columns)
        if pet.options.skin_id in self.cards:
            self.tabs.setCurrentWidget(self.current_page)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        close.rejected.connect(self.reject)
        outer.addWidget(close)
        self.resize(width, min(530, screen.height() - 36))

    def add_tab(self, title, forms, pet, columns):
        scroll = QScrollArea(widgetResizable=True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        stack = QVBoxLayout(page)
        for skins in forms.values():
            group = QGroupBox(skins[0].name)
            grid = QGridLayout(group)
            for index, skin in enumerate(skins):
                card = self.make_card(skin, pet.options.enabled and skin.id == pet.options.skin_id)
                grid.addWidget(card, index // columns, index % columns)
                if skin.id == pet.options.skin_id:
                    self.current_page = scroll
            for column in range(columns):
                grid.setColumnStretch(column, 1)
            stack.addWidget(group)
        stack.addStretch()
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)

    def make_card(self, skin, selected):
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        self.cards[skin.id] = card
        layout = QHBoxLayout(card)
        image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        image.setFixedSize(86, 94)
        ratio = self.devicePixelRatioF()
        picture = crop_pet_thumbnail(QImage(str(skin.thumbnail)))
        pixmap = QPixmap.fromImage(picture.scaled(
            round(86 * ratio), round(94 * ratio), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        pixmap.setDevicePixelRatio(ratio)
        image.setPixmap(pixmap)
        layout.addWidget(image)
        actions = QVBoxLayout()
        label = QLabel(skin.outfit, wordWrap=True)
        actions.addWidget(label)
        select = QPushButton("当前桌宠" if selected else "应用桌宠", autoDefault=False)
        select.setEnabled(not selected)
        select.clicked.connect(lambda: self.choose(skin.id, False))
        actions.addWidget(select)
        together = QPushButton("同时应用对应主题", autoDefault=False)
        preset = PRESETS.get(skin.theme_id)
        if preset is None:
            together.setEnabled(False)
            together.setToolTip("本地导入的角色没有对应的内置主题")
        else:
            together.setToolTip(preset[0])
            together.clicked.connect(lambda: self.choose(skin.id, True))
        actions.addWidget(together)
        layout.addLayout(actions, 1)
        return card

    def choose(self, key, with_theme):
        self.skin_selected.emit(key, with_theme)
        self.accept()
