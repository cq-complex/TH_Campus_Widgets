"""Preview and review the local daily adaptive plan."""

from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, time
import logging
import sqlite3

from PySide6.QtCore import QDate, Qt, QTime
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog, QDialogButtonBox,
    QFormLayout, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QTimeEdit, QVBoxLayout, QWidget,
)

from .adaptive_plan import (
    BLOCK_KINDS, STRATEGIES, Constraint, PlanBlock, PlanningOptions, build_plan, hard_conflicts, overlapping, plan_with_attendance, strategy_limits,
)
from .nutrition import meal_slots
from .planning_context import assignment_tasks, evening_blocks, planning_tasks, recovery_advice, sleep_adjustments, sleep_planning
from .interface_copy import exec_window_dialog, message


def clock_field(value):
    return QTimeEdit(QTime(value.hour, value.minute), displayFormat="HH:mm")


def minute_field(value, lower=0, upper=720):
    return QSpinBox(minimum=lower, maximum=upper, value=value, suffix=" 分钟")


def dialog_buttons(dialog):
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    box.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


def edit_task_planning(parent, task):
    dialog = QDialog(parent)
    dialog.setWindowTitle("任务规划属性")
    form = QFormLayout(dialog)
    form.addRow(QLabel(task["title"], wordWrap=True, textFormat=Qt.TextFormat.PlainText))
    level = QComboBox()
    level.addItems(("低", "普通", "高"))
    level.setCurrentIndex(task["priority"])
    estimate = minute_field(task["estimate_minutes"], upper=1440)
    estimate.setToolTip("设为 0 可从自动规划候选中排除。")
    initial = task["deadline_at"] or (task["due_at"] if not task["starts_at"] else None)
    use_deadline = QCheckBox("设置截止时间", checked=bool(initial))
    deadline = QDateTimeEdit(datetime.fromisoformat(initial) if initial else datetime.now(),
                             calendarPopup=True, displayFormat="yyyy-MM-dd HH:mm")
    deadline.setEnabled(bool(initial))
    use_deadline.toggled.connect(deadline.setEnabled)
    split = QCheckBox("允许拆分", checked=bool(task["splittable"]))
    replan = QCheckBox("允许重规划生成的时段", checked=bool(task["allow_replan"]))
    form.addRow("优先级", level)
    form.addRow("预计总时长", estimate)
    form.addRow(use_deadline, deadline)
    form.addRow(split)
    form.addRow(replan)
    if task["starts_at"]:
        hint = QLabel("备考作战已确认的复习时段会保留。预计时长超过已安排时段时，可另行规划补充复习。", wordWrap=True)
        form.addRow(hint)
    form.addRow(dialog_buttons(dialog))
    try:
        if exec_window_dialog(dialog):
            return dict(priority=level.currentIndex(), estimate_minutes=estimate.value(),
                        deadline_at=deadline.dateTime().toPython().isoformat() if use_deadline.isChecked() else None,
                        splittable=split.isChecked(), allow_replan=replan.isChecked())
    finally:
        dialog.deleteLater()


