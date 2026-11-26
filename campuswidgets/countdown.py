from datetime import datetime
from math import ceil

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .appearance import course_attendance_text, phrasing
from .interface_copy import rephrase_widgets
from .typography import DEFAULT_FONT_SIZE, scaled_size

URGENT_SECONDS = 60
EDGE_MARGIN = 14
COURSE_COUNTDOWN_ID = "courses"
SLEEP_CARD_ID = "sleep-routine"
QUOTA_CARD_ID = "agent-quota"


def countdown_sort_key(event):
    return event.get("sort_due", event["due"]) or datetime.max.isoformat()


def remaining_text(now, target, limit=URGENT_SECONDS):
    seconds = max(0, ceil((target - now).total_seconds()))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds_part = divmod(rest, 60)
    clock = f"{hours:02d}:{minutes:02d}:{seconds_part:02d}"
    return (f"{days} 天 {clock}" if days else clock), 0 < seconds <= limit


def course_details(event):
    details = [f"{label} {event[key]}" for key, label in (("room", "教室"), ("teacher", "教师"), ("location", "地点"))
               if event.get(key)]
    if event.get("attendance_label"):
        details.append(event["attendance_label"])
    return " · ".join(details)


class CountdownCard(QFrame):
    def __init__(self, event, now, finish, copy_text, tone):
        super().__init__()
        self.setObjectName("countdownCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 9)
        layout.setSpacing(2)
        self.title = QLabel(textFormat=Qt.TextFormat.PlainText, objectName="countdownCardTitle")
        self.title.setProperty("tone_dynamic", True)
        self.title.setWordWrap(True)
        self.remaining = QLabel(objectName="remaining", wordWrap=True)
        self.current = QLabel(objectName="timing")
        self.target = QLabel(objectName="timing")
        self.current.setProperty("fontRole", "countdownDate")
        self.target.setProperty("fontRole", "countdownDate")
        self.details = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
        self.quota_countdown = QuotaCountdownDisplay()
        for label in (self.title, self.remaining, self.current, self.target):
            layout.addWidget(label)
        layout.addWidget(self.details)
        layout.addWidget(self.quota_countdown)
        self.next_course = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        layout.addWidget(self.next_course)
        self.other_note = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
        layout.addWidget(self.other_note)
        self.note = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="timing")
        layout.insertWidget(layout.indexOf(self.next_course), self.note)
        card_id = event["id"]
        self.close_button = QPushButton({SLEEP_CARD_ID: "隐藏本次作息倒计时", QUOTA_CARD_ID: "隐藏额度浮窗"}
                                       .get(card_id, "关闭此倒计时"))
        self.close_button.setToolTip({
            COURSE_COUNTDOWN_ID: "可从右键菜单重新打开课程倒计时",
            SLEEP_CARD_ID: "睡前提醒仍会按设置发送",
            QUOTA_CARD_ID: "可在「设置 → 小部件」重新显示额度",
        }.get(card_id, "将任务标记为已完成并停止后续提醒"))
        self.close_button.clicked.connect(lambda: finish(self.event["id"], self.event["due"]))
        layout.addWidget(self.close_button, alignment=Qt.AlignmentFlag.AlignRight)
        self.copy_text = copy_text
        self.tone = tone
        rephrase_widgets(self, tone)
        self.update_clock(event, now)

    def update_clock(self, event, now):
        self.event = event
        self.title.setText(event["name"])
        if event["id"] == QUOTA_CARD_ID:
            for label in (self.remaining, self.current, self.target, self.next_course, self.other_note, self.details):
                label.hide()
            self.note.setText(event["quota_text"])
            self.note.show()
            self.quota_countdown.update_rows(event["quota_countdown"], event["quota_green"])
            return
        self.quota_countdown.hide()
        target = datetime.fromisoformat(event["due"])
        display, color, note = self.clock_style(event, now, target)
        self.remaining.setText(display)
        self.remaining.setStyleSheet(f"color: {color};" if color else "")
        self.current.setText(self.copy_text("clock_now", clock=f"{now:%m-%d %H:%M:%S}"))
        self.target.setText(self.copy_text("clock_due", clock=f"{target:%m-%d %H:%M:%S}"))
        self.note.setText(note)
        self.note.setVisible(bool(note))
        details = course_details(event)
        self.details.setText(details)
        self.details.setVisible(bool(details))
        other = event.get("other_course")
        self.next_course.setVisible(other is not None)
        self.other_note.hide()
        if other:
            next_target = datetime.fromisoformat(other["due"])
            clock, color, note = self.clock_style(other, now, next_target)
            lines = [other["name"], f"{clock}  ·  {next_target:%m-%d %H:%M:%S}", course_details(other)]
            self.next_course.setText("\n".join(filter(None, lines)))
            self.next_course.setStyleSheet(f"color: {color};" if color else "")
            self.other_note.setText(note)
            self.other_note.setVisible(bool(note))

    def clock_style(self, event, now, target):
        phase = event.get("phase")
        display, urgent = remaining_text(now, target, event.get("color_seconds", URGENT_SECONDS))
        if phase:
            color = event.get("end_color", "#176497") if phase == "end" else "#e9474b"
            note = course_attendance_text(self.tone, phase, event.get("attendance"))
            if urgent:
                note += "\n" + self.copy_text(f"course_{phase}_urgent")
            return display, color if urgent else "", note
        note = event.get("note") or self.copy_text("countdown_urgent" if urgent else "countdown_note")
        return display, "#e9474b" if urgent else "", note


