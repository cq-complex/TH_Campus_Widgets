"""A click-through speech bubble that follows the desktop companion."""

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygon
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from .pet_assets import BUBBLE_GAP_DEFAULT

TAIL = 7


class PetBubble(QWidget):
    def __init__(self, pet):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(pet, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAccessibleName("桌宠对话")
        self.label = QLabel(wordWrap=True)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setStyleSheet("background: transparent; border: none; color: #282235; font-size: 13px;")
        self.content = QVBoxLayout(self)
        self.content.setContentsMargins(11, 8, 11, 8 + TAIL)
        self.content.addWidget(self.label)
        self.below = False
        self.tip_x = 24

    def follow(self, work, pet_rect, obstacle, gap=BUBBLE_GAP_DEFAULT):
        width = min(275, work.width())
        self.label.setFixedWidth(max(1, width - 22))
        height = self.label.heightForWidth(self.label.width()) + 16 + TAIL
        center = pet_rect.center().x()
        x = max(work.left(), min(center - width // 2, work.right() + 1 - width))
        above = pet_rect.top() - height - gap
        below = pet_rect.bottom() + 1 + gap
        candidates = [(x, above, False), (x, below, True)]
        if obstacle is not None:
            candidates[1:1] = [(obstacle.left() - width - BUBBLE_GAP_DEFAULT, above, False),
                                (obstacle.right() + BUBBLE_GAP_DEFAULT, above, False)]
        for x, y, is_below in candidates:
            rect = QRect(x, y, width, height)
            if work.contains(rect) and (obstacle is None or not obstacle.intersects(rect)):
                if self.below != is_below:
                    self.below = is_below
                    self.content.setContentsMargins(11, 8 + TAIL * is_below, 11, 8 + TAIL * (not is_below))
                self.tip_x = max(13, min(width - 13, center - x))
                if self.geometry() != rect:
                    self.setGeometry(rect)
                    self.update()
                if not self.isVisible():
                    self.show()
                return
        self.hide()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = self.rect().adjusted(1, 1 + TAIL * self.below, -2, -2 - TAIL * (not self.below))
        fill = QColor("#fff9f4")
        border = QColor("#9d5966")
        painter.setPen(QPen(border))
        painter.setBrush(fill)
        painter.drawRoundedRect(body, 10, 10)
        y = body.top() if self.below else body.bottom()
        points = QPolygon([QPoint(self.tip_x - 6, y), QPoint(self.tip_x, y + (-TAIL if self.below else TAIL)),
                           QPoint(self.tip_x + 6, y)])
        painter.drawPolygon(points)
        painter.setPen(fill)
        painter.drawLine(self.tip_x - 5, y, self.tip_x + 5, y)
