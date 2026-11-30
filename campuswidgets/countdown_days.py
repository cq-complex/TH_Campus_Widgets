import logging
import sqlite3
from datetime import date

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .event_options import DATE_INTERVAL_FIELDS, REPEAT_MODES
from .repeat_editor import RepeatEditor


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
        for label, callback in (("添加", lambda: self.edit(add=True)), ("编辑", self.edit), ("删除", self.delete)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)

    def refresh(self, today):
        selected = self.selected()
        try:
            records = self.store.countdown_days(today=today)
        except sqlite3.Error:
            logging.exception("Could not read countdown days")
            return
        today_text = today.isoformat()
        self.rows = sorted(records, key=lambda row: (row["display_target"] < today_text, row["display_target"]))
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
            if selected and selected["id"] == record["id"]:
                self.table.selectRow(index)

    def selected(self):
        index = self.table.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def edit(self, add=False):
        record = {} if add else self.selected()
        if record is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("添加倒数日" if add else "编辑倒数日")
        form = QFormLayout(dialog)
        name = QLineEdit(record.get("name", ""), maxLength=120)
        form.addRow("名称", name)
        target = QDateEdit(QDate.fromString(record.get("target", date.today().isoformat()), Qt.DateFormat.ISODate))
        target.setCalendarPopup(True)
        target.setDisplayFormat("yyyy-MM-dd")
        form.addRow("日期", target)
        repeat = RepeatEditor(form, "重复", record.get("repeat"), interval_fields=DATE_INTERVAL_FIELDS)
        repeat.mode.setToolTip("到达目标日期的零点后，自动倒数至下一次日期。")

        def sync_date_label():
            form.labelForField(target).setText("起始日期" if repeat.mode.currentData() else "日期")

        repeat.mode.currentIndexChanged.connect(sync_date_label)
        sync_date_label()
        desktop = QCheckBox("在右下角显示", checked=record.get("show_on_desktop", False))
        form.addRow(desktop)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        form.addRow(buttons)

        def save():
            try:
                self.store.save_day(name.text(), target.date().toString(Qt.DateFormat.ISODate), record.get("id"),
                                    show_on_desktop=desktop.isChecked(), repeat=repeat.rule())
            except ValueError as error:
                QMessageBox.warning(dialog, "保存失败", str(error))
            except sqlite3.Error:
                logging.exception("Could not save the countdown day")
                QMessageBox.warning(dialog, "保存失败", "无法保存倒数日，详情见日志。")
            else:
                dialog.accept()

        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec():
            self.refresh(date.today())
            self.changed.emit()
        dialog.deleteLater()

    def delete(self):
        record = self.selected()
        if record and QMessageBox.question(self, "删除倒数日", f"确定删除「{record['name']}」？") == QMessageBox.StandardButton.Yes:
            try:
                self.store.delete_day(record["id"])
                self.refresh(date.today())
                self.changed.emit()
            except sqlite3.Error:
                logging.exception("Could not delete the countdown day")
                QMessageBox.warning(self, "删除失败", "无法删除倒数日。")
