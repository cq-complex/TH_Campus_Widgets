from collections import defaultdict
from datetime import date, time, timedelta
from html import escape
from itertools import groupby

from .theme_engine import blend, theme_colors
from .markdown_timetable import DAYS

CURRENT_PERIOD_COLOR = "#e3a23b"


def in_period(clock, start, end):
    return time.fromisoformat(start) <= clock < time.fromisoformat(end)


def active_period(periods, clock):
    return next((number for number, (start, end) in enumerate(periods, 1)
                 if in_period(clock, start, end)), None)


def current_period_background(colors):
    return f' bgcolor="{blend(colors["alt"], CURRENT_PERIOD_COLOR, 0.28)}"'


def course_link(course, content, colors):
    identifier = course.get("id")
    if not identifier:
        return content
    return (f'<a href="course:{escape(identifier, quote=True)}" '
            f'style="text-decoration:none;color:{colors["text"]}">{content}</a>')


def week_ranges(weeks):
    ranges = []
    for _, items in groupby(enumerate(weeks), key=lambda pair: pair[1] - pair[0]):
        group = [week for _, week in items]
        ranges.append(str(group[0]) if len(group) == 1 else f"{group[0]}–{group[-1]}")
    return "、".join(ranges)


def weekday_headers(monday, today_column, colors):
    headers = []
    for index, weekday in enumerate(DAYS):
        current = index == today_column
        label = weekday if monday is None else f"{weekday}<br>{monday + timedelta(days=index):%m-%d}"
        if current:
            highlight = blend(colors["alt"], colors["accent"], 0.35)
            headers.append(f'<th bgcolor="{highlight}">{label} · 今天</th>')
        else:
            headers.append(f"<th>{label}</th>")
    return "".join(headers)


def day_background(day, today_column, colors, default=""):
    shade = blend(colors["alt"], colors["accent"], 0.18) if day == today_column else default
    return f' bgcolor="{shade}"' if shade else ""


def render_timetable(term, courses, colors=None, *, monday=None, today_column=None, current_period=None):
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
            content = (f'<b>{escape(course["name"])}</b><br>{escape(info)}<br>'
                       f'第 {week_ranges(course["weeks"])} 周{periods}')
            cells[day, first].append((first if overlaps else last,
                                      course_link(course, content, colors) if monday is not None else content))
    hidden = set()
    header = weekday_headers(monday, today_column, colors)
    rows = [f"<tr><th>节次 / 周次</th>{header}</tr>"]
    for period, (start, end) in enumerate(term["periods"], 1):
        timing = current_period_background(colors) if period == current_period else ""
        row = [f"<th{timing}>第 {period} 节<br>{start}–{end}</th>"]
        for day in range(7):
            if (day, period) in hidden:
                continue
            entries = cells[day, period]
            if entries:
                last = entries[0][0]
                hidden.update((day, y) for y in range(period + 1, last + 1))
                content = "<br><br>".join(entry[1] for entry in entries)
                active = day == today_column and current_period is not None and period <= current_period <= last
                background = current_period_background(colors) if active else day_background(
                    day, today_column, colors, colors["alt"])
                row.append(f'<td rowspan="{last - period + 1}"{background}>{content}</td>')
            else:
                background = timing if day == today_column and timing else day_background(day, today_column, colors)
                row.append(f"<td{background}>&nbsp;</td>")
        rows.append("<tr>" + "".join(row) + "</tr>")
    return format_grid(rows, colors)


def render_week(term, courses, monday, week, colors, *, today=None, clock=None, default_periods=()):
    offset = ((today or date.today()) - monday).days
    today_column = offset if 0 <= offset < len(DAYS) else None
    clock = clock if today_column is not None else None
    if term:
        current = active_period(term["periods"], clock) if clock is not None else None
        return render_timetable(term, [row for row in courses if week in row["weeks"]], colors,
                                monday=monday, today_column=today_column, current_period=current)
    by_slot = {tuple(period): defaultdict(list) for period in default_periods}
    for course in sorted(courses, key=lambda row: (row["name"], row.get("id", ""))):
        slot = course["start"], course["end"]
        details = " · ".join(filter(None, (course.get("room"), course.get("teacher"))))
        content = f'<b>{escape(course["name"])}</b><br>{escape(details)}'
        by_slot.setdefault(slot, defaultdict(list))[course["weekday"]].append(course_link(course, content, colors))
    rows = ["<tr><th>时间</th>" + weekday_headers(monday, today_column, colors) + "</tr>"]
    for (start, end), days in sorted(by_slot.items()):
        timing = current_period_background(colors) if clock is not None and in_period(clock, start, end) else ""
        cells = [f"<th{timing}>{start}–{end}</th>"]
        for day in range(len(DAYS)):
            background = timing if day == today_column and timing else day_background(day, today_column, colors)
            content = "<br><br>".join(days.get(day, ())) or "&nbsp;"
            cells.append(f"<td{background}>{content}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return format_grid(rows, colors)


def format_grid(rows, colors):
    return (f'<html><body style="color:{colors["text"]};background:{colors["bg"]}">'
            f'<table width="100%" border="1" cellspacing="0" cellpadding="5" style="border-color:{colors["border"]};">'
            + "".join(rows) + "</table></body></html>")
