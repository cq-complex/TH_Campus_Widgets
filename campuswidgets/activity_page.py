"""Exercise journal, reminders and local trend comparisons."""
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDateTimeEdit, QFormLayout, QHBoxLayout,
    QLabel, QProgressBar, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .search_choice import SearchChoice
from .activity import FIELDS, METRICS, normalize, span
from .interface_copy import choose_file, confirm, message
from .nutrition import TYPES, known_totals
from .nutrition_page import Editor, button, choice, field
from .sleep_analysis import daily_sleep_totals
from .sleep_page import date_field
from .theme_engine import phrasing

SPORTS = ["日常步行", "跑步", "骑行", "力量训练", "其他"]


class ActivityEditor(Editor):
    def __init__(self, page, row):
        super().__init__(page, "运动记录与计划")
        self.row = row
        self.name = SearchChoice("运动项目")
        self.name.setEditable(True)
        self.name.addItems(list(dict.fromkeys(SPORTS + page.store.config()["presets"]
                                              + [r["name"] for r in page.records])))
        self.name.setCurrentText(row.get("name", SPORTS[0]))
        self.form.addRow("项目 / 组合", self.name)
        self.favorite = QCheckBox("保存为常用组合（可输入 步行 + 拉伸 等）")
        self.form.addRow(self.favorite)
        self.at = QDateTimeEdit(QDateTime(datetime.fromisoformat(row["at"]) if row else datetime.now()),
                                calendarPopup=True)
        self.at.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.form.addRow("开始", self.at)
        self.minutes = QSpinBox(minimum=1, maximum=1440, value=row.get("minutes", 30))
        self.form.addRow("时长（分钟）", self.minutes)
        self.plan = QCheckBox("计划时段（取消勾选记为实际运动）", checked=row.get("planned", False))
        self.form.addRow(self.plan)
        self.fields = {k: field(self.form, label, row.get(k)) for k, label in {**METRICS, "note": "备注"}.items()}

    def collect(self):
        return normalize(dict(id=self.row.get("id"), name=self.name.currentText(),
                              at=self.at.dateTime().toPython().replace(second=0).isoformat(),
                              minutes=self.minutes.value(), planned=self.plan.isChecked(),
                              **{k: widget.text() for k, widget in self.fields.items()}))


def table(labels):
    view = QTableWidget(0, len(labels))
    view.setHorizontalHeaderLabels(labels)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    return view


def fill(view, i, values):
    for j, value in enumerate(values):
        item = QTableWidgetItem("—" if value is None else str(value))
        item.setToolTip(item.text())
        view.setItem(i, j, item)


