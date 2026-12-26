from datetime import datetime

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QWidget,
)

from .search_choice import SearchChoice
from .interface_copy import confirm, input_text, message
from .retention import RETENTION_FIELDS, Retention
from .theme_dialog import ThemeDialog
from .theme_rotation import MODES, RotationOptions


class ThemeRotationDialog(QDialog):
    def __init__(self, window, parent):
        super().__init__(parent)
        self.setWindowTitle("随机主题")
        self.window_owner = window
        rotation = window.theme_rotation
        options = rotation.options
        self.presets = options.presets
        form = QFormLayout(self)
        row_container = QWidget()
        row = QHBoxLayout(row_container)
        row.setContentsMargins(0, 0, 0, 0)
        self.saved_set = SearchChoice("随机主题套组")
        self.saved_set.activated.connect(self.load_set)
        row.addWidget(self.saved_set, 1)
        for title, callback in (("新建", self.new_set), ("保存套组", self.store_set), ("删除套组", self.delete_set)):
            button = QPushButton(title)
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            row.addWidget(button)
        form.addRow("随机主题套组", row_container)
        self.list_sets()
        self.enabled = QCheckBox("启用自动轮换")
        self.enabled.setChecked(options.enabled)
        form.addRow(self.enabled)
        self.mode = QComboBox()
        for key, label in MODES.items():
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex(self.mode.findData(options.mode))
        form.addRow("轮换时间", self.mode)
        self.weekday = QComboBox()
        self.weekday.addItem("周一", 0)
        self.weekday.addItem("周日", 6)
        self.weekday.setCurrentIndex(self.weekday.findData(options.weekly_day))
        form.addRow("每周起始日", self.weekday)
        self.interval = QWidget()
        row = QHBoxLayout(self.interval)
        row.setContentsMargins(0, 0, 0, 0)
        self.fields = {}
        for name, unit, upper in RETENTION_FIELDS:
            field = QSpinBox(suffix=f" {unit}", accessibleName=unit)
            field.setRange(0, upper)
            field.setValue(getattr(options.interval, name))
            self.fields[name] = field
            row.addWidget(field)
        form.addRow("自定义间隔", self.interval)
        self.interval.setToolTip("以应用设置的时刻为起点，月份按日历计算。")
        self.scope = QPushButton()
        self.scope.setAutoDefault(False)
        self.scope.clicked.connect(self.choose_scope)
        self.update_scope()
        form.addRow("主题范围", self.scope)
        if rotation.due:
            form.addRow("当前下次轮换", QLabel(f"{rotation.due:%Y-%m-%d %H:%M:%S}"))
        self.mode.currentIndexChanged.connect(self.update_fields)
        self.update_fields()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Apply).setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.save)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def update_fields(self):
        self.weekday.setEnabled(self.mode.currentData() == "weekly")
        self.interval.setEnabled(self.mode.currentData() == "custom")

    def update_scope(self):
        self.scope.setText(f"选择主题…（已选 {len(self.presets)} 项）")

    def choose_scope(self):
        dialog = ThemeDialog(self.window_owner, self, selected=self.presets)
        try:
            if self.window_owner.exec_dialog(dialog) == QDialog.DialogCode.Accepted:
                self.presets = dialog.selected_keys()
                self.update_scope()
        finally:
            dialog.deleteLater()

    def save(self):
        options = self.checked_options()
        if options is not None:
            self.window_owner.theme_rotation.configure(options, datetime.now())
            self.accept()

    def checked_options(self):
        values = {key: field.value() for key, field in self.fields.items()}
        options = RotationOptions(self.enabled.isChecked(), self.mode.currentData(), self.weekday.currentData(),
                                  Retention(**values), self.presets)
        if options.enabled and len(options.presets) < 2:
            message(self, "warning", "随机主题", "请至少选择两个主题，确保每次都能换成不同主题。")
            return
        if options.mode == "custom" and not any(values.values()):
            message(self, "warning", "随机主题", "自定义间隔必须大于零。")
            return
        return options

    def list_sets(self, selected=None):
        self.saved_set.clear()
        self.saved_set.addItem("当前规则", None)
        for name in sorted(self.window_owner.theme_rotation.sets()):
            self.saved_set.addItem(name, name)
        self.saved_set.setCurrentIndex(max(0, self.saved_set.findData(selected)))

    def set_options(self, options):
        self.enabled.setChecked(options.enabled)
        self.mode.setCurrentIndex(self.mode.findData(options.mode))
        self.weekday.setCurrentIndex(self.weekday.findData(options.weekly_day))
        for name, field in self.fields.items():
            field.setValue(getattr(options.interval, name))
        self.presets = options.presets
        self.update_scope()

    def load_set(self):
        rotation = self.window_owner.theme_rotation
        name = self.saved_set.currentData()
        self.set_options(rotation.sets().get(name, rotation.options))

    def new_set(self):
        self.saved_set.setCurrentIndex(0)
        self.set_options(RotationOptions())

    def store_set(self):
        options = self.checked_options()
        if options is None:
            return
        if len(options.presets) < 2:
            message(self, "warning", "随机主题", "保存套组前请至少选择两个主题。")
            return
        name, accepted = input_text(self, "保存随机主题套组", "套组名称",
                                              text=self.saved_set.currentData() or "")
        name = name.strip()
        if not accepted or not name:
            return
        rotation = self.window_owner.theme_rotation
        if name in rotation.sets() and name != self.saved_set.currentData():
            if not confirm(self, "覆盖套组", f"替换已有套组「{name}」？", default_yes=True):
                return
        rotation.save_set(name, options)
        self.list_sets(name)

    def delete_set(self):
        name = self.saved_set.currentData()
        if name and confirm(self, "删除套组", f"确定删除「{name}」？", default_yes=True):
            self.window_owner.theme_rotation.save_set(name)
            self.list_sets()
            self.load_set()
