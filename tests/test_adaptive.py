import unittest
from ctypes.wintypes import RECT
from datetime import date, datetime, time, timedelta
from pathlib import Path

from campuswidgets.adaptive_plan import (
    Constraint, PlanBlock, PlanningOptions, build_plan, fixed_constraints, options_from_history,
    overlapping, sleep_adjustments,
)
from campuswidgets.data import Store
from campuswidgets.theme_engine import ENGINE
from campuswidgets.window_order import covers_monitor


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
        source = self.store.todos.rows()
        settings = PlanningOptions(time(8), time(20), 25, 5, 90, True)
        blocks, missing = build_plan(self.day, self.now, settings, "normal", source, fixed)
        study = [block for block in blocks if block.task_id]
        self.assertEqual((study[0].task_id, study[0].minutes), (first, 45))
        self.assertEqual({block.task_id for block in study}, {first, second})
        self.assertEqual(sum(block.minutes for block in study), 90)
        self.assertTrue(all(block.end <= self.at(11) for block in study))
        self.assertEqual(sum(block.kind == "meal" for block in blocks), 2)
        self.assertTrue(any(block.kind == "rest" for block in blocks))
        self.assertTrue(any("已过期" in line for line in missing))
        self.assertTrue(all(not overlapping(block.start, block.end, fixed[0].start, fixed[0].end) for block in blocks))
        self.assertTrue(all(left.end <= right.start for left, right in zip(blocks, blocks[1:])))

    def test_budget_recovery_keeps_fixed_events_and_accepts_provider_suggestions(self):
        item = self.task("可拆分复习", 100)
        options = PlanningOptions(time(8), time(18), 25, 5, 80, False)
        suggestions = [PlanBlock("生活活动", "other", self.at(9), self.at(9, 20))]
        blocks, _ = build_plan(self.day, self.now, options, "recovery", self.store.todos.rows(), [],
                               suggestions=suggestions)
        self.assertIn(suggestions[0], blocks)
        self.assertEqual(sum(block.minutes for block in blocks if block.task_id == item), 40)
        self.assertTrue(all(block.minutes <= 15 for block in blocks if block.task_id == item))
        self.assertIn(12, [block.minutes for block in blocks if block.kind == "rest"])

    def test_sleep_strategy_uses_duration_and_fatigue_and_ignores_hrv_and_scores(self):
        self.assertEqual(options_from_history(self.store, self.day, 28800)[0], "normal")
        for offset in (1, 0):
            day = self.day - timedelta(days=offset)
            self.store.sleep.save(dict(type="long", start=f"{day-timedelta(days=1)}T23:00:00",
                                       end=f"{day}T04:00:00", fatigue=8, average_hrv_ms=200))
            self.store.sleep.save_rating(day.isoformat(), {"sleep_score": 100})
        self.assertEqual(options_from_history(self.store, self.day, 28800)[0], "recovery")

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
