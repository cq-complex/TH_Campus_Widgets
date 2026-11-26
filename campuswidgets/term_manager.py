from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)


class TermManagerDialog(QDialog):
    def __init__(self, window, parent):
        super().__init__(parent)
        self.window_owner = window
        self.setWindowTitle("学期管理")
        self.resize(590, 350)
        outer = QVBoxLayout(self)
        body = QHBoxLayout()
        outer.addLayout(body, 1)
        self.terms = QListWidget()
        self.terms.setAccessibleName("学期列表")
        body.addWidget(self.terms, 1)
        self.empty = QLabel(wordWrap=True)
        body.addWidget(self.empty, 1)

        actions = QVBoxLayout()
        actions.setContentsMargins(6, 0, 0, 0)
        body.addLayout(actions)
        self.edit_button = self.command(actions, "修订…", self.edit_selected)
        self.view_button = self.command(actions, "核对课表…", self.view_selected)
        self.delete_button = self.command(actions, "删除…", self.delete_selected)
        self.current_button = self.command(actions, "设为当前学期", self.set_current)
        actions.addStretch(1)
        self.command(actions, "新增…", self.add_term)
        self.command(actions, "导入 HTML…", self.import_term)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.terms.currentItemChanged.connect(self.update_actions)
        self.terms.itemDoubleClicked.connect(lambda _: self.view_selected())
        self.reload(window.term_selector.currentData())

    @staticmethod
    def command(layout, label, callback):
        button = QPushButton(label, autoDefault=False)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def selected_term_id(self):
        item = self.terms.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def reload(self, preferred=None):
        preferred = preferred or self.selected_term_id()
        self.terms.clear()
        selected = 0
        for index, term in enumerate(self.window_owner.terms.values()):
            detail = self.window_owner.copy_text("term_list_detail", start=term["start_date"], weeks=term["week_count"])
            active = " · 当前学期" if term["id"] == self.window_owner.term_selector.currentData() else ""
            item = QListWidgetItem(f'{term["name"]}{active}\n{detail}')
            item.setData(Qt.ItemDataRole.UserRole, term["id"])
            self.terms.addItem(item)
            if term["id"] == preferred:
                selected = index
        count = self.terms.count()
        self.empty.setText(self.window_owner.copy_text("term_list_empty"))
        self.empty.setVisible(not count)
        self.terms.setVisible(bool(count))
        if count:
            self.terms.setCurrentRow(selected)
        self.update_actions()

    def update_actions(self):
        enabled = self.selected_term_id() is not None
        for button in (self.edit_button, self.view_button, self.delete_button):
            button.setEnabled(enabled)
        self.current_button.setEnabled(enabled and self.selected_term_id() != self.window_owner.term_selector.currentData())

    def set_current(self):
        selected = self.selected_term_id()
        if selected:
            self.window_owner.set_current_term(selected)
            self.reload(selected)

    def edit_selected(self):
        selected = self.selected_term_id()
        if selected:
            self.window_owner.edit_term(term_id=selected, parent=self)
            self.reload(selected)

    def view_selected(self):
        selected = self.selected_term_id()
        if selected:
            self.window_owner.show_term_grid(term_id=selected, parent=self)

    def delete_selected(self):
        selected = self.selected_term_id()
        if selected and self.window_owner.delete_term(term_id=selected, parent=self):
            self.reload()

    def add_term(self):
        term_id = self.window_owner.edit_term(add=True, parent=self)
        if term_id:
            self.reload(term_id)

    def import_term(self):
        term_id = self.window_owner.import_html(parent=self)
        if term_id:
            self.reload(term_id)
