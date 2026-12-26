"""Compact, theme-aware charts for the same daily series used in the report."""
from collections import defaultdict
from datetime import timedelta
from math import ceil
from statistics import mean

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from .life_report import number
from .life_stats import METRICS
from .theme_engine import blend

CHARTS = {"line": "趋势", "bars": "分布", "calendar": "时间热力图", "scatter": "散点关联"}
CENTER = Qt.AlignmentFlag.AlignCenter


def histogram(values):
    """Equal-width bins, left-closed except for the inclusive final upper bound."""
    low, high = min(values), max(values)
    if high == low:
        return [(number(low), len(values))]
    n = min(8, max(2, ceil(len(values) ** 0.5)))
    step = (high-low)/n
    counts = [0] * n
    for v in values:
        counts[min(n - 1, int((v-low)/step))] += 1
    return [(f"[{number(low+i*step)}, {number(low+(i+1)*step)}{']' if i == n-1 else ')'}", count)
            for i, count in enumerate(counts)]


class LifeChart(QWidget):
    day_selected = Signal(object)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.report = None
        self.hits = []
        self.dates = []
        self.setMouseTracking(True)
        self.setMinimumHeight(216)
        self.setAccessibleName("综合生活分析图")

    def display(self, report, reference, mode, key, other=None, lag=0):
        self.report, self.reference = report, reference
        self.mode, self.key, self.other, self.lag = mode, key, other, lag
        self.hits.clear()
        self.dates.clear()
        self.setMinimumHeight(max(216, self.fontMetrics().height()*11))
        self.update()

    def nearby(self, pos):
        return sorted(((pos-area.center()).manhattanLength(), -i) for i, (area, _) in enumerate(self.hits)
                      if area.contains(pos))

    def mouseMoveEvent(self, event):
        hits = self.nearby(event.position())
        if hits:
            tips = [self.hits[-idx][1] for _, idx in hits[:5]]
            if len(hits) > 5:
                tips.append(f"另外 {len(hits)-5} 项")
            if self.dates and self.dates[-hits[0][1]]:
                tips.append("双击打开最近数据点的当日回顾")
            QToolTip.showText(event.globalPosition().toPoint(), "\n".join(tips), self)
        else:
            QToolTip.hideText()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.dates:
            hits = self.nearby(event.position())
            if hits:
                day = self.dates[-hits[0][1]]
                if day:
                    QToolTip.hideText()
                    self.day_selected.emit(day)
                    event.accept()
                    return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):
        QToolTip.hideText()

    def paintEvent(self, event):
        self.hits.clear()
        self.dates.clear()
        colors = self.owner.colors
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.ink = QColor(colors["text"])
            self.muted = QColor(colors["muted"])
            self.grid = QColor(colors["border"])
            self.primary = QColor(colors["accent"])
            self.secondary = QColor(colors["pomodoro"]["focus"]["fill"])
            if self.primary.name() == self.secondary.name():
                self.secondary = QColor(colors["pomodoro"]["break"]["fill"])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(colors["field"]))
            p.drawRoundedRect(QRectF(self.rect()), 9, 9)
            p.setPen(self.muted)
            if not self.report or not self.key:
                p.drawText(self.rect(), CENTER, "所选范围暂无数据")
                return
            self.h = self.fontMetrics().height() + 3
            area = QRectF(self.rect()).adjusted(13, self.h + 6, -13, -self.h - 7)
            series = self.report.series(self.key)
            if self.mode == "scatter":
                points = self.report.pairs(self.key, self.other, self.lag) if self.other else []
                if points:
                    self.scatter(p, area, points)
                    return
            elif self.mode == "line" and (series or self.reference and self.reference.series(self.key)):
                self.line(p, area, series)
                return
            elif series and self.mode == "bars":
                self.bars(p, area, series)
                return
            elif series and self.mode == "calendar":
                self.calendar(p, area, series)
                return
            p.drawText(self.rect(), CENTER, "无可配对日期" if self.mode == "scatter" else "所选范围暂无数据")

    def captions(self, p, area, left, right):
        p.setPen(self.muted)
        rect = QRectF(area.left(), area.bottom()+3, area.width(), self.h)
        p.drawText(rect, Qt.AlignmentFlag.AlignLeft, left)
        p.drawText(rect, Qt.AlignmentFlag.AlignRight, right)

    def axes(self, p, area, values):
        low, high = min(values), max(values)
        if low == high:
            low, high = min(0, low-1), max(0, high+1)
        width = max(self.fontMetrics().horizontalAdvance(number(v)) for v in (low, high, (low + high)/2)) + 9
        area.setLeft(area.left() + width)
        for i in range(3):
            y = area.bottom() - area.height()*i/2
            p.setPen(self.grid)
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(self.muted)
            p.drawText(QRectF(1, y-self.h/2, area.left()-8, self.h),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, number(low+(high-low)*i/2))
        return lambda v: area.bottom() - area.height()*(v-low)/(high-low)

    def dot(self, p, point, title, color, day):
        self.dates.append(day)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(point, 3.8, 3.8)
        self.hits.append((QRectF(point.x()-6, point.y()-6, 12, 12), title))

    def line(self, p, area, series):
        rows = [(self.report.period, series, self.primary, "本期")]
        if self.reference:
            rows.append((self.reference.period, self.reference.series(self.key), self.secondary, "对照"))
        scale = self.axes(p, area, [v for _, data, _, _ in rows for v in data.values()])
        days = max(row[0].length for row in rows)
        for period, data, color, title in reversed(rows):
            prev = prev_day = None
            for day, v in data.items():
                x = (day - period.first).days / (days-1) if days > 1 else .5
                pt = QPointF(area.left() + x*area.width(), scale(v))
                if prev is not None and (day-prev_day).days == 1:
                    pen = QPen(color, 2)
                    if title == "对照":
                        pen.setStyle(Qt.PenStyle.DashLine)
                    p.setPen(pen)
                    p.drawLine(prev, pt)
                self.dot(p, pt, f"{title} {day}　{number(v)} {METRICS[self.key].unit}", color, day)
                prev, prev_day = pt, day
        if self.reference:
            self.captions(p, area, "第 1 天", f"第 {days} 天" if days > 1 else "")
        else:
            self.captions(p, area, str(self.report.period.first), str(self.report.period.last) if days > 1 else "")

    def bars(self, p, area, series):
        bins = histogram(list(series.values()))
        height = max(v for _, v in bins)
        dx = area.width() / len(bins)
        for i, (label, count) in enumerate(bins):
            x = area.left() + dx*i
            h = (area.height()-self.h) * count / height
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.primary)
            p.drawRoundedRect(QRectF(x+dx*.12, area.bottom()-h, dx*.76, h), 3, 3)
            p.setPen(self.ink)
            p.drawText(QRectF(x, area.bottom()-h-self.h, dx, self.h), CENTER, str(count))
            self.hits.append((QRectF(x, area.top(), dx, area.height()), f"{label} {METRICS[self.key].unit} · {count} 天"))
        self.captions(p, area, "最小 " + number(min(series.values())), "最大 " + number(max(series.values())))

    def calendar(self, p, area, series):
        period = self.report.period
        origin = period.first - timedelta(days=period.first.weekday())
        weeks = (period.last-origin).days//7 + 1
        area.setLeft(area.left()+self.h)
        stride = max(1, ceil(weeks / max(1, int(area.width()/9))))
        groups = defaultdict(list)
        for day, v in series.items():
            groups[(day-origin).days//(7*stride), day.weekday()].append((day, v))
        cols = ceil(weeks/stride)
        dx, dy = area.width()/cols, area.height()/7
        low, high = min(series.values()), max(series.values())
        for row, name in enumerate("一二三四五六日"):
            top = area.top() + dy*row
            p.setPen(self.muted)
            p.drawText(QRectF(8, top, self.h, dy), CENTER, name)
            for col in range(cols):
                cell = QRectF(area.left()+col*dx, top, dx-2, dy-2)
                values = groups.get((col, row))
                if not values:
                    p.setPen(QPen(self.grid, 1))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(cell, 2, 2)
                    continue
                v = mean(b for _, b in values)
                shade = (v-low)/(high-low) if high != low else .7
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(blend(self.owner.colors["field"], self.primary.name(), .22+.78*shade)))
                p.drawRoundedRect(cell, 2, 2)
                dates = str(values[0][0]) if len(values) == 1 else f"{values[0][0]} 至 {values[-1][0]} · {len(values)} 日均值"
                self.dates.append(values[0][0] if len(values) == 1 else None)
                self.hits.append((cell, f"{dates}　{number(v)} {METRICS[self.key].unit}"))
        self.captions(p, area, f"每列 {stride} 周", "浅 → 深　空框缺测")

    def scatter(self, p, area, points):
        scale = self.axes(p, area, [v for _, _, v in points])
        xs = [v for _, v, _ in points]
        lo, hi = min(xs), max(xs)
        for day, x, y in points:
            f = (x-lo)/(hi-lo) if hi > lo else .5
            tip = f"{day}　{METRICS[self.key].title} {number(x)}\n{day + timedelta(days=self.lag)}　{METRICS[self.other].title} {number(y)}"
            self.dot(p, QPointF(area.left() + area.width()*f, scale(y)), tip, self.primary, day)
        self.captions(p, area, number(lo), number(hi))
