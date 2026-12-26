"""Local check-ins, day-by-day observations and opt-in prompts."""
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QDateTime, QPointF, Qt, QTime
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QScrollArea, QSpinBox,
    QTabWidget, QTableWidgetItem, QTimeEdit, QToolTip, QVBoxLayout, QWidget,
)

from .search_choice import SearchChoice
from .activity_page import table
from .interface_copy import choose_file, confirm, exec_window_dialog, message
from .mood import CUES, LINKS, SCORES, TAGS, link_choices, normalize, summarize
from .nutrition_page import Editor, button, choice, field
from .sleep_page import date_field

ROLE = Qt.ItemDataRole.UserRole
GUIDANCE = (
    "给自己留一点空白。可以听首歌、散步，或找信任的人聊聊。事情很多时，先挑一件，"
    "把第一步拆小，其余的留待稍后。若困扰持续影响日常生活，可向学校心理中心或专业人员寻求支持。"
    "这里只整理自评，不作诊断。 "
    '<a href="https://www.nimh.nih.gov/health/topics/caring-for-your-mental-health">NIMH 自我关照</a> · '
    '<a href="https://www.who.int/publications/i/item/9789240003927">WHO 压力管理</a>'
)


def line(layout):
    row = QHBoxLayout()
    layout.addLayout(row)
    return row


def private_item(view, key, text):
    item = QListWidgetItem(text)
    item.setData(ROLE, key)
    view.addItem(item)


def items(view):
    return [view.item(i).data(ROLE) for i in range(view.count())]


def remove_item(view):
    if view.currentRow() >= 0:
        view.takeItem(view.currentRow())


class MoodEditor(Editor):
    def __init__(self, page, row):
        super().__init__(page, "编辑状态" if row else "记录此刻")
        self.resize(610, 680)
        self.row, self.source = row, page.owner.store
        self.at = QDateTimeEdit(QDateTime(datetime.fromisoformat(row["at"]) if row else datetime.now()),
                                calendarPopup=True, displayFormat="yyyy-MM-dd HH:mm:ss")
        self.form.addRow("记录时间", self.at)
        self.form.addRow(QLabel("所有项目均可留空。心情从低落到愉快，其余从无到强。0 是有效记录。", wordWrap=True))
        self.scores = {}
        for key, label in SCORES.items():
            value = row.get(key)
            self.scores[key] = QSpinBox(minimum=-1, maximum=10, value=-1 if value is None else value,
                                        specialValueText="未填写")
            self.form.addRow(label + "  0–10", self.scores[key])
        self.fields = {}
        for key, label in TAGS.items():
            widget = field(self.form, label, "、".join(row.get(key, [])))
            widget.setPlaceholderText("自定义，多项用顿号或逗号分隔")
            self.fields[key] = widget
        self.event = field(self.form, "相关事件", row.get("event"))
        self.note = QPlainTextEdit(placeholderText="只留给自己的话")
        self.note.setPlainText(row.get("note", ""))
        self.note.setMaximumHeight(90)
        self.form.addRow("私人备注", self.note)
        self.kind = choice(LINKS)
        self.target = SearchChoice("情绪关联项")
        self.target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.target.setMinimumContentsLength(10)
        self.target.setEditable(True)
        self.target.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.target.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        bar = QHBoxLayout()
        bar.addWidget(self.kind)
        bar.addWidget(self.target, 1)
        button(bar, "关联", self.attach)
        self.form.addRow("可选关联", bar)
        self.links = QListWidget()
        self.links.setMaximumHeight(86)
        self.form.addRow(self.links)
        unlink = QHBoxLayout()
        self.hidden = QCheckBox("单独隐藏这条记录", checked=row.get("hidden", False))
        unlink.addWidget(self.hidden)
        button(unlink, "移除所选关联", lambda: remove_item(self.links))
        self.form.addRow(unlink)
        self.catalog = {}
        for kind, key in row.get("links", []):
            self.add_link(kind, key)
        self.kind.currentIndexChanged.connect(self.populate)
        self.populate()

    def choices(self, kind):
        if kind not in self.catalog:
            self.catalog[kind] = dict(link_choices(self.source, kind))
        return self.catalog[kind]

    def populate(self):
        self.target.clear()
        for key, label in self.choices(self.kind.currentData()).items():
            self.target.addItem(label, key)

    def attach(self):
        index = self.target.currentIndex()
        if index >= 0 and self.target.currentText() == self.target.itemText(index):
            self.add_link(self.kind.currentData(), self.target.currentData())
        else:
            message(self, "information", "选择关联", "请从列表中选择一个已有项目。")

    def add_link(self, kind, key):
        if [kind, key] not in items(self.links):
            label = self.choices(kind).get(key, "原记录暂不可用")
            private_item(self.links, [kind, key], f"{LINKS[kind]} · {label}")

    def collect(self):
        data = {"at": self.at.dateTime().toPython().isoformat(), "note": self.note.toPlainText(),
                "event": self.event.text(), "hidden": self.hidden.isChecked(), "links": items(self.links)}
        if self.row:
            data["id"] = self.row["id"]
        for k, control in self.scores.items():
            data[k] = control.value() if control.value() >= 0 else None
        for k, control in self.fields.items():
            data[k] = [v.strip() for v in re.split("[，,、]", control.text()) if v.strip()]
        return normalize(data)


