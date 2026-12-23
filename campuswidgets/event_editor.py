from PySide6.QtCore import QDate, QDateTime
from PySide6.QtWidgets import (
    QSpinBox,
    QCheckBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
    QTabWidget, QVBoxLayout, QWidget,
)

from .course_options import DurationInput
from .event_options import COLOR_FIELDS
from .repeat_editor import RepeatEditor

DATE_FORMAT = "yyyy-MM-dd'T'HH:mm:ss"


PRIORITIES = {"normal": "普通", "high": "高（全屏仍提醒）"}


def event_priority_default(settings, kind):
    fallback = "high" if kind == "assignment" else "normal"
    value = settings.value(f"event_priority/{kind}", fallback)
    return value if value in PRIORITIES else fallback


def event_color_defaults(settings, kind, key):
    return min(86400, max(0, settings.value(f"event_colors/{kind}/{key}", 60, type=int)))


class EventOptionsEditor:
    def __init__(self, form, record, start, kind, settings, auto_delete):
        self.record, self.kind, self.settings = record, kind, settings
        self.url = QLineEdit(record.get("url", ""), maxLength=2048, placeholderText="https://…（选填）")
        form.addRow("链接", self.url)
        self.planner_important = QCheckBox("纳入提前作息建议", checked=bool(record.get("planner_important")))
        self.planner_important.setToolTip("课程、考试、测验与学校活动已自动参与作息建议。")
        form.addRow(self.planner_important)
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
        self.fixed_quiz = (record.get("repeat") or {}).get("mode") == "dates"
        self.repeat = RepeatEditor(form, "重复提醒", record.get("repeat"))
        self.repeat.mode.setToolTip("重复事件保留原规则，每次结束后进入下一次。")
        self.count = QSpinBox(minimum=0, maximum=9999, specialValueText="不限",
                              value=(record.get("repeat") or {}).get("count", 0))
        form.addRow("总次数（含首次）", self.count)
        def sync_count():
            repeating = self.repeat.mode.currentData() is not None
            form.setRowVisible(self.count, repeating)
            auto_delete.setEnabled(not repeating or self.count.value() > 0)
        self.count.valueChanged.connect(sync_count)
        self.repeat.mode.currentIndexChanged.connect(sync_count)
        sync_count()
        if self.fixed_quiz:
            self.repeat.mode.addItem("按课程设定的日期", "dates")
            self.repeat.mode.setCurrentIndex(self.repeat.mode.findData("dates"))
            for widget in (self.repeat.mode, self.count, start, self.end, self.interval, kind):
                widget.setEnabled(False)
            self.repeat.mode.setToolTip("请在对应课程中修改小测日期及时间。")

    def sync_colors(self):
        end = self.interval.isChecked()
        for key, (control, inherit, duration) in self.colors.items():
            control.setEnabled(end or key == COLOR_FIELDS[0])
            duration.setEnabled(not inherit.isChecked())
            if inherit.isChecked():
                duration.set_seconds(event_color_defaults(self.settings, self.kind.currentData(), key))

    def update(self, record):
        record["url"] = self.url.text().strip()
        record["planner_important"] = self.planner_important.isChecked()
        record["end"] = self.end.dateTime().toString(DATE_FORMAT) if self.interval.isChecked() else ""
        for key, (_, inherit, duration) in self.colors.items():
            if inherit.isChecked() or (key == COLOR_FIELDS[1] and not record["end"]):
                record.pop(key, None)
            else:
                record[key] = duration.seconds()
        if self.fixed_quiz:
            return
        record["repeat"] = self.repeat.rule()
        if record["repeat"] and self.count.value():
            record["repeat"]["count"] = self.count.value()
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
