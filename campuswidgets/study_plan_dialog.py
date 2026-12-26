import json
import logging
import sqlite3
from datetime import datetime, timedelta

from PySide6.QtCore import QDate, Qt, QTime, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QPushButton, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QTextEdit, QTimeEdit, QVBoxLayout, QWidget,
)

from .search_choice import SearchChoice
from .adaptive_plan import ASSIGNMENT_PREFIX
from .data import EXAM_KINDS, KINDS, WEEKDAYS
from .interface_copy import confirm
from .study_plan import calculate_review, save_review


def plan_table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return table


def set_rows(table, records):
    table.setRowCount(len(records))
    for index, values in enumerate(records):
        for column, value in enumerate(values):
            table.setItem(index, column, QTableWidgetItem(value))


class StudyLinkDialog(QDialog):
    def __init__(self, rows, selected, auto_complete, parent, *, assignments=()):
        super().__init__(parent)
        self.setWindowTitle("关联专注任务")
        form = QFormLayout(self)
        self.tasks = SearchChoice("专注任务")
        self.tasks.setMinimumContentsLength(22)
        self.tasks.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.tasks.addItem("不关联任务", None)
        names = {row["id"]: row["title"] for row in rows if row["study_scope"]}
        for task in sorted((row for row in rows if row["starts_at"] and not row["completed_at"]),
                           key=lambda row: (row["starts_at"], row["title"])):
            stamp = task["starts_at"].replace("T", " ")[:16]
            label = " · ".join(filter(None, (stamp, names.get(task["parent_id"]), task["title"])))
            self.tasks.addItem(label, task["id"])
            self.tasks.setItemData(self.tasks.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
        self.parents = {t["parent_id"] for t in rows if t["parent_id"]}
        self.study_keys = {t["id"] for t in rows if t["starts_at"]}
        names = {t["id"]: t["title"] for t in rows}
        for t in rows:
            if t["completed_at"] or t["starts_at"] or t["study_scope"]:
                continue
            title = " › ".join(filter(None, (names.get(t["parent_id"]), t["title"])))
            day = (t["deadline_at"] or "")[:10]
            self.tasks.addItem(" · ".join(filter(None, ("待办", title, day))), t["id"])
        for block in assignments:
            label = f"{block['start'][11:16]} · {block['title']}"
            self.tasks.addItem(label, ASSIGNMENT_PREFIX + block["id"])
            self.tasks.setItemData(self.tasks.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
        self.tasks.setCurrentIndex(max(0, self.tasks.findData(selected)))
        form.addRow("待办或今日作业安排", self.tasks)
        if self.tasks.count() == 1:
            form.addRow(QLabel("暂无可关联的待办或已保存的今日作业安排。"))
        self.auto_complete = QCheckBox("专注自然结束后自动勾选此待办", checked=auto_complete if selected else True)
        self.update_auto_complete()
        if selected and self.auto_complete.isEnabled():
            self.auto_complete.setChecked(auto_complete)
        self.tasks.currentIndexChanged.connect(self.update_auto_complete)
        form.addRow(self.auto_complete)
        actions = QHBoxLayout()
        actions.addStretch()
        save = QPushButton("保存关联", autoDefault=False)
        save.clicked.connect(self.accept)
        cancel = QPushButton("取消", autoDefault=False)
        cancel.clicked.connect(self.reject)
        actions.addWidget(save)
        actions.addWidget(cancel)
        form.addRow(actions)

    def update_auto_complete(self):
        key = self.tasks.currentData()
        single = bool(key and key not in self.parents and not key.startswith(ASSIGNMENT_PREFIX))
        self.auto_complete.setEnabled(single)
        self.auto_complete.setChecked(single and key in self.study_keys)
        self.auto_complete.setToolTip("含子任务的父项需要手动确认完成。" if key in self.parents else "")


class StudyPlanDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.store = owner.store
        self.jump_task = None
        self.draft = None
        self.setWindowTitle("备考作战")
        self.resize(740, 660)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.setup_preview()
        self.setup_saved()
        self.refresh_saved()
        close = QPushButton("关闭", autoDefault=False)
        close.clicked.connect(self.reject)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def setup_preview(self):
        page = QWidget()
        self.tabs.addTab(page, "规划复习")
        layout = QVBoxLayout(page)
        form = QFormLayout()
        layout.addLayout(form)
        self.exam = SearchChoice("考试与课程测验")
        self.exam.setMinimumContentsLength(20)
        self.exam.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        catalog = self.store.timetable.catalog
        for event in self.store.events():
            if event["kind"] not in EXAM_KINDS:
                continue
            category = catalog.raw_category(event.get("category_id"))
            course = category["name"] if category else "其他"
            self.exam.addItem(f'{event["due"].replace("T", " ")} · {KINDS[event["kind"]]} · {event["name"]} · {course}', event)
            self.exam.setItemData(self.exam.count() - 1, self.exam.itemText(self.exam.count() - 1),
                                  Qt.ItemDataRole.ToolTipRole)
        form.addRow("课程测验或考试", self.exam)
        self.scope = QTextEdit(acceptRichText=False, placeholderText="每行一个复习主题，例如第 1–4 章、错题或往年题")
        self.scope.setFixedHeight(self.scope.fontMetrics().height() * 3 + 12)
        form.addRow("复习范围", self.scope)
        self.minutes = QSpinBox(minimum=1, maximum=9999, value=120, suffix=" 分钟")
        self.block = QSpinBox(minimum=1, maximum=180, value=self.owner.widgets.pomodoro.durations["focus"].value(),
                              suffix=" 分钟")
        form.addRow("预计总时长", self.minutes)
        form.addRow("单次专注上限", self.block)
        self.first = QDateEdit(QDate.currentDate(), calendarPopup=True, displayFormat="yyyy-MM-dd")
        self.first.setDateRange(QDate(1900, 1, 1), QDate(9998, 12, 31))
        form.addRow("复习起始日期", self.first)
        period = QWidget()
        hours = QHBoxLayout(period)
        hours.setContentsMargins(0, 0, 0, 0)
        self.opens = QTimeEdit(QTime(18, 0), displayFormat="HH:mm")
        self.closes = QTimeEdit(QTime(22, 0), displayFormat="HH:mm")
        self.opens.setAccessibleName("可用时间开始")
        self.closes.setAccessibleName("可用时间结束")
        hours.addWidget(self.opens)
        hours.addWidget(QLabel("至"))
        hours.addWidget(self.closes)
        form.addRow("每日可用时间", period)
        week = QWidget()
        days = QGridLayout(week)
        days.setContentsMargins(0, 0, 0, 0)
        self.weekdays = [QCheckBox(label, checked=True) for label in WEEKDAYS]
        for index, day in enumerate(self.weekdays):
            days.addWidget(day, index // 4, index % 4)
            day.toggled.connect(self.invalidate)
        form.addRow("可用星期", week)
        self.preview = plan_table(("日期", "开始", "结束", "专注分钟", "范围"))
        layout.addWidget(self.preview, 1)
        self.status = QLabel("填写复习范围和可用时间后生成预览。", wordWrap=True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        generate = QPushButton("生成预览", autoDefault=False)
        generate.setEnabled(self.exam.count() > 0)
        generate.clicked.connect(self.generate)
        self.save_button = QPushButton("确认保存到待办", autoDefault=False)
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save)
        actions.addWidget(generate)
        actions.addStretch()
        actions.addWidget(self.save_button)
        layout.addLayout(actions)
        if not self.exam.count():
            self.status.setText("可先在「事件」添加课程测验或考试。")
        for signal in (self.exam.currentIndexChanged, self.scope.textChanged, self.minutes.valueChanged,
                       self.block.valueChanged, self.first.dateChanged, self.opens.timeChanged, self.closes.timeChanged):
            signal.connect(self.invalidate)

    def invalidate(self):
        if self.draft is not None:
            self.status.setText("设置已有更改，请重新生成预览。")
        self.draft = None
        self.preview.setRowCount(0)
        self.save_button.setEnabled(False)

    def generate(self):
        self.invalidate()
        exam = self.exam.currentData()
        scope = self.scope.toPlainText().strip()
        if not scope or len(scope) > 500:
            self.status.setText("请填写 1 至 500 字的复习范围。")
            return
        if not exam or exam.get("completed"):
            self.status.setText("请选择尚未完成的课程测验或考试。")
            return
        try:
            blocks, missing = calculate_review(
                self.store, exam, scope, self.first.date().toPython(), self.opens.time().toPython(),
                self.closes.time().toPython(), {index for index, box in enumerate(self.weekdays) if box.isChecked()},
                self.minutes.value(), self.block.value(), datetime.now(),
            )
        except ValueError as error:
            self.status.setText(str(error))
            return
        except sqlite3.Error:
            logging.exception("Could not calculate study plan")
            self.status.setText("无法读取日程，详情见日志。")
            return
        set_rows(self.preview, [(block.start.date().isoformat(), block.start.strftime("%H:%M"),
                                 block.end.strftime("%H:%M"), str(block.minutes), block.topic) for block in blocks])
        assigned = self.minutes.value() - missing
        self.status.setText(f"预览已安排 {assigned} 分钟，尚缺 {missing} 分钟。" if missing else
                            f"预览已安排 {assigned} 分钟。确认后将生成待办任务。")
        self.draft = (exam, scope, blocks, missing)
        self.save_button.setEnabled(bool(blocks))

    def save(self):
        if self.draft is None:
            return
        exam, scope, blocks, missing = self.draft
        if missing and not confirm(
            self, "确认保存部分计划", f"当前仍有 {missing} 分钟未排入计划。保存已安排的复习时段？",
        ):
            return
        try:
            key = save_review(self.store, exam, scope, blocks, datetime.now())
        except ValueError as error:
            self.status.setText(str(error))
            return
        except sqlite3.Error:
            logging.exception("Could not save study plan")
            self.status.setText("无法保存备考计划，详情见日志。")
            return
        self.owner.todo.refresh()
        self.owner.todo.changed.emit()
        self.invalidate()
        self.status.setText("计划已保存。")
        self.refresh_saved(key)
        self.tabs.setCurrentIndex(1)

    def setup_saved(self):
        page = QWidget()
        self.tabs.addTab(page, "已保存")
        layout = QVBoxLayout(page)
        self.saved = SearchChoice("备考计划")
        self.saved.setAccessibleName("已保存的备考计划")
        self.saved.currentIndexChanged.connect(self.show_sessions)
        layout.addWidget(self.saved)
        self.saved_status = QLabel(wordWrap=True)
        self.saved_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.saved_status)
        self.sessions = plan_table(("复习任务", "开始", "结束", "状态"))
        self.sessions.itemSelectionChanged.connect(self.sync_focus)
        layout.addWidget(self.sessions)
        self.open_button = QPushButton("在待办中查看", autoDefault=False)
        self.focus_button = QPushButton("预览番茄钟", autoDefault=False)
        self.open_button.clicked.connect(self.open_todo)
        self.focus_button.clicked.connect(self.start_focus)
        controls = QHBoxLayout()
        controls.addWidget(self.open_button)
        controls.addWidget(self.focus_button)
        controls.addStretch()
        layout.addLayout(controls)

    def refresh_saved(self, selected=None):
        self.saved.blockSignals(True)
        self.saved.clear()
        for row in self.store.todos.rows():
            if row["parent_id"] is None and row["study_scope"]:
                self.saved.addItem(f'{row["due_at"].replace("T", " ")} · {row["title"]}', row["id"])
        self.saved.setCurrentIndex(max(0, self.saved.findData(selected)))
        self.saved.blockSignals(False)
        self.show_sessions()

    def show_sessions(self):
        key = self.saved.currentData()
        rows = self.store.todos.rows()
        root = next((row for row in rows if row["id"] == key), None)
        records = [row for row in rows if row["parent_id"] == key and row["starts_at"]] if root else []
        if root:
            for row in self.store.db.execute("SELECT payload FROM recycle_bin WHERE kind = 'todo'"):
                task = json.loads(row["payload"])["record"]
                if task["parent_id"] == key and task.get("starts_at") and task["completed_at"]:
                    records.append(task)
        self.session_rows = sorted(records, key=lambda record: (record["starts_at"], record["id"]))
        set_rows(self.sessions, [(row["title"], row["starts_at"].replace("T", " ")[:16],
                                 row["due_at"].replace("T", " ")[:16], "已完成" if row["completed_at"] else "待复习")
                                for row in self.session_rows])
        self.saved_status.setText(
            f'{sum(bool(row["completed_at"]) for row in self.session_rows)}/{len(self.session_rows)} 段完成\n{root["study_scope"]}'
            if root else "还没有已保存的备考计划。")
        self.open_button.setEnabled(root is not None)
        self.sync_focus()

    def selected_session(self):
        index = self.sessions.currentRow()
        return self.session_rows[index] if 0 <= index < len(self.session_rows) else None

    def sync_focus(self):
        row = self.selected_session()
        self.focus_button.setEnabled(bool(row and not row["completed_at"]))

    def open_todo(self):
        row = self.selected_session()
        root = self.saved.currentData()
        if row:
            live = {task["id"] for task in self.store.todos.rows()}
            root = row["id"] if row["id"] in live else root
        self.jump_task = root
        self.accept()

    def start_focus(self):
        row = self.selected_session()
        if row and not row["completed_at"] and self.owner.open_study_preview(row["id"], parent=self):
            self.accept()


class StudyFocusDialog(QDialog):
    def __init__(self, owner, task, parent):
        super().__init__(parent)
        self.owner, self.task = owner, task
        self.setWindowTitle("备考番茄钟预览" if task["starts_at"] else "待办番茄钟预览")
        form = QFormLayout(self)
        label = QLabel(task["title"], textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        form.addRow("待办", label)
        if task["starts_at"]:
            planned_start = datetime.fromisoformat(task["starts_at"])
            planned_end = datetime.fromisoformat(task["due_at"])
            form.addRow("原计划", QLabel(f"{planned_start:%m-%d %H:%M} – {planned_end:%H:%M}"))
            minutes = int((planned_end - planned_start).total_seconds() // 60)
        else:
            minutes = owner.widgets.pomodoro.durations["focus"].value()
            focused = owner.store.adaptive.task_focus_minutes().get(task["id"], 0)
            estimate = task["estimate_minutes"]
            if estimate:
                form.addRow("已专注 / 预计", QLabel(f"{focused} / {estimate} 分钟"))
                if focused < estimate:
                    minutes = min(minutes, estimate - focused)
                else:
                    form.addRow(QLabel("已达到预计时长，可以继续专注或手动完成。"))
            elif focused:
                form.addRow("已专注", QLabel(f"{focused} 分钟"))
            if task["deadline_at"]:
                form.addRow("截止时间", QLabel(task["deadline_at"].replace("T", " ")))
        self.minutes = QSpinBox(minimum=1, maximum=180, value=minutes, suffix=" 分钟")
        form.addRow("本次专注", self.minutes)
        self.ends = QLabel()
        form.addRow("现在开始预计结束", self.ends)
        single = owner.store.todos.single_open_task(task["id"])
        self.auto_complete = QCheckBox("专注自然结束后自动勾选此待办", checked=bool(single and task["starts_at"]))
        self.auto_complete.setEnabled(single)
        if not single and not task["completed_at"]:
            form.addRow(QLabel("含子任务的父项需要手动确认完成。"))
        form.addRow(self.auto_complete)
        actions = QHBoxLayout()
        self.start = QPushButton("开始专注", autoDefault=False)
        self.start.clicked.connect(self.start_focus)
        cancel = QPushButton("取消", autoDefault=False)
        cancel.clicked.connect(self.reject)
        actions.addStretch()
        actions.addWidget(self.start)
        actions.addWidget(cancel)
        form.addRow(actions)
        self.start.setEnabled(not task["completed_at"])
        if task["completed_at"]:
            form.insertRow(form.rowCount() - 1, QLabel("此待办已完成。取消勾选后可重新专注。"))
        self.minutes.valueChanged.connect(self.update_preview)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.update_preview)
        self.finished.connect(self.timer.stop)
        self.timer.start()
        self.update_preview()

    def update_preview(self):
        end = datetime.now() + timedelta(minutes=self.minutes.value())
        self.ends.setText(f"{end:%m-%d %H:%M:%S}")

    def start_focus(self):
        if self.owner.start_study_focus(self.task["id"], self.minutes.value(), self.auto_complete.isChecked(), self):
            self.accept()
