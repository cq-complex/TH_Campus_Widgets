"""Mouse navigation and current-period styling for the timetable."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyledItemDelegate, QTextBrowser

from .timetable_grid import CURRENT_PERIOD_COLOR


class WeekScheduleBrowser(QTextBrowser):
    day_requested = Signal(int, str)

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.setToolTip("双击课程跳至当天并选中课程，双击空白节次仅跳转日期")

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            target = self.cell_target(event.position().toPoint())
            if target is not None:
                event.accept()
                self.day_requested.emit(*target)
                return
        super().mouseDoubleClickEvent(event)

    def cell_target(self, point):
        cursor = self.cursorForPosition(point)
        table = cursor.currentTable()
        if table is None:
            return None
        cell = table.cellAt(cursor)
        if not cell.isValid() or cell.row() == 0 or cell.column() == 0:
            return None
        link = self.anchorAt(point)
        if not link.startswith("course:"):
            links = set()
            block = cell.firstCursorPosition().block()
            end = cell.lastCursorPosition().position()
            while block.isValid() and block.position() <= end:
                iterator = block.begin()
                while not iterator.atEnd():
                    href = iterator.fragment().charFormat().anchorHref()
                    if href.startswith("course:"):
                        links.add(href)
                    iterator += 1
                block = block.next()
            if len(links) == 1:
                link = links.pop()
        return cell.column() - 1, link.removeprefix("course:")


class CurrentPeriodDelegate(QStyledItemDelegate):
    role = Qt.ItemDataRole.UserRole

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if index.column() == 0 and index.data(self.role):
            stripe = option.rect.adjusted(1, 3, 0, -3)
            stripe.setWidth(3)
            painter.fillRect(stripe, QColor(CURRENT_PERIOD_COLOR))
