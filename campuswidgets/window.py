import logging
import sqlite3
from datetime import date, datetime, timedelta
from math import ceil

from PySide6.QtCore import QDate, QDateTime, QRect, Qt, QTime, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateTimeEdit, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
    QScrollArea, QSizeGrip, QSpinBox, QStackedWidget, QSystemTrayIcon, QTableWidget,
    QTableWidgetItem, QTextBrowser, QTimeEdit, QVBoxLayout, QWidget,
)

from . import __version__
from .appearance import ACCENTS, TONES, course_attendance_text, event_reminder_text, interface_text, phrasing, theme_colors
from .window_order import WindowsWindowOrder
from .attendance import ATTENDANCE, DEFAULT_ATTENDANCE, MAX_COURSE_LEAD
from .countdown import COURSE_COUNTDOWN_ID, QUOTA_CARD_ID, SLEEP_CARD_ID, CountdownOverlay
from .course_options import AttendanceEditor, CourseReminderDialog, format_duration
from .data import KINDS, LEADS, MAX_LEAD, WEEKDAYS, next_course
from .html_timetable import read_html
from .interface_copy import message, rephrase_widgets
from .recycle_dialog import RecycleDialog
from .retention import RETENTION_FIELDS, Retention
from .schedule_dialogs import TermCourseDialog, TermDialog
from .settings_dialog import SettingsDialog
from .timetable import week_number
from .timetable_grid import render_timetable
from .typography import DEFAULT_FONT_SIZE, MAX_FONT_SIZE, MIN_FONT_SIZE, font_stylesheet, scaled_size
from .widgets import WidgetsPanel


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
            self.attendance = AttendanceEditor(form, self.record)
        else:
            self.kind = QComboBox()
            self.kind.setProperty("tone_options", True)
            for key, label in KINDS.items():
                self.kind.addItem(label, key)
            self.kind.setCurrentIndex(self.kind.findData(self.record.get("kind", "assignment")))
            form.addRow("类型", self.kind)
            self.due = QDateTimeEdit()
            self.due.setMinimumDate(QDate(1900, 1, 1))
            self.due.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            self.due.setCalendarPopup(True)
            self.due.setDateTime(QDateTime.fromString(self.record["due"], "yyyy-MM-dd'T'HH:mm:ss")
                                 if "due" in self.record else QDateTime.currentDateTime().addSecs(3600))
            form.addRow("时间", self.due)
            self.location = QLineEdit(self.record.get("location", ""))
            self.location.setMaxLength(160)
            self.location.setPlaceholderText("选填，如教室、会场或线上会议")
            form.addRow("地点", self.location)
            self.reminders = ReminderEditor(self.record.get("leads", [1800, 600]))
            form.addRow("提前提醒", self.reminders)
            self.delete_on_final = QCheckBox("到点自动删除")
            self.delete_on_final.setToolTip("到达事件时间时自动删除。手动关闭该事件的倒计时也会将它标为完成并删除。")
            self.delete_on_final.setChecked(self.record.get("delete_on_final", False))
            form.addRow(self.delete_on_final)
            self.countdown = QCheckBox("倒计时提醒")
            self.countdown.setChecked(self.record.get("countdown", False))
            self.reminders.leads_changed.connect(self.update_countdown_availability)
            self.update_countdown_availability()
            form.addRow(self.countdown)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(
            "保存并恢复" if self.record.get("legacy_countdown") else "保存"
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def update_countdown_availability(self):
        available = bool(self.reminders.values())
        self.countdown.setEnabled(available)
        self.countdown.setToolTip("从首次提醒起，在屏幕右下角显示倒计时。" if available
                                  else "至少设置一个提前提醒。全部移除后，保存时会关闭倒计时。")

    def save(self):
        record = dict(self.record, name=self.name.text())
        if self.group == "courses":
            record.update(weekday=self.weekday.currentIndex(), start=self.start.time().toString("HH:mm"),
                          end=self.end.time().toString("HH:mm"), room=self.room.text())
            record["attendance"] = self.attendance.choice.currentData()
        else:
            leads = self.reminders.values()
            record.update(kind=self.kind.currentData(), due=self.due.dateTime().toString("yyyy-MM-dd'T'HH:mm:ss"),
                          leads=leads, delete_on_final=self.delete_on_final.isChecked(),
                          countdown=bool(leads) and self.countdown.isChecked(), location=self.location.text())
            if record["due"] != self.record.get("due"):
                record.pop("completed", None)
        try:
            if self.group == "courses":
                related = self.attendance.related_ids(self.store.courses(), record, self,
                                                      getattr(self.parent(), "tone", "default"))
                self.store.save(self.group, record, related_ids=related)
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
    def __init__(self, store, settings, startup, icon, *, compatibility=False):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.store, self.settings, self.startup = store, settings, startup
        self.exiting = False
        self.compatibility = compatibility
        self.font_size = DEFAULT_FONT_SIZE
        appearance = settings.value("appearance", {})
        appearance = appearance if isinstance(appearance, dict) else {}
        self.theme_color = appearance.get("color", "blue")
        self.tone = appearance.get("tone", "default")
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

        navigation = QHBoxLayout()
        self.tabs = []
        for index, label in enumerate(("课程", "事件", "小部件")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, index=index: self.switch(index))
            navigation.addWidget(button)
            self.tabs.append(button)
        navigation.addStretch()
        layout.addLayout(navigation)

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
                self.term_selector = QComboBox()
                self.term_selector.setAccessibleName("学期")
                self.week_selector = QComboBox()
                self.week_selector.setAccessibleName("周次")
                term_controls.addWidget(self.term_selector, 1)
                term_controls.addWidget(self.week_selector)
                page_layout.addLayout(term_controls)
                controls = QHBoxLayout()
                self.day = QComboBox()
                self.day.setProperty("tone_options", True)
                self.day.addItems(("今天", *WEEKDAYS))
                self.day.currentIndexChanged.connect(lambda: self.refresh())
                controls.addWidget(self.day)
                self.day_label = QLabel(objectName="muted")
                self.day_label.setProperty("tone_dynamic", True)
                controls.addWidget(self.day_label)
                controls.addStretch()
                page_layout.addLayout(controls)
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
            table.cellDoubleClicked.connect(lambda *_: self.edit())
            self.tables[group] = table
            page_layout.addWidget(table, 1)
            empty = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            empty.setObjectName("muted")
            empty.setProperty("tone_dynamic", True)
            self.empty[group] = empty
            page_layout.addWidget(empty, 1)
            self.pages.addWidget(page)

        self.widgets = WidgetsPanel(settings, self)
        self.widgets_scroll = QScrollArea()
        self.widgets_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.widgets_scroll.setWidgetResizable(True)
        self.widgets_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.widgets_scroll.setWidget(self.widgets)
        self.pages.addWidget(self.widgets_scroll)
        footer = QHBoxLayout()
        self.record_buttons = []
        for label, callback in (("添加", lambda: self.edit(add=True)), ("编辑", self.edit), ("删除", self.delete)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            footer.addWidget(button)
            self.record_buttons.append(button)
        self.copy_button = QPushButton("复制课程")
        self.copy_button.clicked.connect(lambda: self.edit(copy=True))
        footer.addWidget(self.copy_button)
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
        self.topmost_timer = QTimer(self, interval=3000)
        self.topmost_timer.timeout.connect(self.ensure_topmost)
        self.overlay_topmost_timer = QTimer(self, interval=150, timerType=Qt.TimerType.PreciseTimer)
        self.overlay_topmost_timer.timeout.connect(self.ensure_overlay_topmost)
        self.auto_topmost_action = self.toggle_action(
            "自动恢复置顶", settings.value("auto_topmost", True, type=bool), self.set_auto_topmost
        )
        QApplication.instance().aboutToQuit.connect(self.prepare_shutdown)
        if self.window_order and self.auto_topmost_action.isChecked():
            self.start_topmost_checks()
        self.widgets.changed.connect(lambda: self.update_countdowns(datetime.now(), force=True))
        QTimer.singleShot(0, self.widgets.start)
        QTimer.singleShot(0, self.tick)

    @property
    def group(self):
        return ("courses", "events", "widgets")[self.pages.currentIndex()]

    def switch(self, index):
        self.pages.setCurrentIndex(index)
        self.copy_button.setVisible(index == 0)
        for button in self.record_buttons:
            button.setVisible(index != 2)
        for position, button in enumerate(self.tabs):
            button.setChecked(position == index)

    def toggle_action(self, label, checked, callback=None):
        action = QAction(label, self, checkable=True, checked=checked)
        if callback:
            action.toggled.connect(callback)
        return action

    def show_settings(self):
        if self.settings_dialog is not None:
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()
            return
        dialog = SettingsDialog(self)
        self.settings_dialog = dialog
        try:
            self.exec_dialog(dialog)
        finally:
            self.settings_dialog = None
            dialog.deleteLater()

    def close_application(self):
        self.prepare_shutdown()
        QApplication.instance().exit(0)

    def prepare_shutdown(self):
        if self.exiting:
            return
        self.save_geometry()
        self.exiting = True
        self.timer.stop()
        self.geometry_timer.stop()
        self.stop_topmost_checks()
        self.widgets.stop()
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

    def ensure_overlay_topmost(self, force=False):
        overlay = self.countdown_overlay
        if self.exiting or not overlay.isVisible() or overlay.isMinimized():
            return
        if not force and not self.auto_topmost_action.isChecked():
            return
        target = overlay.selector.visible_popup() or overlay
        if self.window_order is None:
            if force:
                target.raise_()
            return
        handle = int(target.winId())
        if force or self.window_order.needs_raise(handle, set()):
            self.window_order.raise_without_focus(handle)

    def ensure_topmost(self, force=False):
        modal = QApplication.activeModalWidget()
        if self.exiting or (modal and modal.isActiveWindow()) or QApplication.activePopupWidget():
            self.ensure_overlay_topmost(force)
            return
        candidates = (self if self.top_action.isChecked() else None, self.reminder_popup)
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
        return phrasing(self.tone, key, **values)

    def exec_dialog(self, dialog):
        rephrase_widgets(dialog, self.tone)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        return dialog.exec()

    def set_appearance(self, color, tone):
        self.theme_color, self.tone = color, tone
        self.settings.setValue("appearance", dict(color=color, tone=tone))
        self.apply_theme()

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
        rephrase_widgets(self, self.tone)
        rephrase_widgets(self.countdown_overlay, self.tone)
        self.countdown_overlay.set_theme(colors, self.copy_text, self.tone)
        self.widgets.set_tone(self.tone, dark)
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
        if event_id in (SLEEP_CARD_ID, QUOTA_CARD_ID):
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
            self.countdown_overlay.reveal_courses()

    def restore_course_countdown(self):
        self.course_countdown_hidden = False
        self.update_countdowns(datetime.now(), force=True)
        self.countdown_overlay.reveal_courses()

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

    def load_weeks(self, selection=None):
        term = self.current_term()
        self.week_selector.blockSignals(True)
        self.week_selector.clear()
        self.week_selector.addItem("本周", None)
        if term:
            for number in range(1, term["week_count"] + 1):
                self.week_selector.addItem(f"第 {number} 周", number)
            self.week_selector.setCurrentIndex(max(0, self.week_selector.findData(selection)))
        self.week_selector.setVisible(term is not None)
        self.week_selector.blockSignals(False)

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
        dialog = QDialog(parent)
        dialog.setWindowTitle(term["name"] + " · 学期课表（全部周次）")
        layout = QVBoxLayout(dialog)
        browser = QTextBrowser()
        browser.setHtml(render_timetable(term, self.store.timetable.records(term["id"]), self.colors))
        layout.addWidget(browser)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        bounds = self.screen().availableGeometry()
        dialog.resize(min(1150, bounds.width() - 40), min(780, bounds.height() - 40))
        self.exec_dialog(dialog)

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

    def resizeEvent(self, event):
        super().resizeEvent(event)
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
            today = now.weekday()
            weekday = today if self.day.currentIndex() == 0 else self.day.currentIndex() - 1
            term = self.current_term()
            week = self.week_selector.currentData()
            view_date = now.date() + timedelta(days=weekday - today)
            if term:
                week = week if week is not None else week_number(term, now.date())
                if week is not None:
                    view_date = date.fromisoformat(term["start_date"]) + timedelta(weeks=week - 1, days=weekday)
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
            label = label + f" · 第 {week} 周" if week else "当前日期在学期之外"
        self.day_label.setText(label)
        upcoming = next_course(courses, now) if view_date == now.date() else None
        self.fill("courses", courses, (
            (row["name"], self.course_times(row),
             " / ".join(filter(None, (row["room"], row.get("teacher"),
                                     ATTENDANCE[row.get("attendance", DEFAULT_ATTENDANCE)]))))
            for row in courses
        ), upcoming)
        self.fill("events", events, (
            (self.copy_text("completed_event", name=row["name"]) if row.get("completed") else row["name"],
             interface_text(self.tone, "旧版倒计时" if row.get("legacy_countdown") else KINDS[row["kind"]]),
             row["due"].replace("T", " "), row.get("location", ""))
            for row in events
        ))
        self.last_view = now.replace(second=0, microsecond=0)

    @staticmethod
    def course_times(row):
        clock = f'{row["start"]} – {row["end"]}'
        if "first_period" not in row:
            return clock
        first, last = row["first_period"], row["last_period"]
        span = f"{first}–{last}" if first != last else str(first)
        return f"第 {span} 节 · {clock}"

    def fill(self, group, records, values, upcoming=None):
        table = self.tables[group]
        selected = self.selected(group)
        table.setRowCount(len(records))
        table.clearSelection()
        table.setCurrentItem(None)
        self.rows[group] = records
        for index, (record, columns) in enumerate(zip(records, values)):
            highlighted = record == upcoming
            for column, value in enumerate(columns):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.ToolTipRole, value)
                if highlighted:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setForeground(self.accent)
                    item.setData(Qt.ItemDataRole.ToolTipRole, self.copy_text("next_course", name=value))
                table.setItem(index, column, item)
            if selected and selected["id"] == record["id"]:
                table.selectRow(index)
        if upcoming:
            table.item(records.index(upcoming), 0).setText(self.copy_text("next_course", name=upcoming["name"]))
        table.setVisible(bool(records))
        self.empty[group].setVisible(not records)

    def selected(self, group):
        rows = self.tables[group].selectionModel().selectedRows()
        return self.rows[group][rows[0].row()] if rows else None

    def edit(self, add=False, copy=False):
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
        record = self.selected(self.group)
        if record is None:
            return
        dialog = QMessageBox(QMessageBox.Icon.Question, "删除记录", self.copy_text("remove_event_question", name=record["name"]),
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if self.exec_dialog(dialog) == QMessageBox.StandardButton.Yes:
            if record.get("legacy_countdown"):
                self.complete_countdown(record["id"], record["due"])
            else:
                self.perform(lambda: self.store.delete("term_courses" if "term_id" in record else self.group,
                                                       record["id"]))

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
        path, _ = QFileDialog.getOpenFileName(self, interface_text(self.tone, "导入 JSON"), filter="JSON (*.json)")
        if path:
            self.perform(lambda: self.store.import_json(path))

    def import_html(self, *, parent=None):
        parent = parent or self
        path, _ = QFileDialog.getOpenFileName(parent, interface_text(self.tone, "导入 HTML 课表"), filter="HTML (*.html *.htm)")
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
        path, _ = QFileDialog.getSaveFileName(self, interface_text(self.tone, "导出 JSON"), "CampusWidgets.json", "JSON (*.json)")
        if path:
            self.perform(lambda: self.store.export_json(path))

    def add_demo(self):
        self.perform(self.store.add_demo)

    def tick(self):
        if self.exiting:
            return
        now = datetime.now()
        expired = 0
        second = now.replace(microsecond=0)
        if self.last_event_expiry != second:
            try:
                expired = self.store.delete_due_events(now)
                self.store.recycle_items(self.retention, now)
            except sqlite3.Error:
                logging.exception("Could not remove events at their scheduled time")
            self.last_event_expiry = second
        if expired or self.last_view != now.replace(second=0, microsecond=0):
            self.refresh(now)
        reminders = []
        notices = []
        sleep_reminder = self.widgets.tick(now)
        try:
            if self.reminder_action.isChecked():
                reminders = self.store.claim_reminders(now)
        except sqlite3.Error:
            logging.exception("Could not check event reminders")
        self.update_countdowns(now, force=bool(reminders))
        try:
            notices = self.check_course_notices(now)
        except sqlite3.Error:
            logging.exception("Could not check course reminders")
        if reminders or notices or sleep_reminder:
            lines = [sleep_reminder] if sleep_reminder else []
            lines += [event_reminder_text(self.tone, row, KINDS[row["kind"]]) for row in reminders]
            lines += [self.copy_text("course_reminder", name=row["name"], due=f'{row["starts_at"]:%m-%d %H:%M:%S}',
                                     location=f' · {row["room"]}' if row["room"] else "")
                      + f'（{ATTENDANCE[row["attendance"]]} · 提前 {format_duration(row["lead"])}）\n'
                      + course_attendance_text(self.tone, "start", row["attendance"])
                      for row in notices]
            message = lines[:3]
            if len(lines) > 3:
                message.append(self.copy_text("reminder_more", count=len(lines) - 3))
            if sleep_reminder and not reminders and not notices:
                title = "作息提醒"
            else:
                title = self.copy_text("course_reminder_title" if notices and not reminders else "reminder_title")
            self.notify(title, "\n".join(message), page=2 if sleep_reminder and not reminders and not notices else 1)
    def update_countdowns(self, now, force=False):
        if self.exiting:
            return
        second = now.replace(microsecond=0)
        if not force and self.last_countdown_update == second:
            return
        try:
            events = self.store.active_countdowns(now)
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
        except sqlite3.Error:
            logging.exception("Could not load active countdowns")
            return
        events[0:0] = self.widgets.overlay_cards(now)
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

    def notify(self, title, message, page=1):
        self.notification_page = page
        tray_available = self.tray.isVisible() and self.tray.isSystemTrayAvailable() and self.tray.supportsMessages()
        if tray_available:
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10000)
            logging.info("Submitted a Windows notification")
        if not tray_available or self.app_reminder_action.isChecked():
            if self.reminder_popup is None:
                self.reminder_popup = QMessageBox()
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
            popup.raise_()
