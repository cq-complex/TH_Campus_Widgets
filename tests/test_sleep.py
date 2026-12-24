import json
from datetime import date, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from campuswidgets.calendar_schedule import schedule_range
from campuswidgets.data import Store
from campuswidgets.retention import Retention
from campuswidgets.sleep_analysis import (
    LONG, analysis_single_voice, analysis_trend_voice, duration_seconds, make_record, score_grade, sleep_summary,
)


class SleepTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(":memory:"))
        self.addCleanup(self.store.db.close)
        self.day = date(2026, 12, 1)
        self.night = make_record(self.day, LONG, "23:30", "07:30", "02:00–02:20",
                                 {"average_hrv_ms": "42"}, {"time_in_bed_seconds": ("8", "15")})
        self.nap = dict(type="short", start="2026-12-01T13:20:00", end="2026-12-01T13:35:00")

    def test_wake_record_prompt_once_per_morning(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QSettings
        from campuswidgets.widgets import WidgetOptions, WidgetsPanel
        from dataclasses import replace

        prompt = WidgetsPanel.sleep_log_reminder
        with TemporaryDirectory() as tmp:
            def reopen():
                return QSettings(str(Path(tmp) / "wake.ini"), QSettings.Format.IniFormat)
            options = WidgetOptions(sleep_enabled=True, bedtime="00:30:00")
            panel = SimpleNamespace(store=self.store, settings=reopen(), options=options)
            self.store.sleep.save(self.night)
            self.assertIsNone(prompt(panel, datetime(2026, 12, 1, 8)))
            morning = datetime(2026, 12, 2, 7)
            self.assertIsNone(prompt(panel, morning.replace(hour=6)))
            panel.options = replace(options, wake_log=False)
            self.assertIsNone(prompt(panel, morning))
            panel.options = options
            self.store.sleep.save(dict(type="short", start="2026-12-02T05:20:00", end="2026-12-02T05:35:00"))
            self.assertIn("昨晚", prompt(panel, morning))
            panel.settings = reopen()
            self.assertIsNone(prompt(panel, morning))
            self.assertIsNone(prompt(panel, datetime(2026, 12, 3, 10)))

    def test_legacy_formats_are_previewed_preserved_and_deduplicated(self):
        raw = {**self.night, "device_extension": {"algorithm": 2}}
        payload = {"records": {"legacy-key": raw, "nap": self.nap},
                   "daily_ratings": {self.day.isoformat(): {"sleep_score": 87}}}
        result = self.store.sleep.import_data(payload, preview=True)
        self.assertEqual((result["added"], result["ratings"], result["invalid"]), (2, 1, []))
        self.assertFalse(self.store.sleep.records())
        with self.store.sleep.transaction():
            self.store.sleep.import_data(payload)
        previous = self.store.sleep.records()
        self.assertEqual(previous["legacy-key"], raw)
        with self.store.sleep.transaction():
            result = self.store.sleep.import_data({"records": [raw, self.nap]})
        self.assertEqual(result["duplicate"], 2)
        self.assertEqual(previous, self.store.sleep.records())

    def test_score_thresholds_and_duration_inputs_match_the_legacy_rules(self):
        self.assertEqual([score_grade(n)[0] for n in (0, 59.99, 60, 79.99, 80, 89.99, 90, 100)],
                         ["d", "d", "c", "c", "b", "b", "a", "a"])
        self.assertIsNone(duration_seconds(("", ""), "阶段"))
        self.assertEqual(duration_seconds(("1", "5.5"), "阶段"), 3930)
        with self.assertRaises(ValueError):
            duration_seconds(("1", "60"), "阶段")

    def test_sleep_voice_uses_observed_context(self):
        self.assertEqual(analysis_single_voice(self.night, {}), ["long", "awake", "device", "hrv_unknown"])
        self.assertEqual(analysis_single_voice(dict(type="short", awakening_count=0), {}), ["nap"])
        empty = dict(recorded_days=0, daily={}, below_goal=0, bedtime_spread=None, wake_spread=None)
        self.assertEqual(analysis_trend_voice(empty), ["empty"])
        self.assertEqual(analysis_trend_voice(dict(empty, daily={"sample": {}})), ["sparse"])
        self.assertEqual(analysis_trend_voice(dict(empty, recorded_days=2, below_goal=1, bedtime_spread=3601)),
                         ["trend", "below", "irregular"])

    def test_contextual_text_branches_use_score_baseline_and_daily_total(self):
        for score, grade, value, position in ((90, "a", 70, "high"), (84, "b", 60, "within"),
                                             (69, "c", 42, "low"), (25, "d", 50, "within")):
            row = dict(self.night, average_hrv_ms=value, hrv_baseline_min_ms=50, hrv_baseline_max_ms=60)
            cues = analysis_single_voice(row, {"sleep_score": score}, daily_total=27_000, target=28_800)
            self.assertEqual(cues[-3:], ["shortfall", f"score_{grade}", f"hrv_{position}"])
            self.assertNotIn("shortfall", analysis_single_voice(row, {}, daily_total=28_800, target=28_800))
        prior = dict(self.night, sleep_score=72, average_hrv_ms=41)
        summary = dict(recorded_days=2, daily={"2026-11-30": prior, "2026-12-01": {"sleep_score": 95}},
                       below_goal=0, bedtime_spread=None, wake_spread=None)
        self.assertEqual(analysis_trend_voice(summary), ["trend", "device", "score_a", "hrv_unknown"])

    def test_bad_import_keeps_all_local_data_and_rating_conflicts_are_retained(self):
        with self.store.sleep.transaction():
            with self.assertRaises(ValueError):
                self.store.sleep.import_data({"records": [self.nap, dict(self.nap, end=self.nap["start"])]})
        self.assertFalse(self.store.sleep.records())
        day = self.day.isoformat()
        self.store.sleep.save_rating(day, {"sleep_score": 79})
        with self.store.sleep.transaction():
            self.store.sleep.import_data({"records": [], "daily_ratings": {day: {"sleep_score": 91}}})
        self.assertEqual(self.store.sleep.ratings()[day], {"sleep_score": 79, "legacy_alternatives": [{"sleep_score": 91}]})

    def test_backup_recycles_and_restores_records_and_ratings(self):
        key = self.store.sleep.save(self.night)
        self.store.sleep.save_rating(self.day.isoformat(), {"sleep_score": 80})
        with TemporaryDirectory() as folder:
            backup = Path(folder) / "backup.json"
            self.store.export_json(backup)
            other = Store(Path(":memory:"))
            self.addCleanup(other.db.close)
            other.import_json(backup)
            self.assertEqual(other.sleep.export(), self.store.sleep.export())
            data = json.loads(backup.read_text(encoding="utf-8"))
            data["sleep"]["records"]["bad"] = {"type": "long"}
            backup.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                other.import_json(backup)
        now = datetime(2026, 12, 1, 16)
        self.store.sleep.delete(key, now)
        self.store.sleep.delete(self.day.isoformat(), now, daily=True)
        self.assertFalse(self.store.sleep.records())
        self.assertFalse(self.store.sleep.ratings())
        for item in self.store.recycle_items(Retention(), now):
            self.store.restore_recycled(item["id"], Retention(), now)
        self.assertEqual(self.store.sleep.records()[key], self.night)
        self.assertEqual(self.store.sleep.ratings()[self.day.isoformat()]["sleep_score"], 80)

    def test_daily_total_includes_multiple_long_sessions_and_nap_only_days(self):
        self.store.sleep.save(self.night)
        self.store.sleep.save(dict(type="long", start="2026-12-01T09:00:00", end="2026-12-01T10:00:00"))
        self.store.sleep.save(self.nap)
        self.store.sleep.save(dict(type="short", start="2026-12-02T13:20:00", end="2026-12-02T13:40:00"))
        summary = sleep_summary(self.store.sleep.records(), {}, date(2026, 11, 30), date(2026, 12, 2), 28800)
        self.assertNotIn("2026-11-30", summary["daily"])
        self.assertEqual(summary["daily"]["2026-12-01"]["daily_sleep_seconds"], 32100)
        self.assertEqual(summary["daily"]["2026-12-01"]["sleep_seconds"], 27600)
        self.assertEqual(summary["daily"]["2026-12-02"], {"daily_sleep_seconds": 1200, "nap_seconds": 1200})
        self.assertEqual((summary["recorded_days"], summary["nights"], summary["below_goal"], summary["goal_gap"]),
                         (2, 1, 1, 27600))

    def test_cross_midnight_trends_and_timeline_include_distinct_planned_and_actual_entries(self):
        self.store.sleep.save(self.night)
        self.store.sleep.save(self.nap)
        records = self.store.sleep.records()
        summary = sleep_summary(records, {}, self.day, self.day, 28800, bedtime=time(23), wake_time=time(8))
        self.assertEqual((summary["nights"], summary["naps"], summary["goal_gap"]), (1, 1, 300))
        self.assertEqual((summary["shortest"], summary["longest"], summary["average_nap"], summary["naps_10_to_20"]),
                         (27600, 27600, 900, 1))
        self.assertEqual(summary["averages"]["start_offset"], 1800)
        self.assertEqual(summary["averages"]["end_offset"], -1800)
        entries, _ = schedule_range(self.store, datetime(2026, 11, 30, 23), datetime(2026, 12, 1, 14),
                                    sleep_plan=(time(23), time(8)))
        self.assertEqual([row.kind for row in entries], ["sleep_plan", "sleep_actual", "sleep_actual", "sleep_actual"])
        self.assertEqual(entries[1].end.time(), time(2))
        self.assertEqual(entries[2].start.time(), time(2, 20))
