from datetime import datetime, timedelta
from math import ceil

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QBoxLayout, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .theme_engine import course_attendance_text, phrasing, theme_colors
from .theme_engine import DAY_PREFIX, day_caption
from .theme_engine import event_countdown_text
from .event_options import route_url, valid_link
from .interface_copy import rephrase_widgets
from .pomodoro import POMODORO_CARD_ID, PomodoroProgress, PomodoroTotals, time_display
from .quota import QUOTA_LEVEL_COLORS, QUOTA_NOT_STARTED, quota_level, quota_percent
from .todo_panel import TodoOverlayList
from .timeline_dialog import TimelineView
from .typography import DEFAULT_FONT_SIZE, scaled_size

URGENT_SECONDS = 60
EDGE_MARGIN = 14
COURSE_COUNTDOWN_ID = "courses"
SLEEP_CARD_ID = "sleep-routine"
QUOTA_CARD_ID = "agent-quota"
TODO_CARD_ID = "todo-list"
TIMELINE_CARD_ID = "timeline"


def is_quota_card(card_id):
    return card_id == QUOTA_CARD_ID or card_id.startswith(QUOTA_CARD_ID + ":")


def countdown_sort_key(event):
    return event.get("sort_due", event["due"]) or datetime.max.isoformat()


def seconds_left(now, target):
    return max(0, ceil((target - now).total_seconds()))


def duration_text(seconds):
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds_part = divmod(rest, 60)
    clock = f"{hours:02d}:{minutes:02d}:{seconds_part:02d}"
    return f"{days} 天 {clock}" if days else clock


def remaining_text(now, target, limit=URGENT_SECONDS):
    seconds = seconds_left(now, target)
    return duration_text(seconds), 0 < seconds <= limit


def course_details(event):
    details = [f"{label} {event[key]}" for key, label in (("room", "教室"), ("teacher", "教师"), ("location", "地点"))
               if event.get(key)]
    if event.get("attendance_label"):
        details.append(event["attendance_label"])
    if event.get("kind_label"):
        details.insert(0, event["kind_label"])
    return " · ".join(details)


class DeadlineProgress(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 3)
        layout.setSpacing(2)
        labels = QHBoxLayout()
        self.remaining = QLabel(objectName="timing")
        self.total = QLabel(objectName="timing")
        for label in (self.remaining, self.total):
            label.setProperty("fontRole", "countdownDate")
        labels.addWidget(self.remaining)
        labels.addStretch()
        labels.addWidget(self.total)
        layout.addLayout(labels)
        self.bar = QProgressBar(textVisible=False)
        self.bar.setAccessibleName("变色区间剩余时间")
        self.bar.setFixedHeight(5)
        layout.addWidget(self.bar)
        self.color = None
        self.hide()

    def update_time(self, remaining, total, color, *, show_zero=False):
        active = bool(color and remaining <= total and (remaining > 0 or show_zero))
        self.setVisible(active)
        if not active:
            return
        self.remaining.setText(duration_text(remaining))
        self.total.setText(duration_text(total))
        maximum = min(total, 2_147_483_647)
        value = remaining if maximum == total else round(remaining * maximum / total)
        self.bar.setRange(0, maximum)
        self.bar.setValue(value)
        if color != self.color:
            self.bar.setStyleSheet(
                "QProgressBar {background: palette(mid); border: 0; border-radius: 2px;}"
                f"QProgressBar::chunk {{background: {color}; border-radius: 2px;}}"
            )
            self.color = color


class QuotaRing(QWidget):
    def __init__(self, label):
        super().__init__()
        self.value = None
        self.setAccessibleName(f"{label}剩余额度未知")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(label, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()
        layout.addWidget(self.label)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_colors(theme_colors("blue", False))

    def set_colors(self, colors):
        self.track = QColor(colors["border"])
        self.ink = QColor(colors["text"])
        self.label.setStyleSheet(f"color: {colors['text']};")
        self.update()

    def sizeHint(self):
        side = max(56, self.fontMetrics().horizontalAdvance("99.99%") + 18)
        return QSize(side, side + self.label.sizeHint().height())

    def set_remaining(self, value):
        if value != self.value:
            self.value = value
            self.setAccessibleName(f"{self.label.text()}剩余 {quota_percent(value)}" if value is not None
                                   else f"{self.label.text()}剩余额度未知")
            self.setToolTip(self.accessibleName())
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height() - self.label.height())
        bounds = QRectF((self.width() - side) / 2 + 4, 4, side - 8, side - 8)
        painter.setPen(QPen(self.track, 5))
        painter.drawEllipse(bounds)
        if self.value:
            painter.setPen(QPen(QColor(QUOTA_LEVEL_COLORS[quota_level(self.value)]), 5, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap))
            painter.drawArc(bounds, 90 * 16, round(-360 * 16 * self.value / 100))
        painter.setPen(self.ink)
        percent = "—" if self.value is None else quota_percent(self.value)
        width = painter.fontMetrics().horizontalAdvance(percent)
        if width > bounds.width() - 8:
            font = painter.font()
            font.setPixelSize(max(1, int(painter.fontInfo().pixelSize() * (bounds.width() - 8) / width)))
            painter.setFont(font)
        painter.drawText(bounds, Qt.AlignmentFlag.AlignCenter, percent)


