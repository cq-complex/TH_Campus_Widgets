import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from campuswidgets.data import Store, clean_record
from campuswidgets.event_options import countdown_day_target, next_occurrence, route_url, valid_link


class EventOptionTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.store = Store(self.folder / "profile.sqlite3")
        self.addCleanup(self.store.db.close)
        self.start = datetime(2030, 1, 31, 10)
        self.end = self.start + timedelta(hours=1)
        self.event = clean_record("events", dict(
            name="阶段任务", kind="school", due=self.start.isoformat(), end=self.end.isoformat(),
            url="https://example.org/meeting", leads=[300], countdown=True, start_color_seconds=12, end_color_seconds=90,
        ))

    def test_interval_keeps_options_and_remains_active_until_finish(self):
        self.store.save("events", dict(self.event, delete_on_final=True))
        now = self.start - timedelta(minutes=5)
        self.assertEqual(len(self.store.claim_reminders(now)), 1)
        [active] = self.store.active_countdowns(self.start)
        self.assertEqual(active["end"], self.end.isoformat())
        self.assertEqual(active["url"], self.event["url"])
        self.assertEqual(active["kind"], "school")
        self.assertEqual((active["start_color_seconds"], active["end_color_seconds"]), (12, 90))
        self.assertEqual(self.store.delete_due_events(self.start), 0)
        self.assertEqual(self.store.active_countdowns(self.end), [])
        self.assertEqual(self.store.delete_due_events(self.end), 1)

    def test_repeated_occurrences_keep_the_anchor_duration_and_unique_reminders(self):
        event = dict(self.event, repeat={"mode": "monthly"})
        self.store.save("events", event)
        initial_time = self.start - timedelta(minutes=5)
        self.assertEqual(len(self.store.claim_reminders(initial_time)), 1)
        self.assertEqual(self.store.claim_reminders(initial_time), [])
        self.store.complete_countdown(event["id"], event["due"], self.start)
        [february] = self.store.events()
        self.assertEqual(february["due"], "2030-02-28T10:00:00")
        self.assertEqual(february["end"], "2030-02-28T11:00:00")
        self.assertEqual(february["repeat_anchor"], event["due"])
        february_reminder = datetime(2030, 2, 28, 9, 56)
        self.assertEqual(len(self.store.claim_reminders(february_reminder)), 1)
        self.assertEqual(self.store.claim_reminders(february_reminder), [])
        self.assertEqual(self.store.delete_due_events(datetime(2030, 3, 1)), 1)
        self.assertEqual(self.store.events()[0]["due"], "2030-03-31T10:00:00")

    def test_closing_finite_countdown_only_advances_the_displayed_date(self):
        event = dict(self.event, repeat={"mode": "daily", "count": 2}, delete_on_final=True)
        self.store.save("events", event)
        first = self.start - timedelta(minutes=4)
        self.assertEqual(len(self.store.claim_reminders(first)), 1)
        for _ in range(2):
            self.store.complete_countdown(event["id"], event["due"], first)
        following = first + timedelta(days=1)
        self.assertEqual(len(self.store.claim_reminders(following)), 1)
        self.assertFalse(self.store.claim_reminders(following))
        active, = self.store.active_countdowns(following)
        self.assertEqual(active["due"], (self.start + timedelta(days=1)).isoformat())
        self.store.complete_countdown(event["id"], active["due"], following)
        self.assertFalse(self.store.events())

    def test_calendar_repeat_modes_and_gap_after_sleep(self):
        start = datetime(2032, 2, 29, 14, 15, 16)
        self.assertEqual(next_occurrence(start, start, {"mode": "yearly"}), datetime(2033, 2, 28, 14, 15, 16))
        self.assertEqual(next_occurrence(start, start, {"mode": "weekly"}), start + timedelta(weeks=1))
        weekday = (start.weekday() + 1) % 7
        self.assertEqual(next_occurrence(start, start, {"mode": "weekdays", "weekdays": [weekday]}),
                         start + timedelta(days=1))
        self.assertEqual(next_occurrence(start, start, {"mode": "weeks", "weeks": 3}), start + timedelta(weeks=3))
        self.assertEqual(next_occurrence(start, start + timedelta(days=10), {"mode": "custom", "seconds": 5}),
                         start + timedelta(days=10, seconds=5))

    def test_upcoming_repeat_can_remind_while_an_interval_is_running(self):
        event = dict(self.event, repeat={"mode": "custom", "minutes": 30})
        self.store.save("events", event)
        now = self.start + timedelta(minutes=27)
        [reminder] = self.store.claim_reminders(now)
        self.assertEqual(reminder["due"], (self.start + timedelta(minutes=30)).isoformat())
        self.assertEqual(self.store.claim_reminders(now), [])
        [current] = self.store.active_countdowns(now)
        self.assertEqual(current["due"], event["due"])

    def test_validation_and_json_round_trip(self):
        for value in ("javascript:alert(1)", "file:///C:/", "https://", "https://example.org:99999"):
            self.assertFalse(valid_link(value))
        with self.assertRaisesRegex(ValueError, "结束时间"):
            self.store.save("events", dict(self.event, end=self.event["due"]))
        with self.assertRaisesRegex(ValueError, "重复间隔"):
            self.store.save("events", dict(self.event, repeat={"mode": "custom"}))
        event = dict(self.event, repeat={"mode": "daily"}, repeat_anchor=self.event["due"],
                     allow_route=True, location="东区 A&B #2")
        self.store.save("events", event)
        self.store.save_day("开学", "2030-09-01", show_on_desktop=True)
        self.store.save_day("纪念日", "2031-01-01", repeat={"mode": "yearly"})
        target = self.folder / "export.json"
        self.store.export_json(target)
        imported = Store(self.folder / "import.sqlite3")
        self.addCleanup(imported.db.close)
        imported.import_json(target)
        self.assertEqual(imported.events(), [event])
        self.assertEqual(imported.countdown_days(), self.store.countdown_days())
        [pinned] = imported.countdown_days(desktop_only=True)
        self.assertEqual(pinned["name"], "开学")
        imported.hide_day_on_desktop(pinned["id"])
        self.assertEqual(imported.countdown_days(desktop_only=True), [])
        self.assertEqual(len(imported.countdown_days()), 2)

    def test_countdown_days_roll_over_on_the_target_date(self):
        for anchor, today, rule, expected in (
            ("2030-01-31", "2030-01-30", {"mode": "daily"}, "2030-01-31"),
            ("2030-01-31", "2030-01-31", {"mode": "daily"}, "2030-02-01"),
            ("2030-01-31", "2030-01-31", {"mode": "weekly"}, "2030-02-07"),
            ("2030-01-31", "2030-02-14", {"mode": "weeks", "weeks": 2}, "2030-02-28"),
            ("2030-01-31", "2030-01-28", {"mode": "weekdays", "weekdays": [0, 4]}, "2030-02-01"),
            ("2030-01-31", "2030-02-01", {"mode": "weekdays", "weekdays": [0, 4]}, "2030-02-04"),
            ("2030-01-31", "2030-01-31", {"mode": "monthly"}, "2030-02-28"),
            ("2030-01-31", "2030-02-28", {"mode": "monthly"}, "2030-03-31"),
            ("2028-02-29", "2031-02-28", {"mode": "yearly"}, "2032-02-29"),
            ("2030-01-31", "2030-01-31", {"mode": "custom", "months": 1, "days": 2}, "2030-03-02"),
            ("2030-01-31", "2030-02-06", None, "2030-01-31"),
        ):
            with self.subTest(anchor=anchor, today=today, rule=rule):
                result = countdown_day_target(date.fromisoformat(anchor), date.fromisoformat(today), rule)
                self.assertEqual(result.isoformat(), expected)

    def test_countdown_day_schema_migrates_existing_entries(self):
        self.store.save_day("已有倒数日", "2030-04-30", show_on_desktop=True)
        with self.store.db:
            self.store.db.execute("ALTER TABLE countdown_days DROP COLUMN repeat_rule")
        upgraded = Store(self.folder / "profile.sqlite3")
        self.addCleanup(upgraded.db.close)
        [record] = upgraded.countdown_days(desktop_only=True, today=date(2030, 5, 1))
        self.assertNotIn("repeat", record)
        self.assertEqual(record["display_target"], "2030-04-30")
        with self.assertRaisesRegex(ValueError, "年、月、日"):
            upgraded.save_day("不支持的间隔", "2030-04-30", repeat={"mode": "custom", "hours": 1})
        upgraded.save_day("每月", record["target"], record["id"], show_on_desktop=True, repeat={"mode": "monthly"})
        self.assertEqual(upgraded.countdown_days(today=date(2030, 5, 30))[0]["display_target"], "2030-06-30")
        self.assertEqual(upgraded.countdown_days()[0]["target"], "2030-04-30")

    def test_event_route_requires_opt_in_and_encodes_location_as_one_parameter(self):
        location = "东区 A&B #2?门=1"
        self.assertEqual(route_url(dict(location=location)), "")
        self.assertNotIn("allow_route", clean_record("events", dict(self.event, allow_route=True, location=" ")))
        self.assertNotIn("allow_route", clean_record(
            "events", dict(self.event, allow_route=True, countdown=False, location=location)))
        event = dict(self.event, allow_route=True, location=location)
        self.store.save("events", event)
        [active] = self.store.active_countdowns(self.start)
        url = urlsplit(route_url(active))
        self.assertEqual((url.scheme, url.netloc, url.path, url.fragment), ("https", "map.baidu.com", "/search", ""))
        self.assertEqual(parse_qs(url.query), {"querytype": ["s"], "wd": [location]})
        self.store.save("events", dict(event, allow_route=False))
        [active] = self.store.active_countdowns(self.start)
        self.assertEqual(route_url(active), "")
