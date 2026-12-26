from dataclasses import replace
import json
import logging
import sqlite3
from datetime import date, datetime, time, timedelta
from math import ceil
from random import choice

from PySide6.QtCore import QDate, QDateTime, QItemSelectionModel, QPoint, QRect, QSignalBlocker, Qt, QTime, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog,
    QPlainTextEdit, QDialogButtonBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
    QScrollArea, QSizeGrip, QSpinBox, QStackedWidget, QSystemTrayIcon, QTableWidget,
    QTableWidgetItem, QTextBrowser, QTimeEdit, QVBoxLayout, QWidget,
)

from .search_choice import SearchChoice
from . import __version__
from .theme_engine import ACCENTS, PRESETS, TONES, blend, course_attendance_text, event_reminder_text, interface_text, phrasing, theme_colors
from .window_order import WindowsWindowOrder
from .adaptive_dialog import PlanDialog
from .adaptive_plan import ASSIGNMENT_PREFIX
from .planning_context import fixed_constraints
from .attendance import ATTENDANCE, DEFAULT_ATTENDANCE, MAX_COURSE_LEAD
from .calendar_schedule import ScheduleEntry, course_entries, quota_entries, schedule_range
from .countdown import COURSE_COUNTDOWN_ID, is_quota_card, SLEEP_CARD_ID, TIMELINE_CARD_ID, TODO_CARD_ID, CountdownOverlay
from .countdown_days import CountdownDays
from .theme_engine import DAY_PREFIX, DEFAULT_DAY_THRESHOLD
from .course_catalog import COURSE_TYPES, DEFAULT_COURSE_TYPE
from .course_catalog_dialog import CourseCatalogDialog
from .course_options import AttendanceEditor, CourseReminderDialog, course_type_fields, format_duration
from .data import EXAM_KINDS, KINDS, LEADS, MAX_LEAD, WEEKDAYS, next_course
from .theme_engine import DIALECTS
from .theme_engine.migration import canonical_id
from .display import RESET_DISPLAY, RESTART_DISPLAY_LABEL
from .event_editor import EventOptionsEditor, PRIORITIES, event_color_defaults, event_priority_default
from .html_timetable import read_html
from .pomodoro import POMODORO_CARD_ID
from .pet_store import PetStore
from .pet_window import DesktopPet
from .quota import quota_pet_notices
from .pet_notices import PetNoticeClock
from .interface_copy import choose_file, exec_window_dialog, message, rephrase_widgets
from .recycle_dialog import RecycleDialog
from .retention import RETENTION_FIELDS, Retention
from .schedule_dialogs import TermCourseDialog, TermDialog
from .settings_dialog import SettingsDialog
from .study_plan_dialog import StudyFocusDialog, StudyLinkDialog, StudyPlanDialog
from .theme_rotation import ThemeRotation
from .timetable import week_number
from .timeline_dialog import TimelineDialog
from .sleep_page import SleepPage
from .activity_page import ActivityPage
from .mood_page import MoodPage
from .life_page import LifePage
from .day_review import DayReview
from .nutrition_page import NutritionPage
from .nutrition import MEALS, KINDS as KINDS_NUTRITION, TYPES as NUTRITION_TYPES
from .todo_panel import TodoPanel
from .todo import DEFAULT_OVERLAY_HIDE_DELAY, DEFAULT_RECYCLE_DELAY, MAX_RECYCLE_DELAY
from .timetable_grid import CURRENT_PERIOD_COLOR, active_period, in_period, render_timetable, render_week
from .typography import DEFAULT_FONT_SIZE, MAX_FONT_SIZE, MIN_FONT_SIZE, font_stylesheet, scaled_size
from .widgets import WidgetsPanel
from .week_view import CurrentPeriodDelegate, WeekScheduleBrowser


PAGE_TABS = (
    ("courses", "课程"), ("events", "事件"), ("days", "倒数日"), ("todos", "todo.tab"),
    ("widgets", "小部件"), ("sleep", "睡眠健康"), ("nutrition", "饮食健康"), ("activity", "运动健康"),
    ("mood", "情绪与压力"), ("life", "生活分析"),
)
PAGE_INDEX = {group: index for index, (group, _) in enumerate(PAGE_TABS)}
TODO_PAGE = PAGE_INDEX["todos"]
WIDGETS_PAGE = PAGE_INDEX["widgets"]
SLEEP_PAGE = PAGE_INDEX["sleep"]
NUTRITION_PAGE = PAGE_INDEX["nutrition"]
LIFE_PAGE = PAGE_INDEX["life"]


