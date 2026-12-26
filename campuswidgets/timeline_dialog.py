import logging
import sqlite3
from html import escape
from datetime import datetime, timedelta

from PySide6.QtCore import QDate, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPen
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QDialog, QFrame, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QPushButton,
    QStyle, QToolTip, QVBoxLayout,
)

from .calendar_schedule import day_bounds, timeline_lanes
from .theme_engine import blend


class TimelineView(QGraphicsView):
    activated = Signal(object)
    resized = Signal()

    def __init__(self, *, compact=False):
        super().__init__()
        self.compact = compact
        self.rendered = None
        self.follow_now = True
        self.now_position = "center"
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.verticalScrollBar().actionTriggered.connect(self.stop_following)
        if compact:
            self.setFrameShape(QFrame.Shape.NoFrame)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setAccessibleName("附近时间轴")

    def stop_following(self):
        self.follow_now = False

    def wheelEvent(self, event):
        if event.angleDelta().y() or event.pixelDelta().y():
            self.stop_following()
            bar = self.verticalScrollBar()
            pixels = event.pixelDelta().y() or event.angleDelta().y() * self.fontMetrics().height() // 40
            bar.setValue(bar.value() - pixels)
            event.accept()
            return
        super().wheelEvent(event)

    def set_now_position(self, mode):
        if mode != self.now_position:
            self.now_position = mode
            self.recenter()

    def recenter(self):
        self.follow_now = True
        if self.rendered is not None:
            self.position_now(self.now)

    def restore_position(self):
        bar = self.horizontalScrollBar()
        bar.setValue(bar.minimum())
        self.recenter()

    def position_now(self, now):
        if not self.start <= now < self.end:
            return
        fraction = 0.18 if self.now_position == "upper" else 0.5
        bar = self.verticalScrollBar()
        bar.setValue(round(self.y(now) - self.viewport().height() * fraction))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def mouseDoubleClickEvent(self, event):
        for item in self.items(event.position().toPoint()):
            entry = item.data(0)
            if entry is not None:
                self.activated.emit(entry)
                return
        super().mouseDoubleClickEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            for item in self.items(event.pos()):
                if item.toolTip():
                    QToolTip.showText(event.globalPos(), item.toolTip(), self.viewport())
                    return True
            QToolTip.hideText()
        return super().viewportEvent(event)

    def y(self, instant):
        return self.padding + (instant - self.start).total_seconds() / 3600 * self.hour_height

    def render_schedule(self, entries, start, end, colors, now, *, width=None):
        font = self.font()
        metrics = QFontMetrics(font)
        width = width if width is not None else self.viewport().width()
        key = (tuple(entries), start, end, tuple(colors[name] for name in ("text", "accent", "bg", "border", "muted")),
               font.key(), width, None if self.compact else self.viewport().height())
        if key == self.rendered:
            self.update_now(now)
            return
        bar = self.verticalScrollBar()
        previous_time = None
        if self.rendered is not None and self.start < end and start < self.end:
            offset = bar.value() - self.padding
            previous_time = self.start + timedelta(hours=offset / self.hour_height)
        self.rendered = key
        self.start, self.end = start, end
        self.scene.clear()
        self.padding = metrics.height() // 2 + 3 if self.compact else 16
        height = max(170, metrics.lineSpacing() * 11)
        self.hour_height = ((height - 2 * self.padding - 2) * 7200 / (end - start).total_seconds()
                            if self.compact else max(70, metrics.height() * 4))
        self.left = metrics.horizontalAdvance("00:00") + (11 if self.compact else 22)
        lanes = timeline_lanes(entries, self.start, self.end,
                               minimum=timedelta(hours=(2 * metrics.height() + 7 if self.compact else metrics.height() + 7) /
                                                 self.hour_height),
                               label_time=timedelta(hours=(metrics.height() + 4) / self.hour_height) if self.compact else None)
        lane_count = max((lane.total for lane in lanes), default=1)
        minimum_width = self.left + lane_count * (46 if self.compact else 78) + 10
        if self.compact:
            # Reserve space for wide lanes without changing the visible time scale.
            extra = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent) if minimum_width >= width else 0
            self.setFixedHeight(height + extra)
        width = max(width - 1, minimum_width)
        margin = 0 if self.compact else self.viewport().height()
        bottom_padding = max(self.padding, metrics.height() + 4) if self.compact else self.padding
        self.scene.setSceneRect(0, -margin, width, self.y(self.end) + bottom_padding + 2 * margin)
        self.scene.setBackgroundBrush(QColor(colors["bg"]))
        grid = QPen(QColor(colors["border"]))
        text = QColor(colors["text"])
        muted = QColor(colors["muted"])
        step = 60
        if self.compact:
            hours = (end - start).total_seconds() / 7200
            step = 15 if hours <= 1 else 30 if hours <= 3 else 60 if hours <= 6 else 120
        tick = start.replace(second=0, microsecond=0) - timedelta(minutes=start.minute % min(step, 60))
        if step == 120 and tick.hour % 2:
            tick -= timedelta(hours=1)
        while tick <= end:
            if tick >= start:
                y = self.y(tick)
                self.scene.addLine(self.left, y, width - 4, y, grid)
                label = self.scene.addSimpleText(tick.strftime("%H:%M"), font)
                label.setBrush(muted)
                label.setPos(4, y - metrics.height() / 2)
            tick += timedelta(minutes=step)
        for lane in lanes:
            entry = lane.entry
            column_width = (width - self.left - 8) / lane.total
            x = self.left + lane.column * column_width + 2
            y = self.y(lane.start)
            height = max(metrics.height() + 3, self.y(lane.finish) - y - 2)
            available = max(1, column_width - 5)
            color = QColor({"course": colors["accent"], "todo": "#459f82",
                            "departure": "#ce8840", "activity": "#238598", "nutrition": "#45986d", "sleep_plan": "#7561b0", "sleep_actual": "#367eb5", "quota": "#41a677",
                            "plan_auto": "#5273cb", "plan_manual": "#b97242", "plan_actual": "#438c62"}.get(
                entry.kind, "#b46ed3" if entry.end else "#df974b"))
            interval = entry.end is not None
            if self.compact and interval:
                height = self.y(min(entry.end, self.end)) - y
            outside = not interval or height < metrics.height() + 4
            fill = QColor(blend(colors["bg"], color.name(), 0.17)) if interval else QColor(colors["bg"])
            rect = self.scene.addRect(x, y, available, height if interval else metrics.height() + 3,
                                      QPen(color) if interval else QPen(Qt.PenStyle.NoPen), QBrush(fill))
            if not interval:
                self.scene.addLine(x, y, x + available, y, QPen(color, 2))
            start = entry.start.strftime("%m-%d %H:%M") if entry.start.date() != self.start.date() else entry.start.strftime("%H:%M")
            finish = entry.end.strftime("%m-%d %H:%M" if entry.end.date() != entry.start.date() else "%H:%M") if interval else ""
            full = f"{start}–{finish}  {entry.title}" if interval else f"{start}  {entry.title}"
            source = "固定日程" if entry.kind in ("course", "event") else ""
            stamps = entry.start.strftime("%Y-%m-%d %H:%M")
            if interval:
                stamps += entry.end.strftime(" 至 %Y-%m-%d %H:%M")
            tooltip = "<p>" + "<br>".join(escape(line) for line in
                (entry.title, stamps, source, *entry.detail.splitlines()) if line) + "</p>"
            category = {"plan_auto": "〔建议〕", "plan_manual": "〔手动〕", "plan_actual": "〔实际〕"}.get(entry.kind, "")
            course_detail = "  ".join(entry.detail.splitlines()[:3]) if not self.compact and entry.kind == "course" else ""
            second_line = height >= metrics.lineSpacing() * 2 + 4
            if course_detail and not second_line:
                full += "  " + course_detail
            label = self.scene.addSimpleText(metrics.elidedText(category + (entry.title if self.compact else full), Qt.TextElideMode.ElideRight,
                                                               max(0, int(available - 8))), font)
            label.setBrush(text)
            label.setPos(x + 4, y + (height if interval and outside else 0) + 2)
            items = [rect, label]
            if course_detail and second_line:
                caption = self.scene.addSimpleText(metrics.elidedText(course_detail, Qt.TextElideMode.ElideRight,
                                                                     max(0, int(available - 8))), font)
                caption.setPos(x + 4, y + 2 + metrics.lineSpacing())
                caption.setBrush(text)
                items.append(caption)
            for item in items:
                item.setToolTip(tooltip)
                item.setData(0, entry)
        self.now_line = self.scene.addLine(0, 0, 0, 0, QPen(QColor("#ef5350"), 2))
        self.now_line.setZValue(2)
        self.now_label = self.scene.addSimpleText("", font)
        self.now_label.setBrush(QColor("#ef5350"))
        self.now_label.setZValue(2)
        self.update_now(now)
        if previous_time is not None and not self.follow_now:
            bar.setValue(round(self.y(previous_time)))

    def update_now(self, now):
        if self.rendered is None:
            return
        self.now = now
        visible = self.start <= now < self.end
        self.now_line.setVisible(visible)
        self.now_label.setVisible(visible)
        if visible:
            y = self.y(now)
            self.now_line.setLine(self.left, y, self.scene.width() - 4, y)
            self.now_label.setText(now.strftime("%H:%M"))
            self.now_label.setPos(5, y - self.fontMetrics().height() / 2)
            if self.follow_now:
                self.position_now(now)


