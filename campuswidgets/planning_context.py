"""Adapt existing CampusWidgets data to the independent planning rules."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from .adaptive_plan import ASSIGNMENT_PREFIX, Constraint, PlanBlock, PlanTask
from .calendar_schedule import MAX_DAY_ENTRIES_PER_EVENT, event_occurrences, course_entries, day_bounds, day_schedule, schedule_range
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


def assignment_tasks(events, focused, reserved):
    for event in events:
        if event["kind"] != "assignment" or event.get("completed"):
            continue
        key = f"{ASSIGNMENT_PREFIX}{event['id']}@{event['due']}"
        minutes = max(0, event.get("assignment_minutes", 25) - focused.get(key, 0)) - reserved.get(key, 0)
        if minutes > 0:
            yield PlanTask(key, f"作业 · {event['name']}", minutes, 1, datetime.fromisoformat(event["due"]))


@dataclass(frozen=True)
class SleepPlanning:
    strategy: str
    reason: str
    shortfall: int = 0
    severe: bool = False
    nap_minutes: int = 0


def sleep_planning(store, day, target):
    first = day - timedelta(days=3)
    records = store.sleep.records(first=first, last=day)
    summary = sleep_summary(records, {}, first, day, target)
    # Today's short naps alone do not stand in for last night's sleep.
    days = [summary["daily"].get((day - timedelta(days=i)).isoformat(), {}) for i in range(4)]
    latest = days[0]
    if "start" not in latest:
        return SleepPlanning("normal", "昨夜主睡眠记录不足，可按普通日程生成。")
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
    severe = gap >= 3 * 3600 or (gap >= 2 * 3600 and (recent_short >= 1 or (fatigue or 0) >= 7))
    return SleepPlanning(mode, "；".join(reasons) + "。这是可调整的日程建议。", gap, severe,
                         latest.get("nap_seconds", 0) // 60)


def options_from_history(store, day, target):
    assessment = sleep_planning(store, day, target)
    return assessment.strategy, assessment.reason


def recovery_advice(store, day, now, assessment, bedtime):
    if day < now.date() or assessment.shortfall < 3600:
        return "", None
    early = [entry for entry in course_entries(store, day, store.timetable.terms())
             if entry.start > now and entry.start.time() < time(10)]
    optional = [entry for entry in early if entry.attendance == "optional"]
    recommended = [entry for entry in early if entry.attendance in ("recommended", None)]
    candidates = optional or (recommended if assessment.severe else [])
    candidate = min(candidates, key=lambda entry: entry.start, default=None)
    note = ""
    if candidate is not None:
        check = ("可能签到，只有确认当天无签到、测验或其他必要安排后，才考虑请假或补学。"
                 if candidate not in optional else "如已确认无需到场，可考虑休息，并补看课程内容。")
        note = f"{candidate.start:%H:%M}「{candidate.title}」{check}课表和该时段仍保留。"
    if not note and any(entry.attendance == "required" for entry in early):
        note = "早晨的必须到课课程继续保留，可考虑课后找合适空档短睡。"
    first = datetime.combine(day, time(12, 30))
    last = datetime.combine(day, time(15))
    # Keep early-afternoon naps well away from planned nighttime sleep.
    night = datetime.combine(day, bedtime)
    if bedtime < time(6):
        night += timedelta(days=1)
    last = min(last, night - timedelta(hours=6))
    window = (first, last) if assessment.nap_minutes < 20 and last - max(first, now) >= timedelta(minutes=20) else None
    return note, window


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
    for index, entry in enumerate(entries):
        if entry.kind != "course" or "交作业：" in entry.title:
            continue
        if any(other.kind == "event" and kinds.get(other.id) in ("exam", "quiz")
               and other.start < entry.end and (other.end or other.start + timedelta(minutes=1)) > entry.start
               for other in entries):
            continue
        attendance = entry.attendance or "recommended"
        if attendance in ("optional", "recommended"):
            label = "按需到课" if attendance == "optional" else "建议到课"
            fixed[index] = Constraint(entry.title, entry.start, entry.end, reason=label)
    day_start = day_bounds(day)[0]
    for event in events:
        travel = timedelta(minutes=event.get("travel_minutes", 0))
        if not travel or event.get("completed"):
            continue
        for index, occurrence in enumerate(event_occurrences(event, day_start, now_end + travel)):
            if index >= MAX_DAY_ENTRIES_PER_EVENT:
                raise ValueError("重复活动过密，无法可靠预留路程。")
            departure = occurrence.start - travel
            if departure < now_end and occurrence.start > day_start:
                fixed.append(Constraint(f"前往 · {event['name']}", departure, occurrence.start, reason="活动路程"))
    for row in store.todos.rows():
        if not row["starts_at"] or not row["due_at"] or row["completed_at"]:
            continue
        start, end = (datetime.fromisoformat(row[key]) for key in ("starts_at", "due_at"))
        if start < now_end and end > day_start:
            fixed.append(Constraint(row["title"], start, end, reason="已确认的备考时段"))
    return [*fixed, *extra]


def evening_blocks(day, bedtime, routine):
    """Intersect the evening routine with the requested calendar day."""
    start, end = day_bounds(day)
    for night in (day, day + timedelta(days=1)):
        bed = datetime.combine(night, bedtime)
        adjusted = next(((target, title) for _, target, _, title in routine
                         if bed - timedelta(hours=12) <= target <= bed), None)
        blocks = []
        if adjusted:
            target, title = adjusted
            if target < bed:
                blocks.append(PlanBlock("提前卧床", "rest", target, bed, reason=title))
            bed = target
        blocks.append(PlanBlock("睡前准备", "rest", bed - timedelta(hours=1), bed,
                                reason="睡前一小时可调暗灯光，洗漱、阅读或安静放松（NHLBI）。"))
        for block in blocks:
            left, right = max(start, block.start), min(end, block.end)
            if left < right:
                yield PlanBlock(block.title, block.kind, left, right, reason=block.reason)


def sleep_adjustments(store, day, wake_time, goal_minutes, prepare_minutes, commute_minutes, step_minutes, *, days=7):
    """Work backward from each morning's earliest fixed commitment, without writing settings."""
    first = day_bounds(day + timedelta(days=1))[0]
    last = first + timedelta(days=days)
    events = [row for row in store.events() if not row.get("completed")
              and (row["kind"] in ("quiz", "exam", "school") or row.get("planner_important"))]
    entries, dense = schedule_range(store, first, last, events=events)
    if dense:
        return [], "重要事件中存在密集重复，无法可靠给出作息建议。"
    travel = {row["id"]: row.get("travel_minutes") for row in events}
    required = {}
    reasons = {}
    for entry in entries:
        morning = entry.start.date()
        if first <= entry.start < last:
            journey = travel.get(entry.id)
            desired = entry.start - timedelta(minutes=prepare_minutes + (commute_minutes if journey is None else journey))
            normal = datetime.combine(morning, wake_time)
            if desired < normal - timedelta(minutes=required.get(morning, 0)):
                required[morning] = int((normal - desired).total_seconds() // 60)
                reasons[morning] = entry.title
    shifts = {}
    for start_day, needed in required.items():
        for offset in range(0, (start_day - day).days):
            ahead = max(0, needed - offset * step_minutes)
            date_at = start_day - timedelta(days=offset)
            if ahead > shifts.get(date_at, (0, ""))[0]:
                shifts[date_at] = ahead, reasons[start_day]
    # Offer additional time in bed before a run of at least three early mornings.
    reserve = set()
    for morning in sorted(required):
        if (required.get(morning - timedelta(days=1), 0) < 30
                and all(required.get(morning + timedelta(days=i), 0) >= 30 for i in range(3))):
            reserve.update(morning - timedelta(days=i) for i in range(0, 4)
                           if morning - timedelta(days=i) > day)
    result = []
    for morning in reserve:
        shifts.setdefault(morning, (0, "连续早起前准备"))
    for date_at, (shift, title) in sorted(shifts.items()):
        wake = datetime.combine(date_at, wake_time) - timedelta(minutes=shift)
        extra = 30 if date_at in reserve else 0
        if extra:
            title += " · 睡眠储备（提前留出 30 分钟卧床机会）"
        result.append((date_at, wake - timedelta(minutes=goal_minutes + extra), wake, title))
    short_runway = any(shift > (start - day).days * step_minutes for start, shift in required.items())
    note = "距部分安排较近，按当前每日提前量可能不足以渐进到位。可提前准备或调整通勤安排。" if short_runway else ""
    return result, note
