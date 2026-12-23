import unittest
from ctypes.wintypes import RECT
from datetime import date, datetime, time, timedelta
from pathlib import Path

from campuswidgets.adaptive_plan import (
    Constraint, PlanBlock, PlanTask, PlanningOptions, build_plan, overlapping,
)
from campuswidgets.planning_context import (
    SleepPlanning, assignment_tasks, fixed_constraints, options_from_history, planning_tasks, recovery_advice,
    sleep_adjustments,
)
from campuswidgets.data import Store
from campuswidgets.theme_engine import ENGINE
from campuswidgets.window_order import covers_monitor, fullscreen_mode


class AdaptivePlanTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(":memory:"))
        self.addCleanup(self.store.db.close)
        self.day = date(2032, 2, 1)
        self.now = datetime.combine(self.day, time(8))

    def at(self, hour, minute=0):
        return datetime.combine(self.day, time(hour, minute))

    def task(self, name, estimate, *, priority=1, deadline=None, splittable=True, replan=True):
        key = self.store.todos.add(name)
        self.store.todos.set_planning(key, priority=priority, estimate_minutes=estimate,
                                      deadline_at=deadline.isoformat() if deadline else None,
                                      splittable=splittable, allow_replan=replan)
        return key

    def test_schedule_reserves_meals_and_breaks_and_obeys_priority_deadline_and_budget(self):
        first = self.task("实验", 45, priority=2, deadline=self.at(11), splittable=False)
        second = self.task("题集", 120, priority=1, deadline=self.at(11))
        self.task("已过期", 20, deadline=self.at(7))
        fixed = [Constraint("考试", self.at(9), self.at(9, 30))]
        source = planning_tasks(self.store.todos.rows(), {})
        settings = PlanningOptions(time(8), time(20), 25, 5, 90, True, 0)
        blocks, missing = build_plan(self.day, self.now, settings, "normal", source, fixed)
        study = [block for block in blocks if block.task_id]
        [continuous] = [block for block in study if block.task_id == first]
        self.assertEqual((continuous.start, continuous.minutes), (self.at(9, 30), 45))
        self.assertEqual({block.task_id for block in study}, {first, second})
        self.assertEqual(sum(block.minutes for block in study), 90)
        self.assertTrue(all(block.end <= self.at(11) for block in study))
        self.assertEqual([block.title for block in blocks if block.kind == "meal"], ["早餐", "午餐", "晚餐"])
        self.assertTrue(any(block.kind == "rest" for block in blocks))
        self.assertTrue(any(item.title == "已过期" and "截止" in item.reason for item in missing))
        self.assertTrue(all(not overlapping(block.start, block.end, fixed[0].start, fixed[0].end) for block in blocks))
        self.assertTrue(all(left.end <= right.start for left, right in zip(blocks, blocks[1:])))

    def test_budget_recovery_keeps_fixed_events_and_accepts_provider_suggestions(self):
        item = self.task("可拆分复习", 100)
        options = PlanningOptions(time(8), time(18), 25, 5, 80, False, 0)
        suggestions = [PlanBlock("生活活动", "other", self.at(9), self.at(9, 20))]
        blocks, _ = build_plan(self.day, self.now, options, "recovery", planning_tasks(self.store.todos.rows(), {}), [],
                               suggestions=suggestions)
        self.assertIn(suggestions[0], blocks)
        self.assertEqual(sum(block.minutes for block in blocks if block.task_id == item), 40)
        self.assertTrue(all(block.minutes <= 15 for block in blocks if block.task_id == item))
        self.assertIn(12, [block.minutes for block in blocks if block.kind == "rest"])

    def test_breakfast_delay_and_minimum_homework_gap(self):
        options = PlanningOptions(wake_time=time(8, 30), breakfast_delay=25, personal_minutes=0)
        blocks, _ = build_plan(self.day, self.now, options, "normal", [], [])
        breakfast = next(block for block in blocks if block.title == "早餐")
        self.assertEqual(breakfast.start, self.at(8, 55))
        for gap in (29, 30):
            due = self.now + timedelta(minutes=gap)
            homework = PlanTask("assignment:test", "报告", 10, 1, due)
            blocks, missing = build_plan(self.day, self.now, PlanningOptions(meals=False, personal_minutes=0),
                                         "normal", [homework], [])
            self.assertEqual(any(block.task_id for block in blocks), gap == 30)
            if gap == 29:
                self.assertIn("30 分钟", missing[0].reason)

    def test_sleep_strategy_uses_duration_and_fatigue_and_ignores_hrv_and_scores(self):
        self.assertEqual(options_from_history(self.store, self.day, 28800)[0], "normal")
        for offset in (1, 0):
            day = self.day - timedelta(days=offset)
            self.store.sleep.save(dict(type="long", start=f"{day-timedelta(days=1)}T23:00:00",
                                       end=f"{day}T04:00:00", fatigue=8, average_hrv_ms=200))
            self.store.sleep.save_rating(day.isoformat(), {"sleep_score": 100})
        self.assertEqual(options_from_history(self.store, self.day, 28800)[0], "recovery")

    def test_assignment_preview_respects_due_and_completion_and_retains_overdue_work(self):
        key = "a2643dab-6981-460a-ae49-f18677a2eddf"
        due = self.at(9).isoformat()
        self.store.save("events", dict(id=key, kind="assignment", name="报告", due=due, leads=[]))
        [task] = assignment_tasks(self.store.events(), {}, {})
        options = PlanningOptions(meals=False, personal_minutes=0)
        blocks, _ = build_plan(self.day, self.now, options, "normal", [task], ())
        [work] = [block for block in blocks if block.task_id]
        self.assertLessEqual(work.end, self.at(9))
        self.store.adaptive.accept(self.day, [work], self.now, lambda: [])
        [saved] = self.store.adaptive.pending_assignment_blocks(self.day)
        self.assertEqual(saved["task_id"], task.id)
        later = self.at(10)
        late_blocks, _ = build_plan(self.day, later, options, "normal", [task], ())
        [late] = [block for block in late_blocks if block.task_id]
        self.assertIn("补做", late.reason)
        self.store.adaptive.accept(self.day, [late], later, lambda: [])
        self.store.complete_countdown(key, due, now=later)
        self.assertFalse(self.store.adaptive.pending_assignment_blocks(self.day))
        self.assertFalse(list(assignment_tasks(self.store.events(), {}, {})))
        with self.assertRaises(ValueError):
            self.store.adaptive.accept(self.day, [late], later, lambda: [])

    def test_recovery_advice_is_conservative_and_the_nap_respects_other_commitments(self):
        for label, hour, kind in (("签到课", 8, "required"), ("可能签到课", 9, "recommended")):
            self.store.save("courses", dict(name=label, weekday=self.day.weekday(), start=f"{hour:02d}:15",
                                            end=f"{hour:02d}:55", room="", attendance=kind))
        moderate = SleepPlanning("lighter", "", 3600)
        severe = SleepPlanning("recovery", "", 10800, True)
        note, _ = recovery_advice(self.store, self.day, self.now, moderate, time(23))
        self.assertNotIn("可能签到课", note)
        note, window = recovery_advice(self.store, self.day, self.now, severe, time(23))
        self.assertIn("「可能签到课」", note)
        self.assertIn("确认", note)
        self.store.save("courses", dict(name="选听课", weekday=self.day.weekday(), start="09:00",
                                        end="09:45", room="", attendance="optional"))
        note, _ = recovery_advice(self.store, self.day, self.now, severe, time(23))
        self.assertIn("「选听课」", note)
        self.assertNotIn("「可能签到课」", note)
        fixed = fixed_constraints(self.store, self.day, (time(23), time(7)))
        self.assertTrue(all(block.hard for block in fixed))
        fixed.append(Constraint("复习会", self.at(12), self.at(14)))
        blocks, _ = build_plan(self.day, self.now, PlanningOptions(personal_minutes=0), "recovery", [], fixed,
                               nap_window=window)
        [nap] = [block for block in blocks if block.title == "短睡眠"]
        self.assertEqual((nap.start, nap.minutes), (self.at(14), 20))
        _, too_late = recovery_advice(self.store, self.day, self.now, severe, time(18))
        self.assertIsNone(too_late)

    def test_partial_accept_recheck_and_undo_keep_protected_rows(self):
        key = self.task("待办", 60)
        a = PlanBlock("第一段", "study", self.at(9), self.at(9, 25), key)
        b = PlanBlock("第二段", "study", self.at(10), self.at(10, 25), key)
        self.store.adaptive.accept(self.day, [a], self.now, lambda: [])
        [initial] = self.store.adaptive.rows(self.day)
        self.store.adaptive.set_lock(initial["id"], True)
        with self.assertRaises(ValueError):
            self.store.adaptive.accept(self.day, [b], self.now, lambda: [], replace_ids={initial["id"]})
        with self.assertRaises(ValueError):
            self.store.adaptive.accept(self.day, [b], self.now, lambda: [Constraint("新增课程", self.at(10), self.at(11))])
        self.store.adaptive.accept(self.day, [b], self.now, lambda: [])
        self.assertEqual(len(self.store.adaptive.rows(self.day)), 2)
        self.store.adaptive.undo(self.day, self.now, lambda: [])
        self.assertEqual([row["id"] for row in self.store.adaptive.rows(self.day)], [initial["id"]])
        self.assertTrue(self.store.adaptive.rows(self.day)[0]["locked"])

    def test_focus_is_atomic_and_its_history_protects_scheduled_block(self):
        key = self.task("物理", 25)
        block = PlanBlock("物理", "study", self.at(10), self.at(10, 25), key)
        self.store.adaptive.accept(self.day, [block], self.now, lambda: [])
        [saved] = self.store.adaptive.rows(self.day)
        plan = saved["id"]
        self.store.save_pomodoro_progress([("focus", {self.day: 180000},
                                            (plan, self.at(8).isoformat(), self.at(8,3).isoformat()))],
                                         "focus", 100, study_task_id=key, plan_block_id=plan)
        self.assertEqual(self.store.pomodoro_plan_block(), plan)
        self.assertEqual(self.store.pomodoro_totals(self.day)["focus"], 180000)
        self.assertEqual(self.store.adaptive.focus(plan), 180000)
        self.assertFalse(self.store.adaptive.replannable(saved, self.now))
        self.assertTrue(self.store.adaptive.complete(plan, self.at(10, 20)))
        entries = list(self.store.adaptive.timeline(self.at(7), self.at(13)))
        self.assertEqual([row.kind for row in entries].count("plan_actual"), 2)

    def test_travel_crosses_midnight_and_homework_budget(self):
        due = self.at(0, 10) + timedelta(days=1)
        event = dict(id="a2643dab-6981-460a-ae49-f18677a2eddf", name="集会", kind="school",
                     due=due.isoformat(), leads=[], travel_minutes=35)
        self.store.save("events", event)
        travel, = fixed_constraints(self.store, self.day, None)
        self.assertEqual((travel.start, travel.end), (self.at(23, 35), due))
        from campuswidgets.calendar_schedule import schedule_range
        self.store.save("events", dict(event, repeat={"mode": "daily", "count": 2}))
        entries, dense = schedule_range(self.store, self.at(22), self.at(0) + timedelta(days=2),
                                        include_departures=True)
        self.assertFalse(dense)
        self.assertEqual([(item.start, item.id) for item in entries if item.kind == "departure"],
                         [(self.at(23, 35), event["id"]), (self.at(23, 35) + timedelta(days=1), event["id"])])
        self.assertEqual([item.start for item in entries if item.kind == "event"], [due])
        self.store.save("events", dict(event, kind="assignment", assignment_minutes=90))
        saved, = self.store.events()
        self.assertNotIn("travel_minutes", saved)
        task, = assignment_tasks([saved], {}, {})
        self.assertEqual(task.minutes, 90)
        remaining, = assignment_tasks([saved], {task.id: 25}, {task.id: 20})
        self.assertEqual(remaining.minutes, 45)
        self.store.adaptive.accept(self.day, [PlanBlock("作业", "study", self.at(10), self.at(10, 25), task.id)],
                                   self.now, lambda: [])
        self.assertEqual(self.store.adaptive.other_assignment_reservations(self.day + timedelta(days=1), self.now),
                         {task.id: 25})
        self.assertFalse(self.store.adaptive.other_assignment_reservations(self.day, self.now))

    def test_banking_and_wind_down_before_early_run(self):
        from campuswidgets.planning_context import evening_blocks
        from uuid import uuid4
        for offset in (3, 4, 5):
            self.store.save("events", dict(id=str(uuid4()), kind="exam", name="早场",
                            due=(self.at(7) + timedelta(days=offset)).isoformat(), leads=[]))
        routine, _ = sleep_adjustments(self.store, self.day, time(8), 480, 0, 0, 30)
        self.assertEqual(routine[0][2] - routine[0][1], timedelta(minutes=510))
        # Normal midnight bedtime: both extra time in bed and preparation fall on this evening.
        evening = list(evening_blocks(self.day, time(0), routine))
        self.assertEqual({item.title: item.minutes for item in evening}, {"提前卧床": 30, "睡前准备": 60})
        blocks, missed = build_plan(self.day, self.now, PlanningOptions(), "normal", [],
                                    [Constraint("聚会", self.at(23), self.at(23, 10))], evening=evening)
        self.assertIn("提前卧床", [b.title for b in blocks])
        self.assertIn("睡前准备", [b.title for b in missed])

    def test_homework_shortfall_requires_gain_and_protects_attendance(self):
        from campuswidgets.adaptive_plan import plan_with_attendance
        optional = Constraint("选修", self.at(8), self.at(9), reason="按需到课")
        recommended = Constraint("理论", self.at(9), self.at(10), reason="建议到课")
        required = Constraint("实验", self.at(10), self.at(11), reason="固定课程")
        settings = PlanningOptions(time(8), time(11), 60, 5, 180, False, 0)
        for duration, expected in ((40, {optional}), (120, {optional, recommended})):
            tasks = [PlanTask("assignment:test", "作业", duration, 1, self.at(11))]
            def schedule(occupied):
                return build_plan(self.day, self.now, settings, "normal", tasks, occupied)
            blocks, _, skipped = plan_with_attendance(schedule, tasks, [optional, recommended, required],
                                                     self.day, self.now)
            self.assertEqual(skipped, expected)
            self.assertFalse(any(overlapping(b.start, b.end, required.start, required.end) for b in blocks))

    def test_fixed_quiz_dates_and_course_link(self):
        from campuswidgets.timetable import DEFAULT_PERIODS
        monday = self.day - timedelta(days=self.day.weekday())
        term_id = self.store.timetable.save_term(dict(name="学期", start_date=monday.isoformat(), week_count=5,
                                                      periods=DEFAULT_PERIODS))
        term, = self.store.timetable.terms()
        course_id = self.store.timetable.save_course(dict(term_id=term_id, weekday=2, weeks=[1, 3], first_period=1,
                                                   last_period=2, room="101", teacher="A", name="数学"))
        course, = self.store.timetable.records(term_id)
        for priority in ("high", "normal"):
            self.store.add_course_quizzes(term, course, [1, 3], "08:05", "08:20", priority=priority)
        row, = self.store.events()
        self.assertEqual(row["reminder_priority"], "high")
        self.assertEqual((row["quiz_course_id"], row["kind"]), (course_id, "quiz"))
        self.assertEqual(row["repeat"]["count"], 2)
        first, second = map(datetime.fromisoformat, row["repeat"]["dates"])
        self.assertEqual(second - first, timedelta(weeks=2))
        self.store.delete_due_events(first + timedelta(minutes=15))
        advanced, = self.store.events()
        self.assertEqual((advanced["id"], advanced["due"]), (row["id"], second.isoformat()))
        self.store.delete_due_events(second + timedelta(minutes=15))
        self.assertEqual(self.store.delete_due_events(second + timedelta(days=1)), 0)
        self.assertEqual(self.store.course_quiz_records(course_id)[0]["repeat"], row["repeat"])
        with self.assertRaises(ValueError):
            self.store.add_course_quizzes(term, course, [2], "08:05", "08:20")

    def test_finite_interval_series_recycles_once_after_final_end(self):
        key = "9d700da0-608a-4d61-b350-cc67af2556ad"
        self.store.save("events", dict(id=key, name="活动", kind="school", due=self.at(8).isoformat(),
                        end=self.at(9).isoformat(), repeat={"mode":"daily","count":3}, leads=[600], delete_on_final=True))
        notices = []
        self.store.delete_due_events(self.at(9), notices)
        self.assertFalse(notices)
        final = self.at(9) + timedelta(days=2)
        self.store.delete_due_events(final - timedelta(seconds=1), notices)
        self.assertEqual(len(self.store.events()), 1)
        self.store.delete_due_events(final, notices)
        self.store.delete_due_events(final, notices)
        self.assertEqual([row["end"] for row in notices], [final.isoformat()])
        self.assertFalse(self.store.events())
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM recycle_bin").fetchone()[0], 1)

    def test_course_quiz_conflicts_and_gradual_adjustment(self):
        exam_day = self.day + timedelta(days=3)
        now = datetime.combine(exam_day, time(7))
        self.store.save("events", dict(id="a2643dab-6981-460a-ae49-f18677a2eddf", name="考试", kind="exam",
                                       due=now.isoformat(), leads=[], countdown=False))
        fixed = fixed_constraints(self.store, exam_day, None)
        self.assertEqual((fixed[0].start, fixed[0].end), (now, now + timedelta(minutes=90)))
        advice, error = sleep_adjustments(self.store, self.day, time(8), 480, 30, 30, 30)
        self.assertIn("渐进", error)
        self.assertEqual([wake.time() for _, _, wake, _ in advice], [time(7), time(6,30), time(6)])
        self.assertTrue(all(wake-bed == timedelta(hours=8) for _, bed, wake, _ in advice))
        early = datetime.combine(self.day + timedelta(days=1), time(6))
        key = "9d700da0-608a-4d61-b350-cc67af2556ad"
        self.store.save("events", dict(id=key, name="集合", kind="personal", due=early.isoformat(),
                                       leads=[], planner_important=True))
        self.assertTrue(self.store.events(event_id=key)[0]["planner_important"])
        advice, _ = sleep_adjustments(self.store, self.day, time(8), 480, 30, 30, 30)
        self.assertEqual((advice[0][2].time(), advice[0][3]), (time(5), "集合"))

    def test_task_options_survive_recycling_and_old_defaults_remain_available(self):
        key = self.task("不拆分", 80, priority=2, deadline=self.at(14), splittable=False, replan=False)
        self.store.todos.delete(key, self.now)
        from campuswidgets.retention import Retention
        item, = self.store.recycle_items(Retention(), self.now)
        self.store.restore_recycled(item["id"], Retention(), self.now)
        result = self.store.todos.get(key)
        self.assertEqual((result["estimate_minutes"], result["priority"], result["deadline_at"],
                          result["splittable"], result["allow_replan"]), (80, 2, self.at(14).isoformat(), 0, 0))

    def test_theme_planning_copy_and_fullscreen_edges(self):
        for theme in ENGINE.themes.values():
            tones = [theme.id, theme.id + "/dialect"] if theme.dialect else [theme.id]
            for tone in tones:
                self.assertIn("4", ENGINE.resolve(tone, "plan.today", count=4))
                for key in ("start", "rest", "done"):
                    self.assertIn("测试安排", ENGINE.resolve(tone, f"plan.{key}", name="测试安排"))
        screen = RECT(-1920, 0, 0, 1080)
        self.assertTrue(covers_monitor(RECT(-1920, 0, 0, 1080), screen))
        self.assertFalse(covers_monitor(RECT(-1920, 0, 0, 1040), screen))
        self.assertFalse(covers_monitor(RECT(-1900, 0, 0, 1080), screen))
        self.assertIsNone(fullscreen_mode(screen, screen, caption=True))
        self.assertIsNone(fullscreen_mode(screen, screen, process_name=r"C:\Apps\PowerToys.Peek.UI.exe"))
        self.assertIsNone(fullscreen_mode(screen, screen, class_name="TaskListThumbnailWnd"))
        self.assertIsNone(fullscreen_mode(screen, screen, class_name="Shell_SecondaryTrayWnd", exclusive=True))
        self.assertIsNone(fullscreen_mode(screen, screen, cloaked=True))
        self.assertEqual(fullscreen_mode(screen, screen), "borderless")
        self.assertEqual(fullscreen_mode(RECT(-1900, 1, -3, 1000), screen, exclusive=True), "exclusive")

    def test_typed_solver_keeps_cross_day_sleep_and_preference_and_explains_failure(self):
        sleep = Constraint("睡眠", self.at(0) - timedelta(hours=2), self.at(8, 45), reason="跨日")
        preference = Constraint("运动", self.at(8, 45), self.at(9), hard=False)
        options = PlanningOptions(time(8), time(9, 20), 25, 5, 60, False, 0)
        tasks = [PlanTask("a", "连续任务", 25, 2, splittable=False),
                 PlanTask("b", "可拆任务", 10, 1)]
        blocks, deficits = build_plan(self.day, self.now, options, "normal", tasks, (sleep, preference))
        self.assertEqual(blocks[0].start, self.at(9))
        self.assertIn("优先级普通", blocks[0].reason)
        self.assertEqual(deficits[0].title, "连续任务")
        self.assertIn("连续", deficits[0].reason)
        blocked, deficits = build_plan(self.day, self.at(10), options, "normal", tasks, (sleep, preference))
        self.assertFalse(blocked)
        self.assertTrue(all("已无剩余可用时间" in row.reason for row in deficits))

    def test_protected_sleep_spans_midnight_without_requiring_the_sleep_widget(self):
        busy = fixed_constraints(self.store, self.day, (time(23, 30), time(7)))
        self.assertTrue(all(item.hard for item in busy))
        self.assertTrue(any(item.start.date() < self.day and item.end == self.at(7) for item in busy))
        self.assertTrue(any(item.start == self.at(23, 30) and item.end.date() > self.day for item in busy))

    def test_older_planner_undo_state_survives_schema_upgrade(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            path = Path(folder) / "legacy.db"
            store = Store(path)
            row = PlanBlock("旧计划", "other", self.at(9), self.at(9, 20))
            store.adaptive.accept(self.day, [row], self.now, lambda: [])
            with store.db:
                store.db.execute("UPDATE adaptive_undo SET added=json_remove(added, '$[0].reason')")
                store.db.execute("ALTER TABLE adaptive_blocks DROP COLUMN reason")
            store.db.close()
            store = Store(path)
            try:
                self.assertEqual(store.adaptive.rows(self.day)[0]["reason"], "")
                store.adaptive.undo(self.day, self.now, lambda: [])
                self.assertFalse(store.adaptive.rows(self.day))
            finally:
                store.db.close()

    def test_soft_override_cannot_bypass_hard_constraint_and_reason_survives_reopen(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            store = Store(path)
            soft = Constraint("运动偏好", self.at(9), self.at(9, 30), hard=False)
            hard = Constraint("考试", self.at(10), self.at(11))
            row = PlanBlock("个人活动", "other", self.at(9), self.at(9, 20), reason="用户确认覆盖软偏好")
            with self.assertRaisesRegex(ValueError, "软偏好"):
                store.adaptive.accept(self.day, [row], self.now, lambda: [soft, hard])
            with self.assertRaisesRegex(ValueError, "硬约束"):
                store.adaptive.edit(self.day, PlanBlock("冲突", "other", self.at(10), self.at(10, 20)),
                                    self.now, lambda: [soft, hard], allowed_soft=[hard, soft])
            store.adaptive.accept(self.day, [row], self.now, lambda: [soft, hard], allowed_soft=[soft])
            store.db.close()
            store = Store(path)
            try:
                self.assertEqual(store.adaptive.rows(self.day)[0]["reason"], row.reason)
                store.adaptive.undo(self.day, self.now, lambda: [hard])
                self.assertFalse(store.adaptive.rows(self.day))
            finally:
                store.db.close()
