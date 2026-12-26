"""Dated views of the existing timetable and events."""

from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta

from .event_options import KINDS, next_occurrence
from .attendance import ATTENDANCE, DEFAULT_ATTENDANCE
from .course_catalog import COURSE_TYPES, DEFAULT_COURSE_TYPE
from .timetable import week_number
from .quota import quota_percent

MAX_DAY_ENTRIES_PER_EVENT = 250


@dataclass(frozen=True)
class ScheduleEntry:
    id: str
    title: str
    kind: str
    start: datetime
    end: datetime | None
    detail: str = ""
    term_id: str | None = None
    attendance: str | None = None
    room: str = ""


def day_bounds(day):
    start = datetime.combine(day, time.min)
    return start, start + timedelta(days=1)


def event_occurrences(event, start, end, *, starts_only=False):
    current = datetime.fromisoformat(event["due"])
    duration = datetime.fromisoformat(event["end"]) - current if event.get("end") else None
    rule = event.get("repeat")
    # A saved recurring event keeps the original anchor as it advances.
    anchor = datetime.fromisoformat(event.get("repeat_anchor", event["due"])) if rule else current
    earliest = start if starts_only else start - min(duration or timedelta(), start - datetime.min)
    occurrence = anchor
    if rule and occurrence < earliest:
        occurrence = next_occurrence(anchor, earliest - timedelta(microseconds=1), rule)
    count = 0
    while occurrence is not None and occurrence < end:
        finish = occurrence + min(duration, datetime.max - occurrence) if duration else None
        if occurrence >= start or (not starts_only and finish is not None and finish > start):
            if count > MAX_DAY_ENTRIES_PER_EVENT:
                break
            details = [KINDS.get(event.get("kind"), "事件")]
            if event.get("location"):
                details.append("地点 · " + event["location"])
            if event.get("url"):
                details.append("链接 · " + event["url"])
            yield ScheduleEntry(event["id"], event["name"], "event", occurrence, finish, "\n".join(details))
            count += 1
        occurrence = next_occurrence(anchor, occurrence, rule) if rule else None


def day_schedule(store, day, *, terms=None, events=None, include_study=False, sleep_plan=None):
    start, end = day_bounds(day)
    return schedule_range(store, start, end, terms=terms, events=events, include_study=include_study, sleep_plan=sleep_plan)


def quota_entries(windows, start, end):
    for window in windows:
        if window.reset is not None and not window.not_started and start <= window.reset < end:
            yield ScheduleEntry(f"quota:{window.label}", f"额度重置 · {window.label}", "quota", window.reset, None,
                                f"{getattr(window, 'provider', 'Codex')} · 最近查询剩余 {quota_percent(window.remaining)}（{window.status_label}）")


def schedule_range(store, start, end, *, terms=None, events=None, include_study=False, sleep_plan=None,
                   quota_windows=(), include_departures=False, include_campus=True):
    """Read the exact visible interval, including courses on either side of midnight."""
    if include_campus:
        terms = store.timetable.terms() if terms is None else terms
        events = store.events() if events is None else events
    else:
        events = ()
    entries = list(quota_entries(quota_windows, start, end))
    day = start.date()
    while include_campus and datetime.combine(day, time.min) < end:
        entries.extend(entry for entry in course_entries(store, day, terms)
                       if entry.start < end and entry.end > start)
        day += timedelta(days=1)
    dense = []
    course_slots = {(item.id, item.start.date()): i for i, item in enumerate(entries) if item.kind == "course"}
    for event in events:
        if include_departures and event.get("travel_minutes"):
            travel = timedelta(minutes=event["travel_minutes"])
            for index, occurrence in enumerate(event_occurrences(event, start + travel, end + travel, starts_only=True)):
                if index >= MAX_DAY_ENTRIES_PER_EVENT:
                    if event["name"] not in dense:
                        dense.append(event["name"])
                    break
                departure = occurrence.start - travel
                detail = (f"活动开始 · {occurrence.start:%m-%d %H:%M}\n预计路程 · {event['travel_minutes']} 分钟"
                          f"\n{occurrence.detail}")
                entries.append(replace(occurrence, kind="departure", title=f"出发 · {occurrence.title}",
                                       start=departure, end=None, detail=detail))
        link = event.get("submission_course_id") if event.get("kind") == "assignment" else None
        matches = [entries[i] for (key, _), i in course_slots.items() if key == link] if link else []
        first = min([start, *(item.start for item in matches)])
        last = max([end, *(item.end + timedelta(seconds=1) for item in matches)])
        found = list(event_occurrences(event, first, last))
        if len(found) > MAX_DAY_ENTRIES_PER_EVENT and event["name"] not in dense:
            dense.append(event["name"])
        for submission in found[:MAX_DAY_ENTRIES_PER_EVENT]:
            index = course_slots.get((link, submission.start.date()))
            course = entries[index] if index is not None else None
            if course and course.start <= submission.start <= (submission.end or submission.start) <= course.end:
                entries[index] = replace(course, title=f"{course.title} · 交作业：{submission.title}",
                                         detail=f"{course.detail}\n{submission.start:%H:%M} 交作业 · {submission.title}\n{submission.detail}")
            elif submission.start < end and (submission.end > start if submission.end else submission.start >= start):
                entries.append(submission)
    if include_study:
        for task in store.todos.rows():
            if task["starts_at"] and task["due_at"]:
                task_start = datetime.fromisoformat(task["starts_at"])
                task_end = datetime.fromisoformat(task["due_at"])
                if task_start < end and task_end > start:
                    detail = "已完成" if task["completed_at"] else "备考复习"
                    entries.append(ScheduleEntry(task["id"], task["title"], "todo", task_start, task_end, detail))
            elif task["deadline_at"] and not task["study_scope"]:
                due = datetime.fromisoformat(task["deadline_at"])
                if start <= due < end:
                    detail = "已完成" if task["completed_at"] else "待办截止"
                    entries.append(ScheduleEntry(task["id"], "待办 · " + task["title"], "todo", due, None, detail))
    if sleep_plan is not None:
        entries.extend(sleep_entries(store, start, end, *sleep_plan))
    return sorted(entries, key=lambda entry: (entry.start, entry.end or entry.start, entry.id)), dense


