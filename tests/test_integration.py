"""Local, synthetic regression data for the links added in 0.26.1."""
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from campuswidgets.adaptive_plan import PlanBlock
from campuswidgets.calendar_schedule import day_bounds, schedule_range
from campuswidgets.course_catalog_dialog import course_values, target_date
from campuswidgets.data import Store
from campuswidgets.day_review import review_metrics
from campuswidgets.life_report import render, snapshot, Privacy
from campuswidgets.life_stats import collect, daily_execution, period_for
from campuswidgets.planning_context import planning_tasks
from campuswidgets.retention import Retention
from campuswidgets.search_choice import matches


class ModuleLinks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "synthetic.db"
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.db.close())
        self.day = date(2024, 1, 1)
        self.at = datetime.combine(self.day, time(10))
        self.span = period_for("year", self.day)

    def add_term(self):
        tt = self.store.timetable
        with self.store.db:
            key = tt.save_term(dict(name="秋季", start_date=str(self.day), week_count=12,
                                    periods=[["08:00","08:45"],["09:00","09:45"]]))
            tt.save_course(dict(term_id=key, name="物理实验 (Test.01)", weekday=1, weeks=[1, 4, 10],
                                first_period=1, last_period=2, room="北楼 301", teacher="王老师"))
        return tt.terms()[0], tt.records(key)[0]

    def test_course_grouping_jump_and_search(self):
        term, course = self.add_term()
        course["attendance_weeks"] = {"4": "required"}
        self.assertEqual(target_date(term, course, today=date(2024, 1, 3)), date(2024, 1, 23))
        self.assertEqual(target_date(term, course, 1), date(2024, 1, 2))
        self.assertEqual(target_date(term, course, today=date(2025, 1, 1)), date(2024, 3, 5))
        values = course_values(term, course, 4)
        self.assertEqual(values[-1], "必须到课")
        self.assertIn("建议到课", course_values(term, course, None)[-1])
        self.assertTrue(matches("test 王 301 必须", " ".join(values)))
        self.assertFalse(matches("王 南楼", " ".join(values)))

    def test_course_todos_follow_category_redirect_and_delete(self):
        term, course = self.add_term()
        src = course["category_id"]
        with self.store.db:
            dst = self.store.timetable.catalog.category_for(term["id"], "其他")
        key = self.store.todos.add("关联任务", course_id=src)
        child = self.store.todos.add("分支", key)
        self.store.change_course_category(src, dst)
        for k in (key, child):
            self.assertEqual(self.store.todos.get(k)["course_id"], dst)
        with self.assertRaises(ValueError):
            self.store.todos.add("过期分类", course_id=src)
        self.store.change_course_category(dst)
        for k in (key, child):
            self.assertIsNone(self.store.todos.get(k)["course_id"])

    def test_class_hours_exclude_breaks_and_export_no_names(self):
        self.add_term()
        self.store.save("events", dict(kind="assignment", name="秘密作业", due=self.at.isoformat(),
                                       leads=[], repeat={"mode": "daily", "count": 3}))
        self.store.save("events", dict(kind="quiz", name="私人测验", due=self.at.isoformat(),
                                       end=(self.at+timedelta(days=1)).isoformat(), leads=[]))
        report = collect(self.store, self.span, ["campus"])
        self.assertEqual(report.summary("assignments")["total"], 3)
        self.assertEqual(report.summary("exams")["total"], 1)
        self.assertEqual(report.summary("class_time")["total"], 270)
        self.assertEqual(report.summary("lessons")["total"], 3)
        self.assertEqual(report.subset(["focus"]).daily, {})
        content = render(snapshot(report, privacy=Privacy(daily=True)), "json")
        for leak in ("秘密作业", "私人测验", "王老师", "北楼", "物理实验"):
            self.assertNotIn(leak, content)
        with patch.object(self.store, "events", side_effect=AssertionError):
            self.assertEqual(collect(self.store, self.span, ["tasks"]).daily, {})

    def test_daily_repeats_continue_across_annual_limit(self):
        self.store.save("events", dict(kind="other", name="周期", due=self.at.isoformat(),
                                       leads=[], repeat={"mode": "daily"}))
        report = collect(self.store, self.span, ["campus"])
        self.assertEqual(report.summary("events")["total"], 366)
        self.assertEqual(report.series("events")[self.span.last], 1)

    def test_time_lookup_is_constant_across_range_and_preserves_missing(self):
        block = PlanBlock("学习", "study", self.at, self.at + timedelta(minutes=20))
        self.store.adaptive.accept(self.day, [block], self.at-timedelta(hours=1), lambda: [])
        later = self.day + timedelta(days=1)
        self.store.add_pomodoro_time("focus", {later: 90000})
        log = []
        self.store.db.set_trace_callback(log.append)
        result = daily_execution(self.store, self.day, self.span.last)
        self.store.db.set_trace_callback(None)
        self.assertEqual(len(log), 2)
        self.assertEqual(result[self.day]["done"], 0)
        self.assertNotIn("focus", result[self.day])
        self.assertEqual(result[later], {"focus": 1.5})
        self.assertNotIn(self.span.last, result)
        report = collect(self.store, self.span, ["plan", "focus"])
        self.assertEqual(report.daily, result)
        self.assertIn("0 项", [r[2] for r in review_metrics(report, self.day)])
        self.assertFalse(daily_execution(self.store, self.day, self.span.last, focus=False, plan=False))

    def test_manual_focus_survives_reopen_and_restore_without_duplicate_plan_credit(self):
        key = self.store.todos.add("普通任务")
        self.assertTrue(self.store.todos.single_open_task(key))
        plan = self.store.adaptive
        block = PlanBlock("时段", "study", self.at, self.at+timedelta(minutes=20), task_id=key)
        plan.accept(self.day, [block], self.at-timedelta(hours=1), lambda: [])
        block_id = plan.rows(self.day)[0]["id"]
        self.store.save_pomodoro_progress([
            ("focus", {self.day: 80500, self.day+timedelta(days=1): 59500}, None, key),
            ("focus", {self.day: 100000}, (block_id, self.at.isoformat(), block.end.isoformat()), key),
            ("break", {self.day: 150000}, None, key),
        ], "focus", 200, study_task_id=key)
        self.store.db.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.todos.get(key)["manual_focus_ms"], 140000)
        self.assertEqual(self.store.pomodoro_focus_task()["study_task_id"], key)
        self.assertEqual(self.store.pomodoro_totals(self.day)["focus"], 180500)
        self.assertEqual(self.store.adaptive.task_focus_minutes()[key], 4)
        task, = planning_tasks(self.store.todos.rows(), self.store.adaptive.task_focus_minutes())
        self.assertEqual(task.minutes, 21)
        self.store.todos.delete(key, self.at)
        record, = self.store.recycle_items(Retention(), self.at)
        self.store.restore_recycled(record["id"], Retention(), self.at)
        self.assertEqual(self.store.todos.get(key)["manual_focus_ms"], 140000)
        self.store.todos.add("子任务", key)
        self.assertFalse(self.store.todos.single_open_task(key))

    def test_deadline_is_point_on_timeline_only(self):
        key = self.store.todos.add("待办")
        self.store.todos.set_planning(key, priority=1, estimate_minutes=25, deadline_at=self.at.isoformat(),
                                     splittable=True, allow_replan=True)
        start, end = day_bounds(self.day)
        with patch.object(self.store, "events", side_effect=AssertionError):
            entries, _ = schedule_range(self.store, start, end, include_campus=False, include_study=True)
        self.assertEqual([(r.id, r.start, r.end) for r in entries], [(key, self.at, None)])
        self.assertEqual(schedule_range(self.store, start, end)[0], [])
        self.assertEqual(schedule_range(self.store, start, self.at, include_study=True)[0], [])
