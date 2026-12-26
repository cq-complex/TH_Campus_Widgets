import logging
import sqlite3
from datetime import date, timedelta

from PySide6.QtCore import QDate, QSignalBlocker, QTime, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .attendance import ATTENDANCE, attendance_for_week
from .course_catalog import COURSE_TYPES, DEFAULT_COURSE_TYPE
from .data import KINDS, WEEKDAYS
from .interface_copy import confirm, input_text, message
from .schedule_dialogs import TermCourseDialog
from .search_choice import ChoiceDialog, SearchChoice, matches
from .timetable_grid import week_ranges

ALL = "*"


def target_date(term, course, week=None, today=None):
    start = date.fromisoformat(term["start_date"]) + timedelta(days=course["weekday"])
    weeks = [week] if week in course["weeks"] else sorted(course["weeks"])
    dates = [start + timedelta(weeks=n-1) for n in weeks]
    return next((day for day in dates if day >= (today or date.today())), dates[-1])


def course_values(term, course, week):
    a, b = course["first_period"], course["last_period"]
    day = WEEKDAYS[course["weekday"]]
    span = str(a) if a == b else f"{a}–{b}"
    periods = term["periods"]
    clock = f"{periods[a-1][0]}–{periods[b-1][1]}"
    attendance = dict.fromkeys(ATTENDANCE[attendance_for_week(course, n)]
                               for n in ([week] if week else course["weeks"]))
    return (course["name"], COURSE_TYPES[course.get("course_type", DEFAULT_COURSE_TYPE)],
            f"{day} · {span} 节　{clock}", week_ranges(course["weeks"]), course["room"],
            course["teacher"], " / ".join(attendance))


def table(headers):
    view = QTableWidget(0, len(headers))
    view.setHorizontalHeaderLabels(headers)
    view.verticalHeader().hide()
    view.setAlternatingRowColors(True)
    view.setWordWrap(False)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    header = view.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setMinimumSectionSize(54)
    header.setStretchLastSection(True)
    return view


def fill(view, rows, widths):
    view.setRowCount(len(rows))
    for i, values in enumerate(rows):
        for j, value in enumerate(values):
            item = QTableWidgetItem(value or "—")
            item.setToolTip(value or "—")
            view.setItem(i, j, item)
    if not view.property("sized"):
        for j, width in enumerate(widths):
            view.setColumnWidth(j, width * view.fontMetrics().horizontalAdvance("课"))
        view.setProperty("sized", True)


class CourseCatalogDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.store = owner.store
        self.owner = self.window_owner = owner
        self.settings, self.tone = owner.settings, owner.tone
        self.picked = self.destination = None
        self.records = []
        self.links = []
        self.setWindowTitle("学期课程一览")
        area = self.screen().availableGeometry()
        self.resize(min(1050, int(area.width()*.92)), min(670, int(area.height()*.88)))
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.term = SearchChoice("学期")
        self.category = SearchChoice("课程分类")
        self.week = SearchChoice("上课周次", minimum=6)
        preferred = owner.current_term()
        for term in self.store.timetable.terms():
            self.term.addItem(term["name"], term)
            if preferred and term["id"] == preferred["id"]:
                self.term.setCurrentIndex(self.term.count()-1)
        for label, box in (("学期", self.term), ("分类", self.category), ("周次", self.week)):
            filters.addWidget(QLabel(label))
            filters.addWidget(box, 1 if box is self.week else 2)
        layout.addLayout(filters)

        def button(row, title, slot):
            control = QPushButton(title, autoDefault=False)
            control.clicked.connect(slot)
            row.addWidget(control)
            return control

        bar = QHBoxLayout()
        self.search = QLineEdit(placeholderText="搜课程、教师、教室、星期或到课类型，支持多个关键词")
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search, 1)
        button(bar, "重置筛选", self.reset)
        self.merge_button = button(bar, "合并分类…", self.merge)
        self.remove_button = button(bar, "删除分类…", self.remove)
        layout.addLayout(bar)
        self.summary = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        split = QSplitter(Qt.Orientation.Vertical)
        self.table = table(("课程", "课程类型", "星期 · 节次与时间", "周次", "教室", "教师", "到课类型"))
        self.table.cellDoubleClicked.connect(self.jump)
        self.table.itemSelectionChanged.connect(self.update_selection)
        split.addWidget(self.table)
        lower = QWidget()
        bottom = QVBoxLayout(lower)
        bottom.setContentsMargins(0, 2, 0, 0)
        self.selected_note = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        bottom.addWidget(self.selected_note)
        actions = QHBoxLayout()
        self.actions = []
        for title, slot in (("日视图", lambda: self.jump(self.table.currentRow())), ("编辑课程", self.edit_course),
                            ("记作业", lambda: self.add_event("assignment")),
                            ("加测验", lambda: self.add_event("quiz")), ("加考试", lambda: self.add_event("exam")),
                            ("记待办", self.add_task)):
            self.actions.append(button(actions, title, slot))
        actions.addStretch()
        bottom.addLayout(actions)
        self.linked = table(("关联事项 · 双击打开", "类型", "时间", "状态"))
        self.linked.cellDoubleClicked.connect(self.open_link)
        self.linked.itemSelectionChanged.connect(self.sync_link)
        bottom.addWidget(self.linked, 1)
        split.addWidget(lower)
        split.setSizes([365, 190])
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)
        footer = QHBoxLayout()
        self.open_button = button(footer, "打开关联项", lambda: self.open_link(self.linked.currentRow()))
        self.exam_button = button(footer, "为此考试备考…", self.prepare_exam)
        footer.addStretch()
        button(footer, "关闭", self.reject)
        layout.addLayout(footer)
        self.term.currentIndexChanged.connect(self.term_changed)
        self.category.currentIndexChanged.connect(self.refresh_courses)
        self.week.currentIndexChanged.connect(self.refresh_courses)
        self.search.textChanged.connect(self.refresh_courses)
        self.term_changed()

    def term_changed(self):
        term = self.term.currentData()
        with QSignalBlocker(self.week), QSignalBlocker(self.search):
            self.search.clear()
            self.week.clear()
            self.week.addItem("全部周次", None)
            for n in range(1, term["week_count"]+1 if term else 1):
                self.week.addItem(f"第 {n} 周", n)
        self.refresh_categories()

    def reset(self):
        with QSignalBlocker(self.week), QSignalBlocker(self.category), QSignalBlocker(self.search):
            self.search.clear()
            self.week.setCurrentIndex(0)
            self.category.setCurrentIndex(0)
        self.refresh_courses()

    def refresh_categories(self, selected=ALL, course_id=None):
        term = self.term.currentData()
        self.categories = self.store.timetable.catalog.categories(term["id"]) if term else []
        self.all_courses = self.store.timetable.records(term["id"]) if term else []
        self.events = self.store.events()
        self.tasks = self.store.todos.rows()
        with QSignalBlocker(self.category):
            self.category.clear()
            self.category.addItem("全部分类", ALL)
            for entry in self.categories:
                self.category.addItem(entry["name"], entry["id"])
            self.category.addItem("未分类课程", None)
            if selected == ALL and len(self.categories) == 1 and all(c["category_id"] for c in self.all_courses):
                selected = self.categories[0]["id"]
            self.category.setCurrentIndex(max(0, self.category.findData(selected)) if selected else self.category.count()-1)
        self.refresh_courses(keep_id=course_id)

    def refresh_courses(self, *_, keep_id=None):
        term, week = self.term.currentData(), self.week.currentData()
        selected = self.category.currentData()
        specific = selected not in (None, ALL)
        self.merge_button.setEnabled(specific and len(self.categories) > 1)
        self.remove_button.setEnabled(specific)
        tip = "" if specific else "先在上方选择要合并或移除的具体分类。"
        self.merge_button.setToolTip(tip)
        self.remove_button.setToolTip(tip)
        self.records = []
        values = []
        names = {c["id"]: c["name"] for c in self.categories}
        total = 0
        for course in self.all_courses:
            if (selected != ALL and course["category_id"] != selected) or (week and week not in course["weeks"]):
                continue
            parts = course_values(term, course, week)
            if not matches(self.search.text(), " ".join(parts) + " " + names.get(course["category_id"], "")):
                continue
            self.records.append(course)
            values.append(parts)
            total += 1 if week else len(course["weeks"])
        self.summary.setText(f"共 {len(self.records)} 条上课计划 · {total} 次课　双击定位到日视图，选择分类后可合并或删除。"
                             if values else "没有匹配的上课计划。" if term else "尚无学期，请先在设置中添加或导入。")
        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setCurrentItem(None)
            fill(self.table, values, (16, 6, 16, 8, 9, 7, 9))
            if values:
                self.table.selectRow(next((i for i, c in enumerate(self.records) if c["id"] == keep_id), 0))
        self.update_selection()

    def current(self):
        i = self.table.currentRow()
        return self.records[i] if 0 <= i < len(self.records) else None

    def update_selection(self):
        course = self.current()
        selected = course["category_id"] if course else self.category.currentData()
        for button in self.actions:
            button.setEnabled(bool(course))
        self.actions[-1].setEnabled(selected not in (None, ALL))
        if course:
            target = target_date(self.term.currentData(), course, self.week.currentData())
            self.selected_note.setText(f'{course["name"]}　·　定位 {target}　·　关联同类考试与待办、本节作业和小测')
        else:
            self.selected_note.setText("选择课程后可编辑或创建关联事项。")
        self.links = []
        by_category = selected not in (None, ALL)
        for e in self.events:
            exact = course and course["id"] in (e.get("submission_course_id"), e.get("quiz_course_id"))
            if exact or (by_category and e.get("category_id") == selected and not e.get("quiz_course_id")):
                self.links.append((e["name"], KINDS[e["kind"]], e["due"].replace("T", " "),
                                   "已完成" if e.get("completed") else "已登记", "event", e["id"], e["kind"]))
        for t in self.tasks:
            if by_category and t["course_id"] == selected:
                stamp = t["starts_at"] or t["deadline_at"] or t["due_at"] or ""
                self.links.append((t["title"], "备考" if t["exam_id"] else "待办", stamp.replace("T", " "),
                                   "已完成" if t["completed_at"] else "待完成", "todo", t["id"], ""))
        self.links.sort(key=lambda r: (r[2] or "9999", r[0]))
        with QSignalBlocker(self.linked):
            self.linked.clearSelection()
            self.linked.setCurrentItem(None)
            fill(self.linked, [row[:4] for row in self.links], (26, 8, 14, 8))
            if self.links:
                self.linked.selectRow(0)
        self.sync_link()

    def sync_link(self):
        i = self.linked.currentRow()
        valid = 0 <= i < len(self.links)
        self.open_button.setEnabled(valid)
        self.exam_button.setEnabled(valid and self.links[i][-1] in ("quiz", "exam"))

    def open_link(self, i, *_):
        if 0 <= i < len(self.links):
            self.destination = self.links[i][4:6]
            self.accept()

    def prepare_exam(self):
        if self.exam_button.isEnabled():
            self.destination = ("study", self.links[self.linked.currentRow()][5])
            self.accept()

    def jump(self, row, *_):
        if 0 <= row < len(self.records):
            course = self.records[row]
            term = self.term.currentData()
            self.picked = (term["id"], target_date(term, course, self.week.currentData()), course["id"])
            self.accept()

    def reload(self, key):
        self.owner.refresh()
        self.owner.last_course_check = None
        self.owner.adaptive_changed()
        self.refresh_categories(self.category.currentData(), key)

    def edit_course(self):
        course = self.current()
        if course:
            dialog = TermCourseDialog(self.store.timetable, self, self.term.currentData(), course["weekday"], course)
            if self.owner.exec_dialog(dialog):
                self.reload(course["id"])
            dialog.deleteLater()

    def add_task(self):
        course = self.current()
        category = course["category_id"] if course else self.category.currentData()
        if not category or category == ALL:
            return
        title, ok = input_text(self, "课程待办", f'新建待办 · {course["name"] if course else self.category.currentText()}')
        if ok:
            try:
                key = self.store.todos.add(title, course_id=category)
            except (ValueError, sqlite3.Error) as exc:
                message(self, "warning", "新建待办", str(exc))
                return
            self.owner.todo.refresh(key)
            self.reload(course["id"] if course else None)

    def add_event(self, kind):
        from .window import RecordDialog
        course = self.current()
        if not course:
            return
        term = self.term.currentData()
        target = target_date(term, course, self.week.currentData())
        dialog = RecordDialog("events", None, self.store, self)
        dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
        dialog.name.setText(f'{course["name"]} · {KINDS[kind]}')
        dialog.name.selectAll()
        dialog.due.setDate(QDate(target))
        dialog.due.setTime(QTime.fromString(term["periods"][course["first_period"]-1][0], "HH:mm"))
        dialog.location.setText(course["room"])
        if kind == "assignment":
            i = dialog.submission.findData(course["id"])
            if i > 0:
                dialog.submission.setCurrentIndex(i)
                dialog.apply_submission_course()
        elif course["category_id"]:
            dialog.category.setCurrentIndex(max(0, dialog.category.findData(course["category_id"])))
        if self.owner.exec_dialog(dialog):
            self.reload(course["id"])
        dialog.deleteLater()

    def change(self, source, target):
        try:
            self.store.change_course_category(source, target)
        except ValueError as error:
            message(self, "warning", "课程分类", str(error))
        except sqlite3.Error:
            logging.exception("Could not update course category")
            message(self, "warning", "课程分类", "无法保存课程分类，详情见日志。")
        else:
            self.owner.todo.refresh()
            self.owner.refresh()
            self.owner.adaptive_changed()
            self.refresh_categories(target)

    def merge(self):
        source = self.category.currentData()
        if not self.merge_button.isEnabled():
            return
        choices = SearchChoice("保留的目标分类")
        choices.setParent(self)
        choices.hide()
        for category in self.categories:
            if category["id"] != source:
                choices.addItem(category["name"], category["id"])
        dialog = ChoiceDialog(choices, "合并到哪个分类？")
        if self.owner.exec_dialog(dialog):
            i = dialog.selected.row()
            prompt = (f'将「{self.category.currentText()}」合并到「{choices.itemText(i)}」？\n'
                      "保留上课计划，关联的测验、考试及待办会转到目标分类。")
            if confirm(self, "合并课程分类", prompt):
                self.change(source, choices.itemData(i))
        dialog.deleteLater()
        choices.deleteLater()

    def remove(self):
        source = self.category.currentData()
        prompt = (f'删除「{self.category.currentText()}」分类？\n'
                  "上课计划会移到「未分类课程」。课程测验、考试和待办都会保留，分类关联会解除。")
        if self.remove_button.isEnabled() and confirm(self, "删除课程分类", prompt):
            self.change(source, None)
