from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from campuswidgets.data import Store
from campuswidgets.pomodoro import PomodoroTimer, end_time_display, progress_value, split_elapsed
from campuswidgets.theme_engine import blend, theme_colors
from campuswidgets.timetable_grid import CURRENT_PERIOD_COLOR, active_period, render_week


class StudyViewTests(unittest.TestCase):
    def test_pomodoro_text_contrast_in_both_appearance_modes(self):
        def luminance(shade):
            scaled = [int(shade[pos:pos + 2], 16) / 255 for pos in (1, 3, 5)]
            linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                      for value in scaled]
            return sum(weight * component for weight, component in zip((0.2126, 0.7152, 0.0722), linear))

        for dark in (False, True):
            for phase, shades in theme_colors("yellow", dark)["pomodoro"].items():
                with self.subTest(dark=dark, phase=phase):
                    low, high = sorted((luminance(shades["text"]), luminance(shades["bg"])))
                    self.assertGreaterEqual((high + 0.05) / (low + 0.05), 4.5)
                    self.assertEqual(luminance(shades["text"]) > luminance(shades["bg"]), dark)

    def test_pomodoro_progress_modes(self):
        for mode, focus, rest in (("increase", 20, 20), ("decrease", 40, 40), ("earn_rest", 20, 40)):
            self.assertEqual(progress_value("focus", 40, 60, mode), focus)
            self.assertEqual(progress_value("break", 40, 60, mode), rest)
        self.assertEqual(progress_value("focus", 0, 1500, "earn_rest"), 1500)
        self.assertEqual(progress_value("break", 300, 300, "earn_rest"), 300)
        self.assertEqual(progress_value("break", 0, 300, "earn_rest"), 0)

    def test_current_period_highlights_empty_slot_and_merged_course(self):
        monday = date(2030, 1, 7)
        periods = [("08:15", "09:00"), ("09:10", "09:55")]
        term = {"periods": periods}
        colors = theme_colors("blue", False)
        shade = blend(colors["alt"], CURRENT_PERIOD_COLOR, 0.28)
        for courses in ([], [dict(id="course-id", weekday=0, first_period=1, last_period=2,
                                  teacher="", room="", name="课程", weeks=[1])]):
            current = render_week(term, courses, monday, 1, colors, today=monday, clock=time(9, 10))
            self.assertEqual(current.count(shade), 2)
        self.assertIn('href="course:course-id"', current)
        self.assertIn(f'rowspan="2" bgcolor="{shade}"', current)
        self.assertIsNone(active_period(periods, time(9)))
        self.assertIsNone(active_period(periods, time(9, 55)))
        self.assertEqual(active_period(periods, time(9, 10)), 2)
        last_week = render_week(term, [], monday, 1, colors, today=monday + timedelta(days=7), clock=time(9, 10))
        self.assertNotIn(shade, last_week)

    def test_overnight_focus_and_break_exact_minutes(self):
        today = date(2030, 1, 8)
        tomorrow = today + timedelta(days=1)
        for minute, duration, first, second in ((50, 25, 10, 15), (58, 5, 2, 3)):
            started = datetime(2030, 1, 8, 23, minute).timestamp()
            actual = split_elapsed(started, duration * 60)
            self.assertEqual(actual, {today: first * 60_000, tomorrow: second * 60_000})
        self.assertEqual(end_time_display(datetime(2030, 1, 9, 0, 15), today), "01-09 00:15:00")

    def test_pomodoro_pause_and_elapsed_share_a_persisted_update(self):
        today = date(2030, 1, 8)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "schedule.sqlite3"
            store = Store(path)
            try:
                store.save_pomodoro_progress([("focus", {today: 600_000})], "focus", 900)
            finally:
                store.db.close()
            reopened = Store(path)
            try:
                phase, remaining = reopened.pomodoro_pause()
                timer = PomodoroTimer(phase=phase, paused=remaining)
                timer.toggle(1000, 1500)
                self.assertEqual(timer.deadline, 1900)
                reopened.save_pomodoro_progress([], phase, None)
                self.assertIsNone(reopened.pomodoro_pause())
                self.assertEqual(reopened.pomodoro_totals(today), {"focus": 600_000})
            finally:
                reopened.db.close()

    def test_elapsed_totals_persist_and_partial_round_spans_midnight(self):
        day = date(2030, 1, 8)
        start = datetime(2030, 1, 8, 18).timestamp()
        midnight = datetime(2030, 1, 9).timestamp()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "schedule.sqlite3"
            store = Store(path)
            store.add_pomodoro_time("focus", split_elapsed(start, 25 * 60))
            store.add_pomodoro_time("break", split_elapsed(start + 25 * 60, 5 * 60))
            store.add_pomodoro_time("focus", split_elapsed(start + 30 * 60, 3 * 60 + 25))
            self.assertEqual(store.pomodoro_totals(day), {"focus": 1_705_000, "break": 300_000})
            store.add_pomodoro_time("focus", split_elapsed(midnight - 0.25, 0.75))
            store.db.close()
            reopened = Store(path)
            try:
                self.assertEqual(reopened.pomodoro_totals(day)["focus"], 1_705_250)
                self.assertEqual(reopened.pomodoro_totals(day + timedelta(days=1)), {"focus": 500})
            finally:
                reopened.db.close()

    def test_pomodoro_pause_resume_and_single_completion(self):
        timer = PomodoroTimer()
        timer.toggle(10, 60)
        timer.toggle(40.5, 60)
        self.assertEqual(timer.remaining(900, 60), 30)
        timer.toggle(900, 60)
        self.assertIsNone(timer.advance(929.49))
        self.assertEqual(timer.advance(929.5), "focus")
        self.assertEqual(timer.phase, "break")
        self.assertIsNone(timer.advance(1000))
        timer.toggle(1000, 15)
        self.assertEqual(timer.advance(1015), "break")
        self.assertEqual(timer.phase, "focus")

    def test_week_grid_filters_week_and_preserves_spans_and_dates(self):
        term = {"periods": [("08:15", "09:00"), ("09:10", "09:55")]}
        course = {"weekday": 0, "first_period": 1, "last_period": 2, "teacher": "老师", "room": "A101"}
        courses = [dict(course, name="<课程甲>", weeks=[3]), dict(course, name="课程乙", weeks=[4])]
        colors = theme_colors("blue", False)
        grid = render_week(term, courses, date(2026, 11, 30), 3, colors)
        self.assertIn("&lt;课程甲&gt;", grid)
        self.assertNotIn("课程乙", grid)
        self.assertIn('rowspan="2"', grid)
        self.assertIn("11-30", grid)
        self.assertIn("12-06", grid)
        self.assertNotIn("课程甲", render_week(term, courses, date(2026, 11, 30), None, colors))

    def test_week_grid_handles_legacy_daily_courses(self):
        courses = [dict(weekday=0, start="08:15", end="09:00", name="旧课程", room="A101")]
        grid = render_week(None, courses, date(2026, 11, 30), None, theme_colors("blue", True))
        self.assertIn("旧课程", grid)
        self.assertIn("08:15–09:00", grid)

    def test_today_highlight_advances_only_in_the_current_week(self):
        monday = date(2030, 1, 7)
        colors = theme_colors("blue", True)
        today_bg = blend(colors["alt"], colors["accent"], 0.18)
        term = {"periods": [("08:15", "09:00"), ("09:10", "09:55")]}
        for mode in (None, term):
            current = render_week(mode, [], monday, 1, colors, today=monday, default_periods=term["periods"][:1])
            self.assertIn("01-07 · 今天", current)
            self.assertEqual(current.count(today_bg), 2 if mode else 1)
            rolled = render_week(mode, [], monday, 1, colors, today=monday + timedelta(days=1))
            self.assertIn("01-08 · 今天", rolled)
            self.assertNotIn("01-07 · 今天", rolled)
            old = render_week(mode, [], monday, 1, colors, today=monday + timedelta(weeks=1))
            self.assertNotIn(" · 今天", old)
            self.assertNotIn(today_bg, old)