class ActivityPage(QTabWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner, self.store = owner, owner.store.activity
        self.last_tick = None
        self.rest_at = monotonic()
        self.records = []
        journal, trends, settings = QWidget(), QWidget(), QWidget()
        for widget, title in ((journal, "运动日志"), (trends, "趋势与对照"), (settings, "目标与提醒")):
            self.addTab(widget, title)
        layout = QVBoxLayout(journal)
        self.status = QLabel()
        layout.addWidget(self.status)
        self.view = table(["开始", "项目", "状态", "分钟", *METRICS.values(), "备注"])
        layout.addWidget(self.view)
        self.view.cellDoubleClicked.connect(lambda *_: self.edit(True))
        actions = QHBoxLayout()
        layout.addLayout(actions)
        button(actions, "新增", lambda: self.edit(False))
        button(actions, "编辑", lambda: self.edit(True))
        button(actions, "删除", self.remove)
        button(actions, "导入", lambda: self.transfer("import"))
        for fmt in ("JSON", "CSV"):
            button(actions, "导出 " + fmt, lambda checked=False, f=fmt: self.transfer(f))

        layout = QVBoxLayout(trends)
        dates = QHBoxLayout()
        layout.addLayout(dates)
        self.period = choice({1: "今日", 7: "本周", 30: "本月", 0: "自定义"}, 7)
        self.first = date_field(date.today() - timedelta(days=6))
        self.last = date_field(date.today())
        for control in (self.period, self.first, self.last):
            dates.addWidget(control)
        self.report = QLabel(wordWrap=True)
        layout.addWidget(self.report)
        self.chart = table(["日期", "运动分钟", "次数", "开始 / 强度", "睡眠 h", "醒后疲劳", "已知摄入 kcal"])
        layout.addWidget(self.chart)
        layout.addWidget(QLabel("按同日并列观察，不代表因果。— 表示缺少记录。睡眠按醒来日期统计。", wordWrap=True))
        self.period.currentIndexChanged.connect(self.trends)
        self.first.dateChanged.connect(self.trends)
        self.last.dateChanged.connect(self.trends)
        self.currentChanged.connect(self.refresh)

        form = QFormLayout(settings)
        self.options = {}
        for key, title in (("enabled", "启用运动管理与日程联动"), ("alerts", "计划开始与运动完成反馈"),
                           ("sedentary", "定时提醒起身（按程序运行时间，未检测坐姿）"),
                           ("breaks", "番茄钟休息时提醒活动")):
            self.options[key] = QCheckBox(title)
            form.addRow(self.options[key])
        for key, title in (("goal", "每日目标（分钟，0 不设）"), ("interval", "久坐提醒间隔（分钟）")):
            self.options[key] = QSpinBox(minimum=int(key == "interval"), maximum=1440)
            form.addRow(title, self.options[key])
        self.load_options()
        button(form, "应用运动设置", self.apply)
        guidance = QLabel('步行、骑行和日常活动都算运动。可从短时间轻活动开始，循序渐进，适时休息。'
                          '能量消耗仅为估算，目标仅供参考，无须补练。'
                          '<a href="https://www.who.int/news-room/fact-sheets/detail/physical-activity">WHO 身体活动资料</a>',
                          wordWrap=True, openExternalLinks=True)
        form.addRow(guidance)
        self.refresh()

    def load_options(self):
        config = self.store.config()
        for key, control in self.options.items():
            if isinstance(control, QSpinBox):
                control.setValue(config[key])
            else:
                control.setChecked(config[key])

    def apply(self):
        cfg = self.store.config()
        for key, control in self.options.items():
            cfg[key] = control.value() if isinstance(control, QSpinBox) else control.isChecked()
        self.store.configure(cfg)
        self.rest_at = monotonic()
        self.refresh()

    def refresh(self, *_):
        cfg = self.store.config()
        self.setTabEnabled(0, cfg["enabled"])
        self.setTabEnabled(1, cfg["enabled"])
        if not cfg["enabled"]:
            self.setCurrentIndex(2)
            return
        if self.currentIndex() == 1:
            self.trends()
            return
        today = date.today()
        total = self.store.summary(today, today).get(today, {}).get("minutes", 0)
        self.status.setText(f"今日已记录 {total:g} 分钟" + (f" / 目标 {cfg['goal']} 分钟" if cfg["goal"] else ""))
        self.records = self.store.rows()
        self.view.setRowCount(len(self.records))
        for i, row in enumerate(self.records):
            fill(self.view, i, [row["at"][:16].replace("T", " "), row["name"], "计划" if row["planned"] else "实际",
                                row["minutes"], *(row[k] for k in METRICS), row["note"]])
        self.view.resizeColumnsToContents()

    def edit(self, existing):
        index = self.view.currentRow()
        if existing and index < 0:
            return
        old = self.records[index] if existing else {}
        editor = ActivityEditor(self, old)
        if not editor.exec():
            return
        row = self.store.save(editor.value)
        cfg = self.store.config()
        if editor.favorite.isChecked() and row["name"] not in cfg["presets"]:
            cfg["presets"].append(row["name"])
            self.store.configure(cfg)
        self.refresh()
        if not row["planned"] and (not old or old["planned"]):
            self.rest_at = monotonic()
            if cfg["alerts"]:
                self.notify("done", row["name"])

    def remove(self):
        i = self.view.currentRow()
        if i >= 0 and confirm(self, "运动健康", "将选中记录移入回收站？"):
            self.store.delete(self.records[i])
            self.refresh()

    def transfer(self, fmt):
        importing = fmt == "import"
        path = choose_file(self, "运动健康", "JSON / CSV (*.json *.csv)" if importing else f"{fmt} (*.{fmt.lower()})",
                           filename="" if importing else "运动健康." + fmt.lower())
        if not path:
            return
        try:
            if importing:
                with open(path, encoding="utf-8-sig", newline="") as f:
                    data = dict(records=list(csv.DictReader(f))) if path.lower().endswith(".csv") else json.load(f)
                if not isinstance(data, dict) or not isinstance(data.get("records"), list):
                    raise ValueError("需要运动健康 JSON 或 CSV")
                if confirm(self, "导入运动", f"合并 {len(data['records'])} 条记录？JSON 中的运动设置将一并应用。"):
                    self.store.import_data(data)
                    self.load_options()
                    self.refresh()
            elif fmt == "JSON":
                Path(path).write_text(json.dumps(self.store.export(), ensure_ascii=False, indent=2), encoding="utf8")
            else:
                with open(path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.DictWriter(f, FIELDS)
                    writer.writeheader()
                    writer.writerows(self.store.rows())
        except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
            message(self, "warning", "运动健康", str(exc))

    def trends(self, *_):
        period = self.period.currentData()
        today = date.today()
        first, last = self.first.date().toPython(), self.last.date().toPython()
        self.first.setEnabled(not period)
        self.last.setEnabled(not period)
        if period:
            first = {1: today, 7: today - timedelta(days=today.weekday()), 30: today.replace(day=1)}[period]
            last = today
        count = (last - first).days + 1
        self.chart.setRowCount(0)
        if not 1 <= count <= 366:
            self.report.setText("请选择 1–366 天。")
            return
        stats = self.store.summary(first, last)
        sleep = self.owner.store.sleep.records(first=first, last=last).values()
        hours = daily_sleep_totals(sleep)
        fatigue = {r["end"][:10]: r["fatigue"] for r in sleep if r.get("fatigue") is not None}
        food = defaultdict(list)
        for row in self.owner.store.nutrition.rows(TYPES[0], first, last):
            food[row["at"][:10]].append(row)
        totals = Counter()
        sessions = 0
        peak = max((v["minutes"] for v in stats.values()), default=1)
        self.chart.setRowCount(count)
        for i in range(count):
            day = last - timedelta(days=i)
            k = day.isoformat()
            values = stats.get(day, {})
            rows = values.get("sessions", [])
            sessions += len(rows)
            totals.update(values.get("types", {}))
            times = "、".join(r["at"][11:16] + " / " + str(r["intensity"] or "—") for r in rows)
            kcal = known_totals(food[k])[0].get(("能量", "kcal"))
            fill(self.chart, i, [k, None, len(rows), times, round(hours[k]/3600, 2) if k in hours else None,
                                 fatigue.get(k), kcal])
            if values:
                bar = QProgressBar(maximum=max(1, round(peak)), value=round(values["minutes"]))
                bar.setFormat(f"{values['minutes']:g} 分")
                self.chart.setCellWidget(i, 1, bar)
        self.chart.resizeColumnsToContents()
        self.chart.setColumnWidth(1, 142)
        self.report.setText(f"记录 {len(stats)} 天 · {sessions} 次 · {sum(totals.values()):g} 分钟\n" +
                            "  ".join(f"{k} {v:g} 分" for k, v in totals.most_common()) +
                            ("  数据不足，建议持续记录。" if len(stats) < 3 else ""))

    def notify(self, cue, name=""):
        if self.owner.fullscreen_silent:
            return
        key = "plan." + cue
        label = "起身舒展，量力而行" if not name else "运动 · " + name
        self.owner.notify("运动健康", self.owner.copy_text(key, name=label), page=self.owner.pages.indexOf(self))
        pet = self.owner.desktop_pet
        if pet.skin:
            self.owner.pet_text(key, name=label)

    def on_break(self):
        config = self.store.config()
        if config["enabled"] and config["breaks"]:
            self.rest_at = monotonic()
            self.notify("rest")

    def tick(self, now):
        minute = now.replace(second=0, microsecond=0)
        if self.last_tick is not None and minute.date() != self.last_tick.date():
            self.refresh()
        if minute == self.last_tick:
            return
        self.last_tick = minute
        cfg = self.store.config()
        if not cfg["enabled"]:
            return
        if cfg["alerts"]:
            for row in self.store.rows(now.date(), now.date()):
                if row["planned"] and span(row)[0].replace(second=0) == minute:
                    if self.store.claim(row["id"] + row["at"]):
                        self.rest_at = monotonic()
                        self.notify("start", row["name"])
        if cfg["sedentary"] and monotonic() - self.rest_at >= cfg["interval"] * 60:
            self.rest_at = monotonic()
            self.notify("rest")
