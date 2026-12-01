import logging
import sqlite3
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .interface_copy import message


class RecycleDialog(QDialog):
    def __init__(self, window, parent):
        super().__init__(parent)
        self.window_owner = window
        self.setWindowTitle("回收站")
        self.resize(690, 355)
        layout = QVBoxLayout(self)
        filters = QFormLayout()
        self.category = QComboBox()
        for label, kinds in (("全部", None), ("学期", ("term",)), ("事件", ("event", "legacy")), ("待办", ("todo",)),
                             ("睡眠", ("sleep", "sleep_daily"))):
            self.category.addItem(label, kinds)
        filters.addRow("类别", self.category)
        layout.addLayout(filters)
        self.empty = QLabel("回收站为空")
        layout.addWidget(self.empty)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("名称", "类型", "删除时间", "保留至"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        self.restore_button = QPushButton("恢复所选")
        self.restore_button.setAutoDefault(False)
        self.restore_button.clicked.connect(self.restore_selected)
        buttons.addButton(self.restore_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.discard_button = QPushButton("彻底删除所选…")
        self.discard_button.setAutoDefault(False)
        self.discard_button.clicked.connect(self.discard_selected)
        buttons.addButton(self.discard_button, QDialogButtonBox.ButtonRole.ActionRole)
        layout.addWidget(buttons)
        self.items = None
        self.category.currentIndexChanged.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self.update_button)
        self.table.cellDoubleClicked.connect(lambda *_: self.restore_selected())
        self.refresh()
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.refresh)
        self.finished.connect(self.timer.stop)
        self.timer.start()

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.items[rows[0].row()] if rows and self.items else None

    def update_button(self):
        selected = self.selected() is not None
        self.restore_button.setEnabled(selected)
        self.discard_button.setEnabled(selected)

    def refresh(self):
        owner = self.window_owner
        try:
            items = owner.store.recycle_items(owner.retention, datetime.now())
        except sqlite3.Error:
            logging.exception("Could not read the recycle bin")
            return
        kinds = self.category.currentData()
        if kinds is not None:
            items = [item for item in items if item["kind"] in kinds]
        self.empty.setText("该类别没有项目" if kinds is not None else "回收站为空")
        if items == self.items:
            return
        selected = self.selected()
        self.table.clearSelection()
        self.items = items
        self.table.setRowCount(len(items))
        labels = {"term": "学期", "event": "事件", "legacy": "旧版事件", "todo": "待办",
                  "sleep": "睡眠记录", "sleep_daily": "每日睡眠评分"}
        for index, item in enumerate(items):
            for column, value in enumerate((item["name"], labels.get(item["kind"], item["kind"]), item["deleted_at"].replace("T", " "),
                                            item["expires_at"].replace("T", " "))):
                self.table.setItem(index, column, QTableWidgetItem(value))
            if selected and selected["id"] == item["id"]:
                self.table.selectRow(index)
        self.empty.setVisible(not items)
        self.update_button()

    def restore_selected(self):
        item = self.selected()
        if item:
            owner = self.window_owner
            if owner.perform(lambda: owner.store.restore_recycled(item["id"], owner.retention, datetime.now()), parent=self):
                if item["kind"] == "todo":
                    owner.todo.refresh()
                    owner.todo.changed.emit()
                elif item["kind"] in ("sleep", "sleep_daily"):
                    owner.sleep_page.refresh()
                    owner.update_countdowns(datetime.now(), force=True)
            self.refresh()

    def discard_selected(self):
        item = self.selected()
        if not item:
            return
        dialog = QMessageBox(QMessageBox.Icon.Warning, "彻底删除", f'彻底删除「{item["name"]}」？此操作无法撤销。',
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        owner = self.window_owner
        if owner.exec_dialog(dialog) == QMessageBox.StandardButton.Yes:
            owner.perform(lambda: owner.store.discard_recycled(item["id"]), parent=self)
            self.refresh()
