"""PySide6 sleep journal, migration preview, and trends."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import sqlite3

from PySide6.QtCore import QDate, QRectF, QTime, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHeaderView,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QTimeEdit, QToolTip, QVBoxLayout, QWidget,
)

from .search_choice import SearchChoice
from .dream_page import DreamPage
from .dreams import report, redact
from .interface_copy import choose_file, message
from .life_goals import remember_goal
from .sleep_analysis import (
    BED_TIME, HRV_BASELINE, LONG, METRICS, RATINGS, SHORT, STAGES, awakening_intervals,
    analysis_single_voice, analysis_trend_voice, daily_sleep_totals, display_duration, duration_seconds, make_record, optional_number,
    hrv_position, score_grade, sleep_breakdown, sleep_continuity,
    sleep_guidance, sleep_interval, sleep_summary,
)
from .sleep_store import duration_fields, normalize_record

FIELDS = (*METRICS, (HRV_BASELINE[0], "个人 HRV 基线下限（ms）"), (HRV_BASELINE[1], "个人 HRV 基线上限（ms）"),
          ("fatigue", "醒后疲劳（0–10）"), ("sleepiness", "醒后困倦（0–10）"))
LENGTHS = (*STAGES, (BED_TIME, "卧床"))
SLEEP_HRV = "average_hrv_ms"
OVERVIEW = (("long_total_seconds", "长睡眠合计", "#008579"), ("sleep_seconds", "主睡眠", "#387ce1"),
            (BED_TIME, "卧床", "#9565bd"), ("awake_seconds", "清醒", "#ce8137"),
            ("light_seconds", "浅睡眠", "#54b5bf"), ("rem_seconds", "REM", "#c14c87"),
            ("deep_seconds", "深睡眠", "#65714a"))
TREND = (("daily_sleep_seconds", "当日睡眠（小时）"), ("overview", "睡眠概览（小时）"), ("sleep_seconds", "主睡眠（小时）"), (BED_TIME, "卧床（小时）"),
         ("sleep_efficiency_percent", "效率（%）"), ("start_offset", "入睡偏差（分钟）"),
         ("end_offset", "起床偏差（分钟）"), ("awakening_count", "夜醒次数"),
         ("awake_seconds", "清醒（分钟）"), ("nap_seconds", "短睡眠（分钟）"),
         *((key, label + "（分钟）") for key, label in STAGES),
         *((key, "睡眠HRV" if key == SLEEP_HRV else label) for key, label in FIELDS if key not in HRV_BASELINE),
         *RATINGS)


def trend_scale(key):
    if key in ("daily_sleep_seconds", "sleep_seconds", BED_TIME):
        return 3600
    return 60 if key.endswith(("_seconds", "_offset")) else 1


def date_field(day):
    field = QDateEdit(QDate(day.year, day.month, day.day), calendarPopup=True)
    field.setDisplayFormat("yyyy-MM-dd")
    field.setMinimumDate(QDate(1900, 1, 2))
    field.setMaximumDate(QDate(9998, 12, 31))
    return field


def buttons(dialog, layout, *, read_only=False):
    types = QDialogButtonBox.StandardButton
    box = QDialogButtonBox(types.Close if read_only else types.Save | types.Cancel)
    for kind, label in ((types.Close, "关闭"), (types.Save, "保存"), (types.Cancel, "取消")):
        if box.button(kind):
            box.button(kind).setText(label)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    return box


class SleepEditor(QDialog):
    def __init__(self, parent, previous):
        super().__init__(parent)
        self.setWindowTitle("编辑睡眠" if previous else "记录睡眠")
        self.resize(475, 585)
        self.previous = previous or {}
        previous = self.previous
        start = datetime.fromisoformat(previous.get("start", "2000-01-01T23:00:00"))
        end = datetime.fromisoformat(previous["end"]) if previous else datetime.combine(date.today(), time(7))
        outer = QVBoxLayout(self)
        area = QScrollArea(widgetResizable=True)
        page = QWidget()
        form = QFormLayout(page)
        self.kind = QComboBox()
        self.kind.addItems([LONG, SHORT])
        self.kind.setCurrentIndex(previous.get("type") == "short")
        self.day = date_field(end.date())
        self.start, self.end = (QTimeEdit(QTime(t.hour, t.minute, t.second)) for t in (start, end))
        for clock in (self.start, self.end):
            clock.setDisplayFormat("HH:mm:ss")
        form.addRow("类型", self.kind)
        form.addRow("醒来日期", self.day)
        form.addRow("开始时间", self.start)
        form.addRow("结束时间", self.end)
        hint = QLabel("开始晚于结束时，开始时间属于前一天。", wordWrap=True)
        form.addRow(hint)
        self.details = QGroupBox("长睡眠详情（可选）")
        form.addRow(self.details)
        details_form = QFormLayout(self.details)
        self.awake = QPlainTextEdit("\n".join(f"{item['start'][11:]}–{item['end'][11:]}"
                                               for item in previous.get("awakenings", [])))
        self.awake.setPlaceholderText("每行一个区间，例如 02:10–02:20")
        self.awake.setFixedHeight(70)
        details_form.addRow("清醒区间", self.awake)
        self.durations = {}
        for key, label in LENGTHS:
            value = previous.get(key)
            if key == BED_TIME and previous.get("time_in_bed_source") != "manual":
                value = None
            hours, minutes = duration_fields(value) if value is not None else ("", "")
            field = QWidget()
            row = QHBoxLayout(field)
            row.setContentsMargins(0, 0, 0, 0)
            self.durations[key] = QLineEdit(hours), QLineEdit(minutes)
            for entry, unit in zip(self.durations[key], ("小时", "分钟")):
                entry.setAccessibleName(f"{label}{unit}")
                row.addWidget(entry)
                row.addWidget(QLabel(unit))
            details_form.addRow(label, field)
        details_form.addRow(QLabel("卧床留空时按睡眠起止时间计算。", wordWrap=True))
        self.values = {}
        for key, label in FIELDS:
            value = previous.get(key)
            self.values[key] = QLineEdit("" if value is None else str(value))
            details_form.addRow(label, self.values[key])
        self.feeling = QPlainTextEdit(previous.get("feeling", ""))
        self.feeling.setFixedHeight(72)
        details_form.addRow("睡眠感受", self.feeling)
        area.setWidget(page)
        outer.addWidget(area)
        self.error = QLabel(wordWrap=True)
        outer.addWidget(self.error)
        for signal in (self.kind.currentIndexChanged, self.day.dateChanged, self.start.timeChanged,
                       self.end.timeChanged, self.awake.textChanged,
                       *(entry.textChanged for entry in self.durations[BED_TIME])):
            signal.connect(self.update_summary)
        self.update_summary()
        buttons(self, outer)

    def timing(self):
        return (self.day.date().toPython(), self.start.time().toString("HH:mm:ss"),
                self.end.time().toString("HH:mm:ss"))

    def update_summary(self):
        long = self.kind.currentIndex() == 0
        self.details.setEnabled(long)
        try:
            day, first, last = self.timing()
            if long:
                row = make_record(day, LONG, first, last, self.awake.toPlainText(),
                                  durations={BED_TIME: tuple(entry.text() for entry in self.durations[BED_TIME])})
                self.error.setText(f"卧床 {display_duration(row[BED_TIME])} · 实际睡眠 "
                                   f"{display_duration(row['sleep_seconds'])}\n"
                                   f"清醒 {row['awakening_count']} 次 · 效率 {row['sleep_efficiency_percent']:.2f}%")
            else:
                start, end = sleep_interval(day, first, last)
                self.error.setText(f"短睡眠 {display_duration(int((end - start).total_seconds()))}")
        except (ValueError, OverflowError) as error:
            self.error.setText(str(error))

    def accept(self):
        try:
            start, end = sleep_interval(*self.timing())
            raw = dict(self.previous)
            if self.kind.currentIndex():
                times = dict(type="short", start=start.isoformat(), end=end.isoformat())
                if any(raw.get(key) != value for key, value in times.items()):
                    if self.previous:
                        times["_legacy_original"] = self.previous.get("_legacy_original", self.previous)
                    raw = times
                self.record = normalize_record(raw)
                super().accept()
                return
            raw.update(type="long", start=start.isoformat(), end=end.isoformat(),
                       awakenings=[dict(start=a.isoformat(), end=b.isoformat())
                                   for a, b in awakening_intervals(self.awake.toPlainText(), start, end)],
                       feeling=self.feeling.toPlainText())
            raw.pop("time_in_bed_source", None)
            for key, label in (*LENGTHS, *FIELDS):
                raw.pop(key, None)
                value = (duration_seconds(tuple(entry.text() for entry in self.durations[key]), label)
                         if key in self.durations else optional_number(self.values[key].text(), label))
                if value is not None:
                    raw[key] = value
                    if key == BED_TIME:
                        raw["time_in_bed_source"] = "manual"
            self.record = normalize_record(raw)
        except (ValueError, OverflowError) as error:
            self.error.setText(str(error))
            return
        super().accept()


class TrendPlot(QWidget):
    def __init__(self):
        super().__init__()
        self.values = {}
        self.baselines = {}
        self.hover_day = None
        self.metric_key = None
        self.setMouseTracking(True)
        self.series = {}
        self.setMinimumHeight(205)
        self.setAccessibleName("睡眠趋势图")

    def set_series(self, first, last, metric, values, *, baselines=None, series=None):
        self.first, self.last = first, last
        self.span = (last - first).days
        self.metric_key = metric
        self.values = values
        self.series = series or {}
        self.baselines = baselines or {}
        if self.hover_day is not None:
            QToolTip.hideText()
        self.hover_day = None
        self.update()

    def plot_area(self):
        return self.rect().adjusted(52, 15, -15, -28)

    def day_at(self, position):
        box = self.plot_area()
        if (not self.values and not self.baselines and not self.series) or box.width() < 2 or not box.contains(position):
            return None
        index = round(self.span * (position.x() - box.left()) / (box.width() - 1))
        return self.first + timedelta(days=index)

    def mouseMoveEvent(self, event):
        position = event.position().toPoint()
        day = self.day_at(position)
        if day != self.hover_day or (day is not None and not QToolTip.isVisible()):
            self.hover_day = day
            if day is None:
                QToolTip.hideText()
            else:
                label = dict(TREND)[self.metric_key]
                value = self.values.get(day)
                scale = trend_scale(self.metric_key)
                if self.metric_key == "overview":
                    detail = "\n".join(f"{name}  {display_duration(points[day]) if day in points else '无记录'}"
                                       for _, name, color in OVERVIEW for points in (self.series.get(color, {}),))
                elif self.metric_key == SLEEP_HRV:
                    baseline = self.baselines.get(day, (None, None))
                    detail = "\n".join(f"{name}  {number:g} ms" if number is not None else f"{name}  无记录"
                                       for name, number in zip(("HRV", "基线下限", "基线上限"), (value, *baseline)))
                elif value is None:
                    detail = "无记录"
                elif scale == 1:
                    detail = f"{value:g}"
                else:
                    detail = ("−" if value < 0 else "") + display_duration(abs(value))
                QToolTip.showText(event.globalPosition().toPoint(), f"{day.isoformat()} · {label}\n{detail}",
                                  self, self.plot_area())
            self.update()

    def leaveEvent(self, event):
        if self.hover_day is not None:
            self.hover_day = None
            QToolTip.hideText()
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = self.plot_area()
        scale = trend_scale(self.metric_key) if self.metric_key else 1
        points = [value / scale for value in self.values.values()]
        points.extend(value / 3600 for series in self.series.values() for value in series.values())
        points.extend(bound for pair in self.baselines.values() for bound in pair if bound is not None)
        ink = self.palette().text().color()
        painter.setPen(ink)
        if not points:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "该时段没有此指标的记录")
            return
        low, high = min(0, min(points)), max(0, max(points))
        if high == low:
            high = low + 1
        for i in range(3):
            y = box.bottom() - round(box.height() * i / 2)
            painter.setPen(self.palette().mid().color())
            painter.drawLine(box.left(), y, box.right(), y)
            painter.setPen(ink)
            painter.drawText(3, y + 4, f"{low + (high - low) * i / 2:.3g}")
        def x_coord(day):
            return box.left() + round((box.width() - 1) * (day - self.first).days / max(1, self.span))

        def y_coord(value):
            return box.bottom() - round((box.height() - 1) * (value - low) / (high - low))

        if self.baselines:
            half_day = (box.width() - 1) / (2 * max(1, self.span))
            shade = QColor("#2d91cd")
            shade.setAlpha(60)
            for day, (lower, upper) in self.baselines.items():
                if lower is None or upper is None:
                    continue
                center = x_coord(day)
                left = max(box.left(), center - half_day) if self.span else box.left()
                right = min(box.right(), center + half_day) if self.span else box.right()
                y = y_coord(upper)
                painter.fillRect(QRectF(left, y, max(1, right - left), max(1, y_coord(lower) - y)), shade)

        if self.hover_day is not None:
            x = x_coord(self.hover_day)
            painter.setPen(QPen(ink, 1, Qt.PenStyle.DotLine))
            painter.drawLine(x, box.top(), x, box.bottom())
        for color, series in (self.series or {"#2d91cd": self.values}).items():
            previous = None
            for day, value in sorted(series.items()):
                x = x_coord(day)
                y = y_coord(value / (3600 if self.series else scale))
                painter.setPen(QPen(QColor(color), 2))
                if previous and (day - previous[0]).days == 1:
                    painter.drawLine(previous[1], previous[2], x, y)
                painter.drawEllipse(x - 2, y - 2, 4, 4)
                previous = day, x, y
        painter.setPen(ink)
        painter.drawText(box.left(), self.height() - 7, self.first.strftime("%m-%d"))
        if self.span:
            painter.drawText(box.right() - 41, self.height() - 7, self.last.strftime("%m-%d"))


class SleepStrip(QWidget):
    def __init__(self, record):
        super().__init__()
        self.record = record
        self.setFixedHeight(22)
        self.setAccessibleName("蓝色为实际睡眠，橙色为清醒区间")

    def paintEvent(self, event):
        painter = QPainter(self)
        start, end = (datetime.fromisoformat(self.record[key]) for key in ("start", "end"))
        span = (end - start).total_seconds()
        band = self.rect().adjusted(0, 3, 0, -3)
        painter.fillRect(band, QColor("#367eb5"))
        for row in self.record.get("awakenings", []):
            left, right = (round(band.width() * (datetime.fromisoformat(row[key]) - start).total_seconds() / span)
                           for key in ("start", "end"))
            painter.fillRect(left, band.y(), max(1, right - left), band.height(), QColor("#ce8137"))


class SleepPage(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.store = owner.store.sleep
        self.last_pet_check = None
        layout = QVBoxLayout(self)
        self.routine_box = QGroupBox("作息")
        self.sleep_status = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.sleep_status.setProperty("tone_dynamic", True)
        QVBoxLayout(self.routine_box).addWidget(self.sleep_status)
        owner.widgets.routine_visibility_changed.connect(self.routine_box.setVisible)
        owner.widgets.routine_changed.connect(self.sleep_status.setText)
        owner.widgets.render(datetime.now())
        layout.addWidget(self.routine_box)
        self.routine_box.setVisible(owner.widgets.options.sleep_enabled)
        self.tab = QTabWidget()
        layout.addWidget(self.tab)
        records = QWidget()
        self.tab.addTab(records, "记录")
        box = QVBoxLayout(records)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("醒来日期", "类型", "时段", "实际睡眠"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit())
        box.addWidget(self.table)
        for actions in (
            (("记录", lambda: self.edit(new=True)), ("编辑", self.edit), ("移入回收站", self.discard), ("单次分析", self.single)),
            (("触发个性化建议", self.trigger_sleep_advice), ("触发评分建议", self.trigger_rating_advice)),
            (("每日评分", self.ratings), ("导入 JSON…", self.import_file), ("预览 / 导出 JSON…", self.export_range)),
        ):
            line = QHBoxLayout()
            for label, callback in actions:
                button = QPushButton(label)
                button.clicked.connect(callback)
                line.addWidget(button)
            line.addStretch()
            box.addLayout(line)
        trends = QWidget()
        self.tab.addTab(trends, "趋势与作息")
        body = QVBoxLayout(trends)
        filters = QHBoxLayout()
        self.period = QComboBox()
        for days in (3, 7, 14, 30):
            self.period.addItem(f"最近 {days} 天", days)
        self.period.addItem("自定义", None)
        self.period.setCurrentIndex(1)
        self.first, self.last = date_field(date.today() - timedelta(days=6)), date_field(date.today())
        for widget in (self.period, self.first, self.last):
            filters.addWidget(widget)
        body.addLayout(filters)
        choices = QHBoxLayout()
        self.trend_metric = SearchChoice("睡眠趋势指标")
        for key, label in TREND:
            self.trend_metric.addItem(label, key)
        choices.addWidget(self.trend_metric, 1)
        plan = QPushButton("作息计划与目标…")
        plan.clicked.connect(self.plan)
        choices.addWidget(plan)
        self.show_dreams = QCheckBox("梦境统计")
        choices.addWidget(self.show_dreams)
        self.show_dreams.toggled.connect(self.trends)
        self.journal = DreamPage(self)
        self.tab.addTab(self.journal, "梦境日志")
        body.addLayout(choices)
        self.hrv_legend = QLabel("蓝线和圆点为睡眠 HRV，阴影为当日个人基线范围（毫秒）。", wordWrap=True)
        body.addWidget(self.hrv_legend)
        self.plot = TrendPlot()
        body.addWidget(self.plot)
        self.report = QPlainTextEdit(readOnly=True)
        body.addWidget(self.report, 1)
        self.owner.appearance_changed.connect(self.trends)
        for signal in (self.period.currentIndexChanged, self.first.dateChanged, self.last.dateChanged,
                       self.trend_metric.currentIndexChanged):
            signal.connect(self.trends)
        self.refresh()

    def selected(self):
        row = self.table.currentRow()
        return self.keys[row] if 0 <= row < len(self.keys) else None

    def refresh(self, key=None):
        self.rows = self.store.records()
        self.keys = list(reversed(self.rows))
        self.table.setRowCount(len(self.keys))
        for i, id_ in enumerate(self.keys):
            row = self.rows[id_]
            period = f"{row['start'][11:16]}–{row['end'][11:16]}"
            if row["start"][:10] != row["end"][:10]:
                period = "前日 " + period
            for col, value in enumerate((row["end"][:10], LONG if row["type"] == "long" else SHORT,
                                         period, display_duration(row["sleep_seconds"]))):
                self.table.setItem(i, col, QTableWidgetItem(value))
        if key in self.keys:
            self.table.selectRow(self.keys.index(key))
        self.journal.refresh()
        self.trends()

    def edit(self, checked=False, *, new=False):
        key = None if new else self.selected()
        if not new and key is None:
            return
        editor = SleepEditor(self, self.rows.get(key))
        if self.owner.exec_dialog(editor):
            try:
                new_key = self.store.save(editor.record, key)
            except (ValueError, sqlite3.Error):
                message(self, "warning", "睡眠管理", "未能保存睡眠记录。")
            else:
                self.refresh(new_key)
                self.owner.update_countdowns(datetime.now(), force=True)
        editor.deleteLater()

    def discard(self):
        key = self.selected()
        if key and QMessageBox.question(self, "睡眠管理", "将选中的睡眠记录移入回收站？") == QMessageBox.StandardButton.Yes:
            self.owner.perform(lambda: self.store.delete(key, datetime.now()), parent=self)
            self.refresh()
            self.owner.update_countdowns(datetime.now(), force=True)

    def _read_view(self, title, content, record=None, *, cues=()):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(540, 470)
        layout = QVBoxLayout(dialog)
        if record is not None:
            layout.addWidget(QLabel("实际睡眠（蓝色） · 清醒区间（橙色）"))
            layout.addWidget(SleepStrip(record))
            key = self.selected()
            def open_journal():
                self.journal.search.clear()
                self.journal.clarity.setCurrentIndex(0)
                self.journal.refresh(key)
                self.tab.setCurrentWidget(self.journal)
                dialog.accept()
            count = len(self.store.dreams.rows(key))
            layout.addWidget(QPushButton(f"梦境日志（{count}） · 添加 / 查看 / 编辑", clicked=open_journal))
            if record["type"] == "long":
                rows = sleep_breakdown(record)
                table = QTableWidget(len(rows), 4)
                table.setHorizontalHeaderLabels(("阶段", "时长", "占实际睡眠", "占起止区间"))
                table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
                table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
                table.verticalHeader().hide()
                table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
                for i, row in enumerate(rows):
                    for j, value in enumerate(row):
                        item = QTableWidgetItem(value)
                        if j:
                            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                        table.setItem(i, j, item)
                table.resizeRowsToContents()
                table.setMinimumHeight(table.horizontalHeader().sizeHint().height() +
                                       sum(table.rowHeight(i) for i in range(len(rows))) + 4)
                layout.addWidget(table)
        field = QPlainTextEdit(readOnly=True)
        def refresh_text():
            field.setPlainText(self.analysis_copy(cues, content))
        refresh_text()
        layout.addWidget(field)
        buttons(dialog, layout, read_only=True)
        if cues:
            self.owner.appearance_changed.connect(refresh_text)
        try:
            self.owner.exec_dialog(dialog)
        finally:
            if cues:
                self.owner.appearance_changed.disconnect(refresh_text)
            dialog.deleteLater()

    def analysis_copy(self, cues, content):
        if not cues:
            return content
        voice = "\n".join(self.owner.copy_text(f"sleep.analysis.{cue}") for cue in cues)
        return f"分析寄语\n{voice}\n\n{content}"

    def single(self):
        key = self.selected()
        if not key:
            return
        row = self.rows[key]
        longest, awake = sleep_continuity(row)
        lines = [f"{row['start']} 至 {row['end']}", f"卧床 {display_duration(row[BED_TIME])}",
                 f"实际睡眠 {display_duration(row['sleep_seconds'])} · 效率 {row['sleep_efficiency_percent']:g}%",
                 f"夜醒 {row['awakening_count']} 次 · 最长清醒 {display_duration(awake)}",
                 f"最长连续睡眠 {display_duration(longest)}"]
        stage_total = sum(row.get(stage, 0) for stage, _ in STAGES)
        if stage_total > row["sleep_seconds"]:
            lines.append(f"已记录阶段合计超过实际睡眠 {display_duration(stage_total - row['sleep_seconds'])}，"
                         "可核对设备记录。")
        elif all(stage in row for stage, _ in STAGES) and stage_total < row["sleep_seconds"]:
            lines.append(f"阶段合计比实际睡眠少 {display_duration(row['sleep_seconds'] - stage_total)}。")
        lines.extend(f"{label}  {row[key]:g}" for key, label in FIELDS if key in row)
        if (position := hrv_position(row)) is not None:
            labels = {"low": "低于个人基线", "high": "高于个人基线", "within": "位于个人基线内",
                      "unknown": "缺少个人基线"}
            lines.append(f"HRV {labels[position]}")
        if row.get("feeling"):
            lines.extend(("", row["feeling"]))
        stamp = row["end"][:10]
        day = date.fromisoformat(stamp)
        total = daily_sleep_totals(self.store.records(first=day, last=day).values())[stamp]
        target = self.target() * 60
        lines.append(f"当日已记录睡眠 {display_duration(total)} · 个人目标 {display_duration(target)}")
        if total < target:
            lines.append(f"已记录总量比目标少 {display_duration(target - total)}")
        rating = self.store.ratings().get(stamp, {})
        if "sleep_score" in rating:
            score = rating["sleep_score"]
            lines.append(f"睡眠评分 {score:g} · {score_grade(score)[1]}")
        if "user_percentile" in rating:
            lines.append(f"超过用户（%） {rating['user_percentile']:g}")
        cues = analysis_single_voice(row, rating, daily_total=total, target=target)
        self._read_view("单次睡眠分析", "\n".join(lines), row, cues=cues)

    def ratings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("每日睡眠评分")
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        key = self.selected()
        day = date_field(date.fromisoformat(self.rows[key]["end"][:10]) if key else date.today())
        form.addRow("日期", day)
        fields = {key: QLineEdit() for key, label in RATINGS}
        for key, label in RATINGS:
            fields[key].setObjectName(key)
            form.addRow(label, fields[key])
        grade = QLabel()
        form.addRow("等级", grade)
        layout.addLayout(form)
        remove = QPushButton("将这一天的评分移入回收站")
        layout.addWidget(remove)
        controls = buttons(dialog, layout)
        controls.accepted.disconnect()
        notice = QLabel(wordWrap=True)
        layout.addWidget(notice)

        def update_grade():
            try:
                score = optional_number(fields["sleep_score"].text(), "睡眠评分", 100)
            except ValueError:
                grade.setText("请输入 0–100")
            else:
                grade.setText("—" if score is None else score_grade(score)[1])

        def load():
            existing = self.store.ratings().get(day.date().toString("yyyy-MM-dd"), {})
            for key, widget in fields.items():
                widget.setText(str(existing.get(key, "")))
            remove.setEnabled(bool(existing))
            update_grade()

        def save():
            date_key = day.date().toString("yyyy-MM-dd")
            existing = self.store.ratings().get(date_key, {})
            previous_score = existing.get("sleep_score")
            try:
                for key, label in RATINGS:
                    value = optional_number(fields[key].text(), label, 100)
                    if value is not None:
                        existing[key] = value
                    else:
                        existing.pop(key, None)
                if existing:
                    self.store.save_rating(date_key, existing)
                else:
                    self.store.delete(date_key, datetime.now(), daily=True)
            except (ValueError, sqlite3.Error) as error:
                notice.setText(str(error))
                return
            score = existing.get("sleep_score")
            if score is not None and score != previous_score:
                self.rating_notice(date_key, score)
            dialog.accept()

        def discard():
            if QMessageBox.question(dialog, "每日评分", "将这一天的评分移入回收站？") == QMessageBox.StandardButton.Yes:
                self.owner.perform(lambda: self.store.delete(day.date().toString("yyyy-MM-dd"), datetime.now(), daily=True),
                                   parent=dialog)
                load()

        controls.accepted.connect(save)
        fields["sleep_score"].textChanged.connect(update_grade)
        remove.clicked.connect(discard)
        day.dateChanged.connect(load)
        load()
        self.owner.exec_dialog(dialog)
        dialog.deleteLater()
        self.trends()

    def target(self):
        return min(1440, max(1, self.owner.settings.value("sleep/goal_minutes", 480, type=int)))

    def advice_day(self):
        key = self.selected()
        return date.fromisoformat(self.rows[key]["end"][:10]) if key else date.today()

    def deliver_sleep_notice(self, title, body, *, manual):
        if manual:
            self.owner.show_reminder_popup(title, body)
        else:
            self.owner.notify(title, body, page=self.owner.pages.indexOf(self))

    def rating_notice(self, stamp, score, *, manual=False):
        level, grade = score_grade(score)
        self.owner.desktop_pet.speak(f"rating_{level}", score=f"{score:g}")
        voice = self.owner.copy_text(f"sleep.analysis.score_{level}")
        self.deliver_sleep_notice("睡眠评分建议", f"{stamp} · {score:g} 分 · {grade}\n{voice}", manual=manual)

    def trigger_rating_advice(self):
        stamp = self.advice_day().isoformat()
        score = self.store.ratings().get(stamp, {}).get("sleep_score")
        if score is None:
            message(self, "information", "睡眠评分建议", f"{stamp} 暂无睡眠评分。")
            return
        self.rating_notice(stamp, score, manual=True)

    def sleep_advice_notice(self, day, records, *, manual=False):
        stamp = day.isoformat()
        total = daily_sleep_totals(records)[stamp]
        target = self.target() * 60
        if total < target:
            duration = display_duration(target - total)
            self.owner.desktop_pet.speak("shortfall", duration=duration)
            voice = self.owner.copy_text("routine.sleep_shortfall", duration=duration)
        else:
            kind = "long" if any(row["type"] == "long" for row in records) else "nap"
            voice = self.owner.copy_text(f"sleep.analysis.{kind}")
            self.owner.pet_text(f"sleep.analysis.{kind}")
        self.deliver_sleep_notice("睡眠目标提示", f"{stamp} · 已记录 {display_duration(total)}\n{voice}", manual=manual)

    def trigger_sleep_advice(self):
        day = self.advice_day()
        records = list(self.store.records(first=day, last=day).values())
        if not records:
            message(self, "information", "睡眠目标提示", f"{day} 暂无睡眠记录。")
            return
        self.sleep_advice_notice(day, records, manual=True)

    def tell_pet(self, now):
        pet = self.owner.desktop_pet
        if not (self.owner.widgets.options.sleep_enabled and pet.options.enabled and pet.options.bubbles
                and self.owner.settings.value("sleep/pet_tips", True, type=bool)):
            return
        second = now.replace(microsecond=0)
        if self.last_pet_check == second:
            return
        self.last_pet_check = second
        day = now.date()
        stamp = day.isoformat()
        if self.owner.settings.value("sleep/pet_reminded", "", type=str) >= stamp:
            return
        if pet.bubble_queue:
            return
        try:
            records = self.store.records(first=day, last=day)
        except sqlite3.Error:
            return
        completed = [row for row in records.values() if datetime.fromisoformat(row["end"]) <= now]
        if not any(row["type"] == "long" for row in completed):
            return
        total = daily_sleep_totals(completed)[stamp]
        if total < self.target() * 60:
            self.sleep_advice_notice(day, completed)
            self.owner.settings.setValue("sleep/pet_reminded", stamp)
            self.owner.settings.sync()

    def plan(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("作息计划与目标")
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        options = self.owner.widgets.options
        bed, wake = (QTimeEdit(QTime.fromString(value, "HH:mm:ss")) for value in (options.bedtime, options.wake_time))
        for field in (bed, wake):
            field.setDisplayFormat("HH:mm:ss")
        target = QSpinBox(minimum=1, maximum=1440, value=self.target(), suffix=" 分钟")
        form.addRow("计划就寝", bed)
        form.addRow("计划起床", wake)
        form.addRow("每日睡眠目标", target)
        pet_tips = QCheckBox("桌宠提示实际睡眠低于个人目标",
                             checked=self.owner.settings.value("sleep/pet_tips", True, type=bool))
        form.addRow(pet_tips)
        layout.addLayout(form)
        buttons(dialog, layout)
        if self.owner.exec_dialog(dialog):
            with self.store.db:
                remember_goal(self.store.db, "sleep", target.value())
            self.owner.settings.setValue("sleep/goal_minutes", target.value())
            self.owner.settings.setValue("sleep/pet_tips", pet_tips.isChecked())
            self.owner.widgets.configure(replace(options, bedtime=bed.time().toString("HH:mm:ss"),
                                                 wake_time=wake.time().toString("HH:mm:ss")))
            self.trends()
            self.owner.update_countdowns(datetime.now(), force=True)
        dialog.deleteLater()

    def trends(self):
        days = self.period.currentData()
        self.first.setEnabled(days is None)
        self.last.setEnabled(days is None)
        first, last = (self.first.date().toPython(), self.last.date().toPython()) if days is None else (
            date.today() - timedelta(days=days - 1), date.today())
        key = self.trend_metric.currentData()
        self.hrv_legend.setVisible(key in ("overview", SLEEP_HRV))
        self.hrv_legend.setText(("　".join(f'<span style="color:{color}">●</span> {name}'
                                         for _, name, color in OVERVIEW) + "　（除合计外均为主睡眠）")
                                if key == "overview" else "蓝线和圆点为睡眠 HRV，阴影为当日个人基线范围（毫秒）。")
        if first > last:
            self.report.setPlainText("结束日期不能早于开始日期。")
            self.plot.set_series(first, first, None, {})
            return
        options = self.owner.widgets.options
        summary = sleep_summary(self.store.records(first=first, last=last), self.store.ratings(), first, last,
                                60 * self.target(), bedtime=time.fromisoformat(options.bedtime),
                                wake_time=time.fromisoformat(options.wake_time))
        mapping = summary["daily"]
        values = {date.fromisoformat(day): row[key] for day, row in mapping.items() if key in row}
        baselines = {date.fromisoformat(day): tuple(row.get(bound) for bound in HRV_BASELINE)
                     for day, row in mapping.items() if any(bound in row for bound in HRV_BASELINE)} if key == SLEEP_HRV else {}
        series = {color: {date.fromisoformat(day): row[field] for day, row in mapping.items()
                          if row.get(field) is not None} for field, _, color in OVERVIEW} if key == "overview" else {}
        self.plot.set_series(first, last, key, values, baselines=baselines, series=series)
        lines = [f"{first} 至 {last} · 主睡眠 {summary['nights']} 天 · 短睡眠 {summary['naps']} 次",
                 f"计划就寝 {options.bedtime} · 起床 {options.wake_time} · 目标 {self.target()} 分钟",
                 "当日睡眠按醒来日期合计全部长睡眠和短睡眠。主睡眠指当天最长的一次长睡眠。正偏差表示比计划晚。"]
        if summary["nights"]:
            lines.append(f"最短主睡眠 {display_duration(summary['shortest'])} · "
                         f"最长主睡眠 {display_duration(summary['longest'])}")
        if summary["naps"]:
            lines.append(f"平均每次短睡眠 {display_duration(round(summary['average_nap']))} · "
                         f"10–20 分钟 {summary['naps_10_to_20']} 次")
        for field, label in (("bedtime_spread", "入睡时间波动"), ("wake_spread", "起床时间波动")):
            if summary[field] is not None:
                lines.append(f"{label}  {display_duration(summary[field])}")
        for item, label in TREND:
            value = summary["averages"].get(item)
            if value is not None:
                unit = " ms" if item == SLEEP_HRV else ""
                lines.append(f"平均{label}  {value / trend_scale(item):.2f}{unit}")
        for field, label in (("sleep_score", "最近评分"), ("average_hrv_ms", "最近平均 HRV")):
            latest = next(((day, row[field]) for day, row in reversed(mapping.items()) if field in row), None)
            if latest:
                day, value = latest
                detail = f"{value:g} 分 · {score_grade(value)[1]}" if field == "sleep_score" else f"{value:g} 毫秒"
                lines.append(f"{label} · {day} · {detail}")
        lines.extend(("", *sleep_guidance(summary), "",
                      "参考资料：CDC 睡眠概览 · NHLBI 健康睡眠习惯 · AASM 消费级睡眠技术立场声明"))
        if summary["recorded_days"]:
            lines.extend(("", "逐日睡眠"))
            for day, row in mapping.items():
                if "daily_sleep_seconds" not in row:
                    continue
                detail = f"{day} · 当日睡眠 {display_duration(row['daily_sleep_seconds'])}"
                if "start" in row:
                    prefix = "前日 " if row["start"][:10] != day else ""
                    detail += f" · 主睡眠 {prefix}{row['start'][11:16]}–{row['end'][11:16]}"
                score = row.get("sleep_score")
                if score is not None:
                    detail += f" · {score:g} 分 / {score_grade(score)[1]}"
                lines.append(detail)
        if self.show_dreams.isChecked():
            lines.insert(0, report(self.store.records(first=first,last=last), self.store.dreams.rows(),
                                   mapping, self.owner.store.activity.rows(first,last)))
        self.report.setPlainText(self.analysis_copy(analysis_trend_voice(summary), "\n".join(lines)))

    def import_file(self):
        path = choose_file(self, "导入旧版或备份睡眠数据", "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and "version" in data:
                data = data.get("sleep")
            preview = self.store.import_data(data, preview=True)
        except (ValueError, OSError, sqlite3.Error):
            message(self, "warning", "睡眠导入", "文件无法读取或不符合睡眠 JSON 格式。")
            return
        text = f"梦境 {preview['dreams']} 条，新增记录 {preview['added']} 条，重复 {preview['duplicate']} 条，评分 {preview['ratings']} 天，冲突保留 {preview['conflicts']} 项。"
        if preview["invalid"]:
            self._read_view("睡眠导入校验", text + "\n\n" + "\n".join(preview["invalid"]))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("睡眠导入预览")
        dialog.resize(505, 410)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(text, wordWrap=True))
        layout.addWidget(QPlainTextEdit("\n".join(preview["sample"]) or "没有新增的睡眠记录。", readOnly=True))
        controls = buttons(dialog, layout)
        controls.button(QDialogButtonBox.StandardButton.Save).setText("合并到本机")
        approved = self.owner.exec_dialog(dialog)
        dialog.deleteLater()
        if not approved:
            return
        try:
            with self.store.transaction():
                result = self.store.import_data(data)
        except (ValueError, sqlite3.Error):
            message(self, "warning", "睡眠导入", "未能导入睡眠记录。")
            return
        self.refresh()
        self.owner.update_countdowns(datetime.now(), force=True)
        message(self, "information", "睡眠导入", f"已合并 {result['dreams']} 条梦境、{result['added']} 条睡眠记录和 {result['ratings']} 天评分。")

    def export_range(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("按醒来日期预览和导出")
        dialog.resize(560, 440)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        all_data = self.store.export()
        days = sorted(set(all_data["daily_ratings"]) | {row["end"][:10] for row in all_data["records"].values()})
        first = date_field(date.fromisoformat(days[0]) if days else date.today())
        last = date_field(date.fromisoformat(days[-1]) if days else date.today())
        form.addRow("开始日期", first)
        form.addRow("结束日期", last)
        include, body, tags = (QCheckBox(label) for label in ("含梦境", "含标题、正文及关联说明", "含私人标签"))
        privacy = QHBoxLayout()
        for option in (include, body, tags):
            privacy.addWidget(option)
        form.addRow(privacy)
        layout.addLayout(form)
        status = QLabel(wordWrap=True)
        layout.addWidget(status)
        viewer = QPlainTextEdit(readOnly=True)
        layout.addWidget(viewer, 1)
        box = buttons(dialog, layout, read_only=True)
        save = box.addButton("另存为 JSON…", QDialogButtonBox.ButtonRole.ActionRole)

        def update():
            body.setEnabled(include.isChecked())
            tags.setEnabled(include.isChecked())
            begin, end = (field.date().toString("yyyy-MM-dd") for field in (first, last))
            records = {key: row for key, row in all_data["records"].items() if begin <= row["end"][:10] <= end}
            ratings = {day: row for day, row in all_data["daily_ratings"].items() if begin <= day <= end}
            if begin > end:
                status.setText("结束日期不能早于开始日期。")
                viewer.clear()
            else:
                status.setText(f"睡眠记录 {len(records)} 条 · 每日评分 {len(ratings)} 天")
                export = dict(start_date=begin, end_date=end, records=records, daily_ratings=ratings)
                if include.isChecked():
                    export["dreams"] = redact([r for r in all_data["dreams"] if r["sleep_id"] in records],
                                              body.isChecked(), tags.isChecked())
                viewer.setPlainText(json.dumps(export, ensure_ascii=False, indent=2))
            save.setEnabled(bool(records or ratings))

        for option in (include, body, tags):
            option.toggled.connect(update)
        first.dateChanged.connect(update)
        last.dateChanged.connect(update)
        save.clicked.connect(lambda: self.export_file(viewer.toPlainText(), parent=dialog))
        update()
        self.owner.exec_dialog(dialog)
        dialog.deleteLater()

    def export_file(self, payload, *, parent):
        path = choose_file(parent, "导出睡眠数据", "JSON (*.json)", filename="CampusWidgets-sleep.json")
        if path:
            if Path(path).exists():
                message(parent, "warning", "睡眠导出", "请使用新文件名，保留现有睡眠记录文件。")
                return
            def write():
                with Path(path).open("x", encoding="utf-8") as file:
                    file.write(payload + "\n")
            self.owner.perform(write, parent=parent)
