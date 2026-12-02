"""Adapt existing CampusWidgets data to the independent planning rules."""

from datetime import datetime, timedelta

from .adaptive_plan import Constraint, PlanTask
from .calendar_schedule import day_bounds, day_schedule, schedule_range
from .sleep_analysis import sleep_summary

POINT_MINUTES = {"exam": 90, "quiz": 30}


def planning_tasks(rows, reserved):
    parents = {row["parent_id"] for row in rows if row["parent_id"]}
    for row in rows:
        if row["completed_at"] or row["id"] in parents:
            continue
        minutes = row["estimate_minutes"] - reserved.get(row["id"], 0)
        if row["starts_at"] and row["due_at"]:
            start, end = (datetime.fromisoformat(row[key]) for key in ("starts_at", "due_at"))
            minutes -= max(0, int((end - start).total_seconds() // 60))
        if minutes > 0:
            due = row["deadline_at"] or row["due_at"]
            yield PlanTask(row["id"], row["title"], minutes, row["priority"],
                           datetime.fromisoformat(due) if due else None, bool(row["splittable"]),
                           "review" if row["exam_id"] else "study")


def options_from_history(store, day, target):
    first = day - timedelta(days=3)
    records = store.sleep.records(first=first, last=day)
    summary = sleep_summary(records, {}, first, day, target)
    # Today's short naps alone do not stand in for last night's sleep.
    days = [summary["daily"].get((day - timedelta(days=i)).isoformat(), {}) for i in range(4)]
    latest = days[0]
    if "start" not in latest:
        return "normal", "昨夜主睡眠记录不足，可按普通日程生成。"
    prior = [row["daily_sleep_seconds"] for row in days[1:] if "start" in row]
    gap = target - latest["daily_sleep_seconds"]
    fatigue = latest.get("fatigue")
    irregular = any(summary[key] is not None and summary[key] >= 3600 for key in ("bedtime_spread", "wake_spread"))
    recent_short = sum(total < target - 3600 for total in prior)
    reasons = [f"昨夜所在日已记录 {latest['daily_sleep_seconds']//60} 分钟，目标 {target//60} 分钟",
               f"前 3 日有主睡眠记录 {len(prior)} 天，其中比目标少逾 1 小时的有 {recent_short} 天"]
    if fatigue is not None:
        reasons.append(f"自评疲劳 {fatigue:g}/10")
    if irregular:
        reasons.append("近期入睡或起床时刻波动至少 1 小时")
    if (gap >= 7200 and (recent_short >= 1 or (fatigue is not None and fatigue >= 7))
            or fatigue is not None and fatigue >= 8 and recent_short >= 2):
        mode = "recovery"
    elif (gap >= 3600 or recent_short >= 2 or (fatigue is not None and fatigue >= 7)
          or irregular and gap >= 1800):
        mode = "lighter"
    else:
        mode = "normal"
    return mode, "；".join(reasons) + "。这是可调整的日程建议。"


def fixed_constraints(store, day, sleep_plan, *, extra=()):
    events = store.events()
    kinds = {row["id"]: row["kind"] for row in events}
    entries, dense = day_schedule(store, day, events=events, sleep_plan=sleep_plan)
    if dense:
        raise ValueError("重复事件过密，无法可靠判断当天的空闲时间。")
    now_end = day_bounds(day)[1]
    fixed = [Constraint(entry.title, entry.start, entry.end or (
        entry.start + timedelta(minutes=POINT_MINUTES.get(kinds.get(entry.id), 1))), reason={
            "course": "固定课程", "event": "固定事件（含兴趣、社交、娱乐、运动与用餐）",
            "sleep_actual": "已记录睡眠", "sleep_plan": "受保护的作息睡眠",
        }.get(entry.kind, "已有安排")) for entry in entries]
    day_start = day_bounds(day)[0]
    for row in store.todos.rows():
        if not row["starts_at"] or not row["due_at"] or row["completed_at"]:
            continue
        start, end = (datetime.fromisoformat(row[key]) for key in ("starts_at", "due_at"))
        if start < now_end and end > day_start:
            fixed.append(Constraint(row["title"], start, end, reason="已确认的备考时段"))
    return [*fixed, *extra]


def sleep_adjustments(store, day, wake_time, goal_minutes, prepare_minutes, commute_minutes, step_minutes, *, days=7):
    """Work backward from each morning's earliest fixed commitment, without writing settings."""
    first = day_bounds(day + timedelta(days=1))[0]
    last = first + timedelta(days=days)
    events = [row for row in store.events() if not row.get("completed")
              and (row["kind"] in ("quiz", "exam", "school") or row.get("planner_important"))]
    entries, dense = schedule_range(store, first, last, events=events)
    if dense:
        return [], "重要事件中存在密集重复，无法可靠给出作息建议。"
    lead = timedelta(minutes=prepare_minutes + commute_minutes)
    required = {}
    reasons = {}
    for entry in entries:
        morning = entry.start.date()
        if first <= entry.start < last and morning not in required:
            desired = entry.start - lead
            normal = datetime.combine(morning, wake_time)
            if desired < normal:
                required[morning] = int((normal - desired).total_seconds() // 60)
                reasons[morning] = entry.title
    shifts = {}
    for start_day, needed in required.items():
        for offset in range(0, (start_day - day).days):
            ahead = max(0, needed - offset * step_minutes)
            date_at = start_day - timedelta(days=offset)
            if ahead > shifts.get(date_at, (0, ""))[0]:
                shifts[date_at] = ahead, reasons[start_day]
    result = []
    for date_at, (shift, title) in sorted(shifts.items()):
        wake = datetime.combine(date_at, wake_time) - timedelta(minutes=shift)
        result.append((date_at, wake - timedelta(minutes=goal_minutes), wake, title))
    short_runway = any(shift > (start - day).days * step_minutes for start, shift in required.items())
    note = "距部分安排较近，按当前每日提前量可能不足以渐进到位。可提前准备或调整通勤安排。" if short_runway else ""
    return result, note