class TimelineDialog(QDialog):
    def __init__(self, owner, day=None):
        super().__init__(owner)
        self.owner = owner
        self.picked = self.review_day = None
        self.setWindowTitle("时间轴")
        self.resize(730, 560)
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.day = QDateEdit(QDate(day.year, day.month, day.day) if day else QDate.currentDate(), calendarPopup=True, displayFormat="yyyy-MM-dd")
        self.day.setDateRange(QDate(1900, 1, 1), QDate(9998, 12, 31))
        self.day.setAccessibleName("时间轴日期")
        for label, step in (("‹ 前一天", -1), ("后一天 ›", 1), ("今天", 0)):
            button = QPushButton(label, autoDefault=False)
            button.clicked.connect(lambda _, delta=step: self.step(delta))
            if step == 1:
                toolbar.addWidget(self.day)
            toolbar.addWidget(button)
        toolbar.addStretch()
        self.now_position = QComboBox()
        self.now_position.addItem("红线居中", "center")
        self.now_position.addItem("红线靠上", "upper")
        self.now_position.setCurrentIndex(int(owner.timeline_now_position == "upper"))
        toolbar.addWidget(self.now_position)
        reset = QPushButton("恢复定位", autoDefault=False)
        reset.clicked.connect(self.restore_now)
        toolbar.addWidget(reset)
        layout.addLayout(toolbar)
        self.hint = QLabel("双击课程或事件可在主窗口打开对应记录。", wordWrap=True)
        extra = QHBoxLayout()
        extra.addWidget(self.hint, 1)
        review = QPushButton("当日回顾", autoDefault=False)
        review.clicked.connect(self.review)
        extra.addWidget(review)
        layout.addLayout(extra)
        self.canvas = TimelineView()
        self.canvas.set_now_position(owner.timeline_now_position)
        self.now_position.currentIndexChanged.connect(
            lambda: owner.set_timeline_now_position(self.now_position.currentData()))
        self.scene = self.canvas.scene
        layout.addWidget(self.canvas, 1)
        self.day.dateChanged.connect(self.load)
        self.canvas.activated.connect(self.jump)
        self.resize_timer = QTimer(self, singleShot=True, interval=0)
        self.resize_timer.timeout.connect(self.draw)
        self.canvas.resized.connect(lambda: self.resize_timer.start())
        self.clock = QTimer(self, interval=15000)
        self.clock.timeout.connect(self.refresh_schedule)
        self.clock.start()
        owner.widgets.quota_changed.connect(self.refresh_schedule)
        self.load()

    def step(self, delta):
        if delta:
            self.day.setDate(self.day.date().addDays(delta))
        else:
            self.restore_now()

    def review(self):
        self.review_day = self.day.date().toPython()
        self.accept()

    def restore_now(self):
        self.day.setDate(QDate.currentDate())
        self.canvas.restore_position()

    def load(self):
        self.start, self.end = day_bounds(self.day.date().toPython())
        self.refresh_schedule()
        now = datetime.now()
        if self.start <= now < self.end:
            self.canvas.recenter()
        else:
            position = max(self.start, self.entries[0].start) if self.entries else self.start
            self.canvas.stop_following()
            self.canvas.verticalScrollBar().setValue(round(self.canvas.y(position)))

    def refresh_schedule(self):
        try:
            self.entries, dense = self.owner.timeline_schedule(self.start, self.end)
        except sqlite3.Error:
            self.hint.setText("无法读取日程，详情见日志。")
            logging.exception("Could not load timeline")
            self.entries = []
        else:
            self.hint.setText("部分高频事件只显示当天前 250 次。双击条目可在主窗口定位。" if dense else
                              "双击条目可在主窗口定位。" if self.entries else "这一天没有日程。")
        self.draw()

    def draw(self):
        if hasattr(self, "start"):
            self.canvas.render_schedule(self.entries, self.start, self.end, self.owner.colors, datetime.now())

    def update_now(self):
        self.canvas.update_now(datetime.now())

    def jump(self, entry):
        self.picked = entry
        self.accept()
