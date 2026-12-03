import logging
import sqlite3
from datetime import date

from PySide6.QtCore import QDate, QItemSelectionModel, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .event_options import DATE_INTERVAL_FIELDS, REPEAT_MODES
from .interface_copy import confirm, exec_window_dialog, message
from .repeat_editor import RepeatEditor


class CountdownDayEditor(QDialog):
    def __init__(self, store, record, parent, *, adding=False):
        super().__init__(parent)
        self.store, self.record = store, record
        self.setWindowTitle("添加倒数日" if adding else "编辑倒数日")
        form = QFormLayout(self)
        self.name = QLineEdit(record.get("name", ""), maxLength=120)
        form.addRow("名称", self.name)
        self.target = QDateEdit(QDate.fromString(record.get("target", date.today().isoformat()), Qt.DateFormat.ISODate))
        self.target.setCalendarPopup(True)
        self.target.setDisplayFormat("yyyy-MM-dd")
        form.addRow("起始日期", self.target)
        self.repeat = RepeatEditor(form, "重复", record.get("repeat"), interval_fields=DATE_INTERVAL_FIELDS, stable=True)
        self.repeat.mode.setToolTip("到达目标日期的零点后，自动倒数至下一次日期。")
        self.desktop = QCheckBox("在右下角显示", checked=record.get("show_on_desktop", False))
        form.addRow(self.desktop)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.ensurePolished()
        self.setMinimumWidth(max(self.sizeHint().width(), self.fontMetrics().horizontalAdvance("课") * 26))

    def save(self):
        try:
            self.store.save_day(self.name.text(), self.target.date().toString(Qt.DateFormat.ISODate),
                                self.record.get("id"), show_on_desktop=self.desktop.isChecked(),
                                repeat=self.repeat.rule())
        except ValueError as error:
            message(self, "warning", "保存失败", str(error))
        except sqlite3.Error:
            logging.exception("Could not save the countdown day")
            message(self, "warning", "保存失败", "无法保存倒数日，详情见日志。")
        else:
            self.accept()


class CountdownDays(QWidget):
    changed = Signal()

    def __init__(self, store, parent):
        super().__init__(parent)
        self.store = store
        self.rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("倒数日", "日期", "天数", "右下角"))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit())
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        self.record_buttons = []
        for label, callback in (("添加", lambda: self.edit(add=True)), ("编辑", self.edit), ("删除", self.delete)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
            self.record_buttons.append(button)
        self.manage = QPushButton("管理", checkable=True)
        self.manage.toggled.connect(self.set_management)
        actions.addWidget(self.manage)
        actions.addStretch()
        layout.addLayout(actions)

    def set_management(self, active):
        self.table.clearSelection()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection if active
                                    else QAbstractItemView.SelectionMode.SingleSelection)
        self.manage.setText("完成管理" if active else "管理")
        self.record_buttons[2].setText("批量删除" if active else "删除")
        for button in self.record_buttons[:2]:
            button.setEnabled(not active)

    def refresh(self, today):
        selected = {row["id"] for row in self.selected_rows()}
        try:
            records = self.store.countdown_days(today=today)
        except sqlite3.Error:
            logging.exception("Could not read countdown days")
            return
        today_text = today.isoformat()
        self.rows = sorted(records, key=lambda row: (row["display_target"] < today_text, row["display_target"]))
        self.table.clearSelection()
        self.table.setRowCount(len(self.rows))
        for index, record in enumerate(self.rows):
            target = record["display_target"]
            days = (date.fromisoformat(target) - today).days
            countdown = f"还有 {days} 天" if days > 0 else f"已过 {-days} 天" if days < 0 else "就是今天"
            for col, value in enumerate((record["name"], target, countdown,
                                         "显示" if record["show_on_desktop"] else "—")):
                self.table.setItem(index, col, QTableWidgetItem(value))
            if record.get("repeat"):
                mode = REPEAT_MODES[record["repeat"]["mode"]]
                self.table.item(index, 1).setToolTip(f"{mode}\n起始日期 {record['target']}")
            if record["id"] in selected:
                self.table.selectionModel().select(self.table.model().index(index, 0),
                                                  QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)

    def selected_rows(self):
        return [self.rows[index.row()] for index in self.table.selectionModel().selectedRows()
                if index.row() < len(self.rows)]

    def selected(self):
        return next(iter(self.selected_rows()), None)

    def edit(self, add=False):
        if self.manage.isChecked():
            return
        record = {} if add else self.selected()
        if record is None:
            return
        dialog = CountdownDayEditor(self.store, record, self, adding=add)
        if exec_window_dialog(dialog):
            self.refresh(date.today())
            self.changed.emit()
        dialog.deleteLater()

    def delete(self):
        rows = self.selected_rows()
        if not rows:
            return
        question = f"确定删除选中的 {len(rows)} 个倒数日？" if self.manage.isChecked() else f"确定删除「{rows[0]['name']}」？"
        if confirm(self, "删除倒数日", question, default_yes=not self.manage.isChecked()):
            try:
                self.store.delete_days(row["id"] for row in rows)
                self.refresh(date.today())
                self.changed.emit()
            except sqlite3.Error:
                logging.exception("Could not delete the countdown day")
                message(self, "warning", "删除失败", "无法删除倒数日。")
