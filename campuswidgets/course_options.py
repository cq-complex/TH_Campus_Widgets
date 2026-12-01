from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .attendance import ATTENDANCE, DEFAULT_ATTENDANCE, parse_weeks, similar_courses
from .course_catalog import COURSE_TYPES, DEFAULT_COURSE_TYPE
from .interface_copy import rephrase_widgets
from .interface_copy import exec_window_dialog
from .timetable_grid import week_ranges


def course_type_fields(form, record):
    choice = QComboBox()
    for key, label in COURSE_TYPES.items():
        choice.addItem(label, key)
    choice.setCurrentIndex(choice.findData(record.get("course_type", DEFAULT_COURSE_TYPE)))
    apply = QCheckBox("将课程类型同时应用到同类课程")
    form.addRow("课程类型", choice)
    form.addRow(apply)
    return choice, apply


def format_duration(seconds):
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class DurationInput(QWidget):
    def __init__(self, seconds=0, *, maximum_hours=24):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.parts = []
        for value, maximum, scale, label in ((seconds // 3600, maximum_hours, 3600, "小时"),
                                             (seconds // 60 % 60, 59, 60, "分钟"),
                                             (seconds % 60, 59, 1, "秒")):
            spin = QSpinBox()
            spin.setRange(0, maximum)
            spin.setSuffix(f" {label}")
            spin.setAccessibleName(label)
            spin.setValue(value)
            row.addWidget(spin)
            self.parts.append((scale, spin))
        if maximum_hours == 24:
            self.parts[0][1].valueChanged.connect(self.limit_minutes)
            self.limit_minutes(self.parts[0][1].value())

    def limit_minutes(self, hours):
        for _, spin in self.parts[1:]:
            spin.setMaximum(0 if hours == 24 else 59)

    def seconds(self):
        return sum(scale * spin.value() for scale, spin in self.parts)

    def set_seconds(self, seconds):
        for scale, spin in self.parts:
            value, seconds = divmod(seconds, scale)
            spin.setValue(value)

    def reset(self):
        for _, spin in self.parts:
            spin.setValue(0)


class CourseReminderDialog(QDialog):
    def __init__(self, offsets, parent):
        super().__init__(parent)
        self.setWindowTitle("课前提醒")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("按到课类型添加提前时间。空列表表示不提醒。"))
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        self.entries = {}
        for key, name in ATTENDANCE.items():
            page = QWidget()
            content = QVBoxLayout(page)
            time_input = DurationInput()
            content.addWidget(time_input)
            times = QListWidget()
            content.addWidget(times)
            controls = QHBoxLayout()
            add = QPushButton("添加时间", autoDefault=False)
            add.clicked.connect(lambda _, field=time_input, target=times: self.add_time(field, target))
            remove = QPushButton("移除选中时间", autoDefault=False)
            remove.setEnabled(False)
            times.currentRowChanged.connect(lambda row, button=remove: button.setEnabled(row >= 0))
            remove.clicked.connect(lambda _, target=times: target.takeItem(target.currentRow()))
            controls.addWidget(add)
            controls.addWidget(remove)
            content.addLayout(controls)
            for offset in offsets.get(key, ()):
                self.insert_time(times, offset)
            self.entries[key] = (time_input, times)
            tabs.addTab(page, name)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(420, 340)

    @staticmethod
    def offsets(times):
        return {times.item(row).data(Qt.ItemDataRole.UserRole) for row in range(times.count())}

    @staticmethod
    def insert_time(times, seconds):
        item = QListWidgetItem(format_duration(seconds))
        item.setData(Qt.ItemDataRole.UserRole, seconds)
        times.addItem(item)
        times.sortItems(Qt.SortOrder.DescendingOrder)

    def add_time(self, field, times):
        seconds = field.seconds()
        if seconds and seconds not in self.offsets(times):
            self.insert_time(times, seconds)
        field.reset()

    def values(self):
        return {key: sorted((self.offsets(times) | {field.seconds()}) - {0}, reverse=True)
                for key, (field, times) in self.entries.items()}


class AttendanceEditor:
    FIELD_LABELS = {"room": "教室", "teacher": "教师", "attendance": "到课类型"}

    def __init__(self, form, record):
        self.initial = record.get("attendance", DEFAULT_ATTENDANCE)
        self.choice = QComboBox()
        self.choice.setProperty("tone_options", True)
        for key, name in ATTENDANCE.items():
            self.choice.addItem(name, key)
        self.choice.setCurrentIndex(self.choice.findData(self.initial))
        form.addRow("到课类型", self.choice)
        self.batch = {}
        options = QHBoxLayout()
        for field, label in self.FIELD_LABELS.items():
            checkbox = QCheckBox(label)
            checkbox.setAccessibleName(f"同时设置{label}")
            self.batch[field] = checkbox
            options.addWidget(checkbox)
        self.choice.currentIndexChanged.connect(
            lambda: self.batch["attendance"].setChecked(self.choice.currentData() != self.initial))
        form.addRow("同时设置同名或相似课程", options)

    def related_ids(self, records, edited, parent, tone):
        fields = tuple(key for key, checkbox in self.batch.items() if checkbox.isChecked())
        if not fields:
            return (), ()
        candidates = similar_courses(edited["name"], records, edited.get("id"))
        if not candidates:
            return (), ()
        labels = "、".join(self.FIELD_LABELS[key] for key in fields)
        dialog = SimilarAttendanceDialog(candidates, self.choice.currentData(), parent,
                                         fields=fields, labels=labels)
        rephrase_widgets(dialog, tone)
        return (dialog.selection, fields) if exec_window_dialog(dialog) else ((), ())


class SimilarAttendanceDialog(QDialog):
    def __init__(self, candidates, attendance, parent, *, fields=("attendance",), labels="到课类型"):
        super().__init__(parent)
        self.candidates = candidates
        self.selection = []
        self.has_weeks = "weeks" in candidates[0]
        self.edit_weeks = self.has_weeks and "attendance" in fields
        self.setWindowTitle("同时设置相似课程")
        layout = QVBoxLayout(self)
        note = f"选择要同步{labels}的课程。"
        if "attendance" in fields:
            note += f" 到课类型将设为「{ATTENDANCE[attendance]}」。"
        if self.edit_weeks:
            note += " 生效周次只用于到课类型，教室和教师应用于该课程的全部上课周次。"
        intro = QLabel(note)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        controls = QHBoxLayout()
        for label, state in (("全选", Qt.CheckState.Checked), ("取消全选", Qt.CheckState.Unchecked)):
            button = QPushButton(label, autoDefault=False)
            button.clicked.connect(lambda _, state=state: self.check_all(state))
            controls.addWidget(button)
        controls.addStretch(1)
        layout.addLayout(controls)
        headers = ["课程与时段", "教师", "上课周次"]
        if self.edit_weeks:
            headers.append("到课类型生效周次")
        self.table = QTableWidget(len(candidates), len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setStretchLastSection(self.has_weeks)
        layout.addWidget(self.table, 1)
        weekdays = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
        for row, course in enumerate(candidates):
            time = (f'第 {course["first_period"]}–{course["last_period"]} 节' if "first_period" in course
                    else f'{course["start"]}–{course["end"]}')
            title = f'{course["name"]}\n{weekdays[course["weekday"]]} {time} · {course["room"] or "—"}'
            weeks = week_ranges(course["weeks"]) if self.has_weeks else "每周"
            for col, text in enumerate((title, course.get("teacher") or "未填写", weeks)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, col, item)
            self.table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
            if self.edit_weeks:
                edit = QLineEdit(weeks)
                edit.setAccessibleName(f'{course["name"]}的生效周次')
                edit.setMinimumWidth(130)
                edit.setToolTip("可指定 1-3,5 等上课周次")
                self.table.setCellWidget(row, 3, edit)
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用所选课程")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("仅保存当前课程")
        buttons.accepted.connect(self.apply_selected)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(800 if self.has_weeks else 590, 340)

    def check_all(self, state):
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(state)

    def apply_selected(self):
        chosen = [(index, course) for index, course in enumerate(self.candidates)
                  if self.table.item(index, 0).checkState() == Qt.CheckState.Checked]
        if not self.edit_weeks:
            self.selection = [course["id"] for _, course in chosen]
        else:
            weeks_by_course = {}
            for row, course in chosen:
                field = self.table.cellWidget(row, 3)
                try:
                    weeks = parse_weeks(field.text(), max(course["weeks"]))
                    if not set(weeks) <= set(course["weeks"]):
                        raise ValueError("生效周次须在该课程的上课周次内。")
                except ValueError as error:
                    self.error.setText(f'第 {row + 1} 行（{course["name"]}）：{error}')
                    field.setFocus()
                    return
                weeks_by_course[course["id"]] = weeks
            self.selection = weeks_by_course
        self.accept()