def sleep_entries(store, start, end, bedtime, wake_time):
    for key, row in store.sleep.overlapping(start, end).items():
        begin, finish = (datetime.fromisoformat(row[field]) for field in ("start", "end"))
        cursor = begin
        title = "实际短睡眠" if row["type"] == "short" else "实际长睡眠"
        gaps = [(datetime.fromisoformat(item["start"]), datetime.fromisoformat(item["end"]))
                for item in row.get("awakenings", [])]
        for before, after in (*gaps, (finish, finish)):
            if cursor < before and cursor < end and before > start:
                yield ScheduleEntry(key, title, "sleep_actual", cursor, before)
            cursor = after
    if bedtime is None or wake_time is None or bedtime == wake_time:
        return
    awake_day = start.date()
    while awake_day <= end.date() + timedelta(days=1):
        wake = datetime.combine(awake_day, wake_time)
        bed_day = awake_day if bedtime < wake_time else awake_day - timedelta(days=1)
        bed = datetime.combine(bed_day, bedtime)
        if wake > start and bed < end:
            yield ScheduleEntry(awake_day.isoformat(), "计划睡眠", "sleep_plan", bed, wake)
        awake_day += timedelta(days=1)


def course_entries(store, day, terms):
    active = [(term, week) for term in terms if (week := week_number(term, day)) is not None]
    courses = [course for term, week in active for course in store.timetable.day_courses(term, week, day.weekday())]
    if not active:
        courses = store.courses(day.weekday())
    return [
        ScheduleEntry(row["id"], row["name"], "course",
                      datetime.combine(day, time.fromisoformat(row["start"])),
                      datetime.combine(day, time.fromisoformat(row["end"])),
                      f"教室 · {row.get('room') or '未填写'}\n教师 · {row.get('teacher') or '未填写'}\n"
                      f"{ATTENDANCE[row.get('attendance', DEFAULT_ATTENDANCE)]} · "
                      f"{COURSE_TYPES[row.get('course_type', DEFAULT_COURSE_TYPE)]}",
                      row.get("term_id"), row.get("attendance"), row.get("room", ""))
        for row in courses
    ]


@dataclass(frozen=True)
class Lane:
    entry: ScheduleEntry
    start: datetime
    finish: datetime
    column: int
    total: int


def timeline_lanes(entries, start, end, minimum=timedelta(minutes=18), *, label_time=None):
    """Color overlapping groups using the first unoccupied column."""
    positioned = []
    group = []
    columns = []
    ordered = sorted(entries, key=lambda entry: max(entry.start, start))
    for entry in ordered:
        begins = max(entry.start, start)
        actual_end = entry.end or begins
        if label_time is None:
            occupied_end = max(actual_end, begins + minimum)
        else:
            occupied_end = actual_end if min(actual_end, end) - begins >= label_time else max(begins, actual_end) + label_time
        finishes = min(end, occupied_end)
        if begins >= finishes:
            continue
        if columns and begins >= max(columns):
            positioned.extend(Lane(*item, len(columns)) for item in group)
            group, columns = [], []
        for column, occupied_to in enumerate(columns):
            if occupied_to <= begins:
                columns[column] = finishes
                break
        else:
            column = len(columns)
            columns.append(finishes)
        group.append((entry, begins, finishes, column))
    positioned.extend(Lane(*item, len(columns)) for item in group)
    return positioned
