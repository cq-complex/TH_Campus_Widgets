"""Personal report workspace. Reports are generated only on request, never from the 1 s tick."""
from datetime import date, timedelta
import sqlite3
from pathlib import Path

from PySide6.QtCore import QDate, QIODevice, QSaveFile, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from .search_choice import SearchChoice
from .interface_copy import choose_file, message
from .life_charts import CHARTS, LifeChart
from .life_report import LIMITS, PAIRS, Privacy, association, html_report, number, render, snapshot, suggestions
from .life_stats import GROUPS, METRICS, PERIODS, Period, collect, enabled_groups, period_for
from .theme_engine import blend


def button(title, callback):
    b = QPushButton(title)
    b.clicked.connect(callback)
    return b


def combo(items):
    control = QComboBox()
    for key, title in items.items():
        control.addItem(title, key)
    return control


def label(title="", *, muted=False):
    result = QLabel(title, wordWrap=True, textFormat=Qt.TextFormat.PlainText)
    if muted:
        result.setObjectName("muted")
    result.setProperty("tone_dynamic", True)
    return result


def row(*elements):
    layout = QHBoxLayout()
    for item in elements:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return layout


def browser():
    return QTextBrowser(openLinks=False, openExternalLinks=False)


def metric_name(key):
    metric = METRICS[key]
    return f"{metric.title}（{metric.unit}）"


def refill(box, keys, default):
    current = box.currentData()
    with QSignalBlocker(box):
        box.clear()
        for k in keys:
            box.addItem(metric_name(k), k)
        choice = current if current in keys else default
        box.setCurrentIndex(max(0, box.findData(choice)))


def cue(mode):
    return "life.day" if mode == "day" else "life.week" if mode == "week" else "life.period"


def analyze(owner, period, groups=None):
    bed, wake = owner.sleep_plan()
    return collect(owner.store, period, groups, sleep_goal=owner.sleep_page.target(), bedtime=bed, wake_time=wake,
                   focus_enabled=owner.widgets.options.pomodoro_enabled)


def save_report(filename, kind, content):
    """Use a new report file. Never overwrite journals, settings or other user data."""
    path = Path(filename)
    if not path.suffix:
        path = path.with_suffix("." + kind)
    if path.suffix.lower() != "." + kind or path.exists() or path.is_symlink():
        raise ValueError(f"请为报告选择一个新的 .{kind} 文件名。")
    data = content.encode("utf-8")
    out = QSaveFile(str(path))
    if not out.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(out.errorString())
    if out.write(data) != len(data) or not out.commit():
        out.cancelWriting()
        raise OSError("保存报告失败，请检查磁盘空间或更换目录。")
    return path


def dashboard_keys(report):
    """Prefer measured values and distinct dimensions, even for a single enabled group."""
    available = report.keys()
    defaults = ("sleep", "activity", "focus", "done", "class_time", "tasks", "meals", "water", "caffeine")
    candidates = list(dict.fromkeys([k for k in defaults if k in available] + available))
    picked = []
    for key in candidates:
        if not any(METRICS[k].group == METRICS[key].group for k in picked):
            picked.append(key)
    picked.extend(k for k in candidates if k not in picked)
    if not picked:
        picked = [k for k in defaults if METRICS[k].group in report.groups]
    return picked[:4]


