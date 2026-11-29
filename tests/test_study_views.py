from datetime import date
import unittest

from campuswidgets.pomodoro import PomodoroTimer
from campuswidgets.theme_engine import theme_colors
from campuswidgets.timetable_grid import render_week


class StudyViewTests(unittest.TestCase):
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
