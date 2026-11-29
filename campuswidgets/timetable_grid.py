from collections import defaultdict
from datetime import timedelta
from html import escape
from itertools import groupby

from .theme_engine import theme_colors
from .markdown_timetable import DAYS


def week_ranges(weeks):
    ranges = []
    for _, items in groupby(enumerate(weeks), key=lambda pair: pair[1] - pair[0]):
        group = [week for _, week in items]
        ranges.append(str(group[0]) if len(group) == 1 else f"{group[0]}–{group[-1]}")
    return "、".join(ranges)


def render_timetable(term, courses, colors=None, *, monday=None):
    colors = colors or theme_colors("blue", False)
    groups = defaultdict(list)
    for course in courses:
        groups[course["weekday"], course["first_period"], course["last_period"]].append(course)
    cells = defaultdict(list)
    for (day, first, last), group in sorted(groups.items()):
        overlaps = any(other_day == day and (other_first, other_last) != (first, last)
                       and other_first <= last and first <= other_last for other_day, other_first, other_last in groups)
        for course in group:
            info = " · ".join(filter(None, (course["teacher"], course["room"])))
            periods = f' · 第 {first}–{last} 节' if overlaps and first != last else ""
            cells[day, first].append((first if overlaps else last,
                                      f'<b>{escape(course["name"])}</b><br>{escape(info)}<br>'
                                      f'第 {week_ranges(course["weeks"])} 周{periods}'))
    hidden = set()
    header = "".join(f"<th>{day}</th>" if monday is None else
                     f"<th>{day}<br>{monday + timedelta(days=index):%m-%d}</th>"
                     for index, day in enumerate(DAYS))
    rows = [f"<tr><th>节次 / 周次</th>{header}</tr>"]
    for period, (start, end) in enumerate(term["periods"], 1):
        row = [f"<th>第 {period} 节<br>{start}–{end}</th>"]
        for day in range(7):
            if (day, period) in hidden:
                continue
            entries = cells[day, period]
            if entries:
                last = entries[0][0]
                hidden.update((day, y) for y in range(period + 1, last + 1))
                content = "<br><br>".join(entry[1] for entry in entries)
                row.append(f'<td rowspan="{last - period + 1}" bgcolor="{colors["alt"]}">{content}</td>')
            else:
                row.append("<td>&nbsp;</td>")
        rows.append("<tr>" + "".join(row) + "</tr>")
    return format_grid(rows, colors)


def render_week(term, courses, monday, week, colors):
    if term:
        return render_timetable(term, [row for row in courses if week in row["weeks"]], colors, monday=monday)
    days = [[] for _ in DAYS]
    for row in sorted(courses, key=lambda row: (row["start"], row["end"], row["name"])):
        days[row["weekday"]].append(
            f'<b>{escape(row["name"])}</b><br>{escape(row["start"])}–{escape(row["end"])}'
            f'<br>{escape(row.get("room", ""))}')
    rows = ["<tr>" + "".join(f"<th>{day}<br>{monday + timedelta(days=index):%m-%d}</th>"
                             for index, day in enumerate(DAYS)) + "</tr>",
            "<tr>" + "".join("<td valign='top'>" + ("<br><br>".join(items) or "&nbsp;") + "</td>"
                              for items in days) + "</tr>"]
    return format_grid(rows, colors)


def format_grid(rows, colors):
    return (f'<html><body style="color:{colors["text"]};background:{colors["bg"]}">'
            f'<table width="100%" border="1" cellspacing="0" cellpadding="5" style="border-color:{colors["border"]};">'
            + "".join(rows) + "</table></body></html>")
