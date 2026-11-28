from PySide6.QtCore import QDate, QDateTime
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
    QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .course_options import DurationInput
from .event_options import COLOR_FIELDS, INTERVAL_FIELDS, REPEAT_MODES

DATE_FORMAT = "yyyy-MM-dd'T'HH:mm:ss"


def event_color_defaults(settings, kind, key):
    return min(86400, max(0, settings.value(f"event_colors/{kind}/{key}", 60, type=int)))


class EventOptionsEditor:
    def __init__(self, form, record, start, kind, settings, auto_delete):
        self.record, self.kind, self.settings = record, kind, settings
        self.url = QLineEdit(record.get("url", ""), maxLength=2048, placeholderText="https://…（选填）")
        form.addRow("链接", self.url)
        self.interval = QCheckBox("区间任务", checked=bool(record.get("end")))
        form.addRow(self.interval)
        self.end = QDateTimeEdit()
        self.end.setMinimumDate(QDate(1900, 1, 1))
        self.end.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.end.setCalendarPopup(True)
        self.end.setDateTime(QDateTime.fromString(record["end"], DATE_FORMAT) if record.get("end")
                             else start.dateTime().addSecs(3600))
        form.addRow("结束时间", self.end)
        self.end.setEnabled(self.interval.isChecked())
        def update_end(enabled):
            if enabled and self.end.dateTime() <= start.dateTime():
                self.end.setDateTime(start.dateTime().addSecs(3600))
            self.end.setEnabled(enabled)
            form.labelForField(start).setText("开始时间" if enabled else "时间")

        self.interval.toggled.connect(update_end)
        update_end(self.interval.isChecked())
        self.colors = {}
        for key, label in zip(COLOR_FIELDS, ("开始前变红", "结束前变蓝"), strict=True):
            control = QWidget()
            row = QHBoxLayout(control)
            row.setContentsMargins(0, 0, 0, 0)
            inherit = QCheckBox("使用类型默认值", checked=key not in record)
            duration = DurationInput(record.get(key, event_color_defaults(settings, kind.currentData(), key)))
            row.addWidget(inherit)
            row.addWidget(duration)
            form.addRow(label, control)
            self.colors[key] = (control, inherit, duration)
            inherit.toggled.connect(self.sync_colors)
        self.kind.currentIndexChanged.connect(self.sync_colors)
        self.interval.toggled.connect(self.sync_colors)
        self.sync_colors()
        rule = record.get("repeat", {})
        self.mode = QComboBox()
        self.mode.addItem("不重复", None)
        for key, label in REPEAT_MODES.items():
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData(rule.get("mode"))))
        self.mode.setToolTip("重复事件保留原规则，每次结束后进入下一次。")
        form.addRow("重复提醒", self.mode)
        days = QWidget()
        row = QHBoxLayout(days)
        row.setContentsMargins(0, 0, 0, 0)
        self.weekdays = [QCheckBox(label, checked=index in rule.get("weekdays", []))
                         for index, label in enumerate(("周一", "周二", "周三", "周四", "周五", "周六", "周日"))]
        for control in self.weekdays:
            row.addWidget(control)
        self.weeks = QSpinBox(minimum=1, maximum=520, value=rule.get("weeks", 2), suffix=" 周")
        custom = QWidget()
        row = QHBoxLayout(custom)
        row.setContentsMargins(0, 0, 0, 0)
        self.parts = {}
        for key, label, maximum in INTERVAL_FIELDS:
            field = QSpinBox(maximum=maximum, value=rule.get(key, 0), suffix=f" {label}")
            row.addWidget(field)
            self.parts[key] = field
        self.repeat_rows = {"weekdays": days, "weeks": self.weeks, "custom": custom}
        for key, label in (("weekdays", "重复星期"), ("weeks", "重复周数"), ("custom", "重复间隔")):
            form.addRow(label, self.repeat_rows[key])

        def sync_repeat():
            mode = self.mode.currentData()
            for key, widget in self.repeat_rows.items():
                form.setRowVisible(widget, mode == key)
            auto_delete.setEnabled(mode is None)

        self.mode.currentIndexChanged.connect(sync_repeat)
        sync_repeat()

    def sync_colors(self):
        end = self.interval.isChecked()
        for key, (control, inherit, duration) in self.colors.items():
            control.setEnabled(end or key == COLOR_FIELDS[0])
            duration.setEnabled(not inherit.isChecked())
            if inherit.isChecked():
                duration.set_seconds(event_color_defaults(self.settings, self.kind.currentData(), key))

    def update(self, record):
        record["url"] = self.url.text().strip()
        record["end"] = self.end.dateTime().toString(DATE_FORMAT) if self.interval.isChecked() else ""
        for key, (_, inherit, duration) in self.colors.items():
            if inherit.isChecked() or (key == COLOR_FIELDS[1] and not record["end"]):
                record.pop(key, None)
            else:
                record[key] = duration.seconds()
        mode = self.mode.currentData()
        rule = {"mode": mode}
        if mode == "weekdays":
            rule["weekdays"] = [index for index, control in enumerate(self.weekdays) if control.isChecked()]
        elif mode == "weeks":
            rule["weeks"] = self.weeks.value()
        elif mode == "custom":
            rule.update({key: field.value() for key, field in self.parts.items()})
        record["repeat"] = rule if mode else None
        if record["due"] != self.record.get("due") or record["repeat"] != self.record.get("repeat"):
            record.pop("repeat_anchor", None)


class EventColorDialog(QDialog):
    def __init__(self, settings, kinds, parent):
        super().__init__(parent)
        self.setWindowTitle("按事件类型设置默认变色时间")
        self.settings = settings
        self.fields = {}
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        for kind, label in kinds.items():
            page = QWidget()
            form = QFormLayout(page)
            for key, title in zip(COLOR_FIELDS, ("开始前变红", "区间结束前变蓝"), strict=True):
                field = DurationInput(event_color_defaults(settings, kind, key))
                self.fields[kind, key] = field
                form.addRow(title, field)
            tabs.addTab(page, label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        for (kind, key), field in self.fields.items():
            self.settings.setValue(f"event_colors/{kind}/{key}", field.seconds())
        self.settings.sync()
        super().accept()
