import logging
import sqlite3
from collections import defaultdict
from datetime import datetime

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QInputDialog, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from .interface_copy import message


class TodoPanel(QWidget):
    def __init__(self, store, copy_text, parent=None):
        super().__init__(parent)
        self.store = store
        self.copy_text = copy_text
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(self.mark)
        self.tree.itemDoubleClicked.connect(lambda *_: self.edit())
        self.tree.currentItemChanged.connect(lambda *_: self.sync_actions())
        layout.addWidget(self.tree)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.buttons = {}
        for key, action in (("add", self.add), ("child", lambda: self.add(child=True)), ("edit", self.edit),
                            ("delete", self.delete), ("up", lambda: self.move(-1)), ("down", lambda: self.move(1))):
            button = QPushButton()
            button.setProperty("tone_dynamic", True)
            button.clicked.connect(action)
            self.buttons[key] = button
            controls.addWidget(button)
        controls.addStretch()
        self.apply_copy()
        self.refresh()

    def apply_copy(self):
        self.tree.setHeaderLabels([self.copy_text(f"todo.{key}") for key in ("title", "progress", "completed")])
        self.tree.setAccessibleName(self.copy_text("todo.tab"))
        for key, button in self.buttons.items():
            button.setText(self.copy_text(f"todo.{key}"))

    def refresh(self, selected=None):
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
        self.sync_actions()

    @staticmethod
    def insert(parent, task):
        stamp = task["completed_at"]
        completed = datetime.fromisoformat(stamp).strftime("%m-%d %H:%M:%S") if stamp else ""
        row = QTreeWidgetItem(parent, [task["title"], "", completed])
        row.setData(0, Qt.ItemDataRole.UserRole, task["id"])
        row.setCheckState(0, Qt.CheckState.Checked if stamp else Qt.CheckState.Unchecked)
        font = row.font(0)
        font.setStrikeOut(bool(stamp))
        row.setFont(0, font)
        row.setToolTip(0, task["title"])
        row.setToolTip(2, stamp.replace("T", " ") if stamp else "")
        return row

    def sync_actions(self):
        current = self.tree.currentItem()
        for key in ("child", "edit", "delete", "up", "down"):
            self.buttons[key].setEnabled(current is not None)
        if current:
            parent = current.parent() or self.tree.invisibleRootItem()
            index = parent.indexOfChild(current)
            self.buttons["up"].setEnabled(index > 0)
            self.buttons["down"].setEnabled(index + 1 < parent.childCount())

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

    def add(self, *, child=False):
        current = self.tree.currentItem()
        if child and current is None:
            return
        parent = (current.parent() or current).data(0, Qt.ItemDataRole.UserRole) if child else None
        title, accepted = QInputDialog.getText(self, self.copy_text("todo.child" if child else "todo.add"),
                                               self.copy_text("todo.title"))
        if accepted:
            self.perform(lambda: self.store.add(title, parent))

    def edit(self):
        current = self.tree.currentItem()
        if current is None:
            return
        key = current.data(0, Qt.ItemDataRole.UserRole)
        title, accepted = QInputDialog.getText(self, self.copy_text("todo.edit"), self.copy_text("todo.title"),
                                               text=current.text(0))
        if accepted:
            self.perform(lambda: self.store.rename(key, title), key)

    def delete(self):
        current = self.tree.currentItem()
        if current is None:
            return
        prompt = self.copy_text("todo.confirm_delete" if current.childCount() else "todo.confirm_item",
                                name=current.text(0))
        dialog = QMessageBox(QMessageBox.Icon.Question, self.copy_text("todo.delete"), prompt,
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if dialog.exec() == QMessageBox.StandardButton.Yes:
            key = current.data(0, Qt.ItemDataRole.UserRole)
            self.perform(lambda: self.store.delete(key))

    def mark(self, item, column):
        if column == 0:
            key = item.data(0, Qt.ItemDataRole.UserRole)
            checked = item.checkState(0) == Qt.CheckState.Checked
            self.perform(lambda: self.store.complete(key, checked), key)

    def move(self, offset):
        current = self.tree.currentItem()
        if current:
            key = current.data(0, Qt.ItemDataRole.UserRole)
            self.perform(lambda: self.store.move(key, offset), key)
