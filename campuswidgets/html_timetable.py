import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from .markdown_timetable import DAYS, parse_cell
from .timetable import MAX_PERIODS, valid_periods


@dataclass
class Cell:
    rows: str
    columns: str
    text: list = field(default_factory=list)

    def content(self):
        return " ".join("".join(self.text).split())


@dataclass
class Table:
    id: str
    rows: list = field(default_factory=list)
    row: list | None = None
    cell: Cell | None = None


class TimetableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.tables = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "table":
            self.stack.append(Table(attributes.get("id", "")))
        elif self.stack:
            table = self.stack[-1]
            if tag == "tr":
                table.row = []
                table.rows.append(table.row)
                table.cell = None
            elif tag in ("td", "th") and table.row is not None:
                table.cell = Cell(attributes.get("rowspan", "1"), attributes.get("colspan", "1"))
                table.row.append(table.cell)
            elif tag == "br" and table.cell is not None:
                table.cell.text.append(" ")

    def handle_endtag(self, tag):
        if not self.stack:
            return
        table = self.stack[-1]
        if tag == "table":
            self.tables.append(self.stack.pop())
        elif tag in ("td", "th", "tr"):
            table.cell = None
            if tag == "tr":
                table.row = None

    def handle_data(self, data):
        if self.stack and self.stack[-1].cell is not None:
            self.stack[-1].cell.text.append(data)


def parse_html(text):
    parser = TimetableParser()
    parser.feed(text)
    parser.close()
    table = next((table for table in parser.tables if table.id == "manualArrangeCourseTable"), None)
    if table is None:
        table = next((table for table in parser.tables if table.rows
                      and [cell.content().replace(" ", "") for cell in table.rows[0]] == ["节次/周次", *DAYS]), None)
    if (table is None or not 2 <= len(table.rows) <= MAX_PERIODS + 1
            or [cell.content().replace(" ", "") for cell in table.rows[0]] != ["节次/周次", *DAYS]):
        raise ValueError("找不到有效的「节次/周次、星期一至星期日」HTML 课表。")

    periods, courses, occupied = [], [], set()
    for row_number, row in enumerate(table.rows[1:], 1):
        column = 0
        for cell in row:
            while (row_number, column) in occupied:
                column += 1
            try:
                rows, columns = int(cell.rows), int(cell.columns)
            except (TypeError, ValueError) as error:
                raise ValueError(f"第 {row_number} 节的合并单元格无效。") from error
            last_row = row_number + rows - 1
            if rows < 1 or columns < 1 or column + columns > 8 or last_row >= len(table.rows):
                raise ValueError(f"第 {row_number} 节的合并单元格超出课表范围。")
            block = {(y, x) for y in range(row_number, last_row + 1) for x in range(column, column + columns)}
            if occupied & block:
                raise ValueError(f"第 {row_number} 节的合并单元格互相重叠。")
            occupied.update(block)
            if column == 0:
                times = re.fullmatch(r"第.+?节\s*(\d{1,2}:\d{2})\s*[-–—~～]\s*(\d{1,2}:\d{2})", cell.content())
                if rows != 1 or columns != 1 or times is None:
                    raise ValueError(f"第 {row_number} 节的起止时间无效。")
                periods.append([clock.zfill(5) for clock in times.groups()])
            else:
                try:
                    entries = parse_cell(cell.content())
                except ValueError as error:
                    raise ValueError(f"第 {row_number} 节（{DAYS[column - 1]}）：{error}") from error
                for weekday in range(column - 1, column + columns - 1):
                    courses.extend(dict(entry, weekday=weekday, first_period=row_number, last_period=last_row)
                                   for entry in entries)
            column += columns
        if any((row_number, x) not in occupied for x in range(8)):
            raise ValueError(f"第 {row_number} 节的星期列不完整。")
    return valid_periods(periods), courses


def read_html(path):
    path = Path(path)
    periods, courses = parse_html(path.read_text(encoding="utf-8-sig"))
    weeks = max((max(course["weeks"]) for course in courses), default=1)
    return dict(name=path.stem, periods=periods, week_count=weeks), courses
