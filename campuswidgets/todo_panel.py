import logging
import sqlite3
from collections import defaultdict
from datetime import datetime

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLineEdit, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from .adaptive_dialog import edit_task_planning
from .search_choice import matches
from .interface_copy import exec_window_dialog, input_text, message


class TodoTree(QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setUniformRowHeights(True)
        self.setStyleSheet("""
            QTreeWidget::item { padding: 3px 0; }
            QTreeWidget::indicator { width: 16px; height: 16px; }
        """)

    @staticmethod
    def show_check(row, checked):
        row.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        font = row.font(0)
        font.setStrikeOut(checked)
        row.setFont(0, font)


class TodoOverlayList(TodoTree):
    checked = Signal(str, bool)
    todo_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setColumnCount(1)
        self.setHeaderHidden(True)
        self.setIndentation(14)
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items = {}
        self.rows = None
        self.itemChanged.connect(self.mark)
        self.itemDoubleClicked.connect(lambda item, _: self.todo_requested.emit(item.data(0, Qt.ItemDataRole.UserRole)))

    def mark(self, item, column):
        self.checked.emit(item.data(0, Qt.ItemDataRole.UserRole), item.checkState(0) == Qt.CheckState.Checked)

    def update_rows(self, rows):
        if rows != self.rows:
            shape = [(key, parent) for key, _, _, parent, _ in rows]
            with QSignalBlocker(self):
                if shape != [(key, parent) for key, _, _, parent, _ in self.rows or ()]:
                    scroll = self.verticalScrollBar().value()
                    self.items.clear()
                    self.clear()
                    for key, _, _, parent, _ in rows:
                        item = QTreeWidgetItem(self.items[parent] if parent else self)
                        item.setData(0, Qt.ItemDataRole.UserRole, key)
                        self.items[key] = item
                    self.expandAll()
                    self.doItemsLayout()
                    self.verticalScrollBar().setValue(scroll)
                for key, title, checked, _, progress in rows:
                    item = self.items[key]
                    item.setText(0, f"{title} · {progress}" if progress else title)
                    item.setToolTip(0, title)
                    self.show_check(item, checked)
            self.rows = rows
        if rows:
            with QSignalBlocker(self):
                for key, _, checked, _, _ in rows:
                    if (self.items[key].checkState(0) == Qt.CheckState.Checked) != checked:
                        self.show_check(self.items[key], checked)
            height = self.sizeHintForRow(0)
            self.setFixedHeight(min(6, len(rows)) * height + 2 * self.frameWidth())


class TodoPanel(QWidget):
    changed = Signal()
    study_requested = Signal(str)

    def __init__(self, store, copy_text, parent=None):
        super().__init__(parent)
        self.store = store
        self.copy_text = copy_text
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.search = QLineEdit(placeholderText="搜索待办和子任务")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_tasks)
        header.addWidget(self.search, 1)
        self.focus_button = QPushButton("专注…")
        self.focus_button.clicked.connect(self.start_focus)
        header.addWidget(self.focus_button)
        layout.addLayout(header)
        self.tree = TodoTree()
        self.tree.setColumnCount(3)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(self.mark)
        self.tree.itemDoubleClicked.connect(self.open_item)
        self.tree.currentItemChanged.connect(lambda *_: self.sync_actions())
        layout.addWidget(self.tree)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.buttons = {}
        for key, action in (("add", self.add), ("child", lambda: self.add(child=True)), ("edit", self.edit),
                            ("delete", self.delete), ("up", lambda: self.move(-1)), ("down", lambda: self.move(1)),
                            ("planning", self.edit_planning)):
            button = QPushButton()
            button.setProperty("tone_dynamic", True)
            button.clicked.connect(action)
            self.buttons[key] = button
            (header if key == "planning" else controls).addWidget(button)
        controls.addStretch()
        self.apply_copy()
        self.refresh()

    def apply_copy(self):
        self.tree.setHeaderLabels([self.copy_text(f"todo.{key}") for key in ("title", "progress", "completed")])
        self.tree.setAccessibleName(self.copy_text("todo.tab"))
        for key, button in self.buttons.items():
            button.setText("规划属性…" if key == "planning" else self.copy_text(f"todo.{key}"))

    def refresh(self, selected=None):
        requested = selected is not None
        current = self.tree.currentItem()
        if selected is None and current is not None:
            selected = current.data(0, Qt.ItemDataRole.UserRole)
        expanded = {self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole): self.tree.topLevelItem(i).isExpanded()
                    for i in range(self.tree.topLevelItemCount())}
        try:
            tasks = self.store.rows()
        except sqlite3.Error:
            logging.exception("Could not read todo list")
            return
        by_parent = defaultdict(list)
        for item in tasks:
            by_parent[item["parent_id"]].append(item)
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for task in by_parent[None]:
                root = self.insert(self.tree, task)
                children = by_parent[task["id"]]
                if children:
                    root.setText(1, f'{sum(child["completed_at"] is not None for child in children)}/{len(children)}')
                if task["id"] == selected:
                    self.tree.setCurrentItem(root)
                for child in children:
                    item = self.insert(root, child)
                    if child["id"] == selected:
                        self.tree.setCurrentItem(item)
                root.setExpanded(expanded.get(task["id"], True) or
                                 any(child["id"] == selected for child in children))
        if requested and self.search.text() and self.tree.currentItem():
            self.search.clear()
        self.filter_tasks()

    def start_focus(self):
        item = self.tree.currentItem()
        if item:
            self.study_requested.emit(item.data(0, Qt.ItemDataRole.UserRole))

    def filter_tasks(self):
        query = self.search.text().strip()
        visible = []
        with QSignalBlocker(self.tree):
            for i in range(self.tree.topLevelItemCount()):
                root = self.tree.topLevelItem(i)
                show = matches(query, root.text(0))
                for j in range(root.childCount()):
                    child = root.child(j)
                    child.setHidden(not matches(query, root.text(0) + " " + child.text(0)))
                    show |= not child.isHidden()
                root.setHidden(not show)
                if show:
                    visible.append(root)
                    if query:
                        root.setExpanded(True)
            if self.tree.currentItem() and self.tree.currentItem().isHidden():
                self.tree.setCurrentItem(visible[0] if visible else None)
        self.sync_actions()

    @staticmethod
    def insert(parent, task):
        row = QTreeWidgetItem(parent, [task["title"], "", ""])
        row.setData(0, Qt.ItemDataRole.UserRole, task["id"])
        study = bool(task.get("study_scope") or task.get("starts_at"))
        row.setData(0, Qt.ItemDataRole.UserRole + 1, study)
        hint = [task["title"]]
        if task.get("deadline_at"):
            hint.append("截止 " + task["deadline_at"].replace("T", " "))
        if task.get("estimate_minutes"):
            hint.append(f'预计 {task["estimate_minutes"]} 分钟')
        if study:
            hint.append("双击预览备考番茄钟")
        row.setToolTip(0, "\n".join(hint))
        TodoPanel.show_completion(row, task["completed_at"])
        return row

    def open_item(self, item, _column):
        if item.data(0, Qt.ItemDataRole.UserRole + 1):
            self.study_requested.emit(item.data(0, Qt.ItemDataRole.UserRole))
        else:
            self.edit()

    @staticmethod
    def show_completion(row, stamp):
        completed = datetime.fromisoformat(stamp).strftime("%m-%d %H:%M:%S") if stamp else ""
        TodoTree.show_check(row, bool(stamp))
        row.setText(2, completed)
        row.setToolTip(2, stamp.replace("T", " ") if stamp else "")

    def sync_actions(self):
        current = self.tree.currentItem()
        self.focus_button.setEnabled(bool(current and not current.isHidden()
                                          and current.checkState(0) != Qt.CheckState.Checked))
        for key in ("child", "edit", "delete", "up", "down", "planning"):
            self.buttons[key].setEnabled(current is not None)
        if current:
            parent = current.parent() or self.tree.invisibleRootItem()
            index = parent.indexOfChild(current)
            self.buttons["up"].setEnabled(index > 0 and not self.search.text().strip())
            self.buttons["down"].setEnabled(index + 1 < parent.childCount() and not self.search.text().strip())

    def perform(self, operation, selected=None):
        try:
            created = operation()
        except ValueError as error:
            message(self, "warning", self.copy_text("todo.tab"), str(error))
        except sqlite3.Error:
            logging.exception("Could not update todo list")
            message(self, "warning", self.copy_text("todo.tab"), self.copy_text("todo.error"))
        else:
            selected = created or selected
            self.refresh(selected)
            self.changed.emit()
            return
        self.refresh(selected)

    def add(self, *, child=False):
        current = self.tree.currentItem()
        if child and current is None:
            return
        parent = (current.parent() or current).data(0, Qt.ItemDataRole.UserRole) if child else None
        title, accepted = input_text(self, self.copy_text("todo.child" if child else "todo.add"),
                                               self.copy_text("todo.title"))
        if accepted:
            self.perform(lambda: self.store.add(title, parent))

    def edit(self):
        current = self.tree.currentItem()
        if current is None:
            return
        key = current.data(0, Qt.ItemDataRole.UserRole)
        title, accepted = input_text(self, self.copy_text("todo.edit"), self.copy_text("todo.title"),
                                               text=current.text(0))
        if accepted:
            self.perform(lambda: self.store.rename(key, title), key)

    def edit_planning(self):
        current = self.tree.currentItem()
        if current is None:
            return
        key = current.data(0, Qt.ItemDataRole.UserRole)
        task = self.store.get(key)
        if task and (options := edit_task_planning(self, task)):
            self.perform(lambda: self.store.set_planning(key, **options), key)

    def delete(self):
        current = self.tree.currentItem()
        if current is None:
            return
        key = current.data(0, Qt.ItemDataRole.UserRole)
        prompt = self.copy_text("todo.confirm_delete" if current.childCount() else "todo.confirm_item",
                                name=current.text(0))
        dialog = QMessageBox(QMessageBox.Icon.Question, self.copy_text("todo.delete"), prompt,
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if exec_window_dialog(dialog) == QMessageBox.StandardButton.Yes:
            self.perform(lambda: self.store.delete(key))

    def mark(self, item, column):
        if column != 0:
            return
        key = item.data(0, Qt.ItemDataRole.UserRole)
        checked = item.checkState(0) == Qt.CheckState.Checked
        self.set_completion(key, checked)

    def set_completion(self, key, checked):
        try:
            self.store.complete(key, checked)
            stamps = {row["id"]: row["completed_at"] for row in self.store.rows()}
        except sqlite3.Error:
            logging.exception("Could not update todo checkbox")
            QTimer.singleShot(0, self.restore_after_error)
            return
        # The delegate still owns the clicked index until itemChanged returns.
        # Keep every item alive during the signal and only update its data.
        with QSignalBlocker(self.tree):
            for index in range(self.tree.topLevelItemCount()):
                parent = self.tree.topLevelItem(index)
                children = [parent.child(i) for i in range(parent.childCount())]
                for row in (parent, *children):
                    stamp = stamps.get(row.data(0, Qt.ItemDataRole.UserRole))
                    if row.toolTip(2) != (stamp.replace("T", " ") if stamp else ""):
                        self.show_completion(row, stamp)
                if children:
                    count = sum(row.checkState(0) == Qt.CheckState.Checked for row in children)
                    parent.setText(1, f"{count}/{len(children)}")
        self.sync_actions()
        self.changed.emit()

    def restore_after_error(self):
        self.refresh()
        self.changed.emit()
        message(self, "warning", self.copy_text("todo.tab"), self.copy_text("todo.error"))

    def move(self, offset):
        current = self.tree.currentItem()
        if current:
            key = current.data(0, Qt.ItemDataRole.UserRole)
            self.perform(lambda: self.store.move(key, offset), key)
