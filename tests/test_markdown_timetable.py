import unittest

from campuswidgets.markdown_timetable import DAYS, parse_markdown


def row(*columns):
    return "|" + "|".join(columns) + "|"


class MarkdownTimetableTests(unittest.TestCase):
    def test_import_multiple_courses_with_parity_and_rooms(self):
        text = "\n".join((
            "# 测试课表",
            row("节次/周次", *DAYS),
            row(*(["---"] * 8)),
            row("第一节 8:15 - 9:00",
                "课A(CS101.01) (教师甲) (2 双6-16,房间甲,房间乙)<br>课B(EE150.02) (教师乙) (单1-3,校外（另行通知）)",
                "", "", "", "", "", ""),
            row("第二节 9:10 - 9:55", "", "", "", "", "", "", ""),
        ))
        periods, courses = parse_markdown(text)
        self.assertEqual(periods, [["08:15", "09:00"], ["09:10", "09:55"]])
        self.assertEqual([course["weeks"] for course in courses], [[2, 6, 8, 10, 12, 14, 16], [1, 3]])
        self.assertEqual([course["room"] for course in courses], ["房间甲,房间乙", "校外（另行通知）"])
        self.assertEqual(courses[0]["name"], "课A(CS101.01)")

    def test_invalid_cell_reports_its_day(self):
        text = "\n".join((row("节次/周次", *DAYS), row(*(["---"] * 8)),
                          row("第一节 8:15 - 9:00", "", "格式错误", "", "", "", "", "")))
        with self.assertRaisesRegex(ValueError, "星期二"):
            parse_markdown(text)
