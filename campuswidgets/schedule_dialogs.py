import logging
import sqlite3
from datetime import date, timedelta

from PySide6.QtCore import QDate, QTime
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTimeEdit, QWidget,
)

from .data import WEEKDAYS
from .event_editor import event_priority_default
from .attendance import parse_weeks
from .course_options import AttendanceEditor, course_type_fields
from .interface_copy import message
from .timetable import MAX_PERIODS, MAX_WEEKS


class ScheduleDialog(QDialog):
    def __init__(self, title, timetable, parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.timetable = timetable
        self.form = QFormLayout(self)

    def add_buttons(self):
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        self.form.addRow(buttons)

    def save(self):
        try:
            with self.timetable.db:
                self.write()
        except ValueError as error:
            message(self, "warning", "请检查输入", str(error))
        except sqlite3.Error:
            logging.exception("Could not save timetable")
            message(self, "warning", "保存失败", "无法写入本地数据库。详情见日志。")
        else:
            self.accept()


class PeriodEditor(QWidget):
    def __init__(self, periods):
        super().__init__()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.count = QSpinBox()
        self.count.setRange(1, MAX_PERIODS)
        self.count.setValue(len(periods))
        form.addRow("每日节数", self.count)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(("开始时间", "结束时间"))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 128)
        self.table.setMinimumSize(310, 230)
        form.addRow(self.table)
        self.saved = [row.copy() for row in periods]
        self.resize_rows(len(periods))
        self.count.valueChanged.connect(self.resize_rows)

    def resize_rows(self, count):
        prior = self.values()
        self.saved[:len(prior)] = prior
        old_count = self.table.rowCount()
        self.table.setRowCount(count)
        for row in range(old_count, count):
            if row < len(self.saved):
                values = self.saved[row]
            else:
                end = QTime.fromString(self.values()[-1][1], "HH:mm")
                if end < QTime(23, 14):
                    values = [end.addSecs(600).toString("HH:mm"), end.addSecs(3300).toString("HH:mm")]
                else:
                    values = ["23:59", "23:59"]
            self.table.setVerticalHeaderItem(row, QTableWidgetItem(f"第 {row + 1} 节"))
            for column, value in enumerate(values):
                edit = QTimeEdit(QTime.fromString(value, "HH:mm"))
                edit.setDisplayFormat("HH:mm")
                self.table.setCellWidget(row, column, edit)

    def values(self):
        return [[self.table.cellWidget(row, col).time().toString("HH:mm") for col in range(2)]
                for row in range(self.table.rowCount()) if self.table.cellWidget(row, 1) is not None]


class TermDialog(ScheduleDialog):
    def __init__(self, timetable, parent, term=None, defaults=False, imported_courses=None):
        title = "导入 HTML 课表" if imported_courses is not None else (
            "默认节次和时间" if defaults else ("编辑学期" if term else "添加学期")
        )
        super().__init__(title, timetable, parent)
        self.term = term or {}
        self.defaults = defaults
        self.term_id = None
        self.imported_courses = imported_courses
        if not defaults:
            self.name = QLineEdit(self.term.get("name", ""))
            self.name.setMaxLength(120)
            today = date.today()
            monday = today - timedelta(days=today.weekday())
            start = date.fromisoformat(self.term.get("start_date", monday.isoformat()))
            self.start = QDateEdit(QDate(start.year, start.month, start.day))
            self.start.setDisplayFormat("yyyy-MM-dd")
            self.start.setCalendarPopup(True)
            self.count = QSpinBox()
            self.count.setRange(1, MAX_WEEKS)
            self.count.setValue(self.term.get("week_count", 18))
            self.form.addRow("学期名称", self.name)
            self.form.addRow("第 1 周周一", self.start)
            self.form.addRow("学期周数", self.count)
        self.periods = PeriodEditor(self.term.get("periods") or timetable.defaults())
        self.form.addRow(self.periods)
        if imported_courses is not None:
            self.form.addRow(QLabel(f"将新建学期并导入 {len(imported_courses)} 条课程，请确认第 1 周的周一。"))
        self.add_buttons()

    def write(self):
        periods = self.periods.values()
        if self.defaults:
            self.timetable.save_defaults(periods)
        else:
            self.term_id = self.timetable.save_term(dict(
                self.term, name=self.name.text(), start_date=self.start.date().toString("yyyy-MM-dd"),
                week_count=self.count.value(), periods=periods,
            ))
            for course in self.imported_courses or ():
                self.timetable.save_course(dict(course, term_id=self.term_id))


