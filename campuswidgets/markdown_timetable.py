import re
from pathlib import Path

from .timetable import MAX_WEEKS, valid_periods


DAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
GROUP = re.compile(r"\(((?:[^()]|\([^()]*\))*)\)")


def parse_weeks(text):
    weeks = set()
    for token in re.sub(r"\s*[-–—~～]\s*", "-", text).split():
        match = re.fullmatch(r"([单双]?)(\d{1,2})(?:-(\d{1,2}))?", token)
        if not match:
            raise ValueError("无效的周次，请使用 1-3、单1-3 或 双6-16。")
        parity, start, end = match.groups()
        first, last = int(start), int(end or start)
        if not 1 <= first <= last <= MAX_WEEKS:
            raise ValueError("周次超出范围。")
        weeks.update(week for week in range(first, last + 1)
                     if not parity or week % 2 == (parity == "单"))
    if not weeks:
        raise ValueError("课程没有有效的上课周次。")
    return sorted(weeks)


def parse_cell(cell):
    cell = re.sub(r"<br\s*/?>", " ", cell, flags=re.IGNORECASE)
    groups = list(GROUP.finditer(cell))
    cursor = 0
    result = []
    for index, code in enumerate(groups[:-2]):
        if code.start() < cursor or not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*\d[A-Za-z0-9._-]*", code[1]):
            continue
        teacher, schedule = groups[index + 1:index + 3]
        if cell[code.end():teacher.start()].strip() or cell[teacher.end():schedule.start()].strip():
            continue
        details = re.split(r"[,，]", schedule[1], maxsplit=1)
        if len(details) != 2:
            continue
        name = cell[cursor:code.start()].strip()
        if not name:
            raise ValueError("课程名称为空。")
        result.append(dict(name=f"{name}({code[1]})", teacher=teacher[1].strip(),
                           weeks=parse_weeks(details[0]), room=details[1].strip()))
        cursor = schedule.end()
    if cell[cursor:].strip():
        raise ValueError("无法识别课程，请检查「课程名称(课程代码) (教师) (周次,教室)」格式。")
    return result


def cells(line):
    line = line.strip().removeprefix("|")
    if not line.endswith(r"\|"):
        line = line.removesuffix("|")
    return [part.strip().replace(r"\|", "|") for part in re.split(r"(?<!\\)\|", line)]


def parse_markdown(text):
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if cells(line) == ["节次/周次", *DAYS]:
            break
    else:
        raise ValueError("找不到以「节次/周次、星期一至星期日」为表头的课表。")
    if index + 1 >= len(lines):
        raise ValueError("课表缺少分隔行。")
    separator = cells(lines[index + 1])
    if len(separator) != 8 or any(not re.fullmatch(r":?-{3,}:?", part) for part in separator):
        raise ValueError("课表的 Markdown 分隔行无效。")
    periods, courses = [], []
    for line_number, line in enumerate(lines[index + 2:], start=index + 3):
        if "|" not in line:
            break
        row = cells(line)
        times = re.fullmatch(r"第.+?节\s+(\d{1,2}:\d{2})\s*[-–—~～]\s*(\d{1,2}:\d{2})", row[0])
        if len(row) != 8 or not times:
            raise ValueError(f"第 {line_number} 行的节次或列数无效。")
        periods.append([clock.zfill(5) for clock in times.groups()])
        for weekday, cell in enumerate(row[1:]):
            try:
                for course in parse_cell(cell):
                    courses.append(dict(course, weekday=weekday, first_period=len(periods), last_period=len(periods)))
            except ValueError as error:
                raise ValueError(f"第 {line_number} 行（{DAYS[weekday]}）：{error}") from error
    return valid_periods(periods), courses


def read_markdown(path):
    path = Path(path)
    periods, courses = parse_markdown(path.read_text(encoding="utf-8-sig"))
    week_count = max((max(course["weeks"]) for course in courses), default=1)
    return dict(name=path.stem, periods=periods, week_count=week_count), courses
