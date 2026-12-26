"""Navigate an individual day from the report or timeline. Nothing here is exported."""
from html import escape
import sqlite3
from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDateEdit, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .calendar_schedule import day_bounds
from .life_report import number
from .life_stats import GROUPS, METRICS, period_for

ENTRY_LABELS = {
    "course": "课表", "event": "事件", "departure": "出发", "study": "备考", "todo": "待办",
    "sleep_actual": "实记", "sleep_plan": "计划", "activity": "运动", "nutrition": "饮食",
    "plan_auto": "建议", "plan_manual": "手动", "plan_actual": "专注",
}


def review_metrics(report, day):
    """Show observed values only, preserving zero, sparse coverage and date-specific goals."""
    values = report.daily.get(day, {})
    for group in report.groups:
        for k, metric in METRICS.items():
            if metric.group != group or k not in values:
                continue
            notes = []
            if (target := report.goals.get(k, {}).get(day)) is not None:
                notes.append(f"当日目标 {number(target)} {metric.unit}")
            if (coverage := report.coverage.get(k, {}).get(day)):
                known, count = coverage
                notes.append(f"已知 {known}/{count}")
            yield (GROUPS[group], metric.title, f"{number(values[k])} {metric.unit}", " · ".join(notes))


def table(headers):
    view = QTableWidget(0, len(headers))
    view.setHorizontalHeaderLabels(headers)
    view.verticalHeader().hide()
    view.setAlternatingRowColors(True)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    header = view.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(len(headers)-1, QHeaderView.ResizeMode.Stretch)
    view.setWordWrap(False)
    return view


def populate(view, rows):
    view.setRowCount(0)
    view.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            item = QTableWidgetItem(value)
            if value:
                item.setToolTip("<span>" + escape(value) + "</span>")
            view.setItem(i, j, item)


def clock_text(entry, day):
    def stamp(at):
        return at.strftime("%H:%M" if at.date() == day else "%m-%d %H:%M")
    return " – ".join(stamp(t) for t in (entry.start, entry.end) if t)


class DayReview(QDialog):
    def __init__(self, owner, day, groups=None):
        super().__init__(owner)
        self.owner = owner
        self.groups = list(groups) if groups is not None else owner.settings.value("life/groups", list(GROUPS), type=list)
        self.destination = None
        self.entries = []
        self.setWindowTitle("当日回顾 · 生活与日程")
        area = owner.screen().availableGeometry()
        self.resize(min(835, int(area.width()*.9)), min(660, int(area.height()*.86)))
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        self.day = QDateEdit(QDate(day), displayFormat="yyyy-MM-dd", calendarPopup=True)
        self.day.setDateRange(QDate(1900, 1, 1), QDate(9998, 12, 31))
        self.day.setKeyboardTracking(False)
        self.day.setAccessibleName("回顾日期")
        self.command(head, "‹", lambda: self.day.setDate(self.day.date().addDays(-1)), "前一天")
        head.addWidget(self.day)
        self.command(head, "›", lambda: self.day.setDate(self.day.date().addDays(1)), "后一天")
        self.command(head, "今天", lambda: self.day.setDate(QDate.currentDate()))
        head.addStretch()
        self.command(head, "时间轴", lambda: self.pick("timeline"))
        self.command(head, "自适应日程", lambda: self.pick("plan"))
        layout.addLayout(head)
        self.status = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        pane = QSplitter(Qt.Orientation.Vertical)
        self.metrics = table(("维度", "指标", "当日记录", "目标与完整度"))
        self.schedule = table(("时间", "来源", "关联安排与记录 · 双击打开"))
        pane.addWidget(self.metrics)
        pane.addWidget(self.schedule)
        pane.setChildrenCollapsible(False)
        pane.setSizes([280, 210])
        layout.addWidget(pane, 1)
        self.schedule.cellDoubleClicked.connect(self.jump)
        self.schedule.itemSelectionChanged.connect(self.sync)
        footer = QHBoxLayout()
        self.open = self.command(footer, "打开选中项", lambda: self.jump(self.schedule.currentRow()))
        self.focus = self.command(footer, "专注…", self.start_focus)
        self.stats = self.command(footer, "番茄钟统计", lambda: self.pick("focus_stats"))
        footer.addStretch()
        self.command(footer, "关闭", self.reject)
        layout.addLayout(footer)
        self.day.dateChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def command(row, label, action, name=None):
        button = QPushButton(label, autoDefault=False)
        button.setAccessibleName(name or label)
        button.clicked.connect(action)
        row.addWidget(button)
        return button

    def refresh(self):
        from .life_page import analyze
        day = self.day.date().toPython()
        self.entries = []
        self.focus.setEnabled(False)
        self.stats.setVisible(False)
        self.open.setEnabled(False)
        self.metrics.setRowCount(0)
        self.schedule.setRowCount(0)
        try:
            report = analyze(self.owner, period_for("day", day), self.groups)
            entries, dense = self.owner.timeline_schedule(*day_bounds(day), groups=set(report.groups))
        except (ValueError, sqlite3.Error, OverflowError):
            self.status.setText("这一天的数据暂不可用。可切换日期或检查源记录。")
            return
        rows = list(review_metrics(report, day))
        populate(self.metrics, rows)
        self.entries = entries
        populate(self.schedule, [(clock_text(e, day), ENTRY_LABELS.get(e.kind, "安排"), e.title) for e in entries])
        self.status.setText(f"已选维度中有 {len(rows)} 项指标、{len(entries)} 个时间点或时段。"
                            + ("高频事件仅列部分。" if dense else "")
                            + "课表为计划，睡眠按醒来日汇总。未记录的数值不按零计算。")
        self.stats.setVisible("focus" in report.groups)
        if entries:
            self.schedule.selectRow(0)
        self.sync()

    def sync(self):
        i = self.schedule.currentRow()
        entry = self.entries[i] if 0 <= i < len(self.entries) else None
        self.open.setEnabled(bool(entry))
        focus = bool(entry and self.owner.widgets.options.pomodoro_enabled and entry.kind == "todo")
        if entry and self.owner.widgets.options.pomodoro_enabled and entry.kind.startswith("plan_"):
            block = self.owner.store.adaptive.get(entry.id)
            focus = bool(block and block["kind"] in ("study", "review") and not block["completed_at"])
        self.focus.setEnabled(focus)

    def pick(self, action, item=None):
        self.destination = (action, self.day.date().toPython(), item)
        self.accept()

    def jump(self, i, *_):
        if 0 <= i < len(self.entries):
            self.pick("entry", self.entries[i])

    def start_focus(self):
        if self.focus.isEnabled():
            self.pick("focus", self.entries[self.schedule.currentRow()])
