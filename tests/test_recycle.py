import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from campuswidgets.data import Store
from campuswidgets.retention import Retention


class RecycleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "data.db"
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)
        self.now = datetime(2032, 1, 31, 11, 45)
        self.event = dict(id=str(uuid4()), name="活动", kind="school", due="2032-01-31T12:00:00",
                          location="礼堂", leads=[900], countdown=True, delete_on_final=True)
        self.retention = Retention()

    def test_all_retention_fields_and_calendar_month_end(self):
        retention = Retention(months=1, days=1, hours=2, minutes=3, seconds=4)
        expiry = datetime(2032, 3, 1, 13, 48, 4)
        self.assertEqual(retention.expires(self.now), expiry)
        self.store.save("events", self.event)
        self.store.delete("events", self.event["id"], self.now)
        item, = self.store.recycle_items(retention, expiry - timedelta(seconds=1))
        self.assertEqual(item["expires_at"], expiry.isoformat())
        self.assertEqual(self.store.recycle_items(retention, expiry), [])
        with self.assertRaises(ValueError):
            self.store.restore_recycled(item["id"], retention, expiry)

    def test_details_does_not_restore_or_remove_an_expired_item(self):
        self.store.save("events", self.event)
        self.store.delete("events", self.event["id"], self.now)
        item, = self.store.recycle_items(self.retention, self.now)
        payload = self.store.recycled_details(item["id"], self.retention, self.now)
        self.assertEqual(payload["record"], self.event)
        self.assertEqual(self.store.events(), [])
        with self.assertRaises(ValueError):
            self.store.recycled_details(item["id"], self.retention, self.retention.expires(self.now))
        self.assertEqual(self.store.recycle_items(self.retention, self.now), [item])

    def test_manual_event_recovery_retains_countdown_and_dispatch_history(self):
        self.store.save("events", self.event)
        self.assertEqual(self.store.claim_reminders(self.now), [self.event])
        self.store.delete("events", self.event["id"], self.now)
        reopened = Store(self.path)
        self.addCleanup(reopened.db.close)
        item, = reopened.recycle_items(self.retention, self.now)
        reopened.restore_recycled(item["id"], self.retention, self.now)
        self.assertEqual(reopened.events(), [self.event])
        self.assertEqual(reopened.claim_reminders(self.now), [])
        self.assertEqual(reopened.active_countdowns(self.now)[0]["location"], "礼堂")
        self.assertEqual(reopened.recycle_items(self.retention, self.now), [])

    def test_auto_deleted_event_restores_and_can_be_rescheduled(self):
        self.store.save("events", self.event)
        end = datetime.fromisoformat(self.event["due"])
        self.assertEqual(self.store.delete_due_events(end), 1)
        item, = self.store.recycle_items(self.retention, end)
        self.store.restore_recycled(item["id"], self.retention, end)
        self.assertEqual(self.store.delete_due_events(end), 0)
        self.store.save("events", dict(self.event, due="2032-01-31T12:05:00"))
        self.assertEqual(self.store.delete_due_events(end + timedelta(minutes=5)), 1)

    def test_manual_countdown_completion_moves_auto_delete_event_to_recycle_bin(self):
        self.store.save("events", self.event)
        self.store.complete_countdown(self.event["id"], self.event["due"], self.now)
        item, = self.store.recycle_items(self.retention, self.now)
        self.assertEqual(item["kind"], "event")
        self.assertEqual(self.store.events(), [])

    def test_permanent_removal_only_discards_the_selected_item(self):
        first = self.event
        second = dict(first, id=str(uuid4()), name="保留")
        for event in (first, second):
            self.store.save("events", event)
            self.store.delete("events", event["id"], self.now)
        kept, discarded = self.store.recycle_items(self.retention, self.now)
        self.store.discard_recycled(discarded["id"])
        self.assertEqual(self.store.recycle_items(self.retention, self.now), [kept])
        with self.assertRaises(ValueError):
            self.store.restore_recycled(discarded["id"], self.retention, self.now)

    def test_term_recovery_is_atomic_and_preserves_weeks_and_attendance(self):
        term_id = self.store.timetable.save_term(dict(name="示例学期", start_date="2032-02-02", week_count=8,
                                                     periods=[["08:15", "09:00"]]))
        self.store.timetable.save_course(dict(term_id=term_id, name="代数", weeks=[1, 2], first_period=1, last_period=1,
                                              weekday=0, attendance="required", attendance_weeks={"2": "optional"},
                                              room="201", teacher="教师"))
        before = self.store.timetable.export_data()
        self.store.delete_term(term_id, self.now)
        self.assertEqual(self.store.timetable.records(), [])
        item, = self.store.recycle_items(self.retention, self.now)
        self.store.timetable.save_term(before["terms"][0])
        with self.assertRaises(ValueError):
            self.store.restore_recycled(item["id"], self.retention, self.now)
        self.assertEqual(len(self.store.recycle_items(self.retention, self.now)), 1)
        self.store.timetable.delete_term(term_id)
        self.store.restore_recycled(item["id"], self.retention, self.now)
        self.assertEqual(self.store.timetable.export_data(), before)

    def test_edit_and_restore_legacy_snapshot(self):
        with self.store.db:
            self.store.db.execute("INSERT INTO countdown_snapshots VALUES (?, ?, ?)",
                                  (self.event["id"], self.event["name"], self.event["due"]))
            self.store.db.execute("INSERT INTO countdown_locations VALUES (?, ?)", (self.event["id"], "礼堂"))
        old, = self.store.legacy_countdown_events(self.now)
        self.store.recover_legacy_event(dict(old, name="活动改名", kind="school", countdown=True, leads=[900]), self.now)
        event, = self.store.events()
        self.assertEqual((event["name"], event["location"]), ("活动改名", "礼堂"))
        self.assertEqual(self.store.legacy_countdown_events(self.now), [])
        self.assertEqual(self.store.claim_reminders(self.now), [])
        self.assertEqual(self.store.active_countdowns(self.now)[0]["name"], "活动改名")
