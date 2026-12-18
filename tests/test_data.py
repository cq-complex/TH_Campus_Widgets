import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from campuswidgets.data import Store, next_course


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "data.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)
        self.course = dict(id=str(uuid4()), name="代数", weekday=0, start="10:00", end="11:00", room="201")
        self.event = dict(id=str(uuid4()), name="实验报告", kind="assignment",
                          due="2030-01-07T12:00:00", leads=[86400, 3600, 1800, 600])

    def test_high_priority_claim_and_export(self):
        self.store.save("events", dict(self.event, reminder_priority="high"))
        path = self.path.with_suffix(".json")
        self.store.export_json(path)
        other = Store(self.path.with_name("priority.sqlite3"))
        self.addCleanup(other.db.close)
        other.import_json(path)
        now = datetime(2030, 1, 7, 11)
        self.assertEqual(other.claim_reminders(now)[0]["reminder_priority"], "high")
        self.assertFalse(other.claim_reminders(now))
        other.save("events", dict(self.event, reminder_priority="normal"))
        self.assertNotIn("reminder_priority", other.events()[0])
        with self.assertRaises(ValueError):
            other.save("events", dict(self.event, reminder_priority="urgent"))

    def test_course_crud_and_persistence(self):
        self.store.save("courses", self.course)
        self.store.save("courses", dict(self.course, room="305"))
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.courses(0)[0]["room"], "305")
        self.assertEqual(reopened.courses(1), [])
        self.store.delete("courses", self.course["id"])
        self.assertEqual(reopened.courses(), [])

    def test_next_course_changes_at_start(self):
        self.store.save("courses", self.course)
        self.store.save("courses", dict(self.course, id=str(uuid4()), start="13:00", end="14:00"))
        courses = self.store.courses(0)
        self.assertEqual(next_course(courses, datetime(2030, 1, 7, 9, 59))["start"], "10:00")
        self.assertEqual(next_course(courses, datetime(2030, 1, 7, 10))["start"], "13:00")
        self.assertIsNone(next_course(courses, datetime(2030, 1, 7, 15)))

    def test_demo_is_opt_in_and_idempotent(self):
        self.assertEqual(self.store.courses(), [])
        self.store.add_demo()
        self.store.add_demo()
        self.assertEqual(len(self.store.courses()), 8)
        self.assertEqual(len(self.store.courses(0)), 2)

    def test_all_reminder_thresholds_and_no_expired_alert(self):
        self.store.save("events", self.event)
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 6, 11, 59)), [])
        for now in (datetime(2030, 1, 6, 12), datetime(2030, 1, 7, 11),
                    datetime(2030, 1, 7, 11, 30), datetime(2030, 1, 7, 11, 50)):
            self.assertEqual(self.store.claim_reminders(now), [self.event])
            self.assertEqual(self.store.claim_reminders(now), [])
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 12)), [])

    def test_wake_catches_up_once_across_restart_and_backward_clock_change(self):
        self.store.save("events", self.event)
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 11, 35)), [self.event])
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.claim_reminders(datetime(2030, 1, 7, 11, 15)), [])
        self.assertEqual(reopened.claim_reminders(datetime(2030, 1, 7, 11, 40)), [])
        self.assertEqual(reopened.claim_reminders(datetime(2030, 1, 7, 11, 51)), [self.event])

    def test_event_edit_with_same_due_keeps_deduplication(self):
        self.store.save("events", self.event)
        now = datetime(2030, 1, 7, 11, 55)
        self.assertEqual(self.store.claim_reminders(now), [self.event])
        updated = dict(self.event, name="更名")
        self.store.save("events", updated)
        self.assertEqual(self.store.claim_reminders(now), [])
        updated["due"] = "2030-01-07T12:05:00"
        self.store.save("events", updated)
        self.assertEqual(self.store.claim_reminders(now), [updated])
        self.store.delete("events", self.event["id"])
        self.assertEqual(self.store.events(), [])

    def test_json_round_trip_merges_and_validation_is_atomic(self):
        self.store.save("courses", self.course)
        self.store.save("events", self.event)
        path = self.path.with_suffix(".json")
        self.store.export_json(path)
        self.assertIn("代数", path.read_text(encoding="utf-8"))
        other = Store(self.path.with_name("other.sqlite3"))
        self.addCleanup(other.db.close)
        self.assertEqual(other.import_json(path), (1, 1))
        self.assertEqual(other.import_json(path), (1, 1))
        self.assertEqual(other.courses(), [self.course])
        self.assertEqual(other.events(), [self.event])
        bad_payload = dict(version=2, courses=[dict(self.course, name="变更")],
                           events=[dict(self.event, leads=[0])])
        path.write_text(json.dumps(bad_payload), encoding="utf-8")
        with self.assertRaises(ValueError):
            other.import_json(path)
        self.assertEqual(other.courses(), [self.course])

    def test_invalid_course_hours_are_rejected(self):
        with self.assertRaises(ValueError):
            self.store.save("courses", dict(self.course, end="09:00"))
        self.assertEqual(self.store.courses(), [])

    def test_multiple_custom_offsets_with_second_precision(self):
        event = dict(self.event, due="2030-01-07T12:00:15", leads=[172800, 900, 300, 125, 1])
        self.store.save("events", event)
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 11, 58, 9)), [event])
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 11, 58, 10)), [event])
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 12, 0, 13)), [])
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 12, 0, 14)), [event])
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 12, 0, 14)), [])

    def test_legacy_database_migrates_dispatch_history(self):
        legacy_due = "2030-01-07T12:00"
        with self.store.db:
            self.store.db.execute("PRAGMA user_version = 0")
            self.store.db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                                  (self.event["id"], self.event["name"], self.event["kind"], legacy_due, "[30, 10]"))
            self.store.db.execute("INSERT INTO dispatched VALUES (?, ?, ?)", (self.event["id"], legacy_due, 30))
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.events(), [dict(self.event, leads=[1800, 600])])
        self.assertEqual(reopened.claim_reminders(datetime(2030, 1, 7, 11, 40)), [])
        self.assertEqual(len(reopened.claim_reminders(datetime(2030, 1, 7, 11, 50))), 1)

    def test_import_legacy_json_converts_minutes(self):
        path = self.path.with_suffix(".json")
        event = dict(self.event, due="2030-01-07T12:00", leads=[30, 10])
        path.write_text(json.dumps(dict(version=1, courses=[], events=[event])), encoding="utf-8")
        self.store.import_json(path)
        self.assertEqual(self.store.events(), [dict(self.event, leads=[1800, 600])])

    def test_opt_in_deletes_at_due_time_after_all_advance_reminders(self):
        event = dict(self.event, delete_on_final=True)
        self.store.save("events", event)
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 11, 30)), [event])
        self.assertEqual(self.store.events(), [event])
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 11, 50)), [event])
        self.assertEqual(self.store.events(), [event])
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 11, 51)), [])
        self.assertEqual(self.store.delete_due_events(datetime(2030, 1, 7, 11, 59, 59)), 0)
        self.assertEqual(self.store.delete_due_events(datetime(2030, 1, 7, 12)), 1)
        self.assertEqual(self.store.events(), [])

    def test_auto_delete_round_trip_and_expired_without_reminder(self):
        event = dict(self.event, delete_on_final=True)
        self.store.save("events", event)
        path = self.path.with_suffix(".json")
        self.store.export_json(path)
        self.store.delete("events", event["id"])
        self.store.import_json(path)
        self.assertEqual(self.store.claim_reminders(datetime(2030, 1, 7, 12)), [])
        self.assertEqual(self.store.events(), [event])
        keep = dict(self.event, id=str(uuid4()))
        self.store.save("events", keep)
        self.assertEqual(self.store.delete_due_events(datetime(2030, 1, 7, 12, 30)), 1)
        self.assertEqual(self.store.events(), [keep])

    def test_auto_delete_does_not_require_a_reminder(self):
        self.store.save("events", dict(self.event, leads=[], delete_on_final=True))
        self.assertEqual(self.store.delete_due_events(datetime(2030, 1, 7, 12)), 1)

    def test_countdown_starts_on_first_reminder_and_stays_until_due(self):
        event = dict(self.event, countdown=True, delete_on_final=True)
        first = datetime(2030, 1, 6, 12)
        final = datetime(2030, 1, 7, 11, 50)
        self.store.save("events", event)
        self.assertEqual(self.store.active_countdowns(first), [])
        self.store.claim_reminders(first)
        expected = [{key: event[key] for key in ("id", "name", "due", "kind")}]
        self.assertEqual(self.store.active_countdowns(first), expected)
        self.store.claim_reminders(final)
        self.assertEqual(self.store.events(), [event])
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.active_countdowns(final), expected)
        self.assertEqual(reopened.active_countdowns(datetime(2030, 1, 7, 12)), [])

    def test_legacy_snapshot_is_visible_until_due_even_without_original_event(self):
        event = self.event
        with self.store.db:
            self.store.db.execute("INSERT INTO countdown_snapshots VALUES (?, ?, ?)",
                                  (event["id"], event["name"], event["due"]))
            self.store.db.execute("INSERT INTO countdown_locations VALUES (?, ?)", (event["id"], "东区礼堂"))
        first, due = datetime(2030, 1, 7, 11, 59), datetime(2030, 1, 7, 12)
        self.assertEqual(self.store.events(), [])
        self.assertEqual(self.store.legacy_countdown_events(first), [dict(
            id=event["id"], name=event["name"], due=event["due"], location="东区礼堂", legacy_countdown=True
        )])
        self.assertEqual(self.store.delete_due_events(due), 1)
        self.assertEqual(self.store.legacy_countdown_events(first), [])

    def test_countdown_requires_a_reminder_and_can_be_switched_off(self):
        with self.assertRaises(ValueError):
            self.store.save("events", dict(self.event, leads=[], countdown=True))
        start = datetime(2030, 1, 6, 12)
        self.store.save("events", dict(self.event, countdown=True))
        self.store.claim_reminders(start)
        self.assertEqual(len(self.store.active_countdowns(start)), 1)
        self.store.save("events", self.event)
        self.assertEqual(self.store.active_countdowns(start), [])

    def test_removing_triggered_offsets_hides_the_countdown_until_a_remaining_offset_triggers(self):
        event = dict(self.event, countdown=True, leads=[1800, 600])
        start = datetime(2030, 1, 7, 11, 30)
        self.store.save("events", event)
        self.assertEqual(self.store.claim_reminders(start), [event])
        self.assertEqual(len(self.store.active_countdowns(start)), 1)
        updated = dict(event, leads=[600])
        self.store.save("events", updated)
        self.assertEqual(self.store.active_countdowns(start), [])
        self.assertEqual(self.store.claim_reminders(start), [])
        final = datetime(2030, 1, 7, 11, 50)
        self.assertEqual(self.store.claim_reminders(final), [updated])
        self.assertEqual(len(self.store.active_countdowns(final)), 1)

    def test_school_event_location_round_trips_and_survives_final_advance_reminder(self):
        event = dict(self.event, kind="school", location="东区礼堂", countdown=True, delete_on_final=True)
        self.store.save("events", dict(event, location=" 东区礼堂 "))
        path = self.path.with_suffix(".json")
        self.store.export_json(path)
        other = Store(self.path.with_name("imported.sqlite3"))
        self.addCleanup(other.db.close)
        self.assertEqual(other.import_json(path), (0, 1))
        self.assertEqual(other.events(), [event])
        other.save("events", dict(event, location=" "))
        self.assertNotIn("location", other.events()[0])
        first = datetime(2030, 1, 6, 12)
        final = datetime(2030, 1, 7, 11, 50)
        self.assertEqual(self.store.claim_reminders(first), [event])
        self.assertEqual(self.store.active_countdowns(first)[0]["location"], event["location"])
        self.assertEqual(self.store.claim_reminders(final), [event])
        self.assertEqual(self.store.events(), [event])
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.active_countdowns(final)[0]["location"], event["location"])
        self.assertEqual(reopened.active_countdowns(datetime(2030, 1, 7, 12)), [])

    def test_completing_a_countdown_stops_later_reminders_and_survives_restart(self):
        event = dict(self.event, countdown=True)
        first = datetime(2030, 1, 6, 12)
        self.store.save("events", event)
        self.store.claim_reminders(first)
        self.store.complete_countdown(event["id"], event["due"])
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.events(), [dict(event, completed=True)])
        self.assertEqual(reopened.active_countdowns(first), [])
        self.assertEqual(reopened.claim_reminders(datetime(2030, 1, 7, 11, 50)), [])