class QuotaRings(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(12)
        self.rings = {label: QuotaRing(label) for label in ("5 小时", "每周")}
        layout.addStretch()
        for ring in self.rings.values():
            layout.addWidget(ring)
        layout.addStretch()
        self.update_values({})

    def update_values(self, values):
        for label, ring in self.rings.items():
            value = values.get(label)
            ring.set_remaining(value)
            # A real window at 0% or still unstarted still has a valid percentage.
            ring.setVisible(value is not None)
        self.setVisible(any(ring.value is not None for ring in self.rings.values()))

    def set_colors(self, colors):
        for ring in self.rings.values():
            ring.set_colors(colors)


class SleepCourseTable(QTableWidget):
    def __init__(self):
        super().__init__(0, 3)
        self.setAccessibleName("作息课表")
        self.setHorizontalHeaderLabels(("时间", "课程 / 教室 / 教师", "到课类型"))
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        self.lessons = ()

    def set_lessons(self, lessons):
        if lessons != self.lessons:
            self.lessons = lessons
            self.setRowCount(len(lessons))
            for row, (clock, name, room, teacher, attendance) in enumerate(lessons):
                time_item = QTableWidgetItem(clock.replace("–", "\n– "))
                time_item.setToolTip(clock)
                time_item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                details = " · ".join(filter(None, (room, teacher)))
                course_item = QTableWidgetItem("\n".join(filter(None, (name, details))))
                course_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                course_item.setToolTip(course_item.text())
                self.setItem(row, 0, time_item)
                self.setItem(row, 1, course_item)
                attendance_item = QTableWidgetItem(attendance)
                attendance_item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                self.setItem(row, 2, attendance_item)

    def fit_height(self):
        line = self.fontMetrics().lineSpacing()
        self.verticalHeader().setDefaultSectionSize(3 * line + 6)
        self.setFixedHeight(self.horizontalHeader().sizeHint().height()
                            + min(3, self.rowCount()) * self.verticalHeader().defaultSectionSize()
                            + 2 * self.frameWidth())


class CountdownCard(QFrame):
    study_link_requested = Signal()
    notice_requested = Signal(str, str)
    def __init__(self, event, now, finish, copy_text, tone, refresh_quota, pomodoro_action=None, *,
                 colors=None, show_current_time=True, open_todo=None):
        super().__init__()
        self.setObjectName("countdownCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 9)
        layout.setSpacing(2)
        self.title = QLabel(textFormat=Qt.TextFormat.PlainText, objectName="countdownCardTitle")
        self.title.setProperty("tone_dynamic", True)
        self.title.setWordWrap(True)
        self.remaining = QLabel(objectName="remaining", wordWrap=True)
        self.progress = DeadlineProgress()
        self.current = QLabel(objectName="timing")
        self.target = QLabel(objectName="timing")
        self.current.setProperty("fontRole", "countdownDate")
        self.target.setProperty("fontRole", "countdownDate")
        self.details = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
        self.quota_countdown = QuotaCountdownDisplay()
        self.quota_rings = QuotaRings()
        card_id = event["id"]
        for label in (self.title, self.remaining, self.progress, self.current, self.target):
            if label is self.remaining and card_id == POMODORO_CARD_ID:
                timing = QHBoxLayout()
                self.pomodoro_end = QLabel(wordWrap=True, objectName="timing")
                self.pomodoro_end.setProperty("tone_dynamic", True)
                timing.addWidget(label)
                timing.addWidget(self.pomodoro_end, 1)
                layout.addLayout(timing)
            else:
                layout.addWidget(label)
        layout.addWidget(self.details)
        layout.addWidget(self.quota_rings)
        layout.addWidget(self.quota_countdown)
        if is_quota_card(card_id):
            self.balance_display = BalanceDisplay()
            layout.addWidget(self.balance_display)
        self.departure_value = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="departureDigits")
        layout.addWidget(self.departure_value)
        self.departure_value.hide()
        self.next_course = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        layout.addWidget(self.next_course)
        self.other_progress = DeadlineProgress()
        layout.addWidget(self.other_progress)
        self.other_note = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
        layout.addWidget(self.other_note)
        self.note = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
        layout.insertWidget(layout.indexOf(self.next_course), self.note)
        if card_id == SLEEP_CARD_ID:
            self.sleep_heading = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
            self.sleep_course_list = SleepCourseTable()
            self.sleep_course_note = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
            for widget in (self.sleep_heading, self.sleep_course_list, self.sleep_course_note):
                widget.setProperty("tone_dynamic", True)
                layout.addWidget(widget)
        self.todo_preview = None
        self.timeline = None
        if card_id == TODO_CARD_ID:
            self.todo_preview = TodoOverlayList()
            self.todo_preview.setFrameShape(QFrame.Shape.NoFrame)
            layout.addWidget(self.todo_preview)
        if card_id == TIMELINE_CARD_ID:
            self.timeline = TimelineView(compact=True)
            layout.addWidget(self.timeline)
            self.timeline_open_button = QPushButton("打开时间轴")
            reset = QPushButton("恢复定位")
            reset.clicked.connect(self.timeline.restore_position)
            controls = QHBoxLayout()
            controls.addStretch()
            controls.addWidget(reset)
            controls.addWidget(self.timeline_open_button)
            layout.addLayout(controls)
        kind = QUOTA_CARD_ID if is_quota_card(card_id) else card_id
        self.close_button = QPushButton("从浮窗移除" if card_id.startswith(DAY_PREFIX) else
                                       {SLEEP_CARD_ID: "隐藏本次作息倒计时", QUOTA_CARD_ID: "隐藏额度浮窗",
                                        TIMELINE_CARD_ID: "隐藏时间轴"}
                                       .get(kind, "关闭此倒计时"))
        self.close_button.setToolTip({
            COURSE_COUNTDOWN_ID: "可从右键菜单重新打开课程倒计时",
            SLEEP_CARD_ID: "睡前提醒仍会按设置发送",
            QUOTA_CARD_ID: "可在「设置 → 小部件」重新显示额度",
            TIMELINE_CARD_ID: "可在「设置 → 倒计时」重新显示时间轴",
        }.get(kind, "将任务标记为已完成并停止后续提醒"))
        if card_id.startswith(DAY_PREFIX):
            self.close_button.setToolTip("可在编辑倒数日时重新启用右下角显示")
        if card_id == TODO_CARD_ID:
            self.close_button.setProperty("tone_dynamic", True)
            self.close_button.setToolTip("")
        self.close_button.clicked.connect(lambda: finish(
            self.record["id"], self.record.get("completion_due", self.record["due"])))
        self.link_button = QPushButton("打开链接")
        self.link_button.clicked.connect(self.open_link)
        self.route_button = QPushButton("规划路线")
        self.route_button.setToolTip("在百度地图中搜索事件地点")
        self.route_button.clicked.connect(self.open_route)
        self.quota_refresh_button = QPushButton("立即刷新")
        if is_quota_card(card_id):
            provider = event["quota_provider"]
            self.quota_refresh_button.clicked.connect(lambda: refresh_quota(provider))
        self.pomodoro_controls = None
        if card_id == POMODORO_CARD_ID:
            self.pomodoro_progress = PomodoroProgress()
            layout.insertWidget(layout.indexOf(self.current), self.pomodoro_progress)
            self.pomodoro_totals = PomodoroTotals()
            layout.addWidget(self.pomodoro_totals)
            self.pomodoro_study = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
            self.pomodoro_study_button = QPushButton("查看备考待办")
            self.pomodoro_study_button.clicked.connect(lambda: open_todo(self.record["pomodoro_study_id"]))
            layout.addWidget(self.pomodoro_study)
            self.pomodoro_link_button = QPushButton("关联任务…")
            self.pomodoro_link_button.clicked.connect(self.study_link_requested)
            study_actions = QHBoxLayout()
            study_actions.addStretch()
            study_actions.addWidget(self.pomodoro_study_button)
            study_actions.addWidget(self.pomodoro_link_button)
            layout.addLayout(study_actions)
            self.close_button.setToolTip("")
            self.close_button.setProperty("tone_dynamic", True)
            self.pomodoro_controls = QWidget()
            row = QHBoxLayout(self.pomodoro_controls)
            row.setContentsMargins(0, 0, 0, 0)
            self.pomodoro_minutes = QSpinBox(minimum=1, maximum=180, suffix=" min")
            self.pomodoro_value = None
            self.pomodoro_toggle = QPushButton()
            self.pomodoro_toggle.setProperty("tone_dynamic", True)
            self.pomodoro_toggle.clicked.connect(lambda: pomodoro_action(
                self.record["pomodoro_phase"], self.record["pomodoro_state"], self.pomodoro_minutes.value()))
            row.addWidget(self.pomodoro_minutes, 1)
            row.addWidget(self.pomodoro_toggle)
            row.addWidget(self.close_button)
            layout.addWidget(self.pomodoro_controls)
        layout.addWidget(self.link_button, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.route_button, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.quota_refresh_button, alignment=Qt.AlignmentFlag.AlignRight)
        if self.pomodoro_controls is None:
            layout.addWidget(self.close_button, alignment=Qt.AlignmentFlag.AlignRight)
        self.copy_text = copy_text
        self.tone = tone
        self.set_colors(colors or theme_colors("blue", False))
        rephrase_widgets(self, tone)
        self.update_clock(event, now, show_current_time=show_current_time)

    def set_colors(self, colors):
        self.colors = colors
        self.quota_rings.set_colors(colors)
        self.quota_countdown.set_colors(colors)
        if self.pomodoro_controls is not None:
            self.pomodoro_progress.set_colors(colors)
            self.pomodoro_totals.set_colors(colors)
        if self.todo_preview is not None:
            palette = self.todo_preview.palette()
            palette.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
            palette.setColor(QPalette.ColorRole.Base, QColor(colors["bg"]))
            self.todo_preview.setPalette(palette)
        editor = getattr(self, "sleep_course_list", None)
        if editor is not None:
            palette = editor.palette()
            palette.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
            palette.setColor(QPalette.ColorRole.Base, QColor(colors["bg"]))
            editor.setPalette(palette)
            editor.setStyleSheet(f"""
                QTableWidget {{ color: {colors['text']}; background: {colors['bg']};
                               alternate-background-color: {colors['alt']}; gridline-color: {colors['border']}; }}
                QHeaderView::section {{ color: {colors['text']}; background: {colors['alt']}; padding: 3px; }}
                QScrollBar:vertical {{ background: {colors['alt']}; width: 9px; margin: 0; }}
                QScrollBar::handle:vertical {{
                    background: {colors['muted']}; border-radius: 3px; min-height: 18px;
                }}
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
            """)

    def update_clock(self, event, now, *, show_current_time=True):
        self.record = event
        self.now = now
        self.departure_value.hide()
        phase = event.get("event_phase")
        prefix = {"start": "距开始 · ", "end": "距结束 · "}.get(phase, "")
        self.title.setText(prefix + event["name"])
        self.link_button.setVisible(valid_link(event.get("url", "")))
        self.route_button.setVisible(bool(route_url(event)))
        self.quota_refresh_button.setVisible(is_quota_card(event["id"]))
        self.quota_refresh_button.setEnabled(not event.get("quota_pending", False))
        if self.pomodoro_controls is not None:
            self.update_pomodoro(event)
            return
        if self.todo_preview is not None:
            self.update_todo_preview(event["todo_rows"])
            return
        if self.timeline is not None:
            self.update_timeline(event)
            return
        if is_quota_card(event["id"]):
            for label in (self.remaining, self.current, self.target, self.next_course, self.other_note, self.details,
                          self.progress, self.other_progress):
                label.hide()
            self.balance_display.display(event.get("balance_display"))
            self.note.setText(event["quota_text"])
            self.note.show()
            self.quota_countdown.update_rows(event["quota_countdown"], event["quota_green"],
                                             event.get("quota_periods", ()))
            self.quota_rings.update_values(event["quota_remaining"] if event.get("show_rings", True) else {})
            return
        self.quota_countdown.hide()
        self.quota_rings.hide()
        if "day_delta" in event:
            days = event["day_delta"]
            label = f"还有 {days} 天" if days > 0 else f"已过 {-days} 天" if days < 0 else "就是今天"
            color = "#ffb57b" if days < 0 else "#85cefa" if 0 < days < event["day_threshold"] else "#ffffff"
            self.remaining.setText(label)
            self.remaining.setStyleSheet(f"color: {color}; background: #242936; border-radius: 5px; padding: 2px 6px;")
            self.target.setText(f"日期  {event['day_date']}")
            self.note.setText(day_caption(self.tone))
            for label in (self.progress, self.current, self.details, self.next_course, self.other_note, self.other_progress):
                label.hide()
            return
        target = datetime.fromisoformat(event["due"])
        display, color, note = self.clock_style(event, now, target)
        self.remaining.setText(display)
        self.remaining.setStyleSheet(f"color: {color};" if color else "")
        total = event.get("color_seconds", URGENT_SECONDS)
        progress_color = color
        if "interval_start" in event:
            total = seconds_left(datetime.fromisoformat(event["interval_start"]), target)
            progress_color = color or self.colors["muted"]
        self.progress.update_time(seconds_left(now, target), total, progress_color)
        self.current.setText(self.copy_text("clock_now", clock=f"{now:%m-%d %H:%M:%S}"))
        self.current.setVisible(show_current_time)
        self.target.setText(f"{'结束' if phase == 'end' else '开始'}时间  {target:%m-%d %H:%M:%S}" if phase
                            else self.copy_text("clock_due", clock=f"{target:%m-%d %H:%M:%S}"))
        self.note.setText(note)
        self.note.setVisible(bool(note))
        if event["id"] == SLEEP_CARD_ID:
            self.update_sleep_schedule(event.get("sleep_schedule"))
        details = course_details(event)
        self.details.setText(details)
        self.details.setVisible(bool(details))
        other = event.get("other_course")
        self.next_course.setVisible(other is not None)
        self.other_note.hide()
        self.other_progress.hide()
        if event.get("travel_minutes") and phase != "end":
            departure = target - timedelta(minutes=event["travel_minutes"])
            left = seconds_left(now, departure)
            self.departure_value.setText(f"距出发 {duration_text(left)}" if left else "已到出发时间")
            self.departure_value.setStyleSheet("color: #e9474b;" if color else "")
            self.departure_value.show()
            self.next_course.setText(f"出发时间  {departure:%Y-%m-%d %H:%M:%S}")
            self.next_course.setStyleSheet("")
            self.next_course.show()
            buffer = event.get("color_seconds", URGENT_SECONDS) - 60 * event["travel_minutes"]
            total = max(1, buffer)
            if color:
                self.other_progress.update_time(left, total, "#ef5965", show_zero=True)
        if other:
            next_target = datetime.fromisoformat(other["due"])
            clock, color, note = self.clock_style(other, now, next_target)
            lines = [other["name"], f"{clock}  ·  {next_target:%m-%d %H:%M:%S}", course_details(other)]
            self.next_course.setText("\n".join(filter(None, lines)))
            self.next_course.setStyleSheet(f"color: {color};" if color else "")
            self.other_progress.update_time(seconds_left(now, next_target), other.get("color_seconds", URGENT_SECONDS),
                                            color)
            self.other_note.setText(note)
            self.other_note.setVisible(bool(note))

    def update_todo_preview(self, rows):
        for widget in (self.remaining, self.current, self.target, self.next_course, self.other_note,
                       self.details, self.progress, self.other_progress, self.quota_countdown, self.quota_rings):
            widget.hide()
        self.todo_preview.setAccessibleName(self.title.text())
        self.close_button.setText(self.copy_text("todo.hide_overlay"))
        self.note.setVisible(not rows)
        if not rows:
            self.note.setText(self.copy_text("todo.empty"))
        self.todo_preview.setVisible(bool(rows))
        self.todo_preview.update_rows(rows)

    def update_timeline(self, event):
        for widget in (self.remaining, self.current, self.target, self.next_course, self.other_note,
                       self.details, self.progress, self.other_progress, self.quota_countdown, self.quota_rings):
            widget.hide()
        start, end = event["timeline_start"], event["timeline_end"]
        fmt = "%H:%M" if start.date() == end.date() else "%m-%d %H:%M"
        hint = f"{start.strftime(fmt)} – {end.strftime(fmt)}"
        if event["timeline_dense"]:
            hint += "\n高频重复事件已截断"
        elif not event["timeline_entries"]:
            hint += "\n这段时间没有日程"
        self.note.setText(hint)
        self.note.show()

    def size_contents(self, width):
        if self.timeline is not None:
            event = self.record
            self.timeline.set_now_position(event["timeline_now_position"])
            self.timeline.render_schedule(event["timeline_entries"], event["timeline_start"], event["timeline_end"],
                                          self.colors, self.now, width=max(1, width - 24))
        if hasattr(self, "sleep_course_list") and not self.sleep_course_list.isHidden():
            self.sleep_course_list.fit_height()

    def update_sleep_schedule(self, schedule):
        if not schedule:
            for widget in (self.sleep_heading, self.sleep_course_list, self.sleep_course_note):
                widget.hide()
            return
        heading, note, lessons = schedule
        self.sleep_heading.setText(heading)
        self.sleep_heading.show()
        self.sleep_course_note.setText(note)
        self.sleep_course_note.setVisible(bool(note))
        self.sleep_course_list.setVisible(bool(lessons))
        self.sleep_course_list.set_lessons(lessons)

    def update_pomodoro(self, event):
        for widget in (self.current, self.target, self.details, self.next_course, self.other_note,
                       self.progress, self.other_progress, self.quota_countdown, self.quota_rings):
            widget.hide()
        summary = event.get("pomodoro_summary")
        showing_summary = summary is not None
        linked = bool(event.get("pomodoro_study_id"))
        title = event.get("pomodoro_study_title", "")
        self.pomodoro_study.setVisible(bool(title))
        self.pomodoro_study_button.setVisible(linked)
        self.pomodoro_link_button.setVisible(event.get("pomodoro_phase") == "focus")
        self.pomodoro_link_button.setText("更改关联…" if title else "关联任务…")
        self.pomodoro_study.setText(title)
        self.pomodoro_totals.setVisible(showing_summary)
        for widget in (self.pomodoro_progress, self.pomodoro_controls, self.remaining, self.note):
            widget.setVisible(not showing_summary)
        if showing_summary:
            self.pomodoro_end.hide()
            self.pomodoro_totals.update_totals(summary, self.tone)
            return
        phase, state = event["pomodoro_phase"], event["pomodoro_state"]
        shade = self.colors["pomodoro"][phase]
        phase_text = self.copy_text(f"pomodoro.{phase}")
        self.title.setText(f"{event['name']} · {phase_text}")
        self.remaining.setText(time_display(event["pomodoro_seconds"]))
        style = f"color: {shade['text']}; background: {shade['bg']}; border-radius: 5px; padding: 2px 6px;"
        if self.remaining.styleSheet() != style:
            self.remaining.setStyleSheet(style)
        end = event["pomodoro_end"]
        self.pomodoro_end.setText(self.copy_text("pomodoro.end_time", phase=phase_text, clock=end) if end else
                                  self.copy_text("pomodoro.paused") if state == "resume" else "")
        self.pomodoro_end.setVisible(bool(self.pomodoro_end.text()))
        self.pomodoro_progress.update_progress(phase, event["pomodoro_seconds"], event["pomodoro_total"],
                                               event["pomodoro_progress_mode"])
        note_key = f"{phase}_note" if state != "start" else ("break_done" if phase == "focus" else "focus_done")
        self.note.setText(self.copy_text(f"pomodoro.{note_key}"))
        preset = phase, state, event["pomodoro_minutes"]
        if preset != self.pomodoro_value:
            self.pomodoro_value = preset
            self.pomodoro_minutes.setValue(event["pomodoro_minutes"])
        self.pomodoro_minutes.setAccessibleName(phase_text)
        self.pomodoro_minutes.setVisible(state == "start")
        self.pomodoro_toggle.setText(self.copy_text(f"pomodoro.{state}"))
        self.close_button.setText(self.copy_text("pomodoro.stop"))

    def clock_style(self, event, now, target):
        phase = event.get("phase")
        display, urgent = remaining_text(now, target, event.get("color_seconds", URGENT_SECONDS))
        if phase:
            color = event.get("end_color", "#176497") if phase == "end" else "#e9474b"
            note = course_attendance_text(self.tone, phase, event.get("attendance"))
            if urgent:
                note += "\n" + self.copy_text(f"course_{phase}_urgent")
            return display, color if urgent else "", note
        ending = event.get("event_phase") == "end"
        color = event["end_color"] if ending else "#e9474b"
        if "kind" in event:
            note = event_countdown_text(self.tone, event["kind"], ending=ending, urgent=urgent)
        else:
            note = event.get("note") or self.copy_text("countdown_urgent" if urgent else "countdown_note")
        return display, color if urgent else "", note

    def open_link(self):
        url = self.record.get("url", "")
        if valid_link(url) and not QDesktopServices.openUrl(QUrl(url)):
            self.notice_requested.emit("打开链接失败", "无法通过默认浏览器打开此链接。")

    def open_route(self):
        url = route_url(self.record)
        if url and not QDesktopServices.openUrl(QUrl(url)):
            self.notice_requested.emit("打开地图失败", "无法通过默认浏览器打开百度地图。")


class BalanceDisplay(QWidget):
    """Shared by the widget page and the floating quota card."""
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.amount = QLabel(objectName="quotaDigits", wordWrap=True)
        self.funds = QProgressBar(minimum=0, maximum=10000, textVisible=False)
        self.funds.setFixedHeight(6)
        self.funds.setAccessibleName("人民币余额占提醒阈值比例")
        self.phase = QLabel(objectName="quotaDigits")
        self.comment = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.comment.setProperty("tone_dynamic", True)
        self.next_phase = QLabel(wordWrap=True)
        self.clock = QLabel(objectName="quotaDigits")
        self.progress = DeadlineProgress()
        for widget in (self.amount, self.funds, self.phase, self.comment, self.next_phase, self.clock, self.progress):
            layout.addWidget(widget)
        self.hide()

    @staticmethod
    def tint(label, color):
        style = f"color: {color};" if color else ""
        if label.styleSheet() != style:
            label.setStyleSheet(style)

    def display(self, state):
        self.setVisible(bool(state))
        if not state:
            return
        low = state["funds"]
        self.amount.setText(state["amount"])
        self.amount.setVisible(bool(state["amount"]))
        self.tint(self.amount, state["red"] if low is not None else "")
        self.funds.setVisible(low is not None)
        if low is not None:
            self.funds.setValue(low)
            self.funds.setToolTip(state["limit"])
            style = ("QProgressBar {background: palette(mid); border: none; border-radius: 3px;}"
                     "QProgressBar::chunk {background: " + state["red"] + "; border-radius: 3px;}")
            if self.funds.styleSheet() != style:
                self.funds.setStyleSheet(style)
        self.phase.setText(state["current"])
        current = state["orange"] if state["peak"] else state["green"]
        following = state["green"] if state["peak"] else state["orange"]
        self.tint(self.phase, current)
        self.comment.setText(state["note"])
        self.tint(self.comment, current)
        self.next_phase.setText(f'{state["until"]} 转入{state["following"]}')
        self.tint(self.next_phase, following)
        self.next_phase.setVisible(state["show_clock"])
        self.clock.setVisible(state["show_clock"])
        self.clock.setText(duration_text(state["remaining"]))
        color = following if state["advance"] else current
        self.tint(self.clock, color)
        for label in (self.progress.remaining, self.progress.total):
            self.tint(label, color)
        self.progress.update_time(state["remaining"], state["total"], color if state["show_clock"] else "")


class QuotaCycleBar(QProgressBar):
    """A constant-scale clock. The green warning has its own, much shorter scale."""

    def __init__(self, colors):
        super().__init__(textVisible=False)
        self.setFixedHeight(5)
        self.set_colors(colors)
        self.hide()

    def set_colors(self, colors):
        self.setStyleSheet(
            "QProgressBar {background: " + colors["border"] + "; border: 0; border-radius: 2px;}"
            "QProgressBar::chunk {background: " + colors["accent"] + "; border-radius: 2px;}"
        )

    def display(self, label, remaining, period, status):
        # Unknown length, stale reset or a clock beyond the advertised cycle.
        if not 0 <= remaining <= period <= 2_147_483_647 or not period or status == "等待刷新":
            self.hide()
            return
        self.setRange(0, period)
        self.setValue(remaining)
        detail = status or f"剩余 {duration_text(remaining)}（{quota_percent(100 * remaining / period)}）"
        self.setToolTip(f"{label}完整重置周期 {duration_text(period)} · {detail}")
        self.setAccessibleName(self.toolTip())
        self.show()


class QuotaCountdownDisplay(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(2)

        self.colors = theme_colors("blue", False)

    def set_colors(self, colors):
        self.colors = colors
        for _, _, _, cycle in self.rows:
            cycle.set_colors(colors)

    def update_rows(self, clocks, green, periods=()):
        while len(self.rows) > len(clocks):
            for label in self.rows.pop():
                self.layout().removeWidget(label)
                label.hide()
                label.deleteLater()
        while len(self.rows) < len(clocks):
            heading = QLabel(textFormat=Qt.TextFormat.PlainText)
            heading.setWordWrap(True)
            digits = QLabel(textFormat=Qt.TextFormat.PlainText, objectName="quotaDigits")
            for label in (heading, digits):
                label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            progress = DeadlineProgress()
            cycle = QuotaCycleBar(self.colors)
            self.rows.append((heading, digits, progress, cycle))
            self.layout().addWidget(heading)
            self.layout().addWidget(digits)
            self.layout().addWidget(cycle)
            self.layout().addWidget(progress)
        for i, (label, remaining, total, reset_status) in enumerate(clocks):
            heading, digits, progress, cycle = self.rows[i]
            color = green if 0 < remaining <= total else ""
            status = QUOTA_NOT_STARTED if reset_status == QUOTA_NOT_STARTED else "等待刷新" if reset_status else ""
            heading.setText(f"{label}重置倒计时" + (f" · {status}" if status else ""))
            digits.setText(duration_text(remaining))
            style = f"color: {color};" if color else ""
            if style != digits.styleSheet():
                digits.setStyleSheet(style)
            cycle.display(label, remaining, periods[i] if i < len(periods) else 0, status)
            progress.update_time(remaining, total, color)
        self.setVisible(bool(clocks))


class ElidedHeading(QLabel):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width()))


