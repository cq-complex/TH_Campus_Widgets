from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractButton, QComboBox, QFileDialog, QGroupBox, QInputDialog, QLabel, QMessageBox, QTabWidget,
    QTableWidget, QWidget,
)

from .theme_engine import interface_text


def message(parent, method, title, body):
    owner = parent
    while owner is not None and not hasattr(owner, "tone"):
        owner = owner.parent()
    tone = owner.tone if owner is not None else "default"
    icon = {"information": QMessageBox.Icon.Information, "warning": QMessageBox.Icon.Warning}[method]
    dialog = QMessageBox(icon, interface_text(tone, title), interface_text(tone, body),
                         QMessageBox.StandardButton.Ok, parent)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    exec_window_dialog(dialog)


def exec_window_dialog(dialog):
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    return dialog.exec()


def confirm(parent, title, body, *, default_yes=False):
    yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
    dialog = QMessageBox(QMessageBox.Icon.Question, title, body, yes | no, parent)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setDefaultButton(yes if default_yes else no)
    return exec_window_dialog(dialog) == yes


def input_text(parent, title, label, *, text=""):
    dialog = QInputDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setLabelText(label)
    dialog.setTextValue(text)
    accepted = bool(exec_window_dialog(dialog))
    return dialog.textValue(), accepted


def input_choice(parent, title, label, choices):
    dialog = QInputDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setLabelText(label)
    dialog.setComboBoxItems(choices)
    dialog.setComboBoxEditable(False)
    accepted = bool(exec_window_dialog(dialog))
    return dialog.textValue(), accepted


def choose_file(parent, title, filter_text, *, filename=""):
    dialog = QFileDialog(parent, title, "", filter_text)
    if filename:
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.selectFile(filename)
    else:
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    return dialog.selectedFiles()[0] if exec_window_dialog(dialog) and dialog.selectedFiles() else ""


def rephrase_widgets(root, tone):
    def replace(widget, slot, original, setter):
        key = "tone_source_" + slot
        source = widget.property(key)
        if source is None:
            source = original
            widget.setProperty(key, source)
        text = interface_text(tone, source)
        if text != original:
            setter(text)

    for widget in [root, *root.findChildren(QWidget)]:
        if widget.property("tone_dynamic"):
            continue
        if isinstance(widget, (QAbstractButton, QLabel)):
            replace(widget, "text", widget.text(), widget.setText)
        if widget.isWindow():
            replace(widget, "title", widget.windowTitle(), widget.setWindowTitle)
        if widget.toolTip():
            replace(widget, "tooltip", widget.toolTip(), widget.setToolTip)
        if isinstance(widget, QGroupBox):
            replace(widget, "group", widget.title(), widget.setTitle)
        if isinstance(widget, QComboBox) and widget.property("tone_options"):
            for index in range(widget.count()):
                replace(widget, f"option_{index}", widget.itemText(index),
                        lambda text, index=index: widget.setItemText(index, text))
        if isinstance(widget, QTabWidget):
            for index in range(widget.count()):
                replace(widget, f"tab_{index}", widget.tabText(index),
                        lambda text, index=index: widget.setTabText(index, text))
        if isinstance(widget, QTableWidget):
            for index in range(widget.columnCount()):
                item = widget.horizontalHeaderItem(index)
                if item:
                    replace(widget, f"column_{index}", item.text(), item.setText)
    for action in root.findChildren(QAction):
        if action.text():
            replace(action, "text", action.text(), action.setText)