class ReminderEditor(QWidget):
    leads_changed = Signal()
    units = ((86400, "天"), (3600, "小时"), (60, "分钟"), (1, "秒"))

    def __init__(self, leads):
        super().__init__()
        self.checkboxes = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout()
        for index, (lead, label) in enumerate(LEADS.items()):
            checkbox = QCheckBox(label)
            checkbox.setChecked(lead in leads)
            checkbox.toggled.connect(lambda _: self.leads_changed.emit())
            grid.addWidget(checkbox, index // 4, index % 4)
            self.checkboxes[lead] = checkbox
        layout.addLayout(grid)
        layout.addWidget(QLabel("自定义提前时间"))
        inputs = QHBoxLayout()
        self.spins = []
        for (scale, unit), maximum in zip(self.units, (MAX_LEAD // 86400, 23, 59, 59)):
            spin = QSpinBox()
            spin.setRange(0, maximum)
            spin.valueChanged.connect(lambda _: self.leads_changed.emit())
            spin.setSuffix(" " + unit)
            spin.setAccessibleName(unit)
            inputs.addWidget(spin)
            self.spins.append((scale, spin))
        layout.addLayout(inputs)
        self.custom = QListWidget()
        self.custom.setMaximumHeight(85)
        layout.addWidget(self.custom)
        controls = QHBoxLayout()
        self.add_button = QPushButton("添加时间")
        self.add_button.clicked.connect(self.add_custom)
        self.remove_button = QPushButton("移除选中时间")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self.remove_custom)
        self.custom.currentRowChanged.connect(lambda row: self.remove_button.setEnabled(row >= 0))
        for lead in leads:
            if lead not in LEADS:
                self.add_item(lead)
        self.custom.model().rowsInserted.connect(lambda *_: self.leads_changed.emit())
        self.custom.model().rowsRemoved.connect(lambda *_: self.leads_changed.emit())
        for button in (self.add_button, self.remove_button):
            button.setAutoDefault(False)
            controls.addWidget(button)
        controls.addStretch()
        layout.addLayout(controls)

    def custom_values(self):
        return [self.custom.item(index).data(Qt.ItemDataRole.UserRole) for index in range(self.custom.count())]

    def values(self):
        leads = [lead for lead, checkbox in self.checkboxes.items() if checkbox.isChecked()] + self.custom_values()
        pending = self.input_seconds()
        if pending and pending not in leads:
            leads.append(pending)
        return leads

    def input_seconds(self):
        return sum(scale * spin.value() for scale, spin in self.spins)

    def add_item(self, lead):
        duration = lead
        parts = []
        for scale, unit in self.units:
            amount, duration = divmod(duration, scale)
            if amount:
                parts.append(f"{amount} {unit}")
        item = QListWidgetItem(" ".join(parts))
        item.setData(Qt.ItemDataRole.UserRole, lead)
        self.custom.addItem(item)
        self.custom.setCurrentItem(item)

    def add_custom(self):
        lead = self.input_seconds()
        if not lead:
            message(self, "information", "添加提醒时间", "请输入大于 0 秒的提前时间。")
            return
        if lead in self.checkboxes:
            self.checkboxes[lead].setChecked(True)
        elif lead in self.custom_values():
            self.custom.setCurrentRow(self.custom_values().index(lead))
        else:
            self.add_item(lead)
        for _, spin in self.spins:
            spin.setValue(0)

    def remove_custom(self):
        row = self.custom.currentRow()
        if row >= 0:
            self.custom.takeItem(row)


class RecordDialog(QDialog):
    def __init__(self, group, record, store, parent, weekday=None, copy=False):
        super().__init__(parent)
        self.setWindowTitle(("复制" if copy else "编辑" if record else "添加") + ("课程" if group == "courses" else "事件"))
        self.setMinimumWidth(310)
        self.group, self.record, self.store = group, dict(record or {}), store
        if copy:
            self.record.pop("id", None)
        if group == "events":
            layout = QVBoxLayout(self)
            scroll = QScrollArea(widgetResizable=True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            panel = QWidget()
            scroll.setWidget(panel)
            layout.addWidget(scroll)
            form = QFormLayout(panel)
            self.resize(650, min(690, parent.screen().availableGeometry().height() - 48))
        else:
            form = QFormLayout(self)
        if self.record.get("legacy_countdown"):
            self.setWindowTitle("恢复旧版事件")
            remaining = (datetime.fromisoformat(self.record["due"]) - datetime.now()).total_seconds()
            self.record.update(kind="other", leads=[min(MAX_LEAD, ceil(remaining))] if remaining > 0 else [],
                               countdown=remaining > 0)
            explanation = QLabel("已带入名称、时间和地点。请核对事件类型及提醒设置，然后保存并恢复。")
            explanation.setWordWrap(True)
            form.addRow(explanation)
        self.name = QLineEdit(self.record.get("name", ""))
        self.name.setMaxLength(120)
        form.addRow("名称", self.name)
        if group == "courses":
            self.weekday = QComboBox()
            self.weekday.addItems(WEEKDAYS)
            default_day = datetime.now().weekday() if weekday is None else weekday
            self.weekday.setCurrentIndex(self.record.get("weekday", default_day))
            form.addRow("星期", self.weekday)
            self.start = QTimeEdit(QTime.fromString(self.record.get("start", "09:00"), "HH:mm"))
            self.end = QTimeEdit(QTime.fromString(self.record.get("end", "10:00"), "HH:mm"))
            self.start.setDisplayFormat("HH:mm")
            self.end.setDisplayFormat("HH:mm")
            form.addRow("开始", self.start)
            form.addRow("结束", self.end)
            self.room = QLineEdit(self.record.get("room", ""))
            self.room.setMaxLength(120)
            form.addRow("教室", self.room)
            self.teacher = QLineEdit(self.record.get("teacher", ""))
            self.teacher.setMaxLength(120)
            form.addRow("教师", self.teacher)
            self.attendance = AttendanceEditor(form, self.record)
            self.course_type, self.apply_course_type = course_type_fields(form, self.record)
        else:
            self.kind = QComboBox()
            self.kind.setProperty("tone_options", True)
            for key, label in KINDS.items():
                self.kind.addItem(label, key)
            self.kind.setCurrentIndex(self.kind.findData(self.record.get("kind", "assignment")))
            form.addRow("类型", self.kind)
            self.category = SearchChoice("关联课程")
            self.category.addItem("其他（不指定课程）", None)
            catalog = store.timetable.catalog
            for entry in catalog.categories():
                self.category.addItem(f'{entry["term_name"]} · {entry["name"]}', entry["id"])
            saved_category = self.record.get("category_id")
            if saved_category and self.category.findData(saved_category) < 0:
                entry = catalog.raw_category(saved_category)
                if entry is not None:
                    self.category.addItem(f'{entry["name"]}（学期暂不可用）', entry["id"])
            self.category.setCurrentIndex(max(0, self.category.findData(saved_category)))
            form.addRow("关联课程", self.category)
            self.kind.currentIndexChanged.connect(
                lambda: form.setRowVisible(self.category, self.kind.currentData() in EXAM_KINDS))
            form.setRowVisible(self.category, self.kind.currentData() in EXAM_KINDS)
            self.due = QDateTimeEdit()
            self.due.setMinimumDate(QDate(1900, 1, 1))
            self.due.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            self.due.setCalendarPopup(True)
            self.due.setDateTime(QDateTime.fromString(self.record["due"], "yyyy-MM-dd'T'HH:mm:ss")
                                 if "due" in self.record else QDateTime.currentDateTime().addSecs(3600))
            form.addRow("时间", self.due)
            self.reminder_priority = QComboBox()
            owner = getattr(parent, "window_owner", parent)
            for key, label in PRIORITIES.items():
                self.reminder_priority.addItem(label, key)

            def sync_priority():
                kind = self.kind.currentData()
                # Older records store normal priority by omitting the field.
                if self.record.get("kind") == kind:
                    value = self.record.get("reminder_priority", "normal")
                else:
                    value = event_priority_default(owner.settings, kind)
                self.reminder_priority.setCurrentIndex(self.reminder_priority.findData(value))

            self.kind.currentIndexChanged.connect(sync_priority)
            sync_priority()
            form.addRow("提醒优先级", self.reminder_priority)
            self.location = QLineEdit(self.record.get("location", ""))
            self.location.setMaxLength(160)
            self.location.setPlaceholderText("选填，如教室、会场或线上会议")
            form.addRow("地点", self.location)
            self.travel = QSpinBox(minimum=0, maximum=1440, suffix=" 分钟")
            self.travel.setValue(self.record.get("travel_minutes", 0))
            self.travel.setToolTip("开始前变红时间会加上路程时长，规划也会为出发预留时间。")
            self.workload = QSpinBox(minimum=1, maximum=60000, suffix=" 分钟")
            self.workload.setValue(self.record.get("assignment_minutes", 25))
            form.addRow("预计路程时间", self.travel)
            form.addRow("作业预计完成时间", self.workload)
            def show_estimates():
                form.setRowVisible(self.travel, self.kind.currentData() in ("personal", "school"))
                form.setRowVisible(self.workload, self.kind.currentData() == "assignment")
            self.kind.currentIndexChanged.connect(show_estimates)
            show_estimates()
            self.submission = SearchChoice("上课时提交作业")
            form.addRow("课堂交作业", self.submission)
            self.load_submission_courses(self.record.get("submission_course_id"))
            self.due.dateChanged.connect(lambda: self.load_submission_courses(self.submission.currentData()))
            self.submission.activated.connect(self.apply_submission_course)
            self.kind.currentIndexChanged.connect(
                lambda: form.setRowVisible(self.submission, self.kind.currentData() == "assignment"))
            form.setRowVisible(self.submission, self.kind.currentData() == "assignment")
            self.reminders = ReminderEditor(self.record.get("leads", [1800, 600]))
            form.addRow("提前提醒", self.reminders)
            self.delete_on_final = QCheckBox("到点或结束后自动删除")
            self.delete_on_final.setToolTip("单次或有限次事件在最后一次到点或结束时进入回收站。")
            self.delete_on_final.setChecked(self.record.get("delete_on_final", False))
            form.addRow(self.delete_on_final)
            self.countdown = QCheckBox("倒计时提醒")
            self.countdown.setChecked(self.record.get("countdown", False))
            form.addRow(self.countdown)
            self.allow_route = QCheckBox("允许查询路线", checked=self.record.get("allow_route", False))
            self.allow_route.setToolTip("填写地点并开启倒计时后可启用。仅在点击「规划路线」时打开百度地图。")
            form.addRow(self.allow_route)
            self.location.textChanged.connect(self.update_route_availability)
            self.countdown.toggled.connect(self.update_route_availability)
            self.event_options = EventOptionsEditor(form, self.record, self.due, self.kind, owner.settings,
                                                    self.delete_on_final)
            self.event_options.interval.toggled.connect(self.update_countdown_availability)
            self.reminders.leads_changed.connect(self.update_countdown_availability)
            self.update_countdown_availability()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(
            "保存并恢复" if self.record.get("legacy_countdown") else "保存"
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        if group == "events":
            layout.addWidget(buttons)
        else:
            form.addRow(buttons)

    def load_submission_courses(self, selected):
        day = self.due.date().toPython()
        self.submission_courses = {item.id: item for item in course_entries(self.store, day, self.store.timetable.terms())}
        self.submission.clear()
        self.submission.addItem("不关联（按截止日期选择当天课程）", None)
        for item in self.submission_courses.values():
            self.submission.addItem(f"{item.start:%H:%M}–{item.end:%H:%M} · {item.title} · {item.room}", item.id)
        if selected == self.record.get("submission_course_id") and selected and selected not in self.submission_courses:
            self.submission.addItem("原关联课程（当天无课）", selected)
        self.submission.setCurrentIndex(max(0, self.submission.findData(selected)))

    def apply_submission_course(self):
        item = self.submission_courses.get(self.submission.currentData())
        if item:
            self.location.setText(item.room)
            if not item.start <= self.due.dateTime().toPython().replace(tzinfo=None) <= item.end:
                self.due.setTime(QTime(item.start.hour, item.start.minute))

    def update_countdown_availability(self):
        available = bool(self.reminders.values()) or self.event_options.interval.isChecked()
        self.countdown.setEnabled(available)
        self.countdown.setToolTip("从首次提醒起显示倒计时，区间任务开始后显示距结束的时间。" if available
                                  else "至少设置一个提前提醒。全部移除后，保存时会关闭倒计时。")
        self.update_route_availability()

    def update_route_availability(self):
        self.allow_route.setEnabled(bool(self.location.text().strip())
                                    and self.countdown.isEnabled() and self.countdown.isChecked())

    def save(self):
        record = dict(self.record, name=self.name.text())
        if self.group == "courses":
            record.update(weekday=self.weekday.currentIndex(), start=self.start.time().toString("HH:mm"),
                          end=self.end.time().toString("HH:mm"), room=self.room.text(), teacher=self.teacher.text())
            record["attendance"] = self.attendance.choice.currentData()
            record["course_type"] = self.course_type.currentData()
        else:
            leads = self.reminders.values()
            record.update(kind=self.kind.currentData(), due=self.due.dateTime().toString("yyyy-MM-dd'T'HH:mm:ss"),
                          leads=leads, delete_on_final=self.delete_on_final.isChecked(),
                          countdown=self.countdown.isEnabled() and self.countdown.isChecked(), location=self.location.text(),
                          allow_route=self.allow_route.isEnabled() and self.allow_route.isChecked())
            record["reminder_priority"] = self.reminder_priority.currentData()
            record.update(travel_minutes=self.travel.value(), assignment_minutes=self.workload.value())
            record["category_id"] = self.category.currentData()
            record["submission_course_id"] = self.submission.currentData()
            self.event_options.update(record)
            course = self.submission_courses.get(record["submission_course_id"])
            if course and record["kind"] == "assignment" and not course.start <= datetime.fromisoformat(record["due"]) <= course.end:
                message(self, "warning", "请检查交作业时间", "请选择课堂内的截止时间，或将课堂交作业设为不关联。")
                return
            if record["due"] != self.record.get("due"):
                record.pop("completed", None)
        try:
            if self.group == "courses":
                related, fields = self.attendance.related_ids(self.store.courses(), record, self,
                                                      getattr(self.parent(), "tone", "default"))
                self.store.save(self.group, record, related_ids=related, related_fields=fields,
                                apply_type=self.apply_course_type.isChecked())
            elif self.record.get("legacy_countdown"):
                self.store.recover_legacy_event(record)
            else:
                self.store.save(self.group, record)
        except ValueError as error:
            message(self, "warning", "请检查输入", str(error))
        except sqlite3.Error:
            logging.exception("Could not save record")
            message(self, "warning", "保存失败", "无法写入本地数据库。详情见日志。")
        else:
            self.accept()


class TitleBar(QWidget):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.window().locked:
            self.window().windowHandle().startSystemMove()
            event.accept()
            return
        super().mousePressEvent(event)


class CampusWindow(QWidget):
    appearance_changed = Signal()

    def __init__(self, store, settings, startup, icon, *, compatibility=False, pet_store=None):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.store, self.settings, self.startup = store, settings, startup
        self.pet_store = PetStore(pet_store) if pet_store is not None else None
        self.theme_rotation = ThemeRotation(settings, datetime.now())
        self.exiting = False
        self.compatibility = compatibility
        self.font_size = DEFAULT_FONT_SIZE
        appearance = settings.value("appearance", {})
        appearance = appearance if isinstance(appearance, dict) else {}
        self.theme_color = appearance.get("color", "blue")
        saved_tone = appearance.get("tone", "default")
        self.tone = canonical_id(saved_tone)
        if not compatibility and isinstance(saved_tone, str) and saved_tone != self.tone:
            settings.setValue("appearance", {**appearance, "tone": self.tone})
        if not settings.value("zhuangfangyi_grass_green_migrated", False, type=bool):
            if (self.theme_color, self.tone) == ("green", "endfield_zhuangfangyi"):
                self.theme_color = PRESETS[self.tone][1]
                settings.setValue("appearance", dict(color=self.theme_color, tone=self.tone))
            settings.setValue("zhuangfangyi_grass_green_migrated", True)
        known_color = isinstance(self.theme_color, str) and self.theme_color in ACCENTS
        known_tone = isinstance(self.tone, str) and self.tone in TONES
        if compatibility and (not known_color or not known_tone):
            self.theme_color, self.tone = "blue", "default"
        if not known_color:
            self.theme_color = "blue"
        if not known_tone:
            self.tone = "default"
        self.locked = settings.value("locked", False, type=bool)
        self.legacy_course_offset = settings.value("course_notice_minutes", 0, type=int) * 60
        migrated = [self.legacy_course_offset] if 0 < self.legacy_course_offset <= MAX_COURSE_LEAD else []
        self.course_offsets = settings.value("course_notice_offsets", {key: migrated for key in ATTENDANCE})
        self.course_color_seconds = {phase: settings.value(f"course_{phase}_color_seconds", 60, type=int)
                                     for phase in ("start", "end")}
        self.last_view = None
        self.countdown_overlay = CountdownOverlay(settings)
        self.countdown_overlay.complete.connect(self.complete_countdown)
        self.last_countdown_update = None
        self.last_event_expiry = None
        defaults = Retention()
        self.retention = Retention(**{
            key: min(maximum, max(0, settings.value(f"recycle_retention/{key}", getattr(defaults, key), type=int)))
            for key, _, maximum in RETENTION_FIELDS
        })
        self.todo_auto_recycle = settings.value("todo_auto_recycle", True, type=bool)
        self.todo_recycle_delay = min(MAX_RECYCLE_DELAY, max(0, settings.value(
            "todo_recycle_delay", DEFAULT_RECYCLE_DELAY, type=int)))
        self.todo_hide_delay = min(self.todo_recycle_delay, max(0, settings.value(
            "todo_overlay_hide_delay", DEFAULT_OVERLAY_HIDE_DELAY, type=int)))
        self.timeline_minutes = min(360, max(15, settings.value("timeline_overlay_minutes", 60, type=int)))
        self.timeline_now_position = ("upper" if settings.value("timeline_now_position") == "upper" else "center")
        self.course_countdown_hidden = False
        self.last_course_check = None
        self.setWindowTitle(f"CampusWidgets {__version__}" + (" · 兼容模式" if compatibility else ""))
        self.setWindowIcon(icon)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(390, 320)
        self.resize(468, 386)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        self.panel = QFrame(objectName="panel")
        outer.addWidget(self.panel)
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(15, 12, 15, 9)
        layout.setSpacing(9)

        title = TitleBar()
        title_layout = QHBoxLayout(title)
        title_layout.setContentsMargins(0, 0, 0, 0)
        self.brand = QLabel("CampusWidgets · 兼容模式" if compatibility else "CampusWidgets", objectName="brand")
        self.brand.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        title_layout.addWidget(self.brand)
        title_layout.addStretch()
        self.menu_button = QPushButton("设置")
        self.menu_button.clicked.connect(self.show_settings)
        title_layout.addWidget(self.menu_button)
        self.caption_buttons = []
        for symbol, label, callback in (("−", "最小化", self.showMinimized), ("×", "关闭窗口", self.close)):
            button = QPushButton(symbol)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setFixedWidth(31)
            button.clicked.connect(callback)
            title_layout.addWidget(button)
            self.caption_buttons.append(button)
        layout.addWidget(title)

        # One row per category, with a compact selector at narrow widths.
        sections = QHBoxLayout()
        sections.setSpacing(5)
        self.sections = []
        self.last_pages = [0, SLEEP_PAGE]
        for section, name in enumerate(("校园", "健康")):
            button = QPushButton(name, checkable=True)
            button.clicked.connect(lambda checked=False, i=section: self.switch(self.last_pages[i]))
            self.sections.append(button)
            sections.addWidget(button)
        self.tabs = []
        self.navigation = QHBoxLayout()
        self.navigation.setSpacing(5)
        self.page_picker = QComboBox()
        self.page_picker.activated.connect(lambda pos: self.switch(self.page_picker.itemData(pos)))
        self.navigation.addWidget(self.page_picker)
        for index, (group, label) in enumerate(PAGE_TABS):
            button = QPushButton(self.copy_text(label) if group == "todos" else label, checkable=True)
            button.clicked.connect(lambda checked=False, index=index: self.switch(index))
            (sections if index == LIFE_PAGE else self.navigation).addWidget(button)
            self.tabs.append(button)
        self.navigation.addStretch()
        sections.addStretch()
        self.timeline_shortcut = QPushButton("时间轴")
        self.timeline_shortcut.clicked.connect(self.show_timeline)
        sections.addWidget(self.timeline_shortcut)
        self.tools_button = QPushButton("工具")
        tools = QMenu(self.tools_button)
        for name, activate in (("时间轴", self.show_timeline), ("自适应日程", self.show_adaptive_plan),
                               ("备考作战", self.show_study_plan), ("学期课程一览", self.show_course_catalog)):
            tools.addAction(name).triggered.connect(activate)
        self.tools_button.setMenu(tools)
        sections.addWidget(self.tools_button)
        layout.addLayout(sections)
        layout.addLayout(self.navigation)

        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.tables = {}
        self.empty = {}
        self.rows = {}
        for group, headers in (("courses", ("课程", "时间", "教室 / 教师")), ("events", ("事件", "类型", "时间", "地点"))):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            if group == "courses":
                term_controls = QHBoxLayout()
                self.term_selector = SearchChoice("学期")
                self.term_selector.setAccessibleName("学期")
                self.week_selector = SearchChoice("教学周", minimum=5)
                self.week_selector.setAccessibleName("周次")
                term_controls.addWidget(self.term_selector, 1)
                self.term_json = QPushButton("课表 JSON")
                self.term_json.clicked.connect(self.preview_term)
                term_controls.addWidget(self.term_json)
                self.week_controls, self.week_steps = self.step_controls(self.week_selector, "周", self.step_week)
                term_controls.addWidget(self.week_controls)
                page_layout.addLayout(term_controls)
                controls = QHBoxLayout()
                self.day = QComboBox()
                self.day.setProperty("tone_options", True)
                self.day.addItems(("今天", *WEEKDAYS))
                self.day.currentIndexChanged.connect(lambda: self.refresh())
                day_controls, self.day_steps = self.step_controls(self.day, "天", self.step_day)
                controls.addWidget(day_controls)
                self.today_button = QPushButton("今天")
                self.today_button.setToolTip("将周次设为本周，日期设为今天")
                self.today_button.clicked.connect(self.go_to_today)
                controls.addWidget(self.today_button)
                self.day_label = QLabel(objectName="muted")
                self.day_label.setWordWrap(True)
                self.day_label.setProperty("tone_dynamic", True)
                controls.addWidget(self.day_label, 1)
                page_layout.addLayout(controls)
                self.week_view_button = QPushButton(self.copy_text("timetable.week_view"))
                self.week_view_button.setProperty("tone_dynamic", True)
                self.week_view_button.clicked.connect(self.show_week_grid)
                controls.addWidget(self.week_view_button)
            table = QTableWidget(0, len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.verticalHeader().hide()
            table.verticalHeader().setDefaultSectionSize(34)
            table.horizontalHeader().setStretchLastSection(True)
            table.setColumnWidth(0, 128)
            table.setColumnWidth(1, 173 if group == "courses" else 88)
            if group == "events":
                table.setColumnWidth(2, 154)
            table.setWordWrap(False)
            table.setMinimumHeight(90)
            table.setShowGrid(False)
            table.setAlternatingRowColors(True)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            if group == "courses":
                table.setItemDelegate(CurrentPeriodDelegate(table))
            table.cellDoubleClicked.connect(lambda *_: self.edit())
            self.tables[group] = table
            page_layout.addWidget(table, 1)
            empty = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(group == "courses")
            empty.setObjectName("muted")
            empty.setProperty("tone_dynamic", True)
            self.empty[group] = empty
            page_layout.addWidget(empty, 1)
            self.pages.addWidget(page)

        self.countdown_days = CountdownDays(store, self)
        self.countdown_days.changed.connect(lambda: self.update_countdowns(datetime.now(), force=True))
        self.pages.addWidget(self.countdown_days)
        self.todo = TodoPanel(store.todos, self.copy_text, self)
        self.todo.changed.connect(self.adaptive_changed)
        self.todo.study_requested.connect(self.open_study_preview, Qt.ConnectionType.QueuedConnection)
        self.countdown_overlay.todo_checked.connect(self.todo.set_completion, Qt.ConnectionType.QueuedConnection)
        self.countdown_overlay.todo_activated.connect(self.open_overlay_todo, Qt.ConnectionType.QueuedConnection)
        self.countdown_overlay.timeline_activated.connect(self.open_timeline_entry, Qt.ConnectionType.QueuedConnection)
        self.countdown_overlay.timeline_open_requested.connect(self.show_timeline, Qt.ConnectionType.QueuedConnection)
        self.countdown_overlay.pomodoro_todo_requested.connect(self.open_todo, Qt.ConnectionType.QueuedConnection)
        self.pages.addWidget(self.todo)
        self.tabs[TODO_PAGE].setProperty("tone_dynamic", True)
        self.widgets = WidgetsPanel(settings, self, store=store)
        self.extra_pets = []
        self.desktop_pet = DesktopPet(
            settings, lambda: self.widgets.options, self.screen,
            lambda: self.countdown_overlay.frameGeometry() if self.countdown_overlay.isVisible() else None,
            self.desktop_pet_platform_rects, platform_frame=self.desktop_pet_platform_frame, agenda=self.random_pet_agenda,
            store=self.pet_store,
        )
        self.pet_notices = PetNoticeClock()
        self.last_pet_notice_check = None
        self.widgets.pomodoro.study_requested.connect(self.open_todo)
        self.widgets.pomodoro.study_link_requested.connect(self.edit_pomodoro_study_link)
        self.countdown_overlay.pomodoro_link_requested.connect(
            self.edit_pomodoro_study_link, Qt.ConnectionType.QueuedConnection)
        self.pomodoro_link_dialog = None
        self.widgets.pomodoro.study_completed.connect(self.finish_focus_task)
        self.widgets.pomodoro.completed.connect(lambda title, body: self.notify(title, body, page=WIDGETS_PAGE))
        self.countdown_overlay.pomodoro_action.connect(self.widgets.pomodoro.overlay_action)
        self.countdown_overlay.refresh_quota.connect(self.widgets.refresh_provider)
        self.quota_tray_pending = False
        self.quota_pet_states = {}
        self.widgets.quota_changed.connect(self.show_tray_quota_result)
        self.widgets.quota_sample.connect(self.check_quota_pet_sample)
        self.widgets_scroll = QScrollArea()
        self.widgets_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.widgets_scroll.setWidgetResizable(True)
        self.widgets_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.widgets_scroll.setWidget(self.widgets)
        self.pages.addWidget(self.widgets_scroll)
        self.sleep_page = SleepPage(self)
        self.pages.addWidget(self.sleep_page)
        self.nutrition_page = NutritionPage(self)
        self.pages.addWidget(self.nutrition_page)
        self.activity_page = ActivityPage(self)
        self.pages.addWidget(self.activity_page)
        self.mood_page = MoodPage(self)
        self.pages.addWidget(self.mood_page)
        self.life_page = LifePage(self)
        self.pages.addWidget(self.life_page)
        self.widgets.pomodoro.changed.connect(self.life_page.request_refresh)
        self.widgets.pomodoro.break_started.connect(self.activity_page.on_break)
        self.widgets.pomodoro.break_started.connect(self.nutrition_page.break_reminder)
        footer = QHBoxLayout()
        self.record_buttons = []
        for label, callback in (("添加", lambda: self.edit(add=True)), ("编辑", self.edit), ("删除", self.delete)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            footer.addWidget(button)
            self.record_buttons.append(button)
        self.manage_records = QPushButton("管理", checkable=True)
        self.manage_records.toggled.connect(self.set_record_management)
        footer.addWidget(self.manage_records)
        self.copy_button = QPushButton("复制课程")
        self.copy_button.clicked.connect(lambda: self.edit(copy=True))
        footer.addWidget(self.copy_button)
        self.assignment_done = QPushButton("标记作业完成", enabled=False)
        self.assignment_done.clicked.connect(self.complete_selected_assignment)
        self.tables["events"].itemSelectionChanged.connect(self.update_assignment_done)
        footer.addWidget(self.assignment_done)
        footer.addStretch()
        self.grip = QSizeGrip(self)
        self.grip.setToolTip("拖动以调整大小")
        self.grip.setVisible(not self.locked)
        footer.addWidget(self.grip, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(footer)

        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("CampusWidgets")
        tray_menu = QMenu(self)
        tray_menu.addAction("显示窗口", self.reveal)
        tray_menu.addAction("隐藏窗口", self.hide_to_tray)
        tray_menu.addAction("设置…", self.show_settings)
        tray_menu.addAction("回收站…", self.show_recycle_bin)
        self.quota_refresh_action = tray_menu.addAction("立即刷新查询一次额度", self.request_tray_quota)
        self.reset_display_action = tray_menu.addAction(RESTART_DISPLAY_LABEL, self.reset_display)
        self.restore_countdown_action = tray_menu.addAction("重新打开倒计时", self.countdown_overlay.reveal)
        self.raise_topmost_action = tray_menu.addAction("重新置于最上层", lambda: self.ensure_topmost(force=True))
        self.restore_countdown_action.setEnabled(False)
        self.restore_course_countdown_action = tray_menu.addAction("重新打开课程倒计时", self.restore_course_countdown)
        self.countdown_overlay.availability_changed.connect(self.restore_countdown_action.setEnabled)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda position: self.show_countdown_menu(self.mapToGlobal(position)))
        for table in self.tables.values():
            table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            table.customContextMenuRequested.connect(
                lambda position, table=table: self.show_countdown_menu(table.viewport().mapToGlobal(position))
            )
        tray_menu.addSeparator()
        self.exit_action = tray_menu.addAction("退出 CampusWidgets", self.close_application)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.notification_page = 1
        self.tray.messageClicked.connect(lambda: (self.reveal(), self.switch(self.notification_page)))
        self.tray.show()

        self.reminder_action = self.toggle_action("启用事件提醒", settings.value("reminders", True, type=bool),
                                                 self.set_reminders)
        self.app_reminder_action = self.toggle_action("同时显示应用提醒窗口",
                                                      settings.value("app_reminders", False, type=bool),
                                                      lambda enabled: settings.setValue("app_reminders", enabled))
        self.reminder_popup = None
        self.startup_action = self.toggle_action("登录 Windows 后自动启动", startup.enabled())
        self.startup_action.setEnabled(not compatibility)
        self.startup_action.triggered.connect(self.set_startup)
        self.top_action = self.toggle_action("窗口置顶", settings.value("on_top", False, type=bool), self.set_on_top)
        self.lock_action = self.toggle_action("锁定位置和大小", self.locked, self.set_locked)
        self.theme_mode = settings.value("theme_mode", "system", type=str)
        self.course_countdown_action = self.toggle_action("显示课程倒计时",
                                                         settings.value("course_countdown", False, type=bool),
                                                         self.set_course_countdown)
        self.restore_course_countdown_action.setEnabled(self.course_countdown_action.isChecked())
        self.todo_overlay_action = self.toggle_action(self.copy_text("todo.show_overlay"),
                                                      settings.value("todo_overlay", False, type=bool),
                                                      self.set_todo_overlay)
        self.timeline_overlay_action = self.toggle_action("在右下角显示时间轴",
                                                          settings.value("timeline_overlay", False, type=bool),
                                                          self.set_timeline_overlay)
        self.settings_dialog = None
        self.reset_requested = False

        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.top_action.isChecked())
        self.load_terms(initial=True)
        self.term_selector.currentIndexChanged.connect(self.change_term)
        self.week_selector.currentIndexChanged.connect(lambda: self.refresh())
        QApplication.styleHints().colorSchemeChanged.connect(lambda _: self.apply_theme())
        self.apply_theme()
        self.set_font_size(settings.value("font_size", DEFAULT_FONT_SIZE, type=int), persist=False)
        self.switch(0)
        self.restore_window_geometry()
        self.geometry_timer = QTimer(self, singleShot=True, interval=400)
        self.geometry_timer.timeout.connect(self.save_geometry)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.window_order = WindowsWindowOrder() if QApplication.platformName() == "windows" else None
        self.fullscreen_silent = False
        self.fullscreen_action = self.toggle_action(
            "全屏时自动隐藏部件", settings.value("hide_widgets_fullscreen", True, type=bool), self.set_fullscreen_hiding
        )
        self.fullscreen_silent_action = self.toggle_action(
            "全屏时静音提醒", settings.value("quiet_widgets_fullscreen", True, type=bool), self.set_fullscreen_silence
        )
        self.adaptive_reminder_action = self.toggle_action(
            "自适应日程提醒", settings.value("planner/reminders", True, type=bool), self.set_adaptive_reminders
        )
        self.adaptive_dialog = None
        self.timeline_dialog = None
        self.adaptive_last_check = None
        self.planning_constraint_providers = [self.store.activity.constraints]
        self.planning_suggestion_providers = []
        self.topmost_timer = QTimer(self, interval=3000)
        self.topmost_timer.timeout.connect(self.ensure_topmost)
        self.overlay_topmost_timer = QTimer(self, interval=150, timerType=Qt.TimerType.PreciseTimer)
        self.overlay_topmost_timer.timeout.connect(self.ensure_overlay_topmost)
        self.overlay_topmost_timer.timeout.connect(self.ensure_desktop_pet_topmost)
        self.auto_topmost_action = self.toggle_action(
            "自动恢复置顶", settings.value("auto_topmost", True, type=bool), self.set_auto_topmost
        )
        self.countdown_overlay.shown.connect(self.apply_overlay_order_on_show)
        self.countdown_overlay.shown.connect(self.place_reminder_popup)
        self.countdown_overlay.geometry_changed.connect(self.place_reminder_popup, Qt.ConnectionType.QueuedConnection)
        self.countdown_overlay.notice_requested.connect(self.show_reminder_popup)
        self.countdown_overlay.selector.popup_opened.connect(self.apply_overlay_order_on_show)
        self.bind_pet(self.desktop_pet)
        self.desktop_pet.companions = self.extra_pets
        self.desktop_pet.options_changed.connect(self.sync_extra_pets)
        self.desktop_pet.resources_updated.connect(lambda: self.sync_extra_pets(self.desktop_pet.options))
        for key in settings.value("pet/companions", [], type=list):
            if isinstance(key, str):
                self.add_companion(key, restoring=True)
        QApplication.instance().aboutToQuit.connect(self.prepare_shutdown)
        if self.window_order and self.auto_topmost_action.isChecked():
            self.start_topmost_checks()

        self.widgets.changed.connect(lambda: self.update_countdowns(datetime.now(), force=True))
        QTimer.singleShot(0, self.widgets.start)
        QTimer.singleShot(0, self.tick)

    def bind_pet(self, pet):
        pet.targets = self.bubble_targets
        pet.promote.connect(lambda: self.promote_pet(pet))
        pet.keep_primary.connect(self.keep_primary)
        pet.open_main.connect(self.reveal)
        pet.open_settings.connect(lambda: self.show_settings(pets=True))
        pet.apply_theme.connect(self.apply_pet_theme)
        pet.remove_requested.connect(lambda: self.remove_companion(pet))
        pet.surface_shown.connect(
            lambda: self.ensure_desktop_pet_topmost(force=self.settings.value("pet/topmost_mode", "full") == "normal"),
            Qt.ConnectionType.QueuedConnection)

    def bubble_targets(self, single=False):
        mode = self.settings.value("pet/delivery", "main")
        if mode == "main":
            return [self.desktop_pet] if self.desktop_pet.skin else []
        pets = [p for p in (self.desktop_pet, *self.extra_pets)
                if p.skin and p.options.enabled and p.options.bubbles and p.isVisible()
                and not p.fullscreen_hidden and not p.fullscreen_silent]
        if mode == "random" and pets:
            return [choice(pets)]
        if mode == "all" and not single:
            return pets
        return [self.desktop_pet] if self.desktop_pet in pets else []

    def pet_text(self, key, *, single=False, **values):
        for pet in self.bubble_targets(single):
            tone = self.text_tone(getattr(pet.skin, "theme_id", None) or pet.skin.id.split("/")[1])
            pet.speak_line(phrasing(tone, key, **values))

    def promote_pet(self, pet):
        if pet not in self.extra_pets:
            return
        primary = self.desktop_pet
        old = primary.options
        poses = [(p.position, p.level, p.pos()) for p in (pet, primary)]
        primary.configure(pet.options)
        pet.configure(old, persist=False)
        for p, pose in zip((primary, pet), poses):
            p.position, p.level, point = pose
            p.move(point)
        self.save_companions()

    def keep_primary(self):
        for pet in self.extra_pets.copy():
            self.remove_companion(pet)

    def apply_pet_theme(self, key):
        if key in PRESETS:
            _, color, tone = PRESETS[key]
            self.set_appearance(color, tone)

    def add_companion(self, key, *, restoring=False):
        primary = self.desktop_pet
        if not restoring:
            if key not in primary.skins:
                return
            if not primary.options.enabled:
                primary.configure(replace(primary.options, enabled=True, skin_id=key))
                return
        slot = next(i for i in range(1, len(self.extra_pets) + 2)
                    if all(p.slot != i for p in self.extra_pets))
        pet = DesktopPet(self.settings, primary.routine, self.screen, primary.obstacle,
                         primary.platform_rectangles, platform_frame=primary.platform_frame,
                         agenda=primary.agenda, store=self.pet_store, primary=primary, slot=slot)
        self.bind_pet(pet)
        self.extra_pets.append(pet)
        pet.set_fullscreen_silent(primary.fullscreen_silent)
        pet.configure(replace(primary.options, skin_id=key), persist=False)
        if not restoring:
            self.save_companions()

    def save_companions(self):
        self.settings.setValue("pet/companions", [p.options.skin_id for p in self.extra_pets])
        self.settings.sync()

    def sync_extra_pets(self, options):
        for pet in self.extra_pets:
            pet.skins = self.desktop_pet.skins
            pet.configure(replace(options, skin_id=pet.options.skin_id), persist=False)

    def remove_companion(self, pet):
        primary = self.desktop_pet
        if pet is primary:
            pet = next((p for p in self.extra_pets if p.options.enabled), None)
            if pet is None:
                primary.configure(replace(primary.options, enabled=False))
                return
            primary.configure(pet.options)
            primary.position, primary.level = pet.position, pet.level
            primary.move(pet.pos())
        if pet in self.extra_pets:
            self.extra_pets.remove(pet)
            pet.stop()
            pet.deleteLater()
            self.save_companions()

    @property
    def group(self):
        return PAGE_TABS[self.pages.currentIndex()][0]

    def switch(self, index):
        if self.pages.currentIndex() != index:
            self.manage_records.setChecked(False)
        if self.pages.currentIndex() == LIFE_PAGE and index != LIFE_PAGE:
            self.life_page.clear()
        self.pages.setCurrentIndex(index)
        if index == LIFE_PAGE:
            self.life_page.refresh()
        else:
            self.last_pages[int(index >= SLEEP_PAGE)] = index
        self.arrange_tabs()
        self.manage_records.setVisible(index < 2)
        self.copy_button.setVisible(index == 0)
        self.assignment_done.setVisible(index == 1)
        for button in self.record_buttons:
            button.setVisible(index < 2)
        if index == 2:
            self.countdown_days.refresh(date.today())
        if index == SLEEP_PAGE:
            self.sleep_page.refresh()
        if index == PAGE_INDEX["activity"]:
            self.activity_page.refresh()
        if index == PAGE_INDEX["mood"]:
            self.mood_page.refresh()
        if index == NUTRITION_PAGE:
            self.nutrition_page.refresh()
        for position, button in enumerate(self.tabs):
            button.setChecked(position == index)

    def set_record_management(self, active):
        mode = QAbstractItemView.SelectionMode.MultiSelection if active else QAbstractItemView.SelectionMode.SingleSelection
        for table in self.tables.values():
            table.clearSelection()
            table.setSelectionMode(mode)
        self.manage_records.setText("完成管理" if active else "管理")
        self.record_buttons[2].setText("批量删除" if active else "删除")
        for button in (*self.record_buttons[:2], self.copy_button):
            button.setEnabled(not active)
        self.update_assignment_done()

    def toggle_action(self, label, checked, callback=None):
        action = QAction(label, self, checkable=True, checked=checked)
        if callback:
            action.toggled.connect(callback)
        return action

    def show_settings(self, *, pets=False):
        if self.settings_dialog is not None:
            if pets:
                self.settings_dialog.tabs.setCurrentIndex(self.settings_dialog.pet_tab)
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()
            return
        dialog = SettingsDialog(self)
        if pets:
            dialog.tabs.setCurrentIndex(dialog.pet_tab)
        self.settings_dialog = dialog
        try:
            self.exec_dialog(dialog)
        finally:
            self.settings_dialog = None
            dialog.deleteLater()

    def close_application(self):
        self.prepare_shutdown()
        self.settings.sync()
        QApplication.instance().exit(0)

    def reset_display(self):
        if self.exiting:
            return
        self.prepare_shutdown()
        self.settings.sync()
        QApplication.instance().exit(RESET_DISPLAY)

    def request_tray_quota(self):
        self.quota_tray_pending = True
        self.widgets.refresh_quota_once()

    def show_tray_quota_result(self):
        if (self.quota_tray_pending and not self.widgets.refreshing_all
                and not any(p.reader.pending for p in self.widgets.quotas.values())):
            self.quota_tray_pending = False
            if self.tray.isVisible() and not self.fullscreen_silent:
                self.tray.showMessage(self.widgets.quota_title(), self.widgets.quota_result())

    def check_quota_pet_sample(self, provider):
        reader = self.widgets.quotas[provider].reader
        if reader.updated is not None and not reader.status:
            self.check_quota_pet_notices(datetime.now(), fresh_provider=provider)

    def quota_windows(self):
        if not self.widgets.options.quota_enabled:
            return ()
        multiple = len(self.widgets.quotas) > 1
        return tuple(replace(w, label=f"{w.provider} · {w.label}") if multiple else w
                     for panel in self.widgets.quotas.values() for w in panel.reader.windows)

    def check_quota_pet_notices(self, now, *, fresh_provider=None):
        if not self.widgets.options.quota_enabled:
            return
        for provider, panel in self.widgets.quotas.items():
            if provider == "deepseek":
                continue
            key = "quota/pet_notices" if provider == "codex" else f"quota/{provider}/pet_notices"
            if provider not in self.quota_pet_states:
                self.quota_pet_states[provider] = self.settings.value(key, {})
            previous = self.quota_pet_states[provider]
            state, cues = quota_pet_notices(previous, now, panel.reader.windows,
                                           fresh=provider == fresh_provider,
                                           near_leads=self.widgets.options.quota_leads(pet=True))
            if state != previous:
                self.quota_pet_states[provider] = state
                self.settings.setValue(key, state)
                self.settings.sync()
            for cue, values in cues:
                if len(self.widgets.quotas) > 1:
                    values = values.copy()
                    label = {"codex": "ChatGPT", "antigravity": "Antigravity"}.get(provider, "ZCode")
                    values["window"] = f"{label} · {values['window']}"
                self.desktop_pet.speak(cue, **values)

    def random_pet_agenda(self, now):
        def entry(title, kind, target=None):
            clean = " ".join(title.split())
            if len(clean) > 42:
                clean = clean[:41] + "…"
            stamp = (target.strftime("%H:%M") if target.date() == now.date()
                     else target.strftime("%m-%d %H:%M")) if target else ""
            return " · ".join(filter(None, (kind, clean, stamp)))

        try:
            todos = [entry(row["title"], "待办", datetime.fromisoformat(row["due_at"]) if row["due_at"] else None)
                     for row in self.store.todos.rows() if not row["completed_at"]]
            events = []
            for row in self.store.events():
                start = datetime.fromisoformat(row["due"])
                target = datetime.fromisoformat(row["end"]) if start < now and row.get("end") else start
                if not row.get("completed") and now <= target <= now + timedelta(days=1):
                    events.append(entry(row["name"], "事件结束" if target != start else "即将到期", target))
            courses = [entry(row["name"], "下课" if row["phase"] == "end" else "上课",
                             datetime.fromisoformat(row["due"]))
                       for row in self.store.timetable.course_countdown(now, self.current_term(), self.store.courses)]
        except sqlite3.Error:
            logging.exception("Could not read the desktop companion's agenda")
            todos, events, courses = [], [], []
        resets = [entry(row.title, self.widgets.quota_title(), row.start)
                  for row in quota_entries(self.quota_windows(), now, now + timedelta(days=8))]
        groups = [group for group in (todos, events, courses, resets) if group]
        return choice(choice(groups)) if groups else ""

    def desktop_pet_platform_frame(self, handle):
        order = getattr(self, "window_order", None)
        return order.platform_frame(handle) if order is not None else None

    def desktop_pet_platform_rects(self):
        order = getattr(self, "window_order", None)
        if order is None:
            return ()
        excluded = (self.desktop_pet, self.desktop_pet.bubble, self.countdown_overlay,
                    *(w for p in self.extra_pets for w in (p, p.bubble)),
                    getattr(self, "reminder_popup", None))
        return order.platform_rectangles(int(widget.winId()) for widget in excluded
                                         if widget is not None and widget.isVisible())

    def prepare_shutdown(self):
        if self.exiting:
            return
        self.save_geometry()
        self.exiting = True
        self.timer.stop()
        self.geometry_timer.stop()
        self.stop_topmost_checks()
        self.widgets.stop()
        for pet in (self.desktop_pet, *self.extra_pets):
            pet.stop()
        self.tray.hide()
        self.countdown_overlay.hide()
        if self.reminder_popup is not None:
            self.reminder_popup.hide()
        self.hide()

    def show_recycle_bin(self, parent=None):
        dialog = RecycleDialog(self, parent or self)
        try:
            self.exec_dialog(dialog)
        finally:
            dialog.deleteLater()

    def request_data_reset(self):
        if self.compatibility:
            return
        self.reset_requested = True
        self.close_application()

    def set_auto_topmost(self, enabled):
        self.settings.setValue("auto_topmost", enabled)
        if enabled:
            self.start_topmost_checks()
        else:
            self.stop_topmost_checks()

    def start_topmost_checks(self):
        if self.window_order:
            self.topmost_timer.start()
            self.overlay_topmost_timer.start()
            self.window_order.watch_foreground(self.on_foreground_window_changed)
            self.ensure_topmost()

    def stop_topmost_checks(self):
        self.topmost_timer.stop()
        self.overlay_topmost_timer.stop()
        if self.window_order:
            self.window_order.stop_watching()

    def on_foreground_window_changed(self):
        QTimer.singleShot(0, self.ensure_overlay_topmost)
        QTimer.singleShot(0, self.ensure_desktop_pet_topmost)

    def set_fullscreen_hiding(self, enabled):
        self.settings.setValue("hide_widgets_fullscreen", enabled)
        self.check_fullscreen()

    def set_fullscreen_silence(self, enabled):
        self.settings.setValue("quiet_widgets_fullscreen", enabled)
        self.check_fullscreen()

    def check_fullscreen(self):
        hide = self.fullscreen_action.isChecked()
        quiet = self.fullscreen_silent_action.isChecked()
        fullscreen = self.window_order.foreground_fullscreen() if self.window_order and (hide or quiet) else None
        silent = bool(fullscreen and quiet)
        if silent != self.fullscreen_silent:
            self.fullscreen_silent = silent
            for pet in (self.desktop_pet, *self.extra_pets):
                pet.set_fullscreen_silent(silent)
            if silent and self.reminder_popup is not None:
                self.reminder_popup.hide()
        for widget in (self.countdown_overlay, self.desktop_pet, *self.extra_pets):
            hidden = bool(fullscreen and hide and self.window_order.on_monitor(int(widget.winId()), fullscreen.monitor))
            widget.set_fullscreen_hidden(hidden)

    def set_adaptive_reminders(self, enabled):
        self.settings.setValue("planner/reminders", enabled)

    def ensure_desktop_pet_topmost(self, force=False):
        if (self.exiting or QApplication.activePopupWidget()
                or not (force or self.auto_topmost_action.isChecked())):
            return
        visible = [w for p in (self.desktop_pet, *self.extra_pets) for w in (p, p.bubble) if w.isVisible()]
        if self.window_order is None:
            if force:
                for widget in visible:
                    widget.raise_()
            return
        handles = [int(widget.winId()) for widget in visible]
        own = set(handles)
        for handle in handles:
            if self.settings.value("pet/topmost_mode", "full") == "normal":
                self.window_order.keep_pet_above_taskbar(handle, own, force=force)
            elif force or self.window_order.needs_raise(handle, own):
                self.window_order.raise_without_focus(handle)

    def set_pet_topmost_mode(self, mode):
        self.settings.setValue("pet/topmost_mode", mode)
        self.ensure_desktop_pet_topmost(force=True)

    def ensure_overlay_topmost(self, force=False):
        overlay = self.countdown_overlay
        if self.exiting or not overlay.isVisible() or overlay.isMinimized():
            return
        if not force and not self.auto_topmost_action.isChecked():
            return
        popup = overlay.selector.visible_popup()
        if self.window_order is not None and overlay.topmost_mode == "normal":
            handle = int(overlay.winId())
            popup_handle = int(popup.winId()) if popup is not None else None
            self.window_order.keep_below_topmost(handle, (popup_handle,), force=force)
            if popup is not None:
                self.window_order.keep_below_topmost(popup_handle, (handle,), force=force)
            return
        target = popup or overlay
        if self.window_order is None:
            if force:
                target.raise_()
            return
        handle = int(target.winId())
        if force or self.window_order.needs_raise(handle, set()):
            self.window_order.raise_without_focus(handle)

    def apply_overlay_order_on_show(self):
        if self.countdown_overlay.topmost_mode == "normal":
            self.ensure_overlay_topmost(force=True)

    def set_overlay_topmost_mode(self, mode):
        self.countdown_overlay.topmost_mode = mode
        self.settings.setValue("countdown_topmost_mode", mode)
        self.ensure_overlay_topmost(force=True)

    def ensure_topmost(self, force=False):
        self.ensure_desktop_pet_topmost(force)
        modal = QApplication.activeModalWidget()
        if self.exiting or (modal and modal.isActiveWindow()) or QApplication.activePopupWidget():
            self.ensure_overlay_topmost(force)
            return
        popup = self.reminder_popup
        if popup is not None and self.countdown_overlay.isVisible() and popup.frameGeometry().intersects(
            self.countdown_overlay.frameGeometry()
        ):
            popup = None
        candidates = (self if self.top_action.isChecked() else None, popup)
        visible = [widget for widget in candidates if widget is not None and widget.isVisible()
                   and not widget.isMinimized()]
        if self.window_order is None:
            if force:
                for widget in visible:
                    widget.raise_()
            self.ensure_overlay_topmost(force)
            return
        handles = [int(widget.winId()) for widget in visible]
        ignored = set(handles)
        if self.countdown_overlay.isVisible():
            ignored.add(int(self.countdown_overlay.winId()))
        for handle in handles:
            if force or self.window_order.needs_raise(handle, ignored):
                self.window_order.raise_without_focus(handle)
        self.ensure_overlay_topmost(force)

    def copy_text(self, key, **values):
        return phrasing(self.text_tone(), key, **values)

    def exec_dialog(self, dialog):
        rephrase_widgets(dialog, self.text_tone())
        return exec_window_dialog(dialog)

    def set_appearance(self, color, tone):
        tone = canonical_id(tone)
        self.theme_color, self.tone = color, tone
        self.settings.setValue("appearance", dict(color=color, tone=tone))
        self.apply_theme()
        self.appearance_changed.emit()

    def dialect_enabled(self, tone):
        return tone in DIALECTS and self.settings.value(f"theme_effects/{tone}/dialect", False, type=bool)

    def text_tone(self, tone=None):
        tone = self.tone if tone is None else tone
        return f"{tone}/dialect" if self.dialect_enabled(tone) else tone

    def set_dialect_enabled(self, tone, enabled):
        if tone not in DIALECTS or self.dialect_enabled(tone) == enabled:
            return
        self.settings.setValue(f"theme_effects/{tone}/dialect", enabled)
        self.settings.sync()
        if tone == self.tone:
            self.apply_theme()
        self.appearance_changed.emit()

    def rotate_theme(self, now):
        preset = self.theme_rotation.poll(now, (self.theme_color, self.tone))
        if preset is not None:
            _, color, tone = PRESETS[preset]
            self.set_appearance(color, tone)

    def set_theme_mode(self, mode):
        self.theme_mode = mode
        self.settings.setValue("theme_mode", mode)
        self.apply_theme()

    def set_font_size(self, font_size, *, persist=True):
        previous = self.font_size
        self.font_size = max(MIN_FONT_SIZE, min(font_size, MAX_FONT_SIZE))
        app = QApplication.instance()
        font = app.font()
        font.setPixelSize(self.font_size)
        app.setFont(font)
        app.setStyleSheet(font_stylesheet(self.font_size))
        for button in self.caption_buttons:
            button.setFixedWidth(scaled_size(31, self.font_size))
        for table in self.tables.values():
            table.verticalHeader().setDefaultSectionSize(scaled_size(34, self.font_size))
            for column in range(table.columnCount() - 1):
                table.setColumnWidth(column, round(table.columnWidth(column) * self.font_size / previous))
        self.countdown_overlay.set_font_size(self.font_size)
        if persist:
            self.settings.setValue("font_size", self.font_size)
        self.refresh()

    def apply_theme(self):
        dark = self.theme_mode == "dark" or (
            self.theme_mode == "system" and QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        )
        colors = theme_colors(self.theme_color, dark)
        self.colors = colors
        self.course_end_color = ACCENTS["sky_blue"].dark if dark else ACCENTS["sky_blue"].light
        text_tone = self.text_tone()
        rephrase_widgets(self, text_tone)
        rephrase_widgets(self.countdown_overlay, text_tone)
        self.week_view_button.setText(self.copy_text("timetable.week_view"))
        self.tabs[TODO_PAGE].setText(self.copy_text("todo.tab"))
        self.todo.apply_copy()
        bg, text, muted, field, border, accent, alt = (colors[key] for key in (
            "bg", "text", "muted", "field", "border", "accent", "alt"
        ))
        self.empty["courses"].setText(self.copy_text("empty_courses"))
        self.empty["events"].setText(self.copy_text("empty_events"))
        palette = QPalette()
        for role, color in (("Window", bg), ("WindowText", text), ("Text", text), ("Base", field),
                            ("AlternateBase", alt), ("Button", field), ("ButtonText", text),
                            ("Highlight", accent), ("HighlightedText", "#101a2c" if dark else "#ffffff"),
                            ("PlaceholderText", muted), ("Mid", border), ("ToolTipBase", field), ("ToolTipText", text)):
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
        QApplication.instance().setPalette(palette)
        self.countdown_overlay.set_theme(colors, self.copy_text, text_tone)
        self.widgets.set_tone(text_tone, dark, colors)
        self.life_page.recolor()
        r, g, b, _ = QColor(bg).getRgb()
        self.setStyleSheet(f"""
            QFrame#panel {{background: rgba({r}, {g}, {b}, 235); border: 1px solid {border}; border-radius: 17px;}}
            QLabel#muted {{color: {muted};}}
            QPushButton, QComboBox {{padding: 4px 10px; border: 1px solid {border};
                                     border-radius: 7px; background: {field};}}
            QPushButton:checked, QPushButton:hover, QComboBox:hover {{border-color: {accent}; color: {accent};}}
            QTabWidget::pane {{border: 1px solid {border}; background: {field};}}
            QTabBar::tab {{padding: 6px 9px; background: {alt}; border-bottom: 2px solid transparent;}}
            QTabBar::tab:selected {{background: {field}; color: {accent}; border-bottom-color: {accent};}}
            QTableWidget {{border: 1px solid {border}; border-radius: 7px;}}
            QHeaderView::section {{padding: 4px 8px; background: {alt}; border: 0;}}
            QTableWidget::item {{padding-left: 6px;}}
        """)
        self.accent = QColor(accent)
        self.arrange_tabs()
        self.refresh()

    def show_countdown_menu(self, position):
        menu = QMenu(self)
        action = menu.addAction("重新打开倒计时", self.countdown_overlay.reveal)
        action.setEnabled(self.restore_countdown_action.isEnabled())
        course = menu.addAction("重新打开课程倒计时", self.restore_course_countdown)
        course.setEnabled(self.course_countdown_action.isChecked())
        rephrase_widgets(menu, self.tone)
        menu.exec(position)

    def complete_countdown(self, event_id, due):
        if event_id == TIMELINE_CARD_ID:
            self.timeline_overlay_action.setChecked(False)
            return
        if event_id == TODO_CARD_ID:
            self.todo_overlay_action.setChecked(False)
            return
        if event_id == POMODORO_CARD_ID:
            self.widgets.pomodoro.stop()
            return
        if event_id.startswith(DAY_PREFIX):
            try:
                self.store.hide_day_on_desktop(event_id.removeprefix(DAY_PREFIX))
            except sqlite3.Error:
                logging.exception("Could not hide the countdown day")
                message(self, "warning", "操作失败", "无法隐藏倒数日。详情见日志。")
            else:
                now = datetime.now()
                self.countdown_days.refresh(now.date())
                self.update_countdowns(now, force=True)
            return
        if event_id == SLEEP_CARD_ID or is_quota_card(event_id):
            self.widgets.dismiss(event_id, due)
            return
        if event_id == COURSE_COUNTDOWN_ID:
            self.course_countdown_hidden = True
            self.update_countdowns(datetime.now(), force=True)
            return
        try:
            self.store.complete_countdown(event_id, due)
        except sqlite3.Error:
            logging.exception("Could not complete countdown")
            message(self, "warning", "操作失败", "无法将事件标记为已完成。详情见日志。")
        else:
            now = datetime.now()
            self.update_countdowns(now, force=True)
            self.refresh(now)

    def set_course_countdown(self, enabled):
        self.settings.setValue("course_countdown", enabled)
        self.restore_course_countdown_action.setEnabled(enabled)
        self.course_countdown_hidden = False
        self.update_countdowns(datetime.now(), force=True)
        if enabled:
            self.countdown_overlay.reveal_entry(COURSE_COUNTDOWN_ID)

    def restore_course_countdown(self):
        self.course_countdown_hidden = False
        self.update_countdowns(datetime.now(), force=True)
        self.countdown_overlay.reveal_entry(COURSE_COUNTDOWN_ID)

    def set_todo_overlay(self, enabled):
        self.settings.setValue("todo_overlay", enabled)
        self.update_countdowns(datetime.now(), force=True)
        if enabled:
            self.countdown_overlay.reveal_entry(TODO_CARD_ID)

    def set_timeline_overlay(self, enabled):
        self.settings.setValue("timeline_overlay", enabled)
        self.update_countdowns(datetime.now(), force=True)
        if enabled:
            self.countdown_overlay.reveal_entry(TIMELINE_CARD_ID)

    def set_timeline_now_position(self, mode):
        self.timeline_now_position = mode
        self.settings.setValue("timeline_now_position", mode)
        if self.timeline_dialog is not None:
            self.timeline_dialog.canvas.set_now_position(mode)
        self.update_countdowns(datetime.now(), force=True)

    def set_timeline_minutes(self, value):
        self.timeline_minutes = value
        self.settings.setValue("timeline_overlay_minutes", value)
        self.update_countdowns(datetime.now(), force=True)

    def set_reminders(self, enabled):
        self.settings.setValue("reminders", enabled)
        if enabled:
            self.last_course_check = None
            self.tick()

    def edit_course_notices(self):
        dialog = CourseReminderDialog(self.course_offsets, self.settings_dialog or self)
        if self.exec_dialog(dialog):
            self.course_offsets = dialog.values()
            self.settings.setValue("course_notice_offsets", self.course_offsets)
            self.last_course_check = None
            self.tick()
        dialog.deleteLater()

    def set_course_color_seconds(self, phase, seconds):
        self.course_color_seconds[phase] = seconds
        self.settings.setValue(f"course_{phase}_color_seconds", seconds)
        self.update_countdowns(datetime.now(), force=True)

    def current_term(self):
        return self.terms.get(self.term_selector.currentData())

    def load_terms(self, preferred=None, initial=False):
        current = preferred or self.term_selector.currentData()
        self.terms = {term["id"]: term for term in self.store.timetable.terms()}
        if initial:
            current = self.settings.value("selected_term", "", type=str)
        if current not in self.terms and current != "legacy":
            current = next((key for key, term in self.terms.items() if week_number(term, date.today())), None)
            current = current or next(iter(self.terms), "legacy")
        previous_week = self.week_selector.currentData()
        self.term_selector.blockSignals(True)
        self.term_selector.clear()
        for key, term in self.terms.items():
            self.term_selector.addItem(term["name"], key)
        self.term_selector.addItem("每周课表（无学期）", "legacy")
        self.term_selector.setCurrentIndex(self.term_selector.findData(current))
        self.term_selector.blockSignals(False)
        self.load_weeks(previous_week if not preferred else None)

    def preview_term(self):
        from PySide6.QtCore import QSaveFile, QIODevice
        term = self.current_term()
        if not term:
            return
        content = json.dumps(self.store.timetable.export_term(term["id"]), ensure_ascii=False, indent=2)
        dialog = QDialog(self)
        dialog.resize(660, 540)
        dialog.setWindowTitle(f"{term['name']} · 学期课表 JSON")
        layout = QVBoxLayout(dialog)
        viewer = QPlainTextEdit(readOnly=True)
        viewer.setPlainText(content)
        layout.addWidget(viewer)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        save = buttons.addButton("导出 JSON…", QDialogButtonBox.ActionRole)
        layout.addWidget(buttons)

        def export():
            path = choose_file(dialog, "导出学期课表", "JSON (*.json)", filename="CampusWidgets-term.json")
            if path:
                target = QSaveFile(path)
                data = content.encode("utf-8")
                if not (target.open(QIODevice.WriteOnly) and target.write(data) == len(data) and target.commit()):
                    message(dialog, "warning", "导出失败", target.errorString())

        save.clicked.connect(export)
        self.exec_dialog(dialog)
        dialog.deleteLater()

    def load_weeks(self, selection=None):
        term = self.current_term()
        self.term_json.setVisible(term is not None)
        self.week_selector.blockSignals(True)
        self.week_selector.clear()
        self.week_selector.addItem("本周", None)
        if term:
            for number in range(1, term["week_count"] + 1):
                self.week_selector.addItem(f"第 {number} 周", number)
        self.select_schedule_week(selection)
        self.week_controls.setVisible(term is not None)
        self.week_selector.blockSignals(False)

    @staticmethod
    def step_controls(selector, unit, callback):
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        buttons = tuple(QPushButton(symbol) for symbol in ("−", "+"))
        for button, delta, label in zip(buttons, (-1, 1), (f"前一{unit}", f"后一{unit}")):
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(lambda _, offset=delta: callback(offset))
        row.addWidget(buttons[0])
        row.addWidget(selector)
        row.addWidget(buttons[1])
        return container, buttons

    def step_day(self, offset):
        today = date.today()
        term = self.current_term()
        current = self.schedule_date(today, term)
        target = current + timedelta(days=offset)
        weekday = target.weekday() + 1
        if 0 <= current.weekday() + offset < 7:
            self.day.setCurrentIndex(weekday)
            return
        selection = week_number(term, target) if term else None
        monday = target - timedelta(days=target.weekday())
        if selection is None and monday != today - timedelta(days=today.weekday()):
            selection = QDate(monday.year, monday.month, monday.day)
        self.select_schedule_day(weekday, selection)

    def go_to_today(self):
        self.select_schedule_day(0, None)

    def show_course_catalog(self):
        dialog = CourseCatalogDialog(self)
        accepted = self.exec_dialog(dialog)
        dialog.deleteLater()
        if not accepted:
            return
        if dialog.picked:
            term_id, target, course_id = dialog.picked
            self.load_terms(preferred=term_id)
            self.jump_to_schedule_day(target, course_id)
        elif dialog.destination:
            kind, key = dialog.destination
            if kind == "todo":
                self.open_todo(key)
            elif kind == "study":
                self.show_study_plan(exam_id=key)
            else:
                self.select_event(key)

    def show_day_review(self, day=None, groups=None):
        review = DayReview(self, day or date.today(), groups)
        try:
            if not self.exec_dialog(review) or not review.destination:
                return
            action, selected, item = review.destination
        finally:
            review.deleteLater()
        # Return to the Qt event loop between windows. Walking back and forth
        # between the timeline and review must not stack modal dialog calls.
        QTimer.singleShot(0, self, lambda: self.open_day_item(action, selected, item))

    def open_day_item(self, action, day, item):
        if self.exiting:
            return
        if action == "entry":
            self.open_timeline_entry(item)
        elif action == "focus":
            if item.kind == "todo":
                self.open_study_preview(item.id)
            else:
                self.start_adaptive_focus(item.id)
        elif action == "focus_stats":
            self.switch(WIDGETS_PAGE)
            self.widgets.pomodoro.stats_date.setDate(QDate(day))
            self.widgets_scroll.ensureWidgetVisible(self.widgets.pomodoro.stats_date)
        elif action == "plan":
            self.show_adaptive_plan(day)
        elif action == "timeline":
            self.show_timeline(day)

    def show_timeline(self, day=None):
        if self.timeline_dialog is not None:
            if isinstance(day, date):
                self.timeline_dialog.day.setDate(QDate(day))
            self.timeline_dialog.raise_()
            self.timeline_dialog.activateWindow()
            return
        dialog = TimelineDialog(self, day if isinstance(day, date) else None)
        self.timeline_dialog = dialog
        picked = None
        try:
            if self.exec_dialog(dialog):
                picked = dialog.picked
        finally:
            self.timeline_dialog = None
            dialog.deleteLater()
        if picked:
            self.open_timeline_entry(picked)
        elif dialog.review_day:
            day = dialog.review_day
            QTimer.singleShot(0, self, lambda: self.show_day_review(day))

    def timeline_schedule(self, start, end, *, groups=None):
        campus = groups is None or "campus" in groups
        tasks = groups is None or "tasks" in groups
        sleep = self.sleep_plan() if groups is None or "sleep" in groups else None
        entries, dense = schedule_range(self.store, start, end, include_study=tasks, sleep_plan=sleep,
                                        quota_windows=self.quota_windows() if groups is None else (),
                                        include_departures=campus, include_campus=campus)
        if groups is None or "activity" in groups:
            entries.extend(self.store.activity.timeline(start, end))
        if groups is None or "plan" in groups:
            entries.extend(e for e in self.store.adaptive.timeline(start, end)
                           if groups is None or "focus" in groups or e.kind != "plan_actual")
        config = self.nutrition_page.config
        active = {"meal"} if config["enabled"] else set()
        if config["water"]:
            active.update(("water", "drink"))
        if config["caffeine"]:
            active.add("caffeine")
        if groups is not None:
            mapping = {"meal": "food", "drink": "water"}
            active = {k for k in active if mapping.get(k, k) in groups}
        if active:
            for row in self.store.nutrition.rows(NUTRITION_TYPES[0], start.date(), end.date()):
                moment = datetime.fromisoformat(row["at"])
                if row["kind"] in active and start <= moment < end:
                    label = MEALS[row["meal"]] if row["kind"] == "meal" else KINDS_NUTRITION[row["kind"]]
                    details = "\n".join(filter(None, ("实际记录", row["place"], row["note"])))
                    entries.append(ScheduleEntry(row["id"], f"{label} · {row['name']}", "nutrition", moment, None, details))
        return sorted(entries, key=lambda row: (row.start, row.end or row.start, row.id)), dense

    def planning_constraints(self, day):
        options = self.widgets.options
        protected_sleep = time.fromisoformat(options.bedtime), time.fromisoformat(options.wake_time)
        return fixed_constraints(self.store, day, protected_sleep,
                                 extra=(item for provider in self.planning_constraint_providers for item in provider(day)))

    def planning_suggestions(self, day):
        return (item for provider in self.planning_suggestion_providers for item in provider(day))

    def show_adaptive_plan(self, day=None, selected=None, *, report_budget=None):
        if self.adaptive_dialog is not None:
            self.adaptive_dialog.raise_()
            self.adaptive_dialog.activateWindow()
            if isinstance(day, date) and self.adaptive_dialog.day() != day:
                self.adaptive_dialog.date.setDate(QDate(day))
            if selected:
                self.adaptive_dialog.select_key(selected)
            return
        dialog = PlanDialog(self, day if isinstance(day, date) else None, selected)
        self.adaptive_dialog = dialog
        try:
            if report_budget is not None:
                if report_budget > 0:
                    dialog.budget.setValue(min(report_budget, dialog.budget.value()))
                    dialog.temporary_budget = dialog.budget.value()
                dialog.generate()
            self.exec_dialog(dialog)
        finally:
            self.adaptive_dialog = None
            dialog.deleteLater()

    def adaptive_changed(self):
        self.life_page.request_refresh()
        self.update_countdowns(datetime.now(), force=True)
        if self.timeline_dialog is not None:
            self.timeline_dialog.refresh_schedule()

    def start_adaptive_focus(self, key):
        row = self.store.adaptive.get(key)
        if not row or row["completed_at"] or row["kind"] not in ("study", "review"):
            message(self, "information", "开始专注", "请选择尚未完成的学习或复习安排。")
            return False
        if not self.store.adaptive.task_is_open(row):
            message(self, "information", "开始专注", "关联任务已完成、改期或移除。")
            return False
        task = self.store.todos.get(row["task_id"]) if row["task_id"] else None
        length = datetime.fromisoformat(row["end"]) - datetime.fromisoformat(row["start"])
        minutes = max(1, ceil((length.total_seconds() - self.store.adaptive.focus(key) / 1000) / 60))
        pomodoro = self.widgets.pomodoro
        if not self.widgets.options.pomodoro_enabled:
            message(self, "information", "开始专注", "请先在「设置 → 小部件」启用番茄钟。")
            return False
        if minutes > pomodoro.durations["focus"].maximum():
            minutes = pomodoro.durations["focus"].maximum()
        if not pomodoro.start_focus(minutes, task=task, plan_block_id=key):
            message(self, "information", "开始专注", "请先结束或完成当前番茄钟。")
            return False
        self.reveal()
        self.switch(WIDGETS_PAGE)
        return True

    def complete_adaptive_block(self, key):
        try:
            row = self.store.adaptive.get(key)
            if row and self.store.adaptive.complete(key, datetime.now()):
                self.adaptive_notice("done", name=row["title"])
                self.adaptive_changed()
                return True
        except sqlite3.Error:
            logging.exception("Could not mark planned block as complete")
            message(self, "warning", "标记完成", "无法保存完成时间。请查看日志。")
        return False

    def pet_plan_reminders(self):
        return self.settings.value("pet/plan_reminders", True, type=bool)

    def adaptive_notice(self, cue, **values):
        if self.fullscreen_silent:
            return
        key = f"plan.{cue}"
        if self.pet_plan_reminders() and self.desktop_pet.skin is not None:
            self.pet_text(key, **values)
        if self.adaptive_reminder_action.isChecked():
            self.notify("自适应日程", self.copy_text(key, **values))

    def check_adaptive_notices(self, now, second):
        if self.adaptive_last_check == second or not (
                self.adaptive_reminder_action.isChecked()
                or (self.pet_plan_reminders() and self.desktop_pet.options.enabled and self.desktop_pet.options.bubbles)
                or (self.nutrition_page.config["enabled"] and self.nutrition_page.config["meals_alert"])):
            return
        self.adaptive_last_check = second
        try:
            future = [row for row in self.store.adaptive.rows(now.date()) if not row["completed_at"]
                      and datetime.fromisoformat(row["end"]) > now and self.store.adaptive.task_is_open(row)]
            if future and self.store.adaptive.claim_day(now.date()):
                self.adaptive_notice("today", count=len(future))
            for row in self.store.adaptive.notices(now):
                config = self.nutrition_page.config
                meal = next((key for key, name in MEALS.items() if name == row["title"]), None)
                if config["enabled"] and config["meals_alert"] and row["kind"] == "meal" and meal in config["windows"]:
                    if self.store.nutrition.claim(f"{now.date()}:{meal}", now):
                        self.nutrition_page.notify(f"nutrition.{meal}")
                else:
                    self.adaptive_notice("rest" if row["kind"] in ("rest", "meal") else "start", name=row["title"])
        except sqlite3.Error:
            logging.exception("Could not read adaptive notices")

    def sleep_plan(self):
        options = self.widgets.options
        if options.sleep_enabled:
            return time.fromisoformat(options.bedtime), time.fromisoformat(options.wake_time)
        return None, None

    def open_timeline_entry(self, entry):
        self.reveal()
        if entry.kind.startswith("plan_"):
            block = self.store.adaptive.get(entry.id)
            if block:
                self.show_adaptive_plan(date.fromisoformat(block["day"]), entry.id)
        elif entry.kind == "course":
            self.load_terms(preferred=entry.term_id or "legacy")
            self.jump_to_schedule_day(entry.start.date(), entry.id)
        elif entry.kind == "activity":
            self.switch(PAGE_INDEX["activity"])
            self.activity_page.setCurrentIndex(0)
            for i, row in enumerate(self.activity_page.records):
                if row["id"] == entry.id:
                    self.activity_page.view.selectRow(i)
        elif entry.kind == "nutrition":
            self.switch(NUTRITION_PAGE)
            self.nutrition_page.refresh(entry.id)
        elif entry.kind == "todo":
            self.open_todo(entry.id)
        elif entry.kind == "quota":
            self.switch(WIDGETS_PAGE)
            target = next((panel for panel in self.widgets.quotas.values()
                           if any(entry.id == f"quota:{w.provider} · {w.label}" for w in panel.reader.windows)),
                          next(iter(self.widgets.quotas.values())))
            self.widgets_scroll.ensureWidgetVisible(target)
        elif entry.kind in ("sleep_actual", "sleep_plan"):
            self.switch(SLEEP_PAGE)
            if entry.kind == "sleep_actual":
                self.sleep_page.tab.setCurrentIndex(0)
                self.sleep_page.refresh(entry.id)
            else:
                self.sleep_page.tab.setCurrentIndex(1)
        else:
            self.select_event(entry.id)

    def select_event(self, key):
        self.switch(1)
        self.refresh()
        table = self.tables["events"]
        table.clearSelection()
        for index, event in enumerate(self.rows["events"]):
            if event["id"] == key:
                table.selectRow(index)
                table.scrollToItem(table.item(index, 0))
                return
        message(self, "information", "事件", "这条事件已变更或移除。")

    def show_study_plan(self, *, exam_id=None):
        dialog = StudyPlanDialog(self)
        if exam_id:
            index = next((i for i in range(dialog.exam.count()) if dialog.exam.itemData(i)["id"] == exam_id), -1)
            if index < 0:
                dialog.deleteLater()
                message(self, "information", "备考作战", "关联考试已变更或移除。")
                return
            dialog.exam.setCurrentIndex(index)
        if self.exec_dialog(dialog) and dialog.jump_task:
            self.switch(TODO_PAGE)
            self.todo.refresh(dialog.jump_task)
        dialog.deleteLater()

    def open_todo(self, key):
        self.reveal()
        self.switch(TODO_PAGE)
        self.todo.refresh(key)

    def open_overlay_todo(self, key):
        task = self.store.todos.get(key)
        if task and (task["study_scope"] or task["starts_at"]):
            self.open_study_preview(key)
        elif task:
            self.open_todo(key)

    def finish_focus_task(self, key):
        # A user can add subtasks, archive or finish the task while the timer runs.
        if self.store.todos.single_open_task(key):
            self.todo.set_completion(key, True)

    def open_study_preview(self, key, *, parent=None):
        parent = parent or self
        task = self.store.todos.get(key)
        if task and task["study_scope"]:
            pending = [row for row in self.store.todos.rows()
                       if row["parent_id"] == key and row["starts_at"] and not row["completed_at"]]
            task = min(pending, key=lambda row: row["starts_at"], default=None)
            if task is None:
                message(parent, "information", "备考番茄钟", "这项计划没有待复习的时段。")
        if not task:
            return False
        self.reveal()
        dialog = StudyFocusDialog(self, task, parent)
        started = bool(self.exec_dialog(dialog))
        dialog.deleteLater()
        return started

    def start_study_focus(self, key, minutes, auto_complete, dialog):
        if not self.widgets.options.pomodoro_enabled:
            message(dialog, "information", "番茄钟", "请先在「设置 → 小部件」启用番茄钟。")
            return False
        task = self.store.todos.get(key)
        if not task or task["study_scope"] or task["completed_at"]:
            message(dialog, "information", "番茄钟", "此待办已完成或不在待办清单中。")
            return False
        auto_complete = auto_complete and self.store.todos.single_open_task(key)
        if not self.widgets.pomodoro.start_focus(minutes, task=task, auto_complete=auto_complete):
            message(dialog, "information", "番茄钟", "当前番茄钟正在运行或暂停，请先结束该段计时。")
            return False
        self.switch(WIDGETS_PAGE)
        return True

    def edit_pomodoro_study_link(self):
        if self.exiting:
            return
        if self.pomodoro_link_dialog is not None:
            self.pomodoro_link_dialog.raise_()
            self.pomodoro_link_dialog.activateWindow()
            return
        pomodoro = self.widgets.pomodoro
        if pomodoro.update_clock() or pomodoro.session.phase != "focus":
            return
        if pomodoro.plan_block_id:
            message(self, "information", "关联专注任务", "当前番茄钟已关联日程安排，专注记录会归到所选安排。")
            return
        session = pomodoro.session
        dialog = StudyLinkDialog(self.store.todos.rows(), pomodoro.study_task_id, pomodoro.complete_study_task, self,
                                 assignments=self.store.adaptive.pending_assignment_blocks(date.today()))
        self.pomodoro_link_dialog = dialog
        try:
            if self.exec_dialog(dialog) and not self.exiting:
                selected = dialog.tasks.currentData()
                if session is pomodoro.session:
                    if selected and selected.startswith(ASSIGNMENT_PREFIX):
                        if pomodoro.set_assignment_plan_link(selected.removeprefix(ASSIGNMENT_PREFIX)):
                            return
                    elif pomodoro.set_study_link(selected, dialog.auto_complete.isChecked()):
                        return
                message(self, "information", "关联专注任务", "专注阶段已结束，或关联任务已完成、改期或移除。")
        finally:
            self.pomodoro_link_dialog = None
            dialog.deleteLater()

    def jump_to_schedule_day(self, target, course_id):
        self.switch(0)
        term = self.current_term()
        monday = target - timedelta(days=target.weekday())
        today = date.today()
        selection = None
        if monday != today - timedelta(days=today.weekday()):
            selection = week_number(term, target) if term else None
            if selection is None:
                selection = QDate(monday.year, monday.month, monday.day)
        self.select_schedule_day(target.weekday() + 1, selection)
        table = self.tables["courses"]
        table.clearSelection()
        table.setCurrentItem(None)
        if course_id:
            for index, course in enumerate(self.rows["courses"]):
                if course["id"] == course_id:
                    table.selectRow(index)
                    table.scrollToItem(table.item(index, 0))
                    break

    def select_schedule_day(self, weekday_index, week):
        with QSignalBlocker(self.day), QSignalBlocker(self.week_selector):
            self.select_schedule_week(week)
            self.day.setCurrentIndex(weekday_index)
        self.refresh()

    def select_schedule_week(self, selection):
        selector = self.week_selector
        last = selector.count() - 1
        if isinstance(selector.itemData(last), QDate):
            selector.removeItem(last)
        if isinstance(selection, QDate):
            selector.addItem(f"{selection.toString('MM-dd')} 起 · 学期外", selection)
        selector.setCurrentIndex(max(0, selector.findData(selection)))

    def schedule_date(self, today, term):
        weekday = self.day.currentIndex() - 1 if self.day.currentIndex() else today.weekday()
        week = self.week_selector.currentData()
        if isinstance(week, QDate):
            monday = week.toPython()
        elif term and week is not None:
            monday = date.fromisoformat(term["start_date"]) + timedelta(weeks=week - 1)
        else:
            monday = today - timedelta(days=today.weekday())
        return monday + timedelta(days=weekday)

    def step_week(self, offset):
        term = self.current_term()
        if term is not None:
            start = date.fromisoformat(term["start_date"])
            week = (self.schedule_date(date.today(), term) - start).days // 7 + 1
            number = min(term["week_count"], max(1, week + offset))
            self.select_schedule_day(self.day.currentIndex(), number)

    def change_term(self):
        self.settings.setValue("selected_term", self.term_selector.currentData())
        self.load_weeks()
        self.refresh()
        self.update_countdowns(datetime.now(), force=True)

    def set_current_term(self, term_id):
        if term_id in self.terms:
            self.term_selector.setCurrentIndex(self.term_selector.findData(term_id))

    def edit_term(self, *, term_id=None, add=False, defaults=False, parent=None):
        term = self.terms.get(term_id) if term_id is not None else self.current_term()
        parent = parent or self
        if not (term or add or defaults):
            message(parent, "information", "编辑学期", "请先选择已有学期，或选择「添加学期」。")
            return
        dialog = TermDialog(self.store.timetable, parent, None if add or defaults else term, defaults)
        if self.exec_dialog(dialog) and not defaults:
            self.load_terms(dialog.term_id if add else None)
            self.settings.setValue("selected_term", self.term_selector.currentData())
            self.refresh()
            self.update_countdowns(datetime.now(), force=True)
            self.last_course_check = None
            self.tick()
            return dialog.term_id

    def show_term_grid(self, *, term_id=None, parent=None):
        term = self.terms.get(term_id) if term_id is not None else self.current_term()
        parent = parent or self
        if term is None:
            message(parent, "information", "学期课表", "请先选择一个学期。")
            return
        self.show_schedule_grid(term["name"] + " · 学期课表（全部周次）",
                                render_timetable(term, self.store.timetable.records(term["id"]), self.colors),
                                parent)

    def show_week_grid(self):
        term = self.current_term()
        day = self.schedule_date(date.today(), term)
        title = self.copy_text("timetable.week_view")
        if term:
            title = f'{term["name"]} · {title}'
        try:
            courses = self.store.timetable.records(term["id"]) if term else self.store.courses()
        except sqlite3.Error:
            logging.exception("Could not read weekly schedule")
            message(self, "warning", self.copy_text("timetable.week_view"), "读取失败，详情见日志")
            return
        self.show_schedule_grid(title, "", self, week_data=(term, courses, day))

    def show_schedule_grid(self, title, html, parent, *, week_data=None):
        dialog = QDialog(parent)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        browser = QTextBrowser() if week_data is None else WeekScheduleBrowser()
        if week_data is None:
            browser.setHtml(html)
        else:
            self.week_grid_controls(layout, browser, *week_data)
        layout.addWidget(browser)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        bounds = self.screen().availableGeometry()
        dialog.resize(min(1150, bounds.width() - 40), min(780, bounds.height() - 40))
        self.exec_dialog(dialog)

    def week_grid_controls(self, layout, browser, term, courses, day):
        controls = QHBoxLayout()
        layout.addLayout(controls)
        picker = QDateEdit(QDate(day.year, day.month, day.day), calendarPopup=True, displayFormat="yyyy-MM-dd")
        picker.setAccessibleName("选择周内日期")
        previous, following = QPushButton("−"), QPushButton("+")
        previous.setAccessibleName("上一周")
        following.setAccessibleName("下一周")
        previous.clicked.connect(lambda: picker.setDate(picker.date().addDays(-7)))
        following.clicked.connect(lambda: picker.setDate(picker.date().addDays(7)))
        controls.addWidget(previous)
        selector = SearchChoice("教学周", minimum=5)
        if term:
            selector.setAccessibleName("选择学期周次")
            selector.addItem("学期外", None)
            selector.model().item(0).setEnabled(False)
            selector.addItem("本周", 0)
            for number in range(1, term["week_count"] + 1):
                selector.addItem(f"第 {number} 周", number)
            controls.addWidget(selector)

            def select_week(index):
                week = selector.itemData(index)
                if week is None:
                    return
                start = date.fromisoformat(term["start_date"])
                chosen = date.today() if week == 0 else start + timedelta(weeks=week - 1)
                picker.setDate(QDate(chosen.year, chosen.month, chosen.day))

            selector.activated.connect(select_week)
        controls.addWidget(picker)
        controls.addWidget(following)
        today = QPushButton("今天")
        today.setToolTip("定位到本周和今天")
        today.clicked.connect(lambda: picker.setDate(QDate.currentDate()))
        controls.addWidget(today)
        span = QLabel()
        controls.addWidget(span, 1)

        defaults = self.store.timetable.defaults() if term is None else ()
        rendered_on = None

        def render(*, preserve_scroll=False):
            nonlocal rendered_on
            now = datetime.now()
            rendered_on = now.replace(second=0, microsecond=0)
            chosen = picker.date().toPython()
            monday = chosen - timedelta(days=chosen.weekday())
            week = week_number(term, chosen) if term else None
            if term:
                with QSignalBlocker(selector):
                    selector.setCurrentIndex(selector.findData(week))
            span.setText(f"{monday:%m-%d} – {monday + timedelta(days=6):%m-%d}")
            previous.setEnabled(picker.date().addDays(-7) >= picker.minimumDate())
            following.setEnabled(picker.date().addDays(7) <= picker.maximumDate())
            scroll = browser.verticalScrollBar()
            position = scroll.value() if preserve_scroll else 0
            browser.setHtml(render_week(term, courses, monday, week, self.colors,
                                        today=now.date(), clock=now.time(), default_periods=defaults))
            scroll.setValue(position)

        def jump(weekday, course_id):
            chosen = picker.date().toPython()
            target = chosen + timedelta(days=weekday - chosen.weekday())
            self.jump_to_schedule_day(target, course_id)
            browser.window().accept()

        def refresh_period():
            if datetime.now().replace(second=0, microsecond=0) != rendered_on:
                render(preserve_scroll=True)

        picker.dateChanged.connect(lambda: render())
        browser.day_requested.connect(jump)
        rollover = QTimer(browser, interval=1000)
        rollover.timeout.connect(refresh_period)
        rollover.start()
        render()

    def delete_term(self, *, term_id=None, parent=None):
        term = self.terms.get(term_id) if term_id is not None else self.current_term()
        parent = parent or self
        if term is None:
            message(parent, "information", "删除学期", "请先选择要删除的学期。")
            return
        dialog = QMessageBox(QMessageBox.Icon.Question, "删除学期",
                             self.copy_text("remove_term_question", name=term["name"]),
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, parent)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if self.exec_dialog(dialog) == QMessageBox.StandardButton.Yes:
            if self.perform(lambda: self.store.delete_term(term["id"]), parent=parent):
                self.settings.setValue("selected_term", self.term_selector.currentData())
                self.update_countdowns(datetime.now(), force=True)
                return True
        return False

    def set_startup(self, enabled):
        if self.compatibility:
            return
        try:
            self.startup.set_enabled(enabled)
        except OSError:
            logging.exception("Could not update startup entry")
            self.startup_action.setChecked(not enabled)
            message(self, "warning", "设置失败", "无法更新 Windows 启动项。详情见日志。")

    def set_on_top(self, enabled):
        self.settings.setValue("on_top", enabled)
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if visible:
            self.show()

    def set_locked(self, enabled):
        self.locked = enabled
        self.settings.setValue("locked", enabled)
        self.grip.setVisible(not enabled)

    def save_geometry(self):
        if not (self.exiting or self.reset_requested or self.isMinimized() or self.isMaximized() or self.isFullScreen()):
            rect = self.geometry()
            screen = QApplication.screenAt(rect.center()) or self.screen()
            if screen:
                relative = rect.translated(-screen.availableGeometry().topLeft())
                self.settings.setValue("window_geometry/logical_rect", relative)
                self.settings.setValue("window_geometry/screen", screen.name())
                self.settings.sync()

    def restore_window_geometry(self):
        rect = self.settings.value("window_geometry/logical_rect")
        screen_name = self.settings.value("window_geometry/screen", "", type=str)
        if isinstance(rect, QRect) and rect.isValid():
            screen = next((screen for screen in QApplication.screens() if screen.name() == screen_name), None)
            screen = screen or QApplication.primaryScreen()
            if screen:
                bounds = screen.availableGeometry()
                self.setGeometry(self.fit_window_rect(rect.translated(bounds.topLeft()), bounds))
            return
        geometry = self.settings.value("geometry")
        if geometry and self.restoreGeometry(geometry):
            self.setWindowState(Qt.WindowState.WindowNoState)
            screen = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
            if screen:
                self.setGeometry(self.fit_window_rect(self.geometry(), screen.availableGeometry()))

    def fit_window_rect(self, rect, bounds):
        width = max(self.minimumWidth(), min(rect.width(), bounds.width()))
        height = max(self.minimumHeight(), min(rect.height(), bounds.height()))
        x = max(bounds.left(), min(rect.left(), bounds.right() - width + 1))
        y = max(bounds.top(), min(rect.top(), bounds.bottom() - height + 1))
        return QRect(x, y, width, height)

    def moveEvent(self, event):
        super().moveEvent(event)
        self.queue_geometry_save()

    def arrange_tabs(self):
        if not hasattr(self, "pages") or len(self.tabs) != len(PAGE_TABS):
            return
        index = self.pages.currentIndex()
        category = int(index >= SLEEP_PAGE) if index != LIFE_PAGE else None
        for position, button in enumerate(self.sections):
            button.setChecked(category == position)
        controls = (*self.sections, self.tabs[LIFE_PAGE], self.tools_button, self.timeline_shortcut)
        room = self.width() - 34
        self.timeline_shortcut.setVisible(sum(b.sizeHint().width() for b in controls) + 25 <= room)
        items = [i for i in range(LIFE_PAGE) if int(i >= SLEEP_PAGE) == category]
        compact = sum(self.tabs[i].sizeHint().width() + 5 for i in items) > room
        for i, tab in enumerate(self.tabs[:LIFE_PAGE]):
            tab.setVisible(i in items and not compact)
        self.page_picker.setVisible(compact)
        if compact:
            self.page_picker.clear()
            for i in items:
                self.page_picker.addItem(self.tabs[i].text(), i)
            self.page_picker.setCurrentIndex(items.index(index))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange_tabs()
        self.queue_geometry_save()

    def queue_geometry_save(self):
        if hasattr(self, "geometry_timer") and self.isVisible() and not self.isMinimized():
            self.geometry_timer.start()

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.reveal()

    def hide_to_tray(self):
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.save_geometry()
            self.hide()
        else:
            self.showMinimized()

    def closeEvent(self, event):
        event.ignore()
        self.hide_to_tray()

    def refresh(self, now=None):
        now = now or datetime.now()
        try:
            term = self.current_term()
            view_date = self.schedule_date(now.date(), term)
            weekday = view_date.weekday()
            if term:
                week = week_number(term, view_date)
                courses = self.store.timetable.day_courses(term, week, weekday)
            else:
                courses = self.store.courses(weekday)
            events = self.store.events()
            old_countdowns = self.store.legacy_countdown_events(now)
            if old_countdowns:
                events = sorted(events + old_countdowns, key=lambda row: (row["due"], row["name"], row["id"]))
        except sqlite3.Error:
            logging.exception("Could not read schedule")
            self.day_label.setText("读取失败，详情见日志")
            return
        label = f"{view_date:%m 月 %d 日} · {WEEKDAYS[weekday]}"
        if term:
            label += f" · 第 {week} 周" if week else " · 学期外"
        self.day_label.setText(label)
        upcoming = next_course(courses, now) if view_date == now.date() else None
        current_courses = set()
        if view_date == now.date():
            if term is None:
                current_courses = {row["id"] for row in courses if in_period(now.time(), row["start"], row["end"])}
            else:
                period = active_period(term["periods"], now.time())
                if period is not None:
                    current_courses = {row["id"] for row in courses
                                       if row["first_period"] <= period <= row["last_period"]}
        self.fill("courses", courses, (
            (row["name"], self.course_times(row),
             " / ".join(filter(None, (row["room"], row.get("teacher"),
                                     COURSE_TYPES[row.get("course_type", DEFAULT_COURSE_TYPE)],
                                     ATTENDANCE[row.get("attendance", DEFAULT_ATTENDANCE)]))))
            for row in courses
        ), upcoming, current_courses)
        self.fill("events", events, (
            (self.copy_text("completed_event", name=row["name"]) if row.get("completed") else row["name"],
             interface_text(self.tone, "旧版倒计时" if row.get("legacy_countdown") else KINDS[row["kind"]]),
             " – ".join(row[key].replace("T", " ") for key in ("due", "end") if row.get(key)), row.get("location", ""))
            for row in events
        ))
        if self.group == "days":
            self.countdown_days.refresh(now.date())
        self.last_view = now.replace(second=0, microsecond=0)

    @staticmethod
    def course_times(row):
        clock = f'{row["start"]} – {row["end"]}'
        if "first_period" not in row:
            return clock
        first, last = row["first_period"], row["last_period"]
        span = f"{first}–{last}" if first != last else str(first)
        return f"第 {span} 节 · {clock}"

    def fill(self, group, records, values, upcoming=None, current_courses=()):
        table = self.tables[group]
        selected = {record["id"] for record in self.selected_records(group)}
        table.setRowCount(len(records))
        table.clearSelection()
        table.setCurrentItem(None)
        self.rows[group] = records
        current_background = QColor(blend(self.colors["alt"], CURRENT_PERIOD_COLOR, 0.20))
        for index, (record, columns) in enumerate(zip(records, values)):
            highlighted = record == upcoming
            ongoing = record["id"] in current_courses
            for column, value in enumerate(columns):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.ToolTipRole, value)
                if ongoing:
                    item.setBackground(current_background)
                    if column == 0:
                        item.setData(CurrentPeriodDelegate.role, True)
                        item.setData(Qt.ItemDataRole.ToolTipRole, self.copy_text("timetable.current_period", name=value))
                if highlighted:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setForeground(self.accent)
                    item.setData(Qt.ItemDataRole.ToolTipRole, self.copy_text("next_course", name=value))
                table.setItem(index, column, item)
            if record["id"] in selected:
                table.selectionModel().select(table.model().index(index, 0),
                                              QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        if upcoming:
            table.item(records.index(upcoming), 0).setText(self.copy_text("next_course", name=upcoming["name"]))
        table.setVisible(bool(records))
        self.empty[group].setVisible(not records)

    def selected_records(self, group):
        return [self.rows[group][index.row()] for index in self.tables[group].selectionModel().selectedRows()
                if index.row() < len(self.rows[group])]

    def selected(self, group):
        return next(iter(self.selected_records(group)), None)

    def update_assignment_done(self):
        row = self.selected("events")
        self.assignment_done.setEnabled(bool(not self.manage_records.isChecked() and row and row["kind"] == "assignment" and not row.get("completed")))

    def complete_selected_assignment(self):
        row = self.selected("events")
        if not row or row["kind"] != "assignment" or row.get("completed"):
            return
        consequence = (" 下一个周期会继续保留。" if row.get("repeat") else
                       " 此事件将移到回收站。" if row.get("delete_on_final") else "")
        dialog = QMessageBox(QMessageBox.Icon.Question, "标记作业完成", f"确认「{row['name']}」已完成？{consequence}",
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if self.exec_dialog(dialog) == QMessageBox.StandardButton.Yes:
            self.complete_countdown(row["id"], row["due"])

    def edit(self, add=False, copy=False):
        if self.manage_records.isChecked():
            return
        record = None if add else self.selected(self.group)
        if not add and record is None:
            return
        weekday = self.day.currentIndex() - 1 if self.day.currentIndex() else None
        term = self.current_term() if self.group == "courses" else None
        if term:
            dialog = TermCourseDialog(self.store.timetable, self, term,
                                      datetime.now().weekday() if weekday is None else weekday, record, copy)
        else:
            dialog = RecordDialog(self.group, record, self.store, self, weekday, copy)
        if self.exec_dialog(dialog):
            self.refresh()
            self.last_course_check = None
            self.update_countdowns(datetime.now(), force=True)
            self.tick()

    def delete(self):
        group = self.group
        records = self.selected_records(group)
        if not records:
            return
        question = (f"确定删除选中的 {len(records)} 条记录？" if self.manage_records.isChecked()
                    else self.copy_text("remove_event_question", name=records[0]["name"]))
        dialog = QMessageBox(QMessageBox.Icon.Question, "删除记录", question,
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if self.exec_dialog(dialog) == QMessageBox.StandardButton.Yes:
            self.perform(lambda: self.store.delete_records(group, records))

    def perform(self, action, parent=None):
        try:
            action()
        except ValueError as error:
            message(parent or self, "warning", "操作失败", str(error))
        except (sqlite3.Error, OSError):
            logging.exception("Data operation failed")
            message(parent or self, "warning", "操作失败", "无法访问文件或本地数据库。详情见日志。")
        else:
            self.load_terms()
            self.refresh()
            self.last_course_check = None
            self.tick()
            return True
        return False

    def import_json(self):
        path = choose_file(self, interface_text(self.tone, "导入 JSON"), "JSON (*.json)")
        if path:
            if self.perform(lambda: self.store.import_json(path)):
                self.sleep_page.refresh()
                self.nutrition_page.refresh()
                self.mood_page.refresh()
                self.activity_page.load_options()
                self.activity_page.refresh()

    def import_html(self, *, parent=None):
        parent = parent or self
        path = choose_file(parent, interface_text(self.tone, "导入 HTML 课表"), "HTML (*.html *.htm)")
        if not path:
            return
        try:
            term, courses = read_html(path)
        except (OSError, ValueError) as error:
            message(parent, "warning", "导入失败", str(error))
            return
        dialog = TermDialog(self.store.timetable, parent, term, imported_courses=courses)
        if self.exec_dialog(dialog):
            self.load_terms(dialog.term_id)
            self.change_term()
            self.show_term_grid(term_id=dialog.term_id, parent=parent)
            return dialog.term_id

    def export_json(self):
        if self.compatibility:
            return
        path = choose_file(self, interface_text(self.tone, "导出 JSON"), "JSON (*.json)", filename="CampusWidgets.json")
        if path:
            include = self.mood_page.offer_backup()
            if include is not None:
                self.perform(lambda: self.store.export_json(path, **include))

    def add_demo(self):
        self.perform(self.store.add_demo)

    def tick(self):
        if self.exiting:
            return
        now = datetime.now()
        self.check_fullscreen()
        self.rotate_theme(now)
        final_notices = []
        expired = 0
        recycled_todos = False
        second = now.replace(microsecond=0)
        self.check_adaptive_notices(now, second)
        if self.last_event_expiry != second:
            try:
                expired = self.store.delete_due_events(now, final_notices)
                if self.todo_auto_recycle:
                    recycled_todos = self.store.todos.recycle_completed(self.todo_recycle_delay, now)
                self.store.recycle_items(self.retention, now)
            except sqlite3.Error:
                logging.exception("Could not process scheduled recycling")
            self.last_event_expiry = second
        if recycled_todos:
            self.todo.refresh()
        if expired or recycled_todos or (self.last_view and self.last_view.date() != now.date()):
            self.life_page.request_refresh()
        if expired or self.last_view != now.replace(second=0, microsecond=0):
            self.refresh(now)
        reminders = []
        notices = []
        self.check_quota_pet_notices(now)
        sleep_reminder = self.widgets.tick(now)
        greeting = self.widgets.wake_greeting(now)
        sleep_prompt = self.widgets.sleep_log_reminder(now)
        if sleep_reminder:
            bedtime = time.fromisoformat(self.widgets.options.bedtime)
            self.desktop_pet.speak("bedtime", time=f"{bedtime:%H:%M}")
        if greeting:
            wake = time.fromisoformat(self.widgets.options.wake_time)
            self.desktop_pet.speak("wake", time=f"{wake:%H:%M}")
        if greeting or sleep_prompt:
            title = self.copy_text("routine.wake_title") if greeting else "记录前夜睡眠"
            self.notify(title, "\n".join(filter(None, (greeting, sleep_prompt))), page=SLEEP_PAGE)
        self.sleep_page.tell_pet(now)
        self.mood_page.tick(now)
        self.activity_page.tick(now)
        self.nutrition_page.tick(now)
        try:
            if self.reminder_action.isChecked():
                reminders = self.store.claim_reminders(now) + final_notices
        except sqlite3.Error:
            logging.exception("Could not check event reminders")
        self.check_pet_notices(now, second, reminders)
        self.update_countdowns(now, force=bool(reminders) or recycled_todos)
        try:
            notices = self.check_course_notices(now)
        except sqlite3.Error:
            logging.exception("Could not check course reminders")
        if self.fullscreen_silent:
            reminders = [row for row in reminders if row.get("reminder_priority") == "high"]
            notices = []
            sleep_reminder = None
        if reminders or notices or sleep_reminder:
            tone = self.text_tone()
            lines = [sleep_reminder] if sleep_reminder else []
            lines += [(f"{row['name']} · 最后一次日程已结束" if row in final_notices
                       else event_reminder_text(tone, row, KINDS[row["kind"]])) for row in reminders]
            lines += [self.copy_text("course_reminder", name=row["name"], due=f'{row["starts_at"]:%m-%d %H:%M:%S}',
                                     location=f' · {row["room"]}' if row["room"] else "")
                      + f'（{ATTENDANCE[row["attendance"]]} · 提前 {format_duration(row["lead"])}）\n'
                      + course_attendance_text(tone, "start", row["attendance"])
                      for row in notices]
            message = lines[:3]
            if len(lines) > 3:
                message.append(self.copy_text("reminder_more", count=len(lines) - 3))
            if sleep_reminder and not reminders and not notices:
                title = "作息提醒"
            else:
                title = self.copy_text("course_reminder_title" if notices and not reminders else "reminder_title")
            self.notify(title, "\n".join(message),
                        page=SLEEP_PAGE if sleep_reminder and not reminders and not notices else 1,
                        high=any(row.get("reminder_priority") == "high" for row in reminders))

    def check_pet_notices(self, now, second, reminders):
        pet = self.desktop_pet
        if not pet.options.enabled or not pet.options.bubbles:
            return
        if not reminders and self.last_pet_notice_check == second:
            return
        self.last_pet_notice_check = second

        def red_threshold(row):
            key = "start_color_seconds"
            return row.get(key, event_color_defaults(self.settings, row["kind"], key)) + 60 * row.get("travel_minutes", 0)

        try:
            countdowns = self.store.active_countdowns(now)
            cues = self.pet_notices.event_cues(now, reminders, countdowns, red_threshold)
            for cue, values in cues:
                pet.speak(cue, **values)
            for cue, values in self.pet_notices.course_cues(
                    now, self.store.timetable, self.current_term(), self.store.courses, self.course_color_seconds):
                pet.speak(cue, **values)
        except sqlite3.Error:
            logging.exception("Could not check companion reminders")
    def update_countdowns(self, now, force=False):
        if self.exiting:
            return
        second = now.replace(microsecond=0)
        if not force and self.last_countdown_update == second:
            return
        try:
            events = self.store.active_countdowns(now)
            for event in events:
                kind = event["kind"]
                end = event.get("end")
                ending = bool(end and now >= datetime.fromisoformat(event["due"]))
                color_key = "end_color_seconds" if ending else "start_color_seconds"
                event["kind_label"] = interface_text(self.text_tone(), KINDS[kind])
                event["color_seconds"] = event.get(color_key, event_color_defaults(self.settings, kind, color_key))
                if not ending:
                    event["color_seconds"] += 60 * event.get("travel_minutes", 0)
                if end:
                    event["event_phase"] = "end" if ending else "start"
                if ending:
                    event["interval_start"] = event["due"]
                    event["completion_due"], event["due"] = event["due"], end
                    event["end_color"] = self.course_end_color
            threshold = self.settings.value("day_color_threshold", DEFAULT_DAY_THRESHOLD, type=int)
            for record in self.store.countdown_days(desktop_only=True, today=now.date()):
                target = record["display_target"]
                days = (date.fromisoformat(target) - now.date()).days
                due = target + "T00:00:00"
                events.append(dict(id=DAY_PREFIX + record["id"], name=record["name"], due=due,
                                   sort_due=datetime.max.isoformat() if days < 0 else due,
                                   day_date=target, day_delta=days, day_threshold=threshold))
            if self.course_countdown_action.isChecked() and not self.course_countdown_hidden:
                clocks = self.store.timetable.course_countdown(now, self.current_term(), self.store.courses)
                if clocks:
                    for clock in clocks:
                        phase = clock["phase"]
                        clock["name"] = self.copy_text(f"course_{phase}_clock", name=clock["name"])
                        clock["color_seconds"] = self.course_color_seconds[phase]
                        clock["end_color"] = self.course_end_color
                        clock["attendance_label"] = ATTENDANCE[clock["attendance"]]
                    events.insert(0, dict(clocks[0], id=COURSE_COUNTDOWN_ID, other_course=clocks[1] if len(clocks) > 1 else None,
                                          selector_name=self.copy_text("countdown_course_entry")))
            if self.todo_overlay_action.isChecked() and (rows := self.store.todos.preview(now=now, hide_after=self.todo_hide_delay)):
                events.append(dict(id=TODO_CARD_ID, name=self.copy_text("todo.tab"), due="",
                                   sort_due=datetime.min.isoformat(),
                                   todo_rows=rows))
            if self.timeline_overlay_action.isChecked():
                span = timedelta(minutes=2 * self.timeline_minutes)
                anchor = now.replace(second=0, microsecond=0)
                start, end = anchor - span, anchor + span
                entries, dense = self.timeline_schedule(start, end)
                events.append(dict(id=TIMELINE_CARD_ID, name="时间轴", due="",
                                   sort_due=now.isoformat(), timeline_start=start, timeline_end=end,
                                   timeline_entries=entries, timeline_dense=dense,
                                   timeline_now_position=self.timeline_now_position))
        except sqlite3.Error:
            logging.exception("Could not load active countdowns")
            return
        events[0:0] = self.widgets.overlay_cards(now, self.current_term())
        self.last_countdown_update = second
        self.countdown_overlay.update_events(events, now)

    def check_course_notices(self, now):
        second = now.replace(microsecond=0)
        if not any(self.course_offsets.values()) or self.last_course_check == second:
            return []
        with self.store.db:
            notices = self.store.timetable.claim_notices(now, self.course_offsets, self.store.courses,
                                                        self.legacy_course_offset)
        self.last_course_check = second
        return notices

    def test_reminder(self):
        self.notify(self.copy_text("test_title"), self.copy_text("test_message"))

    def place_reminder_popup(self):
        popup, overlay = self.reminder_popup, self.countdown_overlay
        if self.exiting or popup is None or not (popup.isVisible() and overlay.isVisible()):
            return
        frame, obstacle = popup.frameGeometry(), overlay.frameGeometry()
        if not frame.intersects(obstacle):
            return
        candidates = []
        for screen in QApplication.screens():
            bounds = screen.availableGeometry()
            if frame.width() > bounds.width() or frame.height() > bounds.height():
                continue

            def clamp(x, y):
                return QPoint(max(bounds.left(), min(x, bounds.right() - frame.width() + 1)),
                              max(bounds.top(), min(y, bounds.bottom() - frame.height() + 1)))

            for x, y in ((frame.x(), frame.y()), (obstacle.left() - frame.width() - 8, frame.y()),
                         (obstacle.right() + 9, frame.y()), (frame.x(), obstacle.top() - frame.height() - 8),
                         (frame.x(), obstacle.bottom() + 9)):
                corner = clamp(x, y)
                if not QRect(corner, frame.size()).intersects(obstacle):
                    candidates.append(corner)
        if candidates:
            nearest = min(candidates, key=lambda corner: (corner - frame.topLeft()).manhattanLength())
            popup.move(nearest)
        elif self.window_order is not None:
            if overlay.topmost_mode == "normal":
                handle = int(popup.winId())
                self.window_order.raise_without_focus(handle, after=self.window_order.HWND_NOTOPMOST)
            self.ensure_overlay_topmost(force=True)
        else:
            overlay.raise_()

    def notify(self, title, message, page=1, *, high=False):
        if self.fullscreen_silent and not high:
            return
        self.notification_page = page
        tray_available = self.tray.isVisible() and self.tray.isSystemTrayAvailable() and self.tray.supportsMessages()
        if tray_available:
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10000)
            logging.info("Submitted a Windows notification")
        if not tray_available or self.app_reminder_action.isChecked() or (high and self.fullscreen_silent):
            self.show_reminder_popup(title, message, high=high)

    def show_reminder_popup(self, title, message, *, high=False):
        if self.exiting or (self.fullscreen_silent and not high):
            return
        if self.reminder_popup is None:
            self.reminder_popup = QMessageBox()
            self.reminder_popup.setWindowModality(Qt.WindowModality.NonModal)
            self.reminder_popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.reminder_popup.setWindowIcon(self.windowIcon())
            self.reminder_popup.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            self.reminder_popup.setIcon(QMessageBox.Icon.Information)
            self.reminder_popup.setTextFormat(Qt.TextFormat.PlainText)
            self.reminder_popup.setStandardButtons(QMessageBox.StandardButton.Close)
        popup = self.reminder_popup
        popup.button(QMessageBox.StandardButton.Close).setText(interface_text(self.tone, "关闭"))
        popup.setWindowTitle(title)
        popup.setText(message)
        popup.show()
        popup.adjustSize()
        popup.raise_()
        self.place_reminder_popup()
