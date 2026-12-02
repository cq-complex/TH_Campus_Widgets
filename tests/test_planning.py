from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from campuswidgets.quota import QuotaWindow
from campuswidgets.calendar_schedule import day_bounds, day_schedule, schedule_range, timeline_lanes
from campuswidgets.data import Store
from campuswidgets.retention import Retention
from campuswidgets.study_plan import calculate_review, save_review


class PlanningTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)
        self.day = date(2030, 2, 4)
        self.now = datetime.combine(self.day, time(8, 0))
        self.term = self.store.timetable.save_term(dict(
            name="2030 Spring", start_date=self.day.isoformat(), week_count=16,
            periods=[["09:00", "09:45"], ["10:00", "10:45"]],
        ))

    def course(self, name, weekday=0, **fields):
        key = str(uuid4())
        self.store.timetable.save_course(dict(
            id=key, name=name, term_id=self.term, weekday=weekday, weeks=[1, 2], first_period=1,
            last_period=1, room="Room 1", teacher="Teacher", **fields
        ))
        return key

    def event(self, name, due, **fields):
        key = str(uuid4())
        self.store.save("events", dict(id=key, name=name, due=due.isoformat(timespec="seconds"), leads=[], **fields))
        return self.store.events(event_id=key)[0]

    def test_migration_groups_exact_names_in_each_term_and_persists_keys(self):
        self.course("信号与系统(EE150.01)")
        self.course(" 信号与系统（EE150.02） ", weekday=2)
        self.course("信号与系统实验")
        with self.store.db:
            self.store.db.execute("DELETE FROM term_course_metadata")
            self.store.db.execute("DELETE FROM course_categories")
        with closing(Store(self.path).db) as reopened:
            categories = reopened.execute("SELECT id, name FROM course_categories").fetchall()
            self.assertEqual({row["name"] for row in categories}, {"信号与系统", "信号与系统实验"})
            original = {row["id"] for row in categories}
        upgraded = Store(self.path)
        self.addCleanup(upgraded.db.close)
        self.assertEqual({row["id"] for row in upgraded.timetable.catalog.categories(self.term)}, original)
        rows = upgraded.timetable.records(self.term)
        self.assertEqual(len({row["category_id"] for row in rows if row["weekday"] in (0, 2)
                              and "实验" not in row["name"]}), 1)
        another = upgraded.timetable.save_term(dict(
            name="Second", start_date="2030-09-02", week_count=12, periods=[["09:00", "09:45"]],
        ))
        upgraded.timetable.save_course(dict(rows[0], id=str(uuid4()), category_id=None, term_id=another))
        upgraded.timetable.save_course({
            key: value for key, value in dict(rows[0], id=str(uuid4()), term_id=another).items()
            if key != "category_id"
        })
        [other_category] = upgraded.timetable.catalog.categories(another)
        self.assertNotIn(other_category["id"], original)

    def test_categories_merge_dissolve_and_restore_without_losing_records(self):
        self.course("Algorithms")
        self.course("Data structures", weekday=1)
        self.course("Algorithms", weekday=2)
        catalog = self.store.timetable.catalog
        ids = {row["name"]: row["id"] for row in catalog.categories(self.term)}
        source, target = ids["Data structures"], ids["Algorithms"]
        match = next(row for row in self.store.timetable.records(self.term) if row["name"] == "Algorithms")
        self.store.timetable.save_course(dict(match, course_type="tutorial"), apply_type=True)
        self.assertEqual([row.get("course_type") for row in self.store.timetable.records(self.term)],
                         ["tutorial", None, "tutorial"])
        exam = self.event("Exam", self.now + timedelta(days=2), kind="exam", category_id=source)
        quiz = self.event("Quiz", self.now + timedelta(days=1), kind="quiz", category_id=source)
        plan = self.store.todos.add("linked")
        with self.store.db:
            self.store.db.execute("UPDATE todos SET course_id = ?, exam_id = ? WHERE id = ?", (source, exam["id"], plan))
        self.store.delete("events", quiz["id"], self.now)
        self.store.todos.delete(plan, self.now)
        with self.assertRaises(ValueError):
            self.store.change_course_category(source, source)
        self.store.change_course_category(source, target)
        self.assertEqual({row["category_id"] for row in self.store.timetable.records(self.term)}, {target})
        self.assertEqual(self.store.events(event_id=exam["id"])[0]["category_id"], target)
        for item in self.store.recycle_items(Retention(), self.now):
            self.store.restore_recycled(item["id"], Retention(), self.now)
        self.assertEqual(self.store.events(event_id=quiz["id"])[0]["category_id"], target)
        self.assertEqual(self.store.todos.rows()[0]["course_id"], target)
        self.store.delete_term(self.term, self.now)
        [term] = self.store.recycle_items(Retention(), self.now)
        self.store.restore_recycled(term["id"], Retention(), self.now)
        self.assertEqual({row["category_id"] for row in self.store.timetable.records(self.term)}, {target})
        self.store.change_course_category(target)
        self.assertEqual(len(self.store.timetable.records(self.term)), 3)
        self.assertTrue(all(row["category_id"] is None for row in self.store.timetable.records(self.term)))
        self.assertEqual(len(self.store.events()), 2)
        self.assertNotIn("category_id", self.store.events(event_id=exam["id"])[0])
        [task] = self.store.todos.rows()
        self.assertIsNone(task["course_id"])
        self.assertEqual(task["exam_id"], exam["id"])

    def test_category_and_exam_links_survive_json_export(self):
        self.course("Algorithms", course_type="tutorial")
        [category] = self.store.timetable.catalog.categories(self.term)
        exam = self.event("Exam", self.now + timedelta(days=1), kind="exam", category_id=category["id"])
        path = self.path.with_suffix(".json")
        self.store.export_json(path)
        restored = Store(self.path.with_name("imported.sqlite3"))
        self.addCleanup(restored.db.close)
        restored.import_json(path)
        self.assertEqual(restored.timetable.records(self.term), self.store.timetable.records(self.term))
        self.assertEqual(restored.events(event_id=exam["id"]), [exam])

    def test_timeline_clips_overnight_entries_and_allocates_overlap_lanes(self):
        course = self.course("Algorithms")
        overnight = self.event("Overnight", self.now - timedelta(hours=9), kind="personal", end="2030-02-04T10:00:00")
        point = self.event("Deadline", self.now.replace(hour=9, minute=10), kind="assignment")
        recurring = self.event("Recurring", self.now - timedelta(days=5), kind="other", repeat={"mode": "daily"})
        entries, dense = day_schedule(self.store, self.day)
        self.assertFalse(dense)
        lanes = {row.entry.id: row for row in timeline_lanes(entries, *day_bounds(self.day))}
        self.assertEqual(lanes[overnight["id"]].start, day_bounds(self.day)[0])
        self.assertEqual(lanes[recurring["id"]].entry.start, self.now)
        self.assertEqual({lanes[key].total for key in (overnight["id"], course, point["id"])}, {3})
        self.assertEqual(len({lanes[key].column for key in (overnight["id"], course, point["id"])}), 3)
        self.assertIsNone(lanes[point["id"]].entry.end)

    def test_class_submission_merges_only_on_actual_course_and_survives_export(self):
        from campuswidgets.planning_context import fixed_constraints
        course = self.course("算法", attendance="required")
        due = self.now.replace(hour=9, minute=30)
        assignment = self.event("习题一", due, kind="assignment", submission_course_id=course, location="Room 1")
        self.event("习题二", due, kind="assignment", submission_course_id=course)
        [entry], _ = schedule_range(self.store, due - timedelta(minutes=20), due - timedelta(minutes=10))
        self.assertEqual(entry.id, course)
        for fragment in ("习题一", "习题二", "Room 1", "Teacher", "必须到课"):
            self.assertIn(fragment, entry.detail)
        [fixed] = fixed_constraints(self.store, self.day, None)
        self.assertIn("交作业：习题一", fixed.title)
        path = self.path.with_suffix(".json")
        self.store.export_json(path)
        restored = Store(self.path.with_name("restore.sqlite3"))
        self.addCleanup(restored.db.close)
        restored.import_json(path)
        self.assertEqual(restored.events(event_id=assignment["id"])[0]["submission_course_id"], course)
        self.store.delete_term(self.term, self.now)
        entries, _ = day_schedule(self.store, self.day)
        self.assertEqual({item.title for item in entries}, {"习题一", "习题二"})

    def test_timeline_draws_known_quota_resets_in_the_correct_date_range(self):
        from campuswidgets.calendar_schedule import schedule_range

        midnight = datetime.combine(self.day + timedelta(days=1), time.min)
        before = midnight - timedelta(minutes=10)
        after = midnight + timedelta(minutes=10)
        windows = [QuotaWindow("5 小时", 39, midnight), QuotaWindow("每周", 100, None, True),
                   QuotaWindow("每日", 75, after)]
        entries, _ = schedule_range(self.store, before, after, quota_windows=windows)
        [reset] = [entry for entry in entries if entry.kind == "quota"]
        self.assertEqual((reset.start, reset.end, reset.title), (midnight, None, "额度重置 · 5 小时"))
        self.assertIn("39%（告急）", reset.detail)

    def test_review_preview_avoids_busy_times_and_revalidates_before_commit(self):
        self.course("Algorithms")
        category = self.store.timetable.catalog.categories(self.term)[0]["id"]
        exam = self.event("Exam", self.now.replace(hour=12), kind="exam", category_id=category)
        self.event("Meeting", self.now.replace(hour=10), kind="personal", end="2030-02-04T10:30:00")
        args = (self.store, exam, "Arrays\nGraphs", self.day, time(8, 30), time(11), {0}, 85, 30, self.now)
        blocks, missing = calculate_review(*args)
        self.assertEqual(missing, 10)
        self.assertEqual([block.minutes for block in blocks], [30, 15, 30])
        self.assertEqual([block.topic for block in blocks], ["Arrays", "Arrays、Graphs", "Graphs"])
        self.assertEqual(self.store.todos.rows(), [])
        inserted = self.event("Conflict added later", self.now.replace(hour=8, minute=40), kind="personal")
        with self.assertRaisesRegex(ValueError, "冲突"):
            save_review(self.store, exam, "Arrays\nGraphs", blocks, self.now)
        self.assertEqual(self.store.todos.rows(), [])
        self.store.delete("events", inserted["id"], self.now)
        root = save_review(self.store, exam, "Arrays\nGraphs", blocks, self.now)
        self.assertEqual(len(self.store.todos.rows()), 4)
        self.assertTrue(all(row["exam_id"] == exam["id"] and row["course_id"] == category
                            for row in self.store.todos.rows()))
        self.assertTrue(all(row["parent_id"] == root for row in self.store.todos.rows() if row["starts_at"]))
        entries, _ = day_schedule(self.store, self.day, include_study=True)
        self.assertEqual(sum(entry.kind == "todo" for entry in entries), 3)
        with self.assertRaisesRegex(ValueError, "已有"):
            save_review(self.store, exam, "Arrays", blocks, self.now)
        self.store.todos.delete(root, self.now)
        archived = next(row for row in self.store.recycle_items(Retention(), self.now) if row["kind"] == "todo")
        self.store.restore_recycled(archived["id"], Retention(), self.now)
        self.assertEqual(sum(bool(row["starts_at"]) for row in self.store.todos.rows()), 3)

    def test_nearby_timeline_crosses_midnight_without_duplicating_intervals(self):
        previous = self.now - timedelta(days=1)
        midnight = self.now.replace(hour=0, minute=5)
        crossing = self.event("Overnight", previous.replace(hour=23, minute=50), kind="personal",
                              end=midnight.replace(minute=20).isoformat())
        prior = self.event("Before midnight", previous.replace(hour=23, minute=55), kind="other")
        upcoming = self.event("After midnight", midnight.replace(minute=25), kind="assignment")
        self.event("Outside the interval", midnight.replace(hour=1), kind="other")
        start, end = midnight - timedelta(minutes=30), midnight + timedelta(minutes=30)
        entries, dense = schedule_range(self.store, start, end, include_study=True)
        self.assertFalse(dense)
        self.assertEqual([entry.id for entry in entries], [crossing["id"], prior["id"], upcoming["id"]])
        self.assertEqual(timeline_lanes(entries, start, end)[0].entry.id, crossing["id"])

    def test_paused_linked_focus_survives_restart_and_clears_when_stopped(self):
        task = self.store.todos.add("Review")
        self.store.save_pomodoro_progress([], "focus", 640, focus_minutes=15, study_task_id=task, auto_complete=True)
        resumed = Store(self.path)
        self.addCleanup(resumed.db.close)
        self.assertEqual(tuple(resumed.pomodoro_pause()), ("focus", 640))
        self.assertEqual(resumed.pomodoro_focus_minutes(), 15)
        self.assertEqual(tuple(resumed.pomodoro_focus_task()), (task, 1))
        resumed.save_pomodoro_progress([], "focus", None)
        self.assertIsNone(resumed.pomodoro_focus_task())
        self.assertIsNone(resumed.todos.get(task)["completed_at"])

    def test_manual_focus_persists_task_without_changing_configured_duration(self):
        task = self.store.todos.add("Manual review")
        self.store.save_pomodoro_progress([], "focus", 570, study_task_id=task)
        with closing(Store(self.path).db) as database:
            self.assertEqual(tuple(database.execute("SELECT phase, seconds FROM pomodoro_pause").fetchone()),
                             ("focus", 570))
            self.assertIsNone(database.execute("SELECT minutes FROM pomodoro_pause_focus").fetchone())
            self.assertEqual(tuple(database.execute("SELECT study_task_id, auto_complete FROM pomodoro_pause_study")
                                   .fetchone()), (task, 0))