class CountdownHeader(QFrame):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().drag_offset = event.globalPosition().toPoint() - self.window().pos()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.window().drag_offset is not None:
            self.window().move(event.globalPosition().toPoint() - self.window().drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window().drag_offset is not None:
            self.window().finish_drag()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class CountdownSelector(QComboBox):
    popup_opened = Signal()

    def showPopup(self):
        popup = self.view().window()
        if popup is not self.window():
            popup.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        super().showPopup()
        if self.visible_popup():
            if self.window().topmost_mode == "full":
                popup.raise_()
            self.popup_opened.emit()

    def visible_popup(self):
        popup = self.view().window()
        return popup if popup is not self.window() and popup.isWindow() and popup.isVisible() else None


class CountdownOverlay(QWidget):
    complete = Signal(str, str)
    refresh_quota = Signal(str)
    timeline_open_requested = Signal()
    pomodoro_action = Signal(str, str, int)
    todo_checked = Signal(str, bool)
    todo_activated = Signal(str)
    timeline_activated = Signal(object)
    pomodoro_todo_requested = Signal(str)
    pomodoro_link_requested = Signal()
    notice_requested = Signal(str, str)
    availability_changed = Signal(bool)
    shown = Signal()
    geometry_changed = Signal()

    def __init__(self, settings):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("CampusWidgets 倒计时")
        self.settings = settings
        self.topmost_mode = "normal" if settings.value("countdown_topmost_mode") == "normal" else "full"
        self.mode = settings.value("countdown_mode", "switch", type=str)
        self.corner = settings.value("countdown_corner", "bottom_right", type=str)
        self.wheel_delta = 0
        self.move_range = settings.value("countdown_move_range", False, type=bool)
        self.show_current_time = settings.value("countdown_show_current_time", True, type=bool)
        self.range_start = 0
        self.custom_anchor = settings.value("countdown_anchor")
        self.legacy_position = settings.value("countdown_position")
        self.drag_offset = None
        self.minimized = False
        self.fullscreen_hidden = False
        self.fullscreen_was_visible = False
        self.fullscreen_deferred_ids = set()
        self.events = []
        self.now = datetime.now()
        self.order = []
        self.cards = {}
        self.probe = None
        self.tone = "default"
        self.colors = theme_colors("blue", False)
        self.font_size = DEFAULT_FONT_SIZE
        self.copy_text = lambda key, **values: phrasing("default", key, **values)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(5)
        header = CountdownHeader(objectName="countdownHeader")
        self.header = header
        header.setCursor(Qt.CursorShape.SizeAllCursor)
        controls = QHBoxLayout(header)
        controls.setContentsMargins(7, 5, 7, 5)
        self.heading = ElidedHeading("倒计时")
        self.heading.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.heading.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        controls.addWidget(self.heading, 1)
        self.selector = CountdownSelector()
        self.selector.setAccessibleName("选择倒计时")
        self.selector.setMinimumContentsLength(6)
        self.selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.selector.currentIndexChanged.connect(lambda: self.render())
        controls.addWidget(self.selector, 1)
        self.previous_button = QPushButton("‹")
        self.next_button = QPushButton("›")
        for button, offset, label in ((self.previous_button, -1, "显示更早的倒计时"),
                                      (self.next_button, 1, "显示更晚的倒计时")):
            button.setFixedWidth(26)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(lambda _, offset=offset: self.shift_range(offset))
            controls.addWidget(button)
        restore = QPushButton("还原")
        restore.clicked.connect(self.restore_position)
        controls.addWidget(restore)
        self.minimize_button = QPushButton("−")
        self.minimize_button.setFixedWidth(29)
        self.minimize_button.setAccessibleName("最小化倒计时")
        self.minimize_button.setToolTip("最小化倒计时，可从托盘或主窗口右键恢复")
        self.minimize_button.clicked.connect(self.minimize)
        controls.addWidget(self.minimize_button)
        outer.addWidget(header)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.body = QWidget()
        self.body.setObjectName("countdownBody")
        self.cards_layout = QHBoxLayout(self.body)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(5)
        self.scroll.setWidget(self.body)
        outer.addWidget(self.scroll)
        # Intercept wheel events locally, without routing every application event through Python.
        self.header.installEventFilter(self)
        self.scroll.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Wheel and self.move_range and self.mode != "switch"
                and isinstance(watched, QWidget) and watched.window() is self and self.isVisible()):
            delta = event.angleDelta().y()
            button = self.next_button if delta < 0 else self.previous_button
            if delta and button.isVisible() and button.isEnabled():
                if self.wheel_delta * delta < 0:
                    self.wheel_delta = 0
                self.wheel_delta += delta
                if abs(self.wheel_delta) >= 120:
                    self.wheel_delta = 0
                    self.shift_range(1 if delta < 0 else -1)
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def set_theme(self, colors, copy_text, tone):
        self.colors = colors
        self.copy_text = copy_text
        self.tone = tone
        existing = list(self.cards.values())
        if self.probe:
            existing.append(self.probe)
        for card in existing:
            card.tone = tone
            card.copy_text = copy_text
            card.set_colors(colors)
        background, foreground, muted, border, accent = (colors[key] for key in (
            "bg", "text", "muted", "border", "accent"
        ))
        self.setStyleSheet(f"""
            QScrollArea, QWidget#countdownBody {{ background: transparent; }}
            QFrame#countdownCard, QFrame#countdownHeader {{
                background: {background}; border: 1px solid {border}; border-radius: 10px;
            }}
            QLabel {{ color: {foreground}; }}
            QLabel#timing {{ color: {muted}; }}
            QPushButton, QComboBox {{
                color: {foreground}; background: {background}; border: 1px solid {border};
                border-radius: 5px; padding: 3px 6px;
            }}
            QPushButton:hover, QComboBox:hover {{ border-color: {accent}; color: {accent}; }}
        """)
        self.render()

    def set_font_size(self, font_size):
        self.font_size = font_size
        self.minimize_button.setFixedWidth(scaled_size(29, font_size))
        self.previous_button.setFixedWidth(scaled_size(26, font_size))
        self.next_button.setFixedWidth(scaled_size(26, font_size))
        self.render()

    def moveEvent(self, event):
        super().moveEvent(event)
        self.geometry_changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.geometry_changed.emit()

    def update_events(self, events, now):
        if not self.fullscreen_hidden and self.fullscreen_deferred_ids:
            if not events or any(event["id"] not in self.fullscreen_deferred_ids for event in events):
                self.fullscreen_deferred_ids.clear()
        was_active = bool(self.events)
        anchor = self.events[self.range_start]["id"] if 0 < self.range_start < len(self.events) else None
        old_pomodoro = next((event for event in self.events if event["id"] == POMODORO_CARD_ID), None)
        new_pomodoro = next((event for event in events if event["id"] == POMODORO_CARD_ID), None)
        pomodoro_added = new_pomodoro is not None and (
            old_pomodoro is None or ("pomodoro_summary" in new_pomodoro and "pomodoro_summary" not in old_pomodoro))
        self.events, self.now = sorted(events, key=countdown_sort_key), now
        if anchor is not None:
            self.range_start = next((index for index, event in enumerate(self.events) if event["id"] == anchor),
                                    min(self.range_start, max(0, len(self.events) - 1)))
        if was_active != bool(events):
            self.availability_changed.emit(bool(events))
        if not events:
            if was_active and not self.fullscreen_hidden:
                self.minimized = False
            self.range_start = 0
        entries = [(event["id"], event.get("selector_name", event["name"])) for event in self.events]
        if entries != [(self.selector.itemData(i), self.selector.itemText(i)) for i in range(self.selector.count())]:
            selected = POMODORO_CARD_ID if pomodoro_added else self.selector.currentData()
            self.selector.blockSignals(True)
            self.selector.clear()
            for event_id, name in entries:
                self.selector.addItem(name, event_id)
            self.selector.setCurrentIndex(max(0, self.selector.findData(selected)))
            self.selector.blockSignals(False)
        self.render()

    def set_mode(self, mode):
        self.mode = mode
        self.range_start = 0
        self.settings.setValue("countdown_mode", mode)
        self.render()

    def set_move_range(self, enabled):
        self.move_range = enabled
        self.range_start = 0
        self.settings.setValue("countdown_move_range", enabled)
        self.render()

    def set_show_current_time(self, enabled):
        self.show_current_time = enabled
        self.settings.setValue("countdown_show_current_time", enabled)
        self.render()

    def shift_range(self, offset):
        self.range_start = max(0, min(self.range_start + offset, len(self.events) - 1))
        self.render()

    def minimize(self):
        self.minimized = True
        self.hide()

    def reveal(self):
        self.fullscreen_deferred_ids.clear()
        self.minimized = False
        self.render()

    def reveal_entry(self, card_id):
        self.reveal()
        index = self.selector.findData(card_id)
        if index >= 0:
            self.selector.setCurrentIndex(index)
            if self.mode != "switch" and self.move_range and card_id not in self.cards:
                self.range_start = index
                self.render()

    def finish_drag(self):
        self.drag_offset = None
        self.legacy_position = None
        self.custom_anchor = self.geometry().bottomRight()
        self.render()
        self.custom_anchor = self.geometry().bottomRight()
        self.settings.setValue("countdown_anchor", self.custom_anchor)
        self.settings.remove("countdown_position")

    def set_corner(self, corner):
        self.corner = corner
        self.settings.setValue("countdown_corner", corner)
        self.restore_position()

    def restore_position(self):
        self.wheel_delta = 0
        if self.move_range:
            self.range_start = 0
        self.custom_anchor = None
        self.legacy_position = None
        self.settings.remove("countdown_anchor")
        self.settings.remove("countdown_position")
        self.render()

    def set_fullscreen_hidden(self, hidden):
        if self.fullscreen_hidden == hidden:
            return
        self.fullscreen_hidden = hidden
        if hidden:
            self.fullscreen_was_visible = self.isVisible()
            self.drag_offset = None
            self.selector.hidePopup()
        elif not self.fullscreen_was_visible and not self.minimized:
            self.fullscreen_deferred_ids = {event["id"] for event in self.events}
        self.render()

    def render(self):
        if not self.events or self.minimized or self.fullscreen_hidden or self.fullscreen_deferred_ids:
            self.hide()
            return
        position = self.custom_anchor if isinstance(self.custom_anchor, QPoint) else self.legacy_position
        screen = (QApplication.screenAt(position) if isinstance(position, QPoint) else None) or QApplication.primaryScreen()
        if screen is None:
            self.hide()
            return
        bounds = screen.availableGeometry()
        width_limit = max(1, bounds.width() - 2 * EDGE_MARGIN)
        vertical = self.mode == "column"
        parallel = self.mode in ("row", "column")
        self.selector.setVisible(not parallel and len(self.events) > 1)
        height_limit = max(1, bounds.height() - EDGE_MARGIN - self.header.sizeHint().height() - self.layout().spacing())
        index = self.range_start if parallel else max(0, self.selector.currentIndex())
        card_width = min(width_limit, scaled_size(272 if vertical else 245 if parallel else 295, self.font_size))
        spacing = self.cards_layout.spacing()
        total_height = 0
        previous = dict(self.cards)
        if self.probe:
            previous[self.probe.record["id"]] = self.probe
        self.probe = None
        cards = {}
        candidates = self.events[index:] if parallel else self.events[index:index + 1]
        if self.mode == "row":
            count = max(1, (width_limit + spacing) // (card_width + spacing))
            candidates = candidates[:count]
        for event in candidates:
            key = event["id"]
            card = previous.pop(key, None)
            if card is None:
                card = CountdownCard(event, self.now, self.complete.emit, self.copy_text, self.tone,
                                     self.refresh_quota.emit, self.pomodoro_action.emit, colors=self.colors,
                                     show_current_time=self.show_current_time, open_todo=self.pomodoro_todo_requested.emit)
                card.setParent(self.body)
                card.installEventFilter(self)
                card.notice_requested.connect(self.notice_requested)
                if key == POMODORO_CARD_ID:
                    card.study_link_requested.connect(self.pomodoro_link_requested)
                if card.todo_preview is not None:
                    card.todo_preview.checked.connect(self.todo_checked)
                    card.todo_preview.todo_requested.connect(self.todo_activated)
                if card.timeline is not None:
                    card.timeline.activated.connect(self.timeline_activated)
                    card.timeline_open_button.clicked.connect(self.timeline_open_requested.emit)
            else:
                card.update_clock(event, self.now, show_current_time=self.show_current_time)
            card.setFixedWidth(card_width)
            card.ensurePolished()
            card.size_contents(card_width)
            height = max(card.minimumSizeHint().height(), card.layout().totalHeightForWidth(card_width))
            if vertical and cards and total_height + spacing + height > height_limit:
                self.probe = card
                break
            if vertical:
                total_height += height + (spacing if cards else 0)
            else:
                total_height = max(total_height, height)
            card.setFixedHeight(height)
            cards[key] = card
        overflow = len(self.events) - len(cards) if parallel else 0
        movable = parallel and self.move_range and overflow > 0
        self.previous_button.setVisible(movable)
        self.next_button.setVisible(movable)
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(index + len(cards) < len(self.events))
        self.cards_layout.setDirection(QBoxLayout.Direction.TopToBottom if vertical else QBoxLayout.Direction.LeftToRight)
        self.cards_layout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        needs_scroll = total_height > height_limit
        scroll_policy = Qt.ScrollBarPolicy.ScrollBarAsNeeded if needs_scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        self.scroll.setVerticalScrollBarPolicy(scroll_policy)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setLayoutDirection(Qt.LayoutDirection.RightToLeft if vertical else Qt.LayoutDirection.LeftToRight)
        self.body.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        if movable:
            self.heading.setText(f"{index + 1}–{index + len(cards)} / {len(self.events)}")
        else:
            self.heading.setText(self.copy_text("countdown_extra", count=overflow) if overflow
                                 else self.copy_text("countdown_title"))
        self.header.setToolTip(self.heading.text())
        order = list(cards)
        if order != self.order:
            for card in self.cards.values():
                self.cards_layout.removeWidget(card)
            for card in cards.values():
                self.cards_layout.addWidget(card, alignment=Qt.AlignmentFlag.AlignBottom)
                card.show()
        if self.probe:
            self.probe.hide()
        for card in previous.values():
            card.hide()
            card.deleteLater()
        self.cards, self.order = cards, order
        card_span = (card_width + spacing) * len(cards) - spacing if self.mode == "row" else card_width
        scrollbar = self.scroll.verticalScrollBar().sizeHint().width() if needs_scroll else 0
        width = min(width_limit, card_span + scrollbar if vertical else
                    max(295, self.header.minimumSizeHint().width(), card_span + scrollbar))
        self.header.setFixedWidth(card_width if vertical else width)
        self.layout().setAlignment(self.header, Qt.AlignmentFlag.AlignRight)
        self.scroll.setFixedHeight(min(total_height, height_limit))
        self.setFixedWidth(width)
        self.setFixedHeight(self.layout().sizeHint().height())
        if self.drag_offset is None and not self.selector.visible_popup():
            offset = QPoint(self.width() - 1, self.height() - 1)
            anchor = QPoint(bounds.left() + EDGE_MARGIN + offset.x() if self.corner.endswith("_left")
                            else bounds.right() - EDGE_MARGIN,
                            bounds.top() + offset.y() if self.corner.startswith("top_") else bounds.bottom())
            if isinstance(self.custom_anchor, QPoint):
                anchor = self.custom_anchor
            elif isinstance(self.legacy_position, QPoint):
                anchor = self.legacy_position + offset
            corner = anchor - offset
            corner = QPoint(max(bounds.left(), min(corner.x(), bounds.right() - offset.x())),
                            max(bounds.top(), min(corner.y(), bounds.bottom() - offset.y())))
            self.move(corner)
            if isinstance(self.legacy_position, QPoint):
                self.custom_anchor = corner + offset
                self.legacy_position = None
                self.settings.setValue("countdown_anchor", self.custom_anchor)
                self.settings.remove("countdown_position")
        if not self.isVisible():
            self.show()
            if self.topmost_mode == "full":
                self.raise_()
            self.shown.emit()
