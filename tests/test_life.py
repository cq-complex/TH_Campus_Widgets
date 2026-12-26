import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from campuswidgets.adaptive_plan import PlanBlock
from campuswidgets.data import Store
from campuswidgets.life_charts import histogram
from campuswidgets.life_goals import remember_goal
from campuswidgets.life_page import save_report
from campuswidgets.life_report import Privacy, association, render, snapshot, suggestions
from campuswidgets.life_stats import Period, Report, collect, period_for
from campuswidgets.nutrition import TYPES
from campuswidgets.retention import Retention
from campuswidgets.sleep_analysis import LONG, make_record
from campuswidgets.theme_engine import ENGINE, text


class LifeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = self.new_db("test")
        self.day = date(2024, 2, 29)
        self.at = datetime.combine(self.day, time(12))
        self.span = period_for("week", self.day)

    def new_db(self, name):
        db = Store(self.root / (name + ".sqlite3"))
        self.addCleanup(db.db.close)
        return db

    def food(self, kind, **extra):
        return self.store.nutrition.save(TYPES[0], dict(name="私人餐名", at=self.at.isoformat(), kind=kind, **extra))

    def test_unsaved_edits_do_not_leak_between_stores(self):
        from campuswidgets.nutrition import clean_config
        other = self.new_db("other")
        draft = self.store.nutrition.config()
        copy = clean_config(draft)
        draft["windows"]["breakfast"] = ("08:00", "09:00", 45)
        draft["quick_water"].append(77)
        draft["targets"]["能量"] = [None, 1]
        self.store.activity.config()["presets"].append("临时项目")
        for db in (self.store, other):
            self.assertEqual(copy, db.nutrition.config())
            self.assertNotIn("临时项目", db.activity.config()["presets"])
        self.assertNotIn(77, copy["quick_water"])
        self.assertNotEqual(copy["windows"], draft["windows"])

    def test_ranges(self):
        self.assertEqual(period_for("day", self.day).length, 1)
        self.assertEqual(period_for("month", self.day).length, 29)
        self.assertEqual(period_for("year", self.day).length, 366)
        self.assertEqual(self.span.previous().last, date(2024, 2, 25))
        self.assertEqual(self.span.last, date(2024, 3, 3))
        self.assertEqual(period_for("custom", self.day, end=self.span.last).length, 4)
        term = dict(start_date="2023-12-25", week_count=12)
        self.assertEqual(period_for("term", self.day, term=term).length, 84)
        with self.assertRaises(ValueError):
            period_for("term", self.day)
        with self.assertRaises(ValueError):
            period_for("custom", self.day, end=self.span.first)

    def test_missing_is_not_zero(self):
        self.food("water", ml=0)
        self.food("drink")
        self.food("meal")
        self.food("meal", meal="lunch", items=[dict(name="私人食品", base=100, amount=50, unit="g",
                                                  nutrients=[["能量", "kJ", 836.8], ["蛋白质", "g", None]])])
        self.food("caffeine", caffeine=75)
        report = collect(self.store, self.span)
        self.assertEqual(report.summary("water")["total"], 0)
        self.assertIsNone(report.summary("drinks"))
        self.assertEqual(report.summary("caffeine")["average"], 75)
        self.assertEqual(report.coverage["kcal"][self.day], (1, 2))
        self.assertAlmostEqual(report.summary("kcal")["average"], 100)
        self.assertIsNone(report.summary("protein"))
        self.assertEqual(report.summary("meals")["days"], 1)
        self.assertIsNone(report.summary("tasks"))
        self.assertEqual(report.summary("lunch")["total"], 1)
        self.assertIn("已知", render(snapshot(report), "html"))

    def test_sleep_and_split_exercise(self):
        self.store.sleep.save(make_record(self.day, LONG, "23:00", "06:30"))
        self.store.sleep.save(dict(type="short", start="2024-02-29T10:00:00", end="2024-02-29T10:30:00"))
        self.store.activity.save(dict(name="步行", at="2024-02-28T23:40", minutes=40, intensity=3))
        self.store.activity.save(dict(name="试跑", at=self.at.isoformat(), minutes=60, planned=True))
        report = collect(self.store, self.span, bedtime=time(22, 30), wake_time=time(7))
        self.assertEqual(report.series("night"), {self.day: 7.5})
        self.assertEqual(report.series("sleep"), {self.day: 8})
        self.assertEqual(report.series("bed_shift")[self.day], 30)
        self.assertEqual(report.series("wake_shift")[self.day], -30)
        self.assertEqual(report.summary("activity")["total"], 40)
        self.assertEqual(report.series("activity")[self.day], 20)
        self.assertEqual(report.series("planned_activity"), {self.day: 60})
        self.assertEqual(report.summary("sessions")["total"], 1)
        self.assertEqual(report.summary("intensity")["days"], 1)
        self.assertNotIn("bed_shift", collect(self.store, self.span).keys())

    def test_only_enabled_sources_are_read(self):
        self.store.activity.configure({"enabled": False})
        self.store.nutrition.set_config(dict(enabled=False, water=False, caffeine=False))
        self.store.mood.configure(dict(concealed=True))
        with (patch.object(self.store.activity, "rows", side_effect=AssertionError),
              patch.object(self.store.nutrition, "rows", side_effect=AssertionError),
              patch.object(self.store.mood, "summary", side_effect=AssertionError)):
            report = collect(self.store, self.span, focus_enabled=False)
        self.assertEqual(set(report.groups), {"sleep", "tasks", "plan", "campus"})
        self.assertEqual(report.daily, {})
        self.store.nutrition.set_config(dict(enabled=False, water=True, caffeine=False))
        self.food("meal", caffeine=25)
        self.food("water", ml=250)
        self.assertEqual(collect(self.store, self.span).keys(), ["water"])

    def test_export_filter_before_aggregation(self):
        self.store.mood.save(dict(at=self.at.isoformat(), mood=10, stress=10, hidden=True, note="隐藏内容"))
        self.store.mood.save(dict(at=self.at.isoformat(), mood=0, stress=4, note="私人文本", tags=["私人标签"]))
        self.store.mood.save(dict(at=self.at.isoformat(), mood=4, stress=0))
        self.food("water", ml=150)
        report = collect(self.store, self.span)
        self.assertEqual(report.series("mood"), {self.day: 2})
        for kind in ("html", "json"):
            content = render(snapshot(report, report, Privacy(daily=True, relations=True)), kind)
            for private in ("私人", "隐藏内容", "压力", "心情", "2024-", "stress"):
                self.assertNotIn(private, content)
            explicit = render(snapshot(report, privacy=Privacy(dates=True, daily=True, mood=True)), kind)
            self.assertIn("心情", explicit)
            self.assertIn("2024-02-29", explicit)
            self.assertNotIn("私人", explicit)
        self.assertNotIn("daily", snapshot(report)["current"])
        self.assertEqual(snapshot(report.subset(["mood"]))["current"]["recorded_days"], 0)

    def test_goal_history_and_rollback(self):
        self.store.add_pomodoro_time("focus", {self.day: 61000})
        self.food("water", ml=400)
        with self.store.db:
            remember_goal(self.store.db, "water", 100, self.span.first)
            remember_goal(self.store.db, "water", 300, self.day)
            remember_goal(self.store.db, "water", 500, self.day)
            remember_goal(self.store.db, "water", 0, self.span.last)
        report = collect(self.store, self.span)
        self.assertEqual(report.target_pairs("water"), [(self.day, 400, 500)])
        self.assertNotIn("targets", snapshot(report)["current"])
        data = snapshot(report, privacy=Privacy(targets=True))
        self.assertEqual(data["current"]["targets"]["water"]["met"], 0)
        out = self.root / "backup.json"
        self.store.export_json(out)
        other = self.new_db("other")
        other.import_json(out)
        self.assertEqual(other.goal_history("water", self.span.last), self.store.goal_history("water", self.span.last))
        with other.db:
            remember_goal(other.db, "water", 900, self.day)
        with self.assertRaises(ValueError):
            other.import_json(out)
        self.assertEqual(other.goal_history("water", self.day)[0][1], 900)

    def test_task_archive_and_restore_without_double_count(self):
        todos = self.store.todos
        a = todos.add("主任务")
        todos.add("子任务", a)
        todos.complete(a, True, self.at)
        before = collect(self.store, self.span)
        self.assertEqual(before.series("tasks"), {self.day: 1})
        self.assertEqual(before.series("subtasks"), {self.day: 1})
        todos.recycle_completed(0, self.at)
        self.assertEqual(collect(self.store, self.span).daily, before.daily)
        item = self.store.recycle_items(Retention(), self.at)[0]
        self.store.restore_recycled(item["id"], Retention(), self.at)
        # Recovery explicitly reopens the task. Checking it again counts it once.
        self.assertFalse(collect(self.store, self.span).daily)
        todos.complete(a, True, self.at)
        self.assertEqual(collect(self.store, self.span).daily, before.daily)
        todos.delete(a, self.at)
        self.assertFalse(collect(self.store, self.span).daily)

    def test_saved_plan_and_focus_are_distinct(self):
        plan = self.store.adaptive
        block = PlanBlock("私人计划", "study", self.at, self.at + timedelta(minutes=30))
        plan.accept(self.day, [block], self.at - timedelta(hours=1), lambda: [])
        key = plan.rows(self.day)[0]["id"]
        self.assertEqual(collect(self.store, self.span).summary("execution")["average"], 0)
        self.store.save_pomodoro_progress([("focus", {self.day: 300000}, (key, self.at.isoformat(), block.end.isoformat()))],
                                          "focus", None)
        plan.complete(key, block.end + timedelta(minutes=3))
        before = self.store.db.total_changes
        report = collect(self.store, self.span)
        self.assertEqual(self.store.db.total_changes, before)
        for k, v in (("focus", 5), ("linked", 5), ("study", 30), ("delay", 3), ("execution", 100)):
            self.assertEqual(report.series(k)[self.day], v)
        self.assertNotIn("linked", report.subset(["plan"]).keys())
        self.assertNotIn("私人计划", render(snapshot(report), "html"))

    def test_cross_day_pairs_need_seven_real_dates(self):
        first = self.day
        report = Report(Period(first, first + timedelta(days=8)), ("caffeine", "sleep"))
        for i in range(8):
            day = first + timedelta(days=i)
            report.add(day, "caffeine", i)
            if i != 4:
                report.add(day, "night", 8-i/10)
        self.assertEqual(len(report.pairs("caffeine", "night", 1)), 6)
        self.assertIn("不足", association(report, "caffeine", "night", 1))
        report.add(first + timedelta(days=4), "night", 7.6)
        self.assertIn("r=-1.00", association(report, "caffeine", "night", 1))
        self.assertIn("不代表因果", render(snapshot(report, privacy=Privacy(relations=True)), "html"))
        self.assertEqual(histogram([5]*10), [("5", 10)])
        self.assertEqual(sum(n for _, n in histogram([1, 3, 4, 5, 5, 5])), 6)

    def test_reporting_constraints_and_files(self):
        self.store.add_pomodoro_time("focus", {self.day: 3600000})
        report = collect(self.store, self.span)
        data = snapshot(report, collect(self.store, self.span.previous()))
        self.assertIn("reference", data)
        self.assertTrue(suggestions(report))
        for kind in ("html", "json"):
            doc = render(data, kind)
            path = save_report(self.root / "report", kind, doc)
            self.assertEqual(path.read_text(encoding="utf-8"), doc)
            if kind == "json":
                self.assertEqual(json.loads(doc)["current"]["metrics"]["focus"]["total"], 60)
            with self.assertRaises(ValueError):
                save_report(path, kind, "replace")
            with self.assertRaises(ValueError):
                save_report(self.root / "test.sqlite3", kind, "replace")
            self.assertEqual(path.read_text(encoding="utf-8"), doc)

    def test_every_tone_has_private_safe_feedback(self):
        for cue in ("life.day", "life.week", "life.period"):
            all_lines = []
            for k, theme in ENGINE.themes.items():
                self.assertIn(cue, theme.normal)
                all_lines.append(text(k, cue))
                if theme.dialect_info:
                    self.assertIn(cue, theme.dialect)
                    all_lines.append(text(k+"/dialect", cue))
            self.assertEqual(len(all_lines), len(set(all_lines)))
            self.assertFalse(any("{" in msg or not msg for msg in all_lines))