class ScorePlot(QWidget):
    """Raw readings within a day, independent daily means for longer ranges."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(145)
        self.setMouseTracking(True)
        self.points = []
        self.targets = []
        self.setAccessibleName("自评趋势，0 至 10 分")

    def reset(self, first, last, key, rows):
        self.points, self.targets = [], []
        if first == last:
            for row in reversed(rows):
                if row[key] is not None:
                    stamp = datetime.fromisoformat(row["at"])
                    self.points.append(((stamp.hour*3600 + stamp.minute*60 + stamp.second)/86400,
                                        row[key], f"{stamp:%H:%M:%S}", 1))
            self.bounds = "00:00", "24:00"
        else:
            for day, r in summarize(rows).items():
                if r[key] is not None:
                    self.points.append(((day-first).days / (last-first).days, r[key], day.isoformat(), r["samples"][key]))
            self.bounds = first.isoformat(), last.isoformat()
        self.daily = first == last
        self.label = SCORES[key]
        QToolTip.hideText()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.targets.clear()
        if not self.points:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "此范围没有该项自评")
            return
        height = p.fontMetrics().height()
        area = self.rect().adjusted(34, height, -14, -height-10)
        ink = self.palette().text().color()
        for mark in (0, 5, 10):
            y = area.bottom() - round(area.height()*mark/10)
            p.setPen(self.palette().mid().color())
            p.drawLine(area.left(), y, area.right(), y)
            p.setPen(ink)
            p.drawText(4, y+4, str(mark))
        p.drawText(area.left(), self.height()-5, self.bounds[0])
        p.drawText(area.right()-p.fontMetrics().horizontalAdvance(self.bounds[1]), self.height()-5, self.bounds[1])
        color = QColor("#69c8ec" if ink.lightness() > 128 else "#17689c")
        p.setPen(QPen(color, 2))
        p.setBrush(color)
        last_point = None
        for ratio, value, label, count in self.points:
            point = QPointF(area.left()+area.width()*ratio, area.bottom()-area.height()*value/10)
            if last_point and (self.daily or (date.fromisoformat(label)-last_day).days == 1):
                p.drawLine(last_point, point)
            p.drawEllipse(point, 3, 3)
            self.targets.append((point, f"{label} · {self.label} {value:.2f} / 10 · {count} 次"))
            last_point = point
            if not self.daily:
                last_day = date.fromisoformat(label)

    def mouseMoveEvent(self, event):
        if self.targets:
            point, label = min(self.targets, key=lambda pair: (pair[0]-event.position()).manhattanLength())
            if (point-event.position()).manhattanLength() <= 32:
                QToolTip.showText(event.globalPosition().toPoint(), label, self)
                return
        QToolTip.hideText()

    def leaveEvent(self, event):
        QToolTip.hideText()


class MoodPage(QTabWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner, self.store = owner, owner.store.mood
        self.records = []
        self.last_minute = None
        journal, trends = QWidget(), QWidget()
        for content, label in ((journal, "状态日记"), (trends, "趋势")):
            scroll = QScrollArea(widgetResizable=True)
            scroll.setWidget(content)
            self.addTab(scroll, label)
        layout = QVBoxLayout(journal)
        bar = line(layout)
        button(bar, "记录此刻", lambda: self.edit(False))
        button(bar, "编辑", lambda: self.edit(True))
        button(bar, "删除", self.delete)
        bar.addStretch()
        self.reveal = QCheckBox("暂显隐藏项")
        bar.addWidget(self.reveal)
        self.view = table(["时间", *SCORES.values(), "情绪标签"])
        self.view.setMinimumHeight(80)
        self.view.verticalHeader().hide()
        self.view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.view.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.view.cellDoubleClicked.connect(lambda *_: self.edit(True))
        layout.addWidget(self.view)
        self.status = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.status.setProperty("tone_dynamic", True)
        layout.addWidget(self.status)
        files = line(layout)
        button(files, "导入备份", self.import_file)
        button(files, "导出 / 备份…", self.export_file)
        files.addStretch()
        button(files, "隐藏全部", self.conceal)
        graph = QVBoxLayout(trends)
        controls = line(graph)
        self.period = choice({"day": "日", "week": "周", "month": "月", "custom": "自定义"}, "week")
        self.start, self.end = date_field(date.today()), date_field(date.today())
        self.metric_box = choice(SCORES)
        for c in (self.period, self.start, self.end, self.metric_box):
            controls.addWidget(c)
        self.plot = ScorePlot()
        graph.addWidget(self.plot, 1)
        self.stats = QLabel(wordWrap=True)
        self.stats.setProperty("tone_dynamic", True)
        graph.addWidget(self.stats)
        graph.addWidget(QLabel(GUIDANCE, wordWrap=True, openExternalLinks=True))
        self.options_page()
        self.period.currentIndexChanged.connect(self.refresh)
        self.metric_box.currentIndexChanged.connect(self.refresh)
        self.start.dateChanged.connect(self.refresh)
        self.end.dateChanged.connect(self.refresh)
        self.reveal.toggled.connect(self.refresh)
        self.currentChanged.connect(self.refresh)
        self.apply_visibility()

    def options_page(self):
        scroll = QScrollArea(widgetResizable=True)
        page = QWidget()
        scroll.setWidget(page)
        self.addTab(scroll, "提醒与隐私")
        form = QFormLayout(page)
        self.flags = {}
        cfg = self.store.config()
        for key, label in (("enabled", "启用情绪与压力"), ("concealed", "隐藏全部记录和趋势，并暂停联动和提醒"),
                           ("planning", "允许自适应日程预览参考今天的自评"),
                           ("pet", "允许桌宠在记录后或提醒时给予回应")):
            self.flags[key] = QCheckBox(label, checked=cfg[key])
            form.addRow(self.flags[key])
        form.addRow(QLabel("定时提醒默认关闭。可为每类添加多个每日时间，移除后点应用即可关闭。", wordWrap=True))
        row = QHBoxLayout()
        self.cue = choice(CUES)
        self.clock = QTimeEdit(QTime(20, 0), displayFormat="HH:mm")
        row.addWidget(self.cue)
        row.addWidget(self.clock)
        button(row, "添加时间", lambda: self.add_cue(self.cue.currentData(), self.clock.time().toString("HH:mm")))
        form.addRow("每日提醒", row)
        self.alarms = QListWidget()
        self.alarms.setMaximumHeight(106)
        form.addRow(self.alarms)
        for cue, clock in cfg["reminders"]:
            self.add_cue(cue, clock)
        actions = QHBoxLayout()
        button(actions, "移除选中", lambda: remove_item(self.alarms))
        button(actions, "应用", self.apply)
        form.addRow(actions)
        form.addRow(QLabel("仅保存在本机。Windows 账户保护记录内容，时间和隐藏标记可见。"
                            "隐藏用于防止旁观，不是密码锁。隐藏记录不参与趋势与规划。"
                            "导出的 JSON 为明文，请妥善保管。", wordWrap=True))

    def add_cue(self, cue, clock):
        if [cue, clock] not in items(self.alarms):
            private_item(self.alarms, [cue, clock], f"{clock}   {CUES[cue]}")

    def apply(self):
        opts = {k: v.isChecked() for k, v in self.flags.items()}
        self.store.configure(dict(opts, reminders=items(self.alarms)))
        self.apply_visibility()
        self.refresh()

    def conceal(self):
        self.store.configure(dict(self.store.config(), concealed=True))
        self.flags["concealed"].setChecked(True)
        self.apply_visibility()

    def apply_visibility(self):
        cfg = self.store.config()
        visible = cfg["enabled"] and not cfg["concealed"]
        self.setTabEnabled(0, visible)
        self.setTabEnabled(1, visible)
        if not visible:
            self.setCurrentIndex(2)
            self.reveal.setChecked(False)
            self.clear_records()

    def clear_records(self):
        self.records = []
        self.view.setRowCount(0)
        self.status.clear()
        self.plot.reset(date.today(), date.today(), "mood", [])
        self.stats.clear()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.reveal.setChecked(False)
        self.clear_records()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self, *_):
        if not self.isVisible():
            return
        try:
            if self.currentIndex() == 2 or not self.isTabEnabled(0):
                self.reveal.setChecked(False)
                self.clear_records()
                return
            if self.currentIndex() == 1:
                self.reveal.setChecked(False)
                self.trends()
                return
            self.records = self.store.rows(include_hidden=self.reveal.isChecked())
            self.view.setRowCount(len(self.records))
            for i, r in enumerate(self.records):
                values = [r["at"][:19].replace("T", " "), *(r[k] for k in SCORES), "、".join(r["tags"])]
                for j, v in enumerate(values):
                    text = "—" if v is None else str(v)
                    self.view.setItem(i, j, QTableWidgetItem(("隐藏 · " if j == 0 and r["hidden"] else "") + text))
            self.status.setText(f"共 {len(self.records)} 条 · — 表示未填写。双击查看关联与备注。" if self.records
                                else "还没有可见记录。随时可以记一笔，也可以留空。")
        except (ValueError, sqlite3.Error):
            self.clear_records()
            self.status.setText("暂时无法读取，请确认 Windows 账户和本机数据库。")
            self.stats.setText(self.status.text())

    def trends(self):
        anchor = self.start.date().toPython()
        mode = self.period.currentData()
        self.end.setVisible(mode == "custom")
        if mode == "custom":
            first, last = anchor, self.end.date().toPython()
        elif mode == "month":
            first = anchor.replace(day=1)
            last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        elif mode == "week":
            first = anchor - timedelta(days=anchor.weekday())
            last = first + timedelta(days=6)
        else:
            first = last = anchor
        key = self.metric_box.currentData()
        rows = self.store.rows(first, last)
        self.plot.reset(first, last, key, rows)
        vals = [r[key] for r in rows if r[key] is not None]
        label = "单次读数" if first == last else "按日均值 · 缺失日期断开"
        detail = (f"已填 {len(vals)}/{len(rows)} 次 · 按次均值 {sum(vals)/len(vals):.1f} · "
                  f"范围 {min(vals)}–{max(vals)}" if vals else "没有有效样本")
        self.stats.setText(f"{label} · {detail}。仅统计可见记录，未填项不按 0 计算。"
                           if first <= last else "结束日期不能早于开始日期。")

    def edit(self, existing):
        i = self.view.currentRow()
        if existing and i < 0:
            return
        editor = MoodEditor(self, self.records[i] if existing else {})
        try:
            if not exec_window_dialog(editor):
                return
            row = self.store.save(editor.value)
            self.refresh()
            if not row["hidden"]:
                self.status.setText(self.owner.copy_text("mood.saved"))
                if self.store.config()["pet"] and not self.owner.fullscreen_silent:
                    self.owner.pet_text("mood.saved", single=True)
        except (ValueError, sqlite3.Error, OSError):
            message(self, "warning", "情绪与压力", "未能保存，请检查账户与数据目录。")
        finally:
            editor.deleteLater()

    def delete(self):
        i = self.view.currentRow()
        if i >= 0 and confirm(self, "情绪与压力", "将选中记录移至回收站？"):
            if self.owner.perform(lambda: self.store.delete(self.records[i]["id"])):
                self.refresh()

    def offer_backup(self):
        """Full app exports omit all check-ins unless explicitly requested."""
        if not self.isTabEnabled(0) or not self.store.has_records():
            return {}
        dialog = QDialog(self)
        dialog.setWindowTitle("备份范围")
        form = QFormLayout(dialog)
        private = QCheckBox("包含情绪记录、关联和私人备注（明文）")
        hidden = QCheckBox("也包含单独隐藏的记录", enabled=False)
        private.toggled.connect(hidden.setEnabled)
        form.addRow(private)
        form.addRow(hidden)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not exec_window_dialog(dialog):
            return None
        return dict(include_mood=private.isChecked(), include_hidden=hidden.isChecked() and private.isChecked())

    def export_file(self):
        if self.owner.compatibility:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("导出情绪与压力")
        form = QFormLayout(dialog)
        first, last = date_field(date.today()), date_field(date.today())
        all_days = QCheckBox("全部日期")
        all_days.toggled.connect(first.setDisabled)
        all_days.toggled.connect(last.setDisabled)
        form.addRow("从", first)
        form.addRow("到", last)
        form.addRow(all_days)
        private = QCheckBox("完整备份，包含私人备注、标签及关联")
        hidden = QCheckBox("包含单独隐藏的记录", enabled=False)
        private.toggled.connect(hidden.setEnabled)
        form.addRow(private)
        form.addRow(hidden)
        form.addRow(QLabel("默认只导出每日数值摘要，不能用于恢复。JSON 文件未加密。", wordWrap=True))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not exec_window_dialog(dialog):
            return
        dates = () if all_days.isChecked() else (first.date().toPython(), last.date().toPython())
        if dates and dates[0] > dates[1]:
            message(self, "warning", "导出", "结束日期不能早于开始日期。")
            return
        path = choose_file(self, "导出", "JSON (*.json)", filename="状态备份.json" if private.isChecked() else "每日摘要.json")
        if path:
            def save():
                data = self.store.export(*dates, private=private.isChecked(),
                                         include_hidden=private.isChecked() and hidden.isChecked())
                Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            self.owner.perform(save)

    def import_file(self):
        path = choose_file(self, "恢复状态记录", "JSON (*.json)")
        if not path:
            return
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if isinstance(payload, dict) and "mood" in payload:
                payload = payload["mood"]
            self.store.import_data(payload)
        except (ValueError, OSError, sqlite3.Error):
            message(self, "warning", "导入未完成", "备份格式、账户权限或同名记录冲突，请检查。原数据未覆盖。")
        else:
            self.refresh()

    def tick(self, now):
        minute = now.replace(second=0, microsecond=0)
        if minute == self.last_minute:
            return
        self.last_minute = minute
        if self.owner.fullscreen_silent:
            return
        try:
            cues = self.store.claim(now)
            if not cues:
                return
            lines = [self.owner.copy_text("mood." + cue) for cue in cues]
            self.owner.notify("自在一刻", "\n".join(lines), page=self.owner.pages.indexOf(self))
            if self.store.config()["pet"]:
                self.owner.pet_text("mood." + cues[0], single=True)
        except sqlite3.Error:
            # A locked optional journal must not interrupt other reminders.
            return