class QuotaCountdownDisplay(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(0)

    def update_rows(self, clocks, green):
        while len(self.rows) > len(clocks):
            for label in self.rows.pop():
                self.layout().removeWidget(label)
                label.hide()
                label.deleteLater()
        while len(self.rows) < len(clocks):
            heading = QLabel(textFormat=Qt.TextFormat.PlainText)
            digits = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True, objectName="quotaDigits")
            self.rows.append((heading, digits))
            self.layout().addWidget(heading)
            self.layout().addWidget(digits)
        for (heading, digits), (label, clock, urgent, passed) in zip(self.rows, clocks):
            heading.setText(f"{label}重置倒计时" + (" · 等待刷新" if passed else ""))
            digits.setText(clock)
            digits.setStyleSheet(f"color: {green};" if urgent else "")
        self.setVisible(bool(clocks))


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


class CountdownOverlay(QWidget):
    complete = Signal(str, str)
    availability_changed = Signal(bool)

    def __init__(self, settings):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("CampusWidgets 倒计时")
        self.settings = settings
        self.mode = settings.value("countdown_mode", "switch", type=str)
        self.move_range = settings.value("countdown_move_range", False, type=bool)
        self.range_start = 0
        self.custom_position = settings.value("countdown_position")
        self.drag_offset = None
        self.minimized = False
        self.events = []
        self.now = datetime.now()
        self.order = []
        self.cards = {}
        self.probe = None
        self.tone = "default"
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
        self.heading = QLabel("倒计时")
        self.heading.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        controls.addWidget(self.heading)
        self.selector = QComboBox()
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
        controls.addStretch()
        restore = QPushButton("还原窗口位置")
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

    def set_theme(self, colors, copy_text, tone):
        self.copy_text = copy_text
        self.tone = tone
        for card in self.cards.values():
            card.tone = tone
        if self.probe:
            self.probe.tone = tone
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

    def update_events(self, events, now):
        was_active = bool(self.events)
        anchor = self.events[self.range_start]["id"] if 0 < self.range_start < len(self.events) else None
        self.events, self.now = sorted(events, key=countdown_sort_key), now
        if anchor is not None:
            self.range_start = next((index for index, event in enumerate(self.events) if event["id"] == anchor),
                                    min(self.range_start, max(0, len(self.events) - 1)))
        if was_active != bool(events):
            self.availability_changed.emit(bool(events))
        if not events:
            self.minimized = False
            self.range_start = 0
        entries = [(event["id"], event.get("selector_name", event["name"])) for event in self.events]
        if entries != [(self.selector.itemData(i), self.selector.itemText(i)) for i in range(self.selector.count())]:
            selected = self.selector.currentData()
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

    def shift_range(self, offset):
        self.range_start = max(0, min(self.range_start + offset, len(self.events) - 1))
        self.render()

    def minimize(self):
        self.minimized = True
        self.hide()

    def reveal(self):
        self.minimized = False
        self.render()

    def reveal_courses(self):
        self.reveal()
        index = self.selector.findData(COURSE_COUNTDOWN_ID)
        if index >= 0:
            self.selector.setCurrentIndex(index)
            if self.mode != "switch" and self.move_range and COURSE_COUNTDOWN_ID not in self.cards:
                self.range_start = index
                self.render()

    def finish_drag(self):
        self.drag_offset = None
        self.custom_position = self.pos()
        self.render()
        self.custom_position = self.pos()
        self.settings.setValue("countdown_position", self.custom_position)

    def restore_position(self):
        self.custom_position = None
        self.settings.remove("countdown_position")
        self.render()

    def render(self):
        if not self.events or self.minimized:
            self.hide()
            return
        position = self.custom_position
        screen = (QApplication.screenAt(position) if isinstance(position, QPoint) else None) or QApplication.primaryScreen()
        if screen is None:
            self.hide()
            return
        bounds = screen.availableGeometry()
        width_limit = max(1, bounds.width() - 2 * EDGE_MARGIN)
        height_limit = max(1, bounds.height() - 2 * EDGE_MARGIN - self.header.sizeHint().height() - self.layout().spacing())
        vertical = self.mode == "column"
        parallel = self.mode in ("row", "column")
        self.selector.setVisible(not parallel and len(self.events) > 1)
        index = self.range_start if parallel else max(0, self.selector.currentIndex())
        card_width = min(width_limit, scaled_size(272 if vertical else 245 if parallel else 295, self.font_size))
        spacing = self.cards_layout.spacing()
        total_height = 0
        previous = dict(self.cards)
        if self.probe:
            previous[self.probe.event["id"]] = self.probe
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
                card = CountdownCard(event, self.now, self.complete.emit, self.copy_text, self.tone)
                card.setParent(self.body)
            else:
                card.update_clock(event, self.now)
            card.setFixedWidth(card_width)
            card.ensurePolished()
            height = max(card.minimumSizeHint().height(), card.layout().totalHeightForWidth(card_width) + 2)
            if vertical and cards and total_height + spacing + height > height_limit:
                self.probe = card
                break
            if vertical:
                total_height += height + (spacing if cards else 0)
            else:
                total_height = max(total_height, height)
            cards[key] = card
        overflow = len(self.events) - len(cards) if parallel else 0
        movable = parallel and self.move_range and overflow > 0
        self.previous_button.setVisible(movable)
        self.next_button.setVisible(movable)
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(index + len(cards) < len(self.events))
        self.cards_layout.setDirection(QBoxLayout.Direction.TopToBottom if vertical else QBoxLayout.Direction.LeftToRight)
        needs_scroll = total_height > height_limit
        scroll_policy = Qt.ScrollBarPolicy.ScrollBarAsNeeded if needs_scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        self.scroll.setVerticalScrollBarPolicy(scroll_policy)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if movable:
            self.heading.setText(f"{index + 1}–{index + len(cards)} / {len(self.events)}")
        else:
            self.heading.setText(self.copy_text("countdown_extra", count=overflow) if overflow
                                 else self.copy_text("countdown_title"))
        order = list(cards)
        if order != self.order:
            for card in self.cards.values():
                self.cards_layout.removeWidget(card)
            for card in cards.values():
                self.cards_layout.addWidget(card)
                card.show()
        if self.probe:
            self.probe.hide()
        for card in previous.values():
            card.hide()
            card.deleteLater()
        self.cards, self.order = cards, order
        card_span = (card_width + spacing) * len(cards) - spacing if self.mode == "row" else card_width
        scrollbar = self.scroll.verticalScrollBar().sizeHint().width() if needs_scroll else 0
        width = min(width_limit, max(295, self.header.sizeHint().width(), card_span + scrollbar))
        self.scroll.setFixedHeight(min(total_height, height_limit))
        self.setFixedWidth(width)
        self.setFixedHeight(self.layout().sizeHint().height())
        if self.drag_offset is None:
            corner = bounds.bottomRight() - QPoint(width - 1 + EDGE_MARGIN, self.height() - 1 + EDGE_MARGIN)
            if isinstance(position, QPoint):
                corner = QPoint(max(bounds.left(), min(position.x(), bounds.right() - width + 1)),
                                max(bounds.top(), min(position.y(), bounds.bottom() - self.height() + 1)))
            self.move(corner)
        if not self.isVisible():
            self.show()
            self.raise_()
