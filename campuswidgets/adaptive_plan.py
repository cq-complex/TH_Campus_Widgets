"""Offline planning rules and scheduling contracts shared by CampusWidgets features."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from .calendar_schedule import day_bounds, day_schedule, schedule_range
from .sleep_analysis import sleep_summary

STRATEGIES = {"normal": "常规安排", "lighter": "适度减负", "recovery": "优先恢复"}
BLOCK_KINDS = {"study": "学习", "review": "复习", "meal": "用餐", "rest": "休息", "other": "生活"}
POINT_MINUTES = {"exam": 90, "quiz": 30}


@dataclass(frozen=True)
class Constraint:
    title: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class PlanBlock:
    title: str
    kind: str
    start: datetime
    end: datetime
    task_id: str | None = None

    @property
    def minutes(self):
        return int((self.end - self.start).total_seconds() // 60)


@dataclass(frozen=True)
class PlanningOptions:
    opens: time = time(8)
    closes: time = time(22)
    focus_minutes: int = 25
    break_minutes: int = 5
    study_budget: int = 240
    meals: bool = True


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


def overlapping(start, end, other_start, other_end):
    return start < other_end and other_start < end


def free_slots(start, end, constraints):
    cursor = start
    for block in sorted(constraints, key=lambda block: block.start):
        left, right = max(start, block.start), min(end, block.end)
        if right <= cursor or left >= end:
            continue
        if left > cursor:
            yield cursor, left
        cursor = max(cursor, right)
    if cursor < end:
        yield cursor, end


def task_minutes(row, reserved=0):
    estimate = row.get("estimate_minutes") or 0
    if row.get("starts_at") and row.get("due_at"):
        fixed = (datetime.fromisoformat(row["due_at"]) - datetime.fromisoformat(row["starts_at"])).total_seconds() // 60
        estimate -= max(0, int(fixed))
    return max(0, estimate - reserved)


def build_plan(day, now, options, strategy, tasks, constraints, *, reserved=None, suggestions=()):
    """Providers may supply fixed constraints or PlanBlock suggestions (e.g. meal planning)."""
    start = max(datetime.combine(day, options.opens), now.replace(second=0, microsecond=0)
                + timedelta(minutes=bool(now.second or now.microsecond)))
    end = datetime.combine(day, options.closes)
    if options.closes <= options.opens:
        raise ValueError("可用时间结束须晚于开始。")
    budget_factor, focus_factor, minimum_break = {
        "normal": (1, 1, 5), "lighter": (.75, .8, 8), "recovery": (.5, .6, 12)
    }[strategy]
    budget = int(options.study_budget * budget_factor)
    focus = max(5, int(options.focus_minutes * focus_factor))
    rest = timedelta(minutes=max(options.break_minutes, minimum_break))
    constraints = list(constraints)
    blocks = []
    reserved = reserved or {}
    for candidate in suggestions:
        if start <= candidate.start < candidate.end <= end and not any(
                overlapping(candidate.start, candidate.end, block.start, block.end) for block in constraints):
            blocks.append(candidate)
            constraints.append(candidate)
    if options.meals:
        for title, first, last in (("午餐", time(11, 30), time(14)), ("晚餐", time(17, 15), time(20))):
            for left, right in free_slots(max(start, datetime.combine(day, first)), min(end, datetime.combine(day, last)), constraints):
                if right - left >= timedelta(minutes=30):
                    block = PlanBlock(title, "meal", left, left + timedelta(minutes=30))
                    blocks.append(block)
                    constraints.append(block)
                    break

    parents = {row["parent_id"] for row in tasks if row["parent_id"]}
    pending = [row for row in tasks if not row["completed_at"] and row["id"] not in parents
               and task_minutes(row, reserved.get(row["id"], 0)) > 0]
    pending.sort(key=lambda row: (row.get("deadline_at") or row.get("due_at") or "9999",
                                  -row.get("priority", 1), row["title"], row["id"]))
    explanations = []
    for row in pending:
        deadline = row.get("deadline_at") or row.get("due_at")
        cutoff = min(end, datetime.fromisoformat(deadline)) if deadline else end
        remaining = task_minutes(row, reserved.get(row["id"], 0))
        while remaining > 0 and budget > 0:
            selected = None
            for left, right in free_slots(start, cutoff, constraints):
                capacity = int((right - left).total_seconds() // 60)
                minutes = min(remaining, focus, budget, capacity) if row.get("splittable", True) else remaining
                if (minutes <= 0 or minutes > min(budget, capacity)
                        or minutes < min(5, remaining, budget)):
                    continue
                selected = left, minutes
                break
            if selected is None:
                break
            left, minutes = selected
            finish = left + timedelta(minutes=minutes)
            block = PlanBlock(row["title"], "review" if row.get("exam_id") else "study", left, finish, row["id"])
            blocks.append(block)
            constraints.append(block)
            remaining -= minutes
            budget -= minutes
            pause_end = min(end, finish + rest)
            pause_end = min((other.start for other in constraints if finish <= other.start < pause_end), default=pause_end)
            if pause_end - finish >= timedelta(minutes=1):
                pause = PlanBlock("专注后休息", "rest", finish, pause_end)
                constraints.append(pause)
                blocks.append(pause)
        if remaining:
            explanations.append(f'{row["title"]} · 未排入 {remaining} 分钟')
    return sorted(blocks, key=lambda block: block.start), explanations


def fixed_constraints(store, day, sleep_plan, *, extra=()):
    events = store.events()
    kinds = {row["id"]: row["kind"] for row in events}
    entries, dense = day_schedule(store, day, events=events, sleep_plan=sleep_plan)
    if dense:
        raise ValueError("重复事件过密，无法可靠判断当天的空闲时间。")
    now_end = day_bounds(day)[1]
    fixed = [Constraint(entry.title, entry.start, entry.end or (
        entry.start + timedelta(minutes=POINT_MINUTES.get(kinds.get(entry.id), 1)))) for entry in entries]
    day_start = day_bounds(day)[0]
    for row in store.todos.rows():
        if not row["starts_at"] or not row["due_at"] or row["completed_at"]:
            continue
        start, end = (datetime.fromisoformat(row[key]) for key in ("starts_at", "due_at"))
        if start < now_end and end > day_start:
            fixed.append(Constraint(row["title"], start, end))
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
