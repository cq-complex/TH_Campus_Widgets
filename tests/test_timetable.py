import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from campuswidgets.data import Store
from campuswidgets.attendance import similar_courses
from campuswidgets.timetable import MAX_WEEKS, week_number


class TimetableTests(unittest.TestCase):
    def test_batch_sync_only_changes_selected_fields_and_attendance_weeks(self):
        self.add_course(weekday=0, weeks=[1, 2], teacher="王老师", room="A101", attendance="required")
        self.add_course(weekday=1, weeks=[1, 2], teacher="李老师", room="B201", attendance="optional")
        first, second = self.schedule.records(self.term_id)
        with self.store.db:
            self.schedule.save_course(first, related_ids=[second["id"]], related_fields=("teacher",))
        changed = self.schedule.records(self.term_id)[1]
        self.assertEqual((changed["teacher"], changed["room"], changed["attendance"]), ("王老师", "B201", "optional"))
        with self.store.db:
            self.schedule.save_course(first, related_ids={second["id"]: [2]}, related_fields=("room", "attendance"))
        changed = self.schedule.records(self.term_id)[1]
        self.assertEqual(changed["room"], "A101")
        self.assertEqual(changed["attendance"], "optional")
        self.assertEqual(changed["attendance_weeks"], {"2": "required"})

    def test_legacy_batch_teacher_can_be_set_and_cleared(self):
        from uuid import uuid4

        first = dict(id=str(uuid4()), name="物理", weekday=0, start="08:00", end="08:45", room="A101", teacher="王老师")
        second = dict(first, id=str(uuid4()), weekday=1, room="B201", teacher="李老师")
        self.store.save("courses", second)
        self.store.save("courses", first, related_ids=[second["id"]], related_fields=("teacher",))
        self.assertEqual((self.store.courses(1)[0]["teacher"], self.store.courses(1)[0]["room"]), ("王老师", "B201"))
        self.store.save("courses", dict(first, teacher=""), related_ids=[second["id"]], related_fields=("teacher",))
        self.assertNotIn("teacher", self.store.courses(1)[0])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.store = Store(self.folder / "classes.sqlite")
        self.addCleanup(self.store.db.close)
        self.schedule = self.store.timetable
        self.sample = dict(name="春季", start_date="2030-01-07", week_count=16, periods=self.schedule.defaults())
        with self.store.db:
            self.term_id = self.schedule.save_term(self.sample)
        self.term = self.schedule.terms()[0]

    def add_course(self, **changes):
        row = dict(term_id=self.term_id, name="物理", weekday=0, weeks=[1, 3], first_period=1, last_period=2,
                   room="实验楼", teacher="李老师")
        with self.store.db:
            self.schedule.save_course(dict(row, **changes))

    def test_week_filter_and_multiperiod_order(self):
        self.add_course(name="英语", first_period=5, last_period=7)
        self.add_course(weeks=[1, 3])
        self.add_course(name="化学", weeks=[2, 4])
        self.assertEqual(week_number(self.term, date(2030, 1, 13)), 1)
        self.assertEqual(week_number(self.term, date(2030, 1, 14)), 2)
        self.assertIsNone(week_number(self.term, date(2030, 1, 6)))
        self.assertIsNone(week_number(self.term, date(2030, 4, 29)))
        week_one = self.schedule.day_courses(self.term, 1, 0)
        self.assertEqual([(c["name"], c["start"], c["end"]) for c in week_one],
                         [("物理", "08:00", "09:40"), ("英语", "14:00", "16:45")])
        self.assertEqual([c["name"] for c in self.schedule.day_courses(self.term, 2, 0)], ["化学"])

    def test_fewer_periods_or_weeks_cannot_orphan_a_course(self):
        self.add_course()
        for update in ({"week_count": 2}, {"week_count": MAX_WEEKS + 1},
                       {"periods": [["08:00", "08:45"]]}, {"start_date": "2030-01-08"}):
            with self.assertRaises(ValueError), self.store.db:
                self.schedule.save_term(dict(self.term, **update))
        self.assertEqual(self.schedule.terms(), [self.term])

    def test_course_notice_persists_and_uses_the_correct_week(self):
        self.add_course()
        self.add_course(name="另一门课", weeks=[2])
        for now, expected in ((datetime(2030, 1, 7, 7, 49), []), (datetime(2030, 1, 7, 7, 50), ["物理"]),
                              (datetime(2030, 1, 7, 7, 55), []), (datetime(2030, 1, 14, 7, 50), ["另一门课"])):
            with self.store.db:
                rows = self.schedule.claim_notices(now, {"recommended": [600]}, self.store.courses)
            self.assertEqual([row["name"] for row in rows], expected)
        reopened = Store(self.folder / "classes.sqlite")
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.timetable.claim_notices(datetime(2030, 1, 7, 7, 55),
                                                         {"recommended": [600]}, reopened.courses), [])

    def test_course_notice_crosses_midnight(self):
        with self.store.db:
            self.schedule.save_term(dict(self.term, periods=[["00:05", "00:50"], ["01:00", "01:45"]]))
        self.add_course()
        with self.store.db:
            rows = self.schedule.claim_notices(datetime(2030, 1, 6, 23, 55),
                                              {"recommended": [600]}, self.store.courses)
        self.assertEqual([row["starts_at"] for row in rows], [datetime(2030, 1, 7, 0, 5)])

    def test_course_clock_shows_current_end_and_next_matching_week(self):
        self.add_course()
        self.add_course(name="化学", weeks=[2])
        clocks = self.schedule.course_countdown(datetime(2030, 1, 7, 8, 15), self.term, self.store.courses)
        self.assertEqual(clocks, [
            dict(name="物理", phase="end", due="2030-01-07T09:40:00", room="实验楼", teacher="李老师",
                 attendance="recommended", interval_start="2030-01-07T08:00:00"),
            dict(name="化学", phase="start", due="2030-01-14T08:00:00", room="实验楼", teacher="李老师",
                 attendance="recommended"),
        ])
        self.assertEqual(len(self.schedule.course_countdown(datetime(2030, 1, 7, 9, 40),
                                                          self.term, self.store.courses)), 1)

    def test_deleting_a_term_removes_only_its_courses_and_notices(self):
        self.add_course()
        self.store.add_demo()
        with self.store.db:
            other = self.schedule.save_term(dict(self.sample, name="另一个学期"))
            self.schedule.claim_notices(datetime(2030, 1, 7, 7, 55),
                                        {"recommended": [600]}, self.store.courses)
        self.schedule.delete_term(self.term_id)
        self.assertEqual([term["id"] for term in self.schedule.terms()], [other])
        self.assertEqual(self.schedule.records(self.term_id), [])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM course_notices").fetchone()[0], 0)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM course_notice_offsets").fetchone()[0], 0)
        self.assertEqual(len(self.store.courses()), 8)

    def test_json_roundtrip_preserves_defaults_terms_and_old_courses(self):
        with self.store.db:
            self.schedule.save_defaults([["09:00", "09:30"]])
        self.add_course()
        self.store.add_demo()
        path = self.folder / "backup.json"
        self.store.export_json(path)
        other = Store(self.folder / "other.sqlite")
        self.addCleanup(other.db.close)
        other.import_json(path)
        self.assertEqual(other.courses(), self.store.courses())
        self.assertEqual(other.timetable.export_data(), self.schedule.export_data())

    def test_class_reminder_offsets_are_independent_and_exact(self):
        self.add_course(name="必到", attendance="required")
        self.add_course(name="按需", attendance="optional")
        offsets = {"required": [65, 5], "optional": [15]}
        checks = [
            (datetime(2030, 1, 7, 7, 58, 54), []),
            (datetime(2030, 1, 7, 7, 58, 55), [("必到", 65)]),
            (datetime(2030, 1, 7, 7, 59, 45), [("按需", 15)]),
            (datetime(2030, 1, 7, 7, 59, 55), [("必到", 5)]),
            (datetime(2030, 1, 7, 7, 59, 55), []),
        ]
        for now, expected in checks:
            with self.store.db:
                result = self.schedule.claim_notices(now, offsets, self.store.courses)
            self.assertEqual([(row["name"], row["lead"]) for row in result], expected)

    def test_batch_attendance_changes_only_selected_similar_courses(self):
        for name in ("信号与系统(EE150.01)", "信号与系统(EE150.02)", "信号与系统(EE150.03)", "大学物理"):
            self.add_course(name=name)
        rows = self.schedule.records(self.term_id)
        first = next(row for row in rows if row["name"].endswith(".01)"))
        matches = similar_courses(first["name"], rows, first["id"])
        self.assertEqual(len(matches), 2)
        with self.store.db:
            self.schedule.save_course(dict(first, attendance="required"), related_ids=[matches[0]["id"]])
        updated = [row for row in self.schedule.records(self.term_id) if row.get("attendance") == "required"]
        self.assertEqual({row["id"] for row in updated}, {first["id"], matches[0]["id"]})

    def test_batch_week_override_flows_to_notices_countdown_and_backup(self):
        self.add_course(name="另一班", weeks=[1, 2, 3])
        other, = self.schedule.records(self.term_id)
        starter = dict(other, name="当前班", weekday=1, attendance="required")
        starter.pop("id")
        with self.store.db:
            self.schedule.save_course(starter, related_ids={other["id"]: [2]})
        for week, label in ((1, "recommended"), (2, "required"), (3, "recommended")):
            self.assertEqual(self.schedule.day_courses(self.term, week, 0)[0]["attendance"], label)
        now = datetime(2030, 1, 14, 7, 59, 50)
        with self.store.db:
            notices = self.schedule.claim_notices(now, {"required": [10]}, self.store.courses)
        self.assertEqual([row["id"] for row in notices], [other["id"]])
        self.assertEqual(self.schedule.course_countdown(now, self.term, self.store.courses)[0]["attendance"], "required")
        backup = self.folder / "weeks.json"
        self.store.export_json(backup)
        imported = Store(self.folder / "weeks-copy.sqlite")
        self.addCleanup(imported.db.close)
        imported.import_json(backup)
        course = next(row for row in imported.timetable.records(self.term_id) if row["id"] == other["id"])
        self.assertEqual(course["attendance_weeks"], {"2": "required"})

    def test_previous_single_reminder_does_not_repeat_after_upgrade(self):
        self.add_course()
        course = self.schedule.records(self.term_id)[0]
        with self.store.db:
            self.store.db.execute("INSERT INTO course_notices VALUES (?, ?)", (course["id"], "2030-01-07"))
            self.assertEqual(self.schedule.claim_notices(datetime(2030, 1, 7, 7, 50),
                                                         {"recommended": [600, 30]}, self.store.courses, 600), [])
            rows = self.schedule.claim_notices(datetime(2030, 1, 7, 7, 59, 30),
                                               {"recommended": [600, 30]}, self.store.courses, 600)
        self.assertEqual([row["lead"] for row in rows], [30])
