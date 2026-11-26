import unittest

from campuswidgets.html_timetable import DAYS, parse_html
from campuswidgets.timetable_grid import render_timetable


class HtmlTimetableTests(unittest.TestCase):
    def test_merged_cells_preserve_days_and_periods(self):
        headings = "".join(f"<th>{label}</th>" for label in ("节次/周次", *DAYS))
        text = f"""
        <table><tr><td>其他表格</td></tr></table>
        <table id="manualArrangeCourseTable"><tr>{headings}</tr>
        <tr><td>第一节<br>8:15 - 9:00</td><td></td>
            <td rowspan="2">示例课(A101) (甲)<br>(1-3,图书馆)</td><td colspan="5"></td></tr>
        <tr><td>第二节<br>9:10 - 9:55</td><td></td>
            <td>第二门(B102) (乙)<br>(双2-4,教室)</td><td colspan="4"></td></tr></table>
        """
        periods, courses = parse_html(text)
        self.assertEqual([(r["weekday"], r["first_period"], r["last_period"]) for r in courses],
                         [(1, 1, 2), (2, 2, 2)])
        self.assertEqual(courses[1]["weeks"], [2, 4])
        grid = render_timetable({"periods": periods}, courses)
        self.assertIn('rowspan="2"', grid)
        self.assertIn("第 1–3 周", grid)
