"""Compact picker for long combo boxes. The source model keeps its IDs and order."""
from PySide6.QtCore import QEvent, QSortFilterProxyModel, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit,
    QListView, QVBoxLayout,
)

from .interface_copy import exec_window_dialog


def matches(query, text):
    folded = text.casefold()
    return all(part in folded for part in query.casefold().split())


class ChoiceFilter(QSortFilterProxyModel):
    def __init__(self, model, parent):
        super().__init__(parent)
        self.query = ""
        self.setSourceModel(model)

    def filterAcceptsRow(self, row, parent):
        key = self.sourceModel().index(row, 0, parent)
        return matches(self.query, str(key.data() or ""))

    def filter(self, query):
        self.query = query
        # Qt 6.9+ and earlier supported PySide6 versions.
        if hasattr(self, "endFilterChange"):
            self.beginFilterChange()
            self.endFilterChange()
        else:
            self.invalidateFilter()


class ChoiceDialog(QDialog):
    def __init__(self, box, title):
        super().__init__(box.window())
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        self.search = QLineEdit(placeholderText="输入关键词筛选，可用空格分隔")
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.listing = QListView()
        self.proxy = ChoiceFilter(box.model(), self)
        self.listing.setModel(self.proxy)
        self.listing.setAlternatingRowColors(True)
        self.listing.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.setWordWrap(True)
        self.listing.setSpacing(3)
        self.listing.setTextElideMode(Qt.TextElideMode.ElideNone)
        layout.addWidget(self.listing, 1)
        self.count = QLabel()
        layout.addWidget(self.count)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("选择")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self.refilter)
        self.listing.clicked.connect(self.accept)
        self.listing.activated.connect(self.accept)
        area = self.screen().availableGeometry()
        self.resize(min(max(460, self.fontMetrics().height()*30), int(area.width()*.9)),
                    min(520, int(area.height()*.8)))
        self.listing.setCurrentIndex(self.proxy.index(box.currentIndex(), 0))
        self.refilter("")
        self.search.setFocus()

    def refilter(self, query):
        self.proxy.filter(query)
        count = self.proxy.rowCount()
        self.count.setText(f"{count} / {self.proxy.sourceModel().rowCount()} 项　·　↑ ↓ 选择，回车确认"
                           if count else "没有匹配项，请换个关键词。")
        if not self.listing.currentIndex().isValid() or query:
            self.listing.setCurrentIndex(next((idx for i in range(count)
                if (idx := self.proxy.index(i, 0)).flags() & Qt.ItemFlag.ItemIsEnabled), self.proxy.index(-1, 0)))
        self.ok.setEnabled(self.listing.currentIndex().isValid())
        self.listing.scrollTo(self.listing.currentIndex(), QAbstractItemView.ScrollHint.PositionAtCenter)

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            self.listing.keyPressEvent(event)
            return True
        return super().eventFilter(obj, event)

    def accept(self, *_):
        current = self.proxy.mapToSource(self.listing.currentIndex())
        if current.isValid() and current.flags() & Qt.ItemFlag.ItemIsEnabled:
            self.selected = current
            super().accept()


class SearchChoice(QComboBox):
    """Small choices use the native Qt popup. Longer lists support search."""
    def __init__(self, caption, *, minimum=10):
        super().__init__()
        self.caption = caption
        self.setAccessibleName(caption)
        self.setMinimumContentsLength(minimum)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.currentTextChanged.connect(self.hint)

    def hint(self, value):
        self.setToolTip(value + ("　·　点击或按 Ctrl+F 搜索" if self.count() > 10 else ""))

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_F and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.pick()
            return
        super().keyPressEvent(event)

    def showPopup(self):
        if self.count() <= 10:
            super().showPopup()
        else:
            self.pick()

    def pick(self):
        dialog = ChoiceDialog(self, self.caption)
        try:
            if exec_window_dialog(dialog) and dialog.selected.isValid():
                index = dialog.selected.row()
                self.setCurrentIndex(index)
                self.activated.emit(index)
                self.textActivated.emit(self.currentText())
        finally:
            dialog.deleteLater()
            self.hidePopup()
