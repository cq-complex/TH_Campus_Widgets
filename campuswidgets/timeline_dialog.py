import logging
import sqlite3
from datetime import datetime, timedelta

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPen
from PySide6.QtWidgets import (
    QDateEdit, QDialog, QFrame, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QPushButton, QStyle, QVBoxLayout,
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
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        if compact:
            self.setFrameShape(QFrame.Shape.NoFrame)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setAccessibleName("附近时间轴")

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

    def y(self, instant):
        return self.padding + (instant - self.start).total_seconds() / 3600 * self.hour_height

    def render_schedule(self, entries, start, end, colors, now, *, width=None):
        font = self.font()
        metrics = QFontMetrics(font)
        width = width if width is not None else self.viewport().width()
        key = (tuple(entries), start, end, tuple(colors[name] for name in ("text", "accent", "bg", "border", "muted")),
               font.key(), width)
        if key == self.rendered:
            self.update_now(now)
            return
        self.rendered = key
        self.start, self.end = start, end
        scroll = self.verticalScrollBar().value()
        self.scene.clear()
        self.padding = metrics.height() // 2 + 3 if self.compact else 16
        height = max(170, metrics.lineSpacing() * 11)
        self.hour_height = ((height - 2 * self.padding - 2) * 3600 / (end - start).total_seconds()
                            if self.compact else max(70, metrics.height() * 4))
        self.left = metrics.horizontalAdvance("00:00") + (11 if self.compact else 22)
        lanes = timeline_lanes(entries, self.start, self.end,
                               minimum=timedelta(hours=(metrics.height() + 7) / self.hour_height))
        lane_count = max((lane.total for lane in lanes), default=1)
        minimum_width = self.left + lane_count * (46 if self.compact else 78) + 10
        if self.compact:
            # Keep the full time range visible above a horizontal scrollbar.
            extra = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent) if minimum_width >= width else 0
            self.setFixedHeight(height + extra)
        width = max(width - 1, minimum_width)
        self.scene.setSceneRect(0, 0, width, self.y(self.end) + (self.padding if self.compact else 12))
        self.scene.setBackgroundBrush(QColor(colors["bg"]))
        grid = QPen(QColor(colors["border"]))
        text = QColor(colors["text"])
        muted = QColor(colors["muted"])
        step = 60
        if self.compact:
            hours = (end - start).total_seconds() / 3600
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
                            "sleep_plan": "#7561b0", "sleep_actual": "#367eb5", "quota": "#41a677",
                            "plan_auto": "#5273cb", "plan_manual": "#b97242", "plan_actual": "#438c62"}.get(
                entry.kind, "#b46ed3" if entry.end else "#df974b"))
            interval = entry.end is not None
            fill = QColor(blend(colors["bg"], color.name(), 0.17)) if interval else QColor(colors["bg"])
            rect = self.scene.addRect(x, y, available, height if interval else metrics.height() + 3,
                                      QPen(color) if interval else QPen(Qt.PenStyle.NoPen), QBrush(fill))
            if not interval:
                self.scene.addLine(x, y, x + available, y, QPen(color, 2))
            start = entry.start.strftime("%m-%d %H:%M") if entry.start.date() != self.start.date() else entry.start.strftime("%H:%M")
            finish = entry.end.strftime("%m-%d %H:%M" if entry.end.date() != entry.start.date() else "%H:%M") if interval else ""
            full = f"{start}–{finish}  {entry.title}" if interval else f"{start}  {entry.title}"
            source = "固定日程" if entry.kind in ("course", "event") else ""
            tooltip = "\n".join(filter(None, (full, source, entry.detail)))
            category = {"plan_auto": "〔建议〕", "plan_manual": "〔手动〕", "plan_actual": "〔实际〕"}.get(entry.kind, "")
            label = self.scene.addSimpleText(metrics.elidedText(category + (entry.title if self.compact else full), Qt.TextElideMode.ElideRight,
                                                               max(0, int(available - 8))), font)
            label.setBrush(text)
            label.setPos(x + 4, y + 2)
            for item in (rect, label):
                item.setToolTip(tooltip)
                item.setData(0, entry)
        self.now_line = self.scene.addLine(0, 0, 0, 0, QPen(QColor("#ef5350"), 2))
        self.now_line.setZValue(2)
        self.now_label = self.scene.addSimpleText("", font)
        self.now_label.setBrush(QColor("#ef5350"))
        self.now_label.setZValue(2)
        self.update_now(now)
        self.verticalScrollBar().setValue(scroll)

    def update_now(self, now):
        if self.rendered is None:
            return
        visible = self.start <= now < self.end
        self.now_line.setVisible(visible)
        self.now_label.setVisible(visible)
        if visible:
            y = self.y(now)
            self.now_line.setLine(self.left, y, self.scene.width() - 4, y)
            self.now_label.setText(now.strftime("%H:%M"))
            self.now_label.setPos(5, y - self.fontMetrics().height() / 2)


class TimelineDialog(QDialog):
    def __init__(self, owner, day=None):
        super().__init__(owner)
        self.owner = owner
        self.picked = None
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
        layout.addLayout(toolbar)
        self.hint = QLabel("双击课程或事件可在主窗口打开对应记录。", wordWrap=True)
        layout.addWidget(self.hint)
        self.canvas = TimelineView()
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
        owner.widgets.reader.changed.connect(self.refresh_schedule)
        self.load()

    def step(self, delta):
        self.day.setDate(self.day.date().addDays(delta) if delta else QDate.currentDate())

    def load(self):
        self.start, self.end = day_bounds(self.day.date().toPython())
        self.refresh_schedule()
        now = datetime.now()
        position = now if self.start <= now < self.end else self.entries[0].start if self.entries else self.start
        self.canvas.verticalScrollBar().setValue(max(0, int(self.canvas.y(position) - 110)))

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