class TermCourseDialog(ScheduleDialog):
    def __init__(self, timetable, parent, term, weekday, record=None, copy=False):
        super().__init__("复制课程" if copy else ("编辑课程" if record else "添加课程"), timetable, parent)
        self.term = term
        self.record = dict(record or {})
        if copy:
            self.record.pop("id", None)
        self.name = QLineEdit(self.record.get("name", ""))
        self.room = QLineEdit(self.record.get("room", ""))
        self.teacher = QLineEdit(self.record.get("teacher", ""))
        self.weekday = QComboBox()
        self.weekday.addItems(WEEKDAYS)
        self.weekday.setCurrentIndex(self.record.get("weekday", weekday))
        self.first = QSpinBox()
        self.last = QSpinBox()
        for spin, key in ((self.first, "first_period"), (self.last, "last_period")):
            spin.setRange(1, len(term["periods"]))
            spin.setValue(self.record.get(key, 1))
        self.first.valueChanged.connect(lambda first: self.last.setMinimum(first))
        self.last.setMinimum(self.first.value())
        self.weeks = QLineEdit(",".join(map(str, self.record["weeks"])) if "weeks" in self.record
                               else f'1-{term["week_count"]}')
        self.weeks.setPlaceholderText("例如 1-4,6,8")
        for label, widget in (("课程", self.name), ("星期", self.weekday), ("起始节次", self.first),
                              ("结束节次", self.last), ("上课周次", self.weeks),
                              ("教室", self.room), ("教师", self.teacher)):
            self.form.addRow(label, widget)
            if widget in (self.name, self.room, self.teacher):
                widget.setMaxLength(120)
        shortcuts = QHBoxLayout()
        for label, selection in (("全部", f'1-{term["week_count"]}'),
                                 ("单周", ",".join(map(str, range(1, term["week_count"] + 1, 2)))),
                                 ("双周", ",".join(map(str, range(2, term["week_count"] + 1, 2))))):
            button = QPushButton(label)
            button.setEnabled(bool(selection))
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, selection=selection: self.weeks.setText(selection))
            shortcuts.addWidget(button)
        self.form.insertRow(5, shortcuts)
        self.attendance = AttendanceEditor(self.form, self.record)
        self.course_type, self.apply_course_type = course_type_fields(self.form, self.record)
        self.previous_quizzes = parent.store.course_quiz_records(self.record.get("id"))
        self.quiz = QCheckBox("为指定周次添加固定小测", checked=bool(self.previous_quizzes))
        self.form.addRow(self.quiz)
        self.quiz_weeks = QLineEdit(placeholderText="留空表示全部上课周次")
        self.form.addRow("小测周次", self.quiz_weeks)
        start = QTime.fromString(term["periods"][self.first.value()-1][0], "HH:mm")
        self.quiz_start = QTimeEdit(start, displayFormat="HH:mm")
        self.quiz_end = QTimeEdit(start.addSecs(600), displayFormat="HH:mm")
        for label, widget in (("小测开始", self.quiz_start), ("小测结束", self.quiz_end)):
            self.form.addRow(label, widget)
        if self.previous_quizzes:
            current = self.previous_quizzes[0]
            dates = current.get("repeat", {}).get("dates") or [row["due"] for row in self.previous_quizzes]
            monday = date.fromisoformat(term["start_date"])
            weeks = sorted({(date.fromisoformat(stamp[:10]) - monday).days // 7 + 1 for stamp in dates})
            self.quiz_weeks.setText(",".join(map(str, weeks)))
            self.quiz_start.setTime(QTime.fromString(current["due"][11:16], "HH:mm"))
            finish = QTime.fromString((current.get("end") or "")[11:16], "HH:mm")
            self.quiz_end.setTime(finish if finish.isValid() else self.quiz_start.time().addSecs(600))
        for widget in (self.quiz_weeks, self.quiz_start, self.quiz_end):
            widget.setEnabled(self.quiz.isChecked())
            self.quiz.toggled.connect(widget.setEnabled)
        self.setMinimumWidth(360)
        self.add_buttons()

    def write(self):
        course = dict(
            self.record, term_id=self.term["id"], name=self.name.text(), weekday=self.weekday.currentIndex(),
            first_period=self.first.value(), last_period=self.last.value(),
            weeks=parse_weeks(self.weeks.text(), self.term["week_count"]),
            room=self.room.text(), teacher=self.teacher.text(), attendance=self.attendance.choice.currentData(),
            course_type=self.course_type.currentData(),
        )
        if self.attendance.choice.currentData() != self.attendance.initial:
            course.pop("attendance_weeks", None)
        elif "attendance_weeks" in course:
            course["attendance_weeks"] = {key: label for key, label in course["attendance_weeks"].items()
                                          if int(key) in course["weeks"]}
        related, fields = self.attendance.related_ids(self.timetable.records(self.term["id"]), course, self,
                                              getattr(self.parent(), "tone", "default"))
        key = self.timetable.save_course(course, related_ids=related, related_fields=fields,
                                   apply_type=self.apply_course_type.isChecked())
        if self.quiz.isChecked():
            stored = next(row for row in self.timetable.records(self.term["id"]) if row["id"] == key)
            weeks = parse_weeks(self.quiz_weeks.text(), self.term["week_count"]) if self.quiz_weeks.text().strip() else stored["weeks"]
            self.parent().store.add_course_quizzes(self.term, stored, weeks, self.quiz_start.time().toString("HH:mm"),
                                                  self.quiz_end.time().toString("HH:mm"), self.previous_quizzes,
                                                  priority=event_priority_default(self.parent().settings, "quiz"))
        else:
            for event in self.previous_quizzes:
                self.parent().store.delete("events", event["id"])