class PlanDialog(QDialog):
    def __init__(self, owner, day=None, selected=None):
        super().__init__(owner)
        self.owner = owner
        self.store = owner.store
        self.plans = self.store.adaptive
        self.previews = []
        self.replace_ids = set()
        self.saved = []
        self.flex_courses = set()
        self.fixed = []
        self.generation_day = None
        self.explanation_summary = []
        self.setWindowTitle("自适应日程规划")
        screen = owner.screen().availableGeometry()
        self.resize(min(800, screen.width() - 32), min(650, screen.height() - 32))
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        day = day or date.today()
        self.date = QDateEdit(QDate(day.year, day.month, day.day), calendarPopup=True, displayFormat="yyyy-MM-dd")
        self.date.setDateRange(QDate(1901, 1, 1), QDate(9997, 12, 31))
        controls.addWidget(QLabel("规划日期"))
        for offset, label in ((-1, "−"), (1, "+")):
            button = QPushButton(label, autoDefault=False)
            button.setAccessibleName("前一天" if offset < 0 else "后一天")
            button.clicked.connect(lambda checked=False, days=offset: self.date.setDate(self.date.date().addDays(days)))
            controls.addWidget(button)
            if offset < 0:
                controls.addWidget(self.date)
        today = QPushButton("今天", autoDefault=False)
        today.clicked.connect(lambda: self.date.setDate(QDate.currentDate()))
        controls.addWidget(today)
        controls.addStretch()
        layout.addLayout(controls)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        plan = QVBoxLayout()
        page = QWidget()
        page.setLayout(plan)
        tabs.addTab(page, "规划与执行")

        config = QFormLayout()
        self.strategy = QComboBox()
        self.strategy.addItem("按睡眠及授权自评建议", "auto")
        for key, label in STRATEGIES.items():
            self.strategy.addItem(label, key)
        config.addRow("策略", self.strategy)
        bed, wake = owner.sleep_plan()
        default_open, default_close = (wake.isoformat(), bed.isoformat()) if bed and wake and wake < bed else ("08:00", "22:00")
        self.opens = clock_field(self.setting_time("opens", default_open))
        self.wake_time = clock_field(self.setting_time("wake_time", owner.widgets.options.wake_time))
        self.breakfast_delay = minute_field(self.setting_int("breakfast_delay", 15), upper=720)
        self.breakfast_delay.setSuffix(" 分钟")
        self.closes = clock_field(self.setting_time("closes", default_close))
        self.focus_minutes = minute_field(self.setting_int("focus", owner.widgets.pomodoro.durations["focus"].value()), 5, 120)
        self.break_minutes = minute_field(self.setting_int("break", owner.widgets.pomodoro.durations["break"].value()), 1, 60)
        self.budget = minute_field(self.setting_int("budget", 240))
        self.temporary_budget = None
        self.meals = QCheckBox("预留三餐", checked=owner.settings.value("planner/meals", True, type=bool))
        self.recovery = QCheckBox("睡眠不足时提供到课与短睡建议",
                                  checked=owner.settings.value("planner/recovery_advice", True, type=bool))
        self.personal = minute_field(self.setting_int("personal", 30), upper=180)
        self.personal.setToolTip("为兴趣、社交、运动、娱乐或休息预留。0 表示由自己安排。")
        for label, controls in (("可用时段", (self.opens, self.closes)), ("专注与休息时长", (self.focus_minutes, self.break_minutes)),
                                ("学习预算", (self.budget, self.meals))):
            row = QHBoxLayout()
            for widget in controls:
                row.addWidget(widget)
            config.addRow(label, row)
        config.addRow("个人时间（软偏好）", self.personal)
        morning = QHBoxLayout()
        morning.addWidget(self.wake_time)
        morning.addWidget(QLabel("起床后等待"))
        morning.addWidget(self.breakfast_delay)
        config.addRow("起床与早餐", morning)
        config.addRow(self.recovery)
        plan.addLayout(config)
        self.replace = QCheckBox("保存时替换未锁定、尚未开始且允许重规划的建议")
        plan.addWidget(self.replace)
        self.feedback = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        plan.addWidget(self.feedback)
        self.stats = QLabel(wordWrap=True)
        plan.addWidget(self.stats)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("保存", "时间", "安排", "来源 / 状态", "实际"))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.cellDoubleClicked.connect(lambda *_: self.change_block())
        plan.addWidget(self.table, 1)
        for actions in (
            (("生成 / 重生成预览", self.generate), ("保存勾选项…", self.commit_preview),
             ("添加手动安排…", lambda: self.change_block(create=True)), ("撤销上次保存", self.undo)),
            (("调整所选…", self.change_block), ("锁定 / 解锁", self.toggle_lock), ("开始专注", self.start_focus),
             ("标记完成", self.mark_done), ("打开时间轴", lambda: owner.show_timeline(self.day()))),
        ):
            row = QHBoxLayout()
            for title, action in actions:
                button = QPushButton(title, autoDefault=False)
                button.clicked.connect(action)
                row.addWidget(button)
            plan.addLayout(row)
        routine = QWidget()
        routine_form = QFormLayout(routine)
        self.prepare = minute_field(self.setting_int("prepare", 30), upper=240)
        self.commute = minute_field(self.setting_int("commute", 30), upper=240)
        self.step = minute_field(self.setting_int("step", 30), 5, 120)
        routine_form.addRow("起床准备", self.prepare)
        routine_form.addRow("通勤", self.commute)
        routine_form.addRow("每天提前量", self.step)
        self.routine_output = QPlainTextEdit(readOnly=True)
        routine_form.addRow(self.routine_output)
        self.explanations = QPlainTextEdit(readOnly=True)
        tabs.addTab(self.explanations, "依据与未安排")
        tabs.addTab(routine, "提前调整作息")
        self.wake_time.timeChanged.connect(self.update_routine)
        for control in (self.prepare, self.commute, self.step):
            control.valueChanged.connect(self.update_routine)
            control.valueChanged.connect(self.invalidate)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.date.dateChanged.connect(self.load)
        for signal in (self.strategy.currentIndexChanged, self.opens.timeChanged, self.closes.timeChanged,
                       self.budget.valueChanged, self.focus_minutes.valueChanged, self.break_minutes.valueChanged,
                       self.meals.toggled, self.wake_time.timeChanged, self.breakfast_delay.valueChanged,
                       self.recovery.toggled, self.personal.valueChanged, self.replace.toggled):
            signal.connect(self.invalidate)
        owner.widgets.pomodoro.changed.connect(self.refresh_actual)
        owner.todo.changed.connect(self.refresh_actual)
        self.load()
        if selected:
            self.select_key(selected)

    def setting_int(self, key, default):
        return self.owner.settings.value(f"planner/{key}", default, type=int)

    def setting_time(self, key, default):
        try:
            return time.fromisoformat(self.owner.settings.value(f"planner/{key}", default, type=str))
        except ValueError:
            return time.fromisoformat(default)

    def day(self):
        return self.date.date().toPython()

    def constraints(self):
        return [replace(item, hard=False) if item in self.flex_courses else item
                for item in self.owner.planning_constraints(self.day())]

    def operation(self, callback):
        try:
            return callback()
        except (sqlite3.Error, ValueError) as error:
            if isinstance(error, sqlite3.Error):
                logging.exception("Could not update adaptive plan")
            message(self, "warning", "自适应日程规划", str(error) if isinstance(error, ValueError) else "无法读取或保存规划。")
            return None

    def invalidate(self):
        self.flex_courses.clear()
        self.previews.clear()
        self.replace_ids.clear()
        self.generation_day = None
        self.feedback.setText("硬约束受保护。软偏好可在确认后调整。")
        self.explanation_summary.clear()
        self.explanations.setPlainText("生成预览后查看策略依据、每项安排的原因与全部未安排任务。")
        self.render()

    def load(self):
        self.saved = self.plans.rows(self.day())
        self.fixed = self.operation(self.constraints) or []
        self.invalidate()
        self.update_routine()

    def select_key(self, key):
        if key is None:
            return
        for index in range(self.table.rowCount()):
            item = self.table.item(index, 2)
            if item and item.data(Qt.ItemDataRole.UserRole) == key:
                self.table.selectRow(index)
                return

    def selected(self):
        item = self.table.item(self.table.currentRow(), 2)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def render(self):
        key = self.selected()
        rows = [(datetime.fromisoformat(row["start"]), row) for row in self.saved]
        rows.extend((block.start, block) for block in self.fixed)
        rows.extend((block.start, (index, block, checked)) for index, (block, checked) in enumerate(self.previews))
        self.table.setRowCount(len(rows))
        focus_total = completed_blocks = planned_minutes = 0
        planned_tasks = {row["task_id"] for row in self.saved if row["task_id"]}
        for index, (_, row) in enumerate(sorted(rows, key=lambda item: item[0])):
            if isinstance(row, Constraint):
                row_id = None
                columns = ("", f"{row.start:%m-%d %H:%M}–{row.end:%H:%M}", row.title,
                           "硬约束" if row.hard else "软偏好", "")
                reason = row.reason
            elif isinstance(row, tuple):
                i, block, checked = row
                columns = ("", f"{block.start:%H:%M}–{block.end:%H:%M}", block.title,
                           f"待确认 · {BLOCK_KINDS[block.kind]}", "")
                row_id = i
                reason = block.reason
            else:
                row_id = row["id"]
                start, end = (datetime.fromisoformat(row[field]) for field in ("start", "end"))
                source = "手动安排" if row["origin"] == "manual" else "已保存建议"
                if row_id in self.replace_ids:
                    source += " · 保存时替换"
                if row["locked"]:
                    source += " · 硬约束：已锁定"
                reason = row["reason"]
                if any(overlapping(start, end, item.start, item.end) for item in self.fixed):
                    source += " · 时间冲突"
                focus = self.plans.focus(row_id) // 1000
                focus_total += focus
                if row["kind"] in ("study", "review"):
                    planned_minutes += int((end - start).total_seconds() // 60)
                completed_blocks += bool(row["completed_at"])
                actual = f"专注 {focus//60}:{focus%60:02d}" if focus else ""
                if row["completed_at"]:
                    done = datetime.fromisoformat(row["completed_at"])
                    delay = round((done - end).total_seconds() / 60)
                    actual += f" · 完成 {done:%m-%d %H:%M}（{delay:+d} 分钟）"
                columns = ("", f"{start:%H:%M}–{end:%H:%M}", row["title"], source, actual.strip(" ·"))
            for col, value in enumerate(columns):
                item = QTableWidgetItem(value)
                if reason:
                    item.setToolTip(reason)
                if col == 0 and isinstance(row, tuple):
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                if col == 2:
                    item.setData(Qt.ItemDataRole.UserRole, row_id)
                self.table.setItem(index, col, item)
        done = sum(bool(item and item["completed_at"]) for item in map(self.store.planning_task, planned_tasks))
        self.stats.setText(f"已完成安排 {completed_blocks}/{len(self.saved)} · 关联任务完成 {done}/{len(planned_tasks)} · "
                           f"计划学习 {planned_minutes} 分钟 · 已记录专注 {focus_total//60} 分 {focus_total%60:02d} 秒")
        self.select_key(key)

    def refresh_actual(self):
        self.remember_selection()
        self.saved = self.plans.rows(self.day())
        self.render()

    def remember_selection(self):
        for index in range(self.table.rowCount()):
            key = self.table.item(index, 2).data(Qt.ItemDataRole.UserRole)
            if type(key) is int and 0 <= key < len(self.previews):
                block, _ = self.previews[key]
                self.previews[key] = block, self.table.item(index, 0).checkState() == Qt.CheckState.Checked

    def generate(self):
        def preview():
            now = datetime.now()
            day = self.day()
            self.saved = self.plans.rows(day)
            self.replace_ids = {row["id"] for row in self.saved
                                if self.replace.isChecked() and self.plans.replannable(row, now)}
            retained = [row for row in self.saved if row["id"] not in self.replace_ids]
            self.flex_courses.clear()
            self.fixed = self.constraints()
            busy = self.fixed + [self.plans.as_constraint(row) for row in retained]
            focused = self.plans.task_focus_minutes()
            reserved = defaultdict(int, self.plans.other_assignment_reservations(day, now))
            for row in retained:
                if row["task_id"] and not row["completed_at"]:
                    block = self.plans.as_constraint(row)
                    allocated = int((block.end - block.start).total_seconds() // 60)
                    reserved[row["task_id"]] += max(0, allocated - self.plans.focus(row["id"]) // 60_000)
            assessment = sleep_planning(self.store, day, self.owner.sleep_page.target()*60)
            strategy = self.strategy.currentData()
            hint = ""
            if strategy == "auto":
                strategy = assessment.strategy
                hint = self.store.mood.planning_hint(day, now)
                if hint and strategy == "normal":
                    strategy = "lighter"
            nutrition = self.store.nutrition.config()
            options = PlanningOptions(self.opens.time().toPython(), self.closes.time().toPython(),
                                      self.focus_minutes.value(), self.break_minutes.value(), self.budget.value(),
                                      self.meals.isChecked(), self.personal.value(), self.wake_time.time().toPython(),
                                      self.breakfast_delay.value())
            if nutrition["enabled"]:
                options = replace(options, meal_windows=meal_slots(nutrition))
            if nutrition["water"] and nutrition["water_alert"]:
                options = replace(options, hydration_breaks=True)
            todo_reserved = {key: reserved[key] + focused.get(key, 0) for key in reserved.keys() | focused.keys()}
            tasks = [*planning_tasks(self.store.todos.rows(), todo_reserved),
                     *assignment_tasks(self.store.events(), focused, reserved)]
            note, nap_window = "", None
            if self.recovery.isChecked():
                bedtime = time.fromisoformat(self.owner.widgets.options.bedtime)
                note, nap_window = recovery_advice(self.store, day, now, assessment, bedtime)
            routine, _ = sleep_adjustments(self.store, day, options.wake_time, self.owner.sleep_page.target(),
                                          self.prepare.value(), self.commute.value(), self.step.value())
            evening = list(evening_blocks(day, time.fromisoformat(self.owner.widgets.options.bedtime), routine))
            suggestions = list(self.owner.planning_suggestions(day))
            def schedule(occupied):
                return build_plan(day, now, options, strategy, tasks, occupied, suggestions=suggestions,
                                  nap_window=nap_window, evening=evening)
            blocks, deficits, skipped = plan_with_attendance(schedule, tasks, busy, day, now)
            self.flex_courses.update(skipped)
            if self.flex_courses:
                self.fixed = self.constraints()
                note += " 作业临近截止，建议确认签到要求后调整：" + "、".join(
                    f"{c.title}（{c.reason}）" for c in sorted(self.flex_courses, key=lambda c: c.start))
            conflicts = [(left, right) for left, right in hard_conflicts(busy)
                         if {left.reason, right.reason} != {"已记录睡眠", "受保护的作息睡眠"}]
            budget, focus, rest = strategy_limits(options, strategy)
            self.feedback.setText(f"{STRATEGIES[strategy]} · {len(blocks)} 项建议 · {len(deficits)} 项未完全安排"
                                  + (f" · {len(conflicts)} 组已有硬约束冲突" if conflicts else "")
                                  + (" · 有到课建议" if note else "")
                                  + "。详情见「依据与未安排」。")
            explanation = [f"采用{STRATEGIES[strategy]}。学习预算 {budget} 分钟，可拆任务每段最多建议 {focus} 分钟，优先保留 {rest} 分钟休息。",
                           assessment.reason, hint, "硬约束：课程、考试、用户锁定时段、已确认安排与睡眠。",
                           "软约束（偏好）：用餐、个人时间、专注后休息和可调整的时段偏好。"]
            if note:
                explanation.extend(("", "到课建议", note))
            if self.recovery.isChecked() and assessment.shortfall >= 3600 and nap_window is None:
                explanation.append("当前没有适合的短睡窗口，或当日已记录至少 20 分钟短睡。")
            if conflicts:
                explanation.extend(("", "已有硬约束之间的冲突（仍全部保留）",
                                    *(f"• {left.title} / {right.title}" for left, right in conflicts)))
            explanation.extend(("", "生成时未安排或只安排了一部分", *(item.text() for item in deficits)))
            if not deficits:
                explanation.append("暂无。")
            self.explanation_summary = explanation
            self.previews = [(row, True) for row in blocks]
            self.refresh_explanations()
            self.generation_day = day
            self.render()
        self.operation(preview)

    def refresh_explanations(self):
        lines = [*self.explanation_summary, "", "当前预览的时段选择依据"]
        lines.extend(f"{block.start:%H:%M} · {block.title} · {block.reason}"
                     for block, _ in sorted(self.previews, key=lambda item: item[0].start))
        self.explanations.setPlainText("\n".join(lines))

    def save_preferences(self):
        for key, value in (("opens", self.opens.time().toString("HH:mm")), ("closes", self.closes.time().toString("HH:mm")),
                           ("focus", self.focus_minutes.value()), ("break", self.break_minutes.value()),
                           ("budget", self.budget.value()), ("meals", self.meals.isChecked()),
                           ("wake_time", self.wake_time.time().toString("HH:mm")), ("breakfast_delay", self.breakfast_delay.value()),
                           ("recovery_advice", self.recovery.isChecked()),
                           ("personal", self.personal.value())):
            if key == "budget" and value == self.temporary_budget:
                continue
            self.owner.settings.setValue(f"planner/{key}", value)

    def commit_preview(self):
        if self.generation_day != self.day():
            return
        self.remember_selection()
        blocks = [block for block, checked in self.previews if checked]
        if not blocks:
            message(self, "information", "保存计划", "请勾选至少一个建议。")
            return
        text = f"保存 {len(blocks)} 项安排"
        if self.replace_ids:
            text += f"，并替换 {len(self.replace_ids)} 项已保存的建议"
        allowed = self.overridden_preferences(blocks)
        if allowed:
            text += "，并覆盖这些软偏好：" + "、".join(item.title for item in allowed)
        question = QMessageBox(QMessageBox.Icon.Question, "确认计划", text + "？",
                               QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        question.setDefaultButton(QMessageBox.StandardButton.No)
        if self.owner.exec_dialog(question) != QMessageBox.StandardButton.Yes:
            return
        def save():
            self.plans.accept(self.day(), blocks, datetime.now(), self.constraints, replace_ids=self.replace_ids,
                              allowed_soft=allowed)
            self.save_preferences()
            self.changed()
        self.operation(save)

    def overridden_preferences(self, blocks):
        constraints = self.operation(self.constraints)
        return tuple(item for item in constraints or () if not item.hard and any(
            overlapping(block.start, block.end, item.start, item.end) for block in blocks))

    def changed(self):
        self.load()
        self.owner.adaptive_changed()

    def change_block(self, *, create=False):
        key = None if create else self.selected()
        if key is None and not create:
            return
        if type(key) is int:
            self.remember_selection()
            block = self.previews[key][0]
        elif key:
            row = self.plans.get(key)
            if row is None:
                return
            block = PlanBlock(row["title"], row["kind"], datetime.fromisoformat(row["start"]),
                              datetime.fromisoformat(row["end"]), row["task_id"], row["reason"])
        else:
            block = PlanBlock("", "other", datetime.combine(self.day(), time(12)), datetime.combine(self.day(), time(12,30)))
        dialog = QDialog(self)
        dialog.setWindowTitle("调整安排")
        form = QFormLayout(dialog)
        name = QLineEdit(block.title, maxLength=200)
        kind = QComboBox()
        for value, label in BLOCK_KINDS.items():
            kind.addItem(label, value)
        kind.setCurrentIndex(kind.findData(block.kind))
        start, finish = clock_field(block.start.time()), clock_field(block.end.time())
        form.addRow("名称", name)
        form.addRow("类型", kind)
        form.addRow("开始", start)
        form.addRow("结束", finish)
        form.addRow(dialog_buttons(dialog))
        try:
            if not self.owner.exec_dialog(dialog):
                return
            updated = replace(block, title=name.text().strip(), kind=kind.currentData(),
                              start=datetime.combine(self.day(), start.time().toPython()),
                              end=datetime.combine(self.day(), finish.time().toPython()), reason="用户手动调整时段。")
            if not updated.title or updated.end <= updated.start:
                message(self, "warning", "调整安排", "请输入名称，结束时间须晚于开始。")
                return
            if type(key) is int:
                self.previews[key] = updated, self.previews[key][1]
                self.refresh_explanations()
                self.render()
            else:
                allowed = self.overridden_preferences([updated])
                if allowed:
                    question = QMessageBox(QMessageBox.Icon.Question, "覆盖软偏好",
                                           "新时段与以下偏好重叠，继续保存？\n" + "、".join(item.title for item in allowed),
                                           QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
                    question.setDefaultButton(QMessageBox.StandardButton.No)
                    if self.owner.exec_dialog(question) != QMessageBox.StandardButton.Yes:
                        return

                def save():
                    self.plans.edit(self.day(), updated, datetime.now(), self.constraints, key, allowed_soft=allowed)
                    self.changed()
                self.operation(save)
        finally:
            dialog.deleteLater()

    def toggle_lock(self):
        key = self.selected()
        if isinstance(key, str) and (row := self.plans.get(key)):
            self.plans.set_lock(key, not row["locked"])
            self.changed()
            self.select_key(key)

    def undo(self):
        def revert():
            self.plans.undo(self.day(), datetime.now(), self.constraints)
            self.changed()
        self.operation(revert)

    def start_focus(self):
        key = self.selected()
        if isinstance(key, str) and self.owner.start_adaptive_focus(key):
            self.accept()

    def mark_done(self):
        key = self.selected()
        if isinstance(key, str) and self.owner.complete_adaptive_block(key):
            self.changed()
            self.select_key(key)

    def update_routine(self):
        def calculate():
            rows, error = sleep_adjustments(self.store, self.day(), self.wake_time.time().toPython(),
                                            self.owner.sleep_page.target(), self.prepare.value(), self.commute.value(),
                                            self.step.value())
            for key, field in (("prepare", self.prepare), ("commute", self.commute), ("step", self.step)):
                self.owner.settings.setValue(f"planner/{key}", field.value())
            lines = ["按课程、考试、测验、学校活动及标记的重要事件推算未来 7 天。建议尊重个人睡眠目标，作息设置需要手动调整。"]
            lines.append("睡前一小时适合安静放松。遇到连续早起，额外半小时用于增加睡眠机会；这是可调整的规划建议，不能折抵后续睡眠需求。研究出处见本版更新日志。")
            if error:
                lines.append(error)
            if not rows and not error:
                lines.append("暂无需要提前起床的重要安排。")
            lines.extend(f"{day} · {title} · {bed:%m-%d %H:%M} 就寝 / {wake:%m-%d %H:%M} 起床"
                         for day, bed, wake, title in rows)
            self.routine_output.setPlainText("\n".join(lines))
        self.operation(calculate)
