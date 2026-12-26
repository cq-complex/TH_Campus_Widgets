import json
import logging
import sqlite3
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .search_choice import SearchChoice
from .interface_copy import message


class RecycleDialog(QDialog):
    def __init__(self, window, parent):
        super().__init__(parent)
        self.window_owner = window
        self.setWindowTitle("回收站")
        self.resize(690, 355)
        layout = QVBoxLayout(self)
        filters = QFormLayout()
        self.category = SearchChoice("回收站分类")
        for label, kinds in (("全部", None), ("学期", ("term",)), ("事件", ("event", "legacy")), ("待办", ("todo",)),
                             ("睡眠", ("sleep", "sleep_daily")), ("梦境", ("dream",)),
                             ("情绪与压力", ("mood",)), ("运动健康", ("activity",)), ("饮食健康", ("nutrition_entry", "nutrition_food", "nutrition_combo"))):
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
        self.table.cellDoubleClicked.connect(self.open_details)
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
        labels = {"mood": "情绪与压力", "activity": "运动", "term": "学期", "event": "事件", "legacy": "旧版事件", "todo": "待办",
                  "dream": "梦境记录", "sleep": "睡眠记录", "sleep_daily": "每日睡眠评分", "nutrition_entry": "饮食记录",
                  "nutrition_food": "食品", "nutrition_combo": "餐食组合"}
        for index, item in enumerate(items):
            for column, value in enumerate((item["name"], labels.get(item["kind"], item["kind"]), item["deleted_at"].replace("T", " "),
                                            item["expires_at"].replace("T", " "))):
                self.table.setItem(index, column, QTableWidgetItem(value))
            if selected and selected["id"] == item["id"]:
                self.table.selectRow(index)
        self.empty.setVisible(not items)
        self.update_button()

    def open_details(self, row, _column):
        item = self.items[row]
        owner = self.window_owner
        try:
            payload = owner.store.recycled_details(item["id"], owner.retention, datetime.now())
        except ValueError as error:
            message(self, "warning", "无法查看回收站项目", str(error))
            return
        except sqlite3.Error:
            logging.exception("Could not read recycled item")
            message(self, "warning", "无法查看回收站项目", "无法读取本地数据库。详情见日志。")
            return
        if item["kind"] == "mood":
            payload = {"record": "内容受保护，恢复后请在「情绪与压力」中查看。"}
        dialog = QDialog(self)
        dialog.setWindowTitle("回收站详情")
        layout = QVBoxLayout(dialog)
        heading = QLabel(f'{item["name"]} · {self.table.item(row, 1).text()}')
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(QLabel(f'删除于 {item["deleted_at"].replace("T", " ")}'))
        details = QPlainTextEdit(readOnly=True)
        sections = {"record": "原始记录", "children": "子任务", "courses": "课程安排",
                    "history": "提醒记录", "offsets": "调课记录", "notices": "课程提醒记录"}
        details.setPlainText("\n\n".join(f"{sections.get(key, key)}\n{json.dumps(value, ensure_ascii=False, indent=2)}"
                                         for key, value in payload.items() if value or key == "record"))
        layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(560, 430)
        try:
            owner.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def restore_selected(self):
        item = self.selected()
        if item:
            owner = self.window_owner
            if owner.perform(lambda: owner.store.restore_recycled(item["id"], owner.retention, datetime.now()), parent=self):
                if item["kind"] == "todo":
                    owner.todo.refresh()
                    owner.todo.changed.emit()
                elif item["kind"] == "mood":
                    owner.mood_page.refresh()
                elif item["kind"] == "activity":
                    owner.activity_page.refresh()
                elif item["kind"].startswith("nutrition_"):
                    owner.nutrition_page.refresh()
                elif item["kind"] in ("dream", "sleep", "sleep_daily"):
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
