import logging
import sqlite3
from datetime import datetime, timedelta

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPen
from PySide6.QtWidgets import (
    QDateEdit, QDialog, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from .calendar_schedule import day_bounds, day_schedule, timeline_lanes
from .theme_engine import blend


class TimelineView(QGraphicsView):
    activated = Signal(object)
    resized = Signal()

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


class TimelineDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.picked = None
        self.setWindowTitle("时间轴")
        self.resize(730, 560)
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.day = QDateEdit(QDate.currentDate(), calendarPopup=True, displayFormat="yyyy-MM-dd")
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
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.scene = QGraphicsScene(self.canvas)
        self.canvas.setScene(self.scene)
        layout.addWidget(self.canvas, 1)
        self.day.dateChanged.connect(self.load)
        self.canvas.activated.connect(self.jump)
        self.resize_timer = QTimer(self, singleShot=True, interval=0)
        self.resize_timer.timeout.connect(self.draw)
        self.canvas.resized.connect(lambda: self.resize_timer.start())
        self.clock = QTimer(self, interval=15000)
        self.clock.timeout.connect(self.update_now)
        self.clock.start()
        self.load()

    def step(self, delta):
        self.day.setDate(self.day.date().addDays(delta) if delta else QDate.currentDate())

    def load(self):
        self.start, self.end = day_bounds(self.day.date().toPython())
        try:
            self.entries, dense = day_schedule(self.owner.store, self.start.date(), include_study=True)
        except sqlite3.Error:
            self.hint.setText("无法读取日程，详情见日志。")
            logging.exception("Could not load timeline")
            self.entries = []
        else:
            self.hint.setText("部分高频事件只显示当天前 250 次。双击条目可在主窗口定位。" if dense else
                              "双击课程或事件可在主窗口定位。" if self.entries else "这一天没有课程或事件。")
        self.draw()
        now = datetime.now()
        position = now if self.start <= now < self.end else self.entries[0].start if self.entries else self.start
        self.canvas.verticalScrollBar().setValue(max(0, int(self.y(position) - 110)))

    def y(self, instant):
        return 16 + (instant - self.start).total_seconds() / 3600 * self.hour_height

    def draw(self):
        if not hasattr(self, "start"):
            return
        scroll = self.canvas.verticalScrollBar().value()
        self.scene.clear()
        colors = self.owner.colors
        font = self.hint.font()
        metrics = QFontMetrics(font)
        self.hour_height = max(70, metrics.height() * 4)
        self.left = metrics.horizontalAdvance("00:00") + 22
        lanes = timeline_lanes(self.entries, self.start, self.end,
                               minimum=timedelta(hours=(metrics.height() + 7) / self.hour_height))
        lane_count = max((lane.total for lane in lanes), default=1)
        width = max(self.canvas.viewport().width() - 1, self.left + min(lane_count, 12) * 78 + 10)
        self.scene.setSceneRect(0, 0, width, self.y(self.end) + 12)
        self.scene.setBackgroundBrush(QColor(colors["bg"]))
        grid = QPen(QColor(colors["border"]))
        text = QColor(colors["text"])
        muted = QColor(colors["muted"])
        for hour in range(25):
            y = self.y(self.start + timedelta(hours=hour))
            self.scene.addLine(self.left, y, width - 4, y, grid)
            label = self.scene.addSimpleText(f"{hour:02d}:00", font)
            label.setBrush(muted)
            label.setPos(5, y - metrics.height() / 2)
        for lane in lanes:
            entry = lane.entry
            column_width = (width - self.left - 8) / lane.total
            x = self.left + lane.column * column_width + 2
            y = self.y(lane.start)
            height = max(metrics.height() + 3, self.y(lane.finish) - y - 2)
            available = max(1, column_width - 5)
            color = QColor({"course": colors["accent"], "todo": "#459f82"}.get(
                entry.kind, "#b46ed3" if entry.end else "#df974b"))
            interval = entry.end is not None
            fill = QColor(blend(colors["bg"], color.name(), 0.17)) if interval else QColor(colors["bg"])
            rect = self.scene.addRect(x, y, available, height if interval else metrics.height() + 3,
                                      QPen(color) if interval else QPen(Qt.PenStyle.NoPen), QBrush(fill))
            if not interval:
                self.scene.addLine(x, y, x + available, y, QPen(color, 2))
            start = entry.start.strftime("%m-%d %H:%M") if entry.start.date() != self.start.date() else entry.start.strftime("%H:%M")
            finish = entry.end.strftime("%m-%d %H:%M") if interval else ""
            full = f"{start}–{finish}  {entry.title}" if interval else f"{start}  {entry.title}"
            tooltip = "\n".join(filter(None, (full, entry.detail)))
            label = self.scene.addSimpleText(metrics.elidedText(full, Qt.TextElideMode.ElideRight,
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
        self.update_now()
        self.canvas.verticalScrollBar().setValue(scroll)

    def update_now(self):
        now = datetime.now()
        visible = now.date() == self.start.date()
        self.now_line.setVisible(visible)
        self.now_label.setVisible(visible)
        if visible:
            y = self.y(now)
            self.now_line.setLine(self.left, y, self.scene.width() - 4, y)
            self.now_label.setText(now.strftime("%H:%M"))
            self.now_label.setPos(5, y - self.hint.fontMetrics().height() / 2)

    def jump(self, entry):
        self.picked = entry
        self.accept()
