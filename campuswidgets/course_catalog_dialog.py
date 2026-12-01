import logging
import sqlite3
from datetime import date, timedelta

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .course_catalog import COURSE_TYPES, DEFAULT_COURSE_TYPE
from .data import WEEKDAYS
from .interface_copy import input_choice, message
from .timetable_grid import week_ranges


class CourseCatalogDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.store = owner.store
        self.owner = owner
        self.picked = None
        self.setWindowTitle("学期课程一览")
        self.resize(760, 440)
        layout = QVBoxLayout(self)
        filters = QFormLayout()
        self.term = QComboBox()
        self.category = QComboBox()
        for term in self.store.timetable.terms():
            self.term.addItem(term["name"], term)
        preferred = owner.current_term()
        if preferred:
            self.term.setCurrentIndex(self.term.findData(preferred))
        filters.addRow("学期", self.term)
        filters.addRow("课程分类", self.category)
        layout.addLayout(filters)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(("课程", "课程类型", "星期与节次", "周次", "教室", "教师"))
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.cellDoubleClicked.connect(self.jump)
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        self.merge_button = QPushButton("合并到…", autoDefault=False)
        self.remove_button = QPushButton("删除分类…", autoDefault=False)
        self.merge_button.clicked.connect(self.merge)
        self.remove_button.clicked.connect(self.remove)
        actions.addWidget(self.merge_button)
        actions.addWidget(self.remove_button)
        actions.addStretch()
        close = QPushButton("关闭", autoDefault=False)
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.term.currentIndexChanged.connect(lambda: self.refresh_categories())
        self.category.currentIndexChanged.connect(self.refresh_courses)
        self.refresh_categories()

    def refresh_categories(self, selected=None):
        term = self.term.currentData()
        self.categories = self.store.timetable.catalog.categories(term["id"]) if term else []
        with QSignalBlocker(self.category):
            self.category.clear()
            for category in self.categories:
                self.category.addItem(category["name"], category["id"])
            if term:
                self.category.addItem("未分类课程", None)
            index = self.category.findData(selected) if selected else 0
            self.category.setCurrentIndex(max(0, index))
        self.refresh_courses()

    def refresh_courses(self):
        term = self.term.currentData()
        selected = self.category.currentData()
        self.merge_button.setEnabled(bool(selected) and len(self.categories) > 1)
        self.remove_button.setEnabled(bool(selected))
        self.records = [row for row in self.store.timetable.records(term["id"]) if row["category_id"] == selected] if term else []
        self.table.setRowCount(len(self.records))
        for index, row in enumerate(self.records):
            values = (row["name"], COURSE_TYPES[row.get("course_type", DEFAULT_COURSE_TYPE)],
                      f'{WEEKDAYS[row["weekday"]]} 第 {row["first_period"]}–{row["last_period"]} 节',
                      week_ranges(row["weeks"]), row["room"], row["teacher"])
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(index, column, item)

    def change(self, source, target):
        try:
            self.store.change_course_category(source, target)
        except ValueError as error:
            message(self, "warning", "课程分类", str(error))
        except sqlite3.Error:
            logging.exception("Could not update course category")
            message(self, "warning", "课程分类", "无法保存课程分类，详情见日志。")
        else:
            self.owner.todo.refresh()
            self.owner.refresh()
            self.refresh_categories(target)

    def merge(self):
        source = self.category.currentData()
        options = [category for category in self.categories if category["id"] != source]
        labels = {f'{index}. {category["name"]}': category["id"] for index, category in enumerate(options, 1)}
        choice, accepted = input_choice(self, "合并课程分类", "保留的目标分类", tuple(labels))
        if not accepted:
            return
        prompt = (f'将「{self.category.currentText()}」合并到「{choice}」？\n'
                  "课程记录和上课计划会保留，关联的课程测验、考试和备考任务会转到目标分类。")
        if self.confirm("合并课程分类", prompt):
            self.change(source, labels[choice])

    def remove(self):
        source = self.category.currentData()
        prompt = (f'删除「{self.category.currentText()}」分类？\n'
                  "上课计划会移到「未分类课程」。课程测验、考试和待办都会保留，分类关联会解除。")
        if source and self.confirm("删除课程分类", prompt):
            self.change(source, None)
            self.category.setCurrentIndex(self.category.count() - 1)

    def confirm(self, title, prompt):
        dialog = QMessageBox(QMessageBox.Icon.Question, title, prompt,
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        return self.owner.exec_dialog(dialog) == QMessageBox.StandardButton.Yes

    def jump(self, row, _column):
        course = self.records[row]
        term = self.term.currentData()
        start = date.fromisoformat(term["start_date"])
        dates = [start + timedelta(weeks=number - 1, days=course["weekday"]) for number in course["weeks"]]
        target = next((day for day in dates if day >= date.today()), dates[-1])
        self.picked = (term["id"], target, course["id"])
        self.accept()
