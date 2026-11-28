import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QSettings

from campuswidgets.retention import Retention
from campuswidgets.theme_rotation import RotationOptions, ThemeRotation, next_rotation


class ThemeRotationTests(unittest.TestCase):
    def test_saved_theme_sets_keep_separate_options(self):
        now = datetime(2030, 1, 1)
        with TemporaryDirectory() as temp:
            settings = QSettings(str(Path(temp) / "sets.ini"), QSettings.Format.IniFormat)
            rotation = ThemeRotation(settings, now)
            self.assertEqual(rotation.options.presets, ())
            morning = RotationOptions(True, "daily", presets=("default", "w"))
            weekly = RotationOptions(True, "weekly", weekly_day=6, presets=("w", "nian"))
            rotation.save_set("每日", morning)
            rotation.save_set("每周", weekly)
            saved = ThemeRotation(QSettings(settings.fileName(), QSettings.Format.IniFormat), now)
            self.assertEqual(saved.sets(), {"每日": morning, "每周": weekly})
            saved.configure(saved.sets()["每周"], now)
            saved.save_set("每周")
            self.assertEqual(saved.options, weekly)
            self.assertEqual(saved.sets(), {"每日": morning})
    def test_calendar_modes_use_the_next_local_wall_clock_boundary(self):
        now = datetime(2030, 1, 6, 23, 52, 12)  # Sunday
        for mode, weekday, expected in (
            ("minutely", 0, datetime(2030, 1, 6, 23, 53)),
            ("hourly", 0, datetime(2030, 1, 7)),
            ("daily", 0, datetime(2030, 1, 7)),
            ("weekly", 0, datetime(2030, 1, 7)),
            ("weekly", 6, datetime(2030, 1, 13)),
        ):
            self.assertEqual(next_rotation(RotationOptions(mode=mode, weekly_day=weekday), now, now), expected)

    def test_custom_months_use_the_original_calendar_day_after_a_short_month(self):
        anchor = datetime(2032, 1, 31, 10, 12, 13)
        options = RotationOptions(mode="custom", interval=Retention(months=1, days=0))
        due = next_rotation(options, anchor, anchor)
        self.assertEqual(due, datetime(2032, 2, 29, 10, 12, 13))
        self.assertEqual(next_rotation(options, due, anchor), datetime(2032, 3, 31, 10, 12, 13))

    def test_resume_rotates_once_and_excludes_current_theme(self):
        now = datetime(2030, 1, 1, 12, 2, 3)
        interval = Retention(days=1, hours=2, minutes=3, seconds=4)
        options = RotationOptions(True, "custom", interval=interval, presets=("default", "w"))
        with TemporaryDirectory() as temp:
            filename = str(Path(temp) / "settings.ini")
            settings = QSettings(filename, QSettings.Format.IniFormat)
            rotation = ThemeRotation(settings, now)
            rotation.configure(options, now)
            settings.sync()
            elapsed = timedelta(days=1, hours=2, minutes=3, seconds=4)
            self.assertEqual(rotation.due, now + elapsed)
            self.assertIsNone(rotation.poll(rotation.due - timedelta(seconds=1), ("blue", "default")))
            wake = now + elapsed * 3 + timedelta(hours=1)
            reopened = ThemeRotation(QSettings(filename, QSettings.Format.IniFormat), wake)
            self.assertEqual(reopened.poll(wake, ("blue", "default")), "w")
            self.assertEqual(reopened.due, now + elapsed * 4)
            self.assertIsNone(reopened.poll(wake, ("red", "w")))
            self.assertEqual(reopened.poll(reopened.due, ("red", "w")), "default")