class LifePage(QScrollArea):
    """Small dashboard; full controls live in a resizable report window."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setWidgetResizable(True)
        panel = QWidget()
        self.setWidget(panel)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 2, 4, 4)
        self.mode = combo({"day": "今天", "week": "本周", "month": "本月", "year": "今年"})
        self.mode.setCurrentIndex(1)
        self.mode.currentIndexChanged.connect(self.refresh)
        layout.addLayout(row(self.mode, button("刷新", self.refresh), None, button("完整报告与导出", self.open_report)))
        self.subtitle = label(muted=True)
        layout.addWidget(self.subtitle)
        grid = QGridLayout()
        self.tiles = {}
        for i, k in enumerate(("sleep", "activity", "focus", "done")):
            tile = label()
            tile.setMinimumHeight(56)
            self.tiles[k] = tile
            grid.addWidget(tile, i//2, i%2)
        layout.addLayout(grid)
        self.metric_box = SearchChoice("生活趋势指标")
        self.metric_box.currentIndexChanged.connect(self.plot)
        layout.addLayout(row(QLabel("趋势"), self.metric_box, None))
        self.chart = LifeChart(owner)
        self.chart.day_selected.connect(self.review_day)
        layout.addWidget(self.chart, 1)
        self.day = LifeDialog.date_field(date.today())
        self.day.setAccessibleName("回顾日期")
        layout.addLayout(row(self.day, button("当日回顾", lambda: self.review_day(self.day.date().toPython())),
                             None, button("时间轴", lambda: owner.show_timeline(self.day.date().toPython()))))
        self.note = label()
        layout.addWidget(self.note)
        self.report = None
        self.reload_timer = QTimer(self, singleShot=True, interval=200)
        self.reload_timer.timeout.connect(self.refresh)

    def request_refresh(self):
        if self.report is not None:
            self.reload_timer.start()

    def refresh(self):
        self.reload_timer.stop()
        try:
            period = period_for(self.mode.currentData(), date.today())
            groups = self.owner.settings.value("life/groups", list(GROUPS), type=list)
            self.report = analyze(self.owner, period, groups)
        except (sqlite3.Error, ValueError, OverflowError):
            self.clear()
            self.subtitle.setText("暂时无法汇总记录。请核对本地数据后刷新。")
            return
        self.subtitle.setText(f"{period.label}　·　{len(self.report.daily)} 天有记录")
        refill(self.metric_box, self.report.keys(), "sleep")
        self.plot()
        self.recolor()

    def clear(self):
        self.reload_timer.stop()
        self.report = None
        self.chart.display(None, None, "line", None)
        self.metric_box.clear()
        for tile in self.tiles.values():
            tile.clear()
        self.subtitle.clear()
        self.note.clear()

    def recolor(self):
        if not self.report:
            return
        colors = self.owner.colors
        keys = dashboard_keys(self.report)
        for i, tile in enumerate(self.tiles.values()):
            tile.setVisible(i < len(keys))
            if i >= len(keys):
                tile.clear()
                continue
            k = keys[i]
            s = self.report.summary(k)
            total = METRICS[k].additive and k != "sleep"
            suffix = " · 合计" if total else " · 日均"
            value = number(s["total" if total else "average"]) + " " + METRICS[k].unit if s else "暂无记录"
            tile.setToolTip(f"按有记录的 {s['days']} 天统计" if s else "没有记录的日期不按零计算")
            tile.setTextFormat(Qt.TextFormat.RichText)
            tile.setText(f"{METRICS[k].title}{suffix}<br><b style='font-size:120%'>{value}</b>")
            tile.setStyleSheet("QLabel { padding: 8px; border-radius: 8px; background: " +
                               blend(colors["field"], colors["accent"], .09) + "; color: " + colors["text"] + "; }")
        self.note.setText(self.owner.copy_text(cue(self.mode.currentData())))
        self.chart.update()

    def plot(self):
        self.chart.display(self.report, None, "line", self.metric_box.currentData())

    def review_day(self, day):
        self.day.setDate(QDate(day))
        self.owner.show_day_review(day, self.report.groups if self.report else None)

    def open_report(self):
        dialog = LifeDialog(self.owner, self.mode.currentData())
        try:
            self.owner.exec_dialog(dialog)
            budget, review = dialog.plan_budget, dialog.picked_day
        finally:
            dialog.deleteLater()
        self.refresh()
        if review:
            day, groups = review
            self.day.setDate(QDate(day))
            self.owner.show_day_review(day, groups)
        elif budget is not None:
            self.owner.show_adaptive_plan(report_budget=budget)


class LifeDialog(QDialog):
    def __init__(self, owner, mode="week"):
        super().__init__(owner)
        self.owner = owner
        self.plan_budget = self.picked_day = None
        self.report = self.reference = None
        self.setWindowTitle("生活有迹 · 综合生活分析")
        screen = owner.screen().availableGeometry()
        self.resize(min(960, screen.width()-40), min(744, screen.height()-64))
        root = QVBoxLayout(self)
        scroll = QScrollArea(widgetResizable=True)
        root.addWidget(scroll)
        panel = QWidget()
        scroll.setWidget(panel)
        layout = QVBoxLayout(panel)
        self.mode = combo(PERIODS)
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self.term = SearchChoice("分析学期")
        for term in owner.store.timetable.terms():
            self.term.addItem(term["name"], term)
            if owner.current_term() == term:
                self.term.setCurrentIndex(self.term.count()-1)
        self.term.setMinimumContentsLength(12)
        self.term.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        today = date.today()
        self.start, self.end = self.date_field(today), self.date_field(today)
        self.compare = combo({"previous": "上一时段", "custom": "自选对照", "none": "不对照"})
        self.other_start = self.date_field(today-timedelta(days=13))
        self.other_end = self.date_field(today-timedelta(days=7))
        self.until = QLabel("至")
        self.current = label(muted=True)
        self.previous = label(muted=True)
        self.previous.setWordWrap(False)
        self.current.setWordWrap(False)
        layout.addLayout(row(QLabel("范围"), self.mode, self.start, self.until, self.end, self.term,
                             self.current, None, button("刷新", self.refresh)))
        layout.addLayout(row(QLabel("对照"), self.compare, self.other_start, self.other_end, self.previous, None))
        choices = QGridLayout()
        self.checks = {}
        allowed = enabled_groups(owner.store, focus_enabled=owner.widgets.options.pomodoro_enabled)
        prefs = owner.settings.value("life/groups", list(GROUPS), type=list)
        for i, (k, title) in enumerate(GROUPS.items()):
            box = QCheckBox(title)
            box.setEnabled(k in allowed)
            box.setChecked(k in prefs and k in allowed)
            if not box.isEnabled():
                box.setToolTip("模块已关闭或处于隐藏状态")
            choices.addWidget(box, i//5, i%5)
            self.checks[k] = box
            box.toggled.connect(self.refresh)
        save_groups = button("记住维度", self.remember)
        layout.addLayout(choices)
        self.tabs = QTabWidget()
        self.tabs.setMinimumSize(610, 350)
        layout.addWidget(self.tabs, 1)
        self.overview = browser()
        self.tabs.addTab(self.overview, "生活报告")
        self.setup_chart()
        self.setup_goals()
        self.setup_export()
        self.status = label(muted=True)
        self.pet = button("桌宠回应", self.feedback)
        self.pet.setToolTip("向一个启用气泡的桌宠请求一句回顾文案，不包含任何个人数据")
        footer = row(self.status, save_groups, self.pet, button("关闭", self.accept))
        footer.setStretch(0, 1)
        root.addLayout(footer)
        for box in (self.mode, self.term, self.compare):
            box.currentIndexChanged.connect(self.refresh)
        for editor in (self.start, self.end, self.other_start, self.other_end):
            editor.dateChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def date_field(day):
        editor = QDateEdit(QDate(day.year, day.month, day.day), calendarPopup=True)
        editor.setDisplayFormat("yyyy-MM-dd")
        editor.setDateRange(QDate(1900, 1, 1), QDate(9998, 12, 31))
        editor.setKeyboardTracking(False)
        return editor

    def remember(self):
        previous = self.owner.settings.value("life/groups", list(GROUPS), type=list)
        selected = [k for k, box in self.checks.items() if box.isChecked() or (not box.isEnabled() and k in previous)]
        if not any(box.isChecked() for box in self.checks.values()):
            self.status.setText("请至少选择一个维度。")
            return
        self.owner.settings.setValue("life/groups", selected)
        self.status.setText("已保存维度偏好。导出隐私选项只在本次窗口有效。")

    def feedback(self):
        self.owner.pet_text(cue(self.mode.currentData()), single=True)

    def setup_chart(self):
        page = QWidget()
        self.tabs.addTab(page, "图表与关联")
        layout = QVBoxLayout(page)
        self.mode_chart = combo(CHARTS)
        self.x, self.y = SearchChoice("横轴指标"), SearchChoice("纵轴指标")
        self.lag = combo({0: "同日", 1: "次日"})
        self.presets = SearchChoice("常用配对")
        self.presets.addItem("常用配对", None)
        for x, y, lag in PAIRS:
            self.presets.addItem(f"{METRICS[x].title} × {'次日' if lag else ''}{METRICS[y].title}", (x, y, lag))
        self.presets.setMinimumContentsLength(13)
        self.presets.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.presets.activated.connect(self.use_pair)
        layout.addLayout(row(self.mode_chart, self.x, self.lag, self.y, None, self.presets))
        self.chart = LifeChart(self.owner)
        self.chart.day_selected.connect(self.pick_day)
        layout.addWidget(self.chart, 1)
        self.detail = label()
        layout.addWidget(self.detail)
        for box in (self.mode_chart, self.x, self.y, self.lag):
            box.currentIndexChanged.connect(self.plot)

    def pick_day(self, day):
        if self.report:
            self.picked_day = (day, self.report.groups)
            self.accept()

    def setup_goals(self):
        page = QWidget()
        self.tabs.addTab(page, "目标与规划")
        layout = QVBoxLayout(page)
        self.goals = browser()
        layout.addWidget(self.goals)
        self.preview_plan = button("预览今日自适应日程", self.open_plan)
        self.apply_hint = QCheckBox("临时参考本期已结算专注日均值，降低学习预算上限")
        layout.addWidget(self.apply_hint)
        action = row(label("仅调整预览，保存仍需确认。", muted=True), self.preview_plan)
        action.setStretch(0, 1)
        layout.addLayout(action)

    def open_plan(self):
        self.plan_budget = self.suggested_budget if self.apply_hint.isChecked() else 0
        self.accept()

    def setup_export(self):
        page = QWidget()
        self.tabs.addTab(page, "预览与导出")
        layout = QVBoxLayout(page)
        layout.addWidget(label("默认仅保存汇总。报告为本地明文，不含名称、备注、正文、标签或凭据。"))
        boxes = QGridLayout()
        self.private = {}
        for i, (k, name) in enumerate((("dates", "日期"), ("daily", "每日数据"), ("mood", "情绪与压力"),
                                       ("targets", "目标"), ("relations", "历史关联"), ("advice", "回顾与建议"))):
            box = QCheckBox(name)
            boxes.addWidget(box, i//3, i%3)
            self.private[k] = box
            box.toggled.connect(self.preview)
        layout.addLayout(boxes)
        self.export_view = browser()
        layout.addWidget(self.export_view, 1)
        self.format = combo({"html": "HTML 报告", "json": "JSON 汇总"})
        self.format.currentIndexChanged.connect(self.preview)
        self.export_button = button("另存为…", self.export)
        layout.addLayout(row(self.format, None, self.export_button))

    def ranges(self):
        mode, compare = self.mode.currentData(), self.compare.currentData()
        self.term.setVisible(mode == "term")
        self.start.setVisible(mode != "term")
        for w in (self.until, self.end):
            w.setVisible(mode == "custom")
        for w in (self.other_start, self.other_end):
            w.setVisible(compare == "custom")
        span = period_for(mode, self.start.date().toPython(), end=self.end.date().toPython(), term=self.term.currentData())
        other = None
        if compare == "custom":
            other = Period(self.other_start.date().toPython(), self.other_end.date().toPython())
        elif compare == "previous":
            if mode in ("month", "year"):
                other = period_for(mode, span.first-timedelta(days=1))
            elif mode == "term":
                terms = [self.term.itemData(i) for i in range(self.term.count())]
                before = [term for term in terms if term["start_date"] < span.first.isoformat()]
                if before:
                    other = period_for("term", span.first, term=max(before, key=lambda t: t["start_date"]))
            else:
                other = span.previous()
        return span, other

    def refresh(self):
        self.report = self.reference = None
        self.current.clear()
        self.previous.clear()
        self.status.clear()
        selected = [k for k, box in self.checks.items() if box.isChecked()]
        try:
            span, other = self.ranges()
            if not selected:
                raise ValueError("请至少选择一个维度。")
            self.report = analyze(self.owner, span, selected)
            if other:
                self.reference = analyze(self.owner, other, selected)
            self.current.setText(span.label)
            self.previous.setText(other.label if other else "无上个学期" if self.compare.currentData() == "previous" else "")
        except (ValueError, sqlite3.Error, OverflowError) as exc:
            self.report = self.reference = None
            self.status.setText(str(exc) if isinstance(exc, ValueError) else "无法读取所选范围，请检查日期。")
        self.tabs.setEnabled(bool(self.report))
        self.pet.setEnabled(bool(self.report and self.owner.bubble_targets(single=True)))
        if not self.report:
            for w in (self.overview, self.goals, self.export_view, self.detail):
                w.clear()
            self.chart.display(None, None, "line", None)
            self.content = ""
            return
        keys = [key for key, metric in METRICS.items() if metric.group in self.report.groups]
        for key in ("linked", "bed_shift", "wake_shift"):
            if key in keys and ((key == "linked" and "focus" not in self.report.groups)
                                or (key != "linked" and not self.owner.widgets.options.sleep_enabled)):
                keys.remove(key)
        ordered = self.report.keys()
        keys = ordered + [k for k in keys if k not in ordered]
        refill(self.x, keys, keys[0] if keys else "")
        refill(self.y, keys, next((k for k in keys if k != self.x.currentData()), ""))
        for i, (x, y, _) in enumerate(PAIRS, 1):
            self.presets.model().item(i).setEnabled(x in keys and y in keys)
        self.private["mood"].setEnabled("mood" in self.report.groups)
        if not self.private["mood"].isEnabled():
            self.private["mood"].setChecked(False)
        self.overview.setHtml(html_report(snapshot(self.report, self.reference, Privacy(dates=True, mood=True))))
        self.status.setText(self.owner.copy_text(cue(self.mode.currentData())))
        self.plot()
        self.review()
        self.preview()

    def review(self):
        summary = self.report.summary("focus")
        self.suggested_budget = int(summary["average"]) if summary and summary["days"] >= 7 else 0
        budget = self.owner.settings.value("planner/budget", 240, type=int)
        self.apply_hint.setChecked(False)
        self.apply_hint.setEnabled(0 < self.suggested_budget < budget)
        lines = ["目标与实际　·　按有记录且已设置目标的日期计算", ""]
        food = self.owner.store.nutrition.config()
        for k, target in (("sleep", self.owner.sleep_page.target() / 60), ("activity", self.owner.store.activity.config()["goal"]),
                          ("water", food["water_goal"])):
            if k not in self.report.groups:
                continue
            title = METRICS[k].title
            unit = METRICS[k].unit
            lines.append(f"{title}　当前参考 {number(target)} {unit}" if target else f"{title}　当前未设目标")
            for name, report in (("本期", self.report), ("对照", self.reference)):
                if report is None:
                    continue
                pairs = report.target_pairs(k)
                if not pairs:
                    lines.append(f"　{name}无同期目标记录，不追溯套用当前值。")
                    continue
                met = sum(v >= goal for _, v, goal in pairs)
                lines.append(f"　{name}达到目标 {met} / {len(pairs)} 天")
                previous = None
                for day, _, goal in pairs:
                    if goal != previous:
                        lines.append(f"　{day}　适用目标 {number(goal)} {unit}")
                        previous = goal
            lines.append("")
        lines += ["回顾与安排", *suggestions(self.report)]
        if self.apply_hint.isEnabled():
            lines.append(f"可选预算上限 {budget} → {self.suggested_budget} 分钟。"
                         "专注记录可能不完整，预算仅作安排参考。")
        else:
            lines.append("参考预算需至少 7 天有效专注记录，且日均分钟数为正并低于原预算。")
        lines.extend(["", LIMITS])
        self.goals.setPlainText("\n".join(lines))

    def use_pair(self):
        pair = self.presets.currentData()
        if pair:
            x, y, lag = pair
            self.x.setCurrentIndex(self.x.findData(x))
            self.y.setCurrentIndex(self.y.findData(y))
            self.lag.setCurrentIndex(lag)
            self.mode_chart.setCurrentIndex(self.mode_chart.findData("scatter"))
            self.presets.setCurrentIndex(0)

    def plot(self):
        mode, x, y = self.mode_chart.currentData(), self.x.currentData(), self.y.currentData()
        for item in (self.y, self.lag):
            item.setVisible(mode == "scatter")
        lag = self.lag.currentData()
        if mode == "scatter" and x and x == y and not lag:
            self.chart.display(None, None, mode, None)
            self.detail.setText("同日关联请选择两项不同指标。要观察同一指标的变化，可改为次日。")
            return
        self.chart.display(self.report, self.reference, mode, x, y, lag)
        if not self.report or not x:
            self.detail.clear()
        elif mode == "scatter" and y:
            self.detail.setText(association(self.report, x, y, lag) + "\n横轴为左侧指标，纵轴为右侧指标。仅供观察，关联不代表因果。")
        elif mode == "line":
            self.detail.setText("实线为本期，虚线为对照，均按首日对齐。缺失日期断开。" if self.reference else "缺失日期断开，悬停查看数值，双击数据点打开当日回顾。")
        elif mode == "bars":
            self.detail.setText("柱高表示本期落在对应区间的记录天数，悬停查看边界。")
        else:
            self.detail.setText("从左到右按周排列。跨度较大时，同一列取对应星期有记录日期的均值。")

    def preview(self):
        self.content = ""
        if not self.report:
            return
        options = Privacy(**{k: box.isChecked() for k, box in self.private.items()})
        data = snapshot(self.report, self.reference, options)
        kind = self.format.currentData()
        self.content = render(data, kind)
        self.export_button.setEnabled(bool(data["groups"]))
        if not data["groups"]:
            self.export_view.setPlainText("所选维度全部被隐私选项排除。")
        elif kind == "html":
            self.export_view.setHtml(self.content)
        else:
            self.export_view.setPlainText(self.content)

    def export(self):
        kind = self.format.currentData()
        filename = choose_file(self, "保存本地生活报告", f"{kind.upper()} (*.{kind})", filename=f"生活有迹.{kind}")
        if not filename:
            return
        try:
            path = save_report(filename, kind, self.content)
            self.status.setText(f"已保存　{path.name}")
        except (OSError, ValueError) as exc:
            message(self, "warning", "保存失败", str(exc))
