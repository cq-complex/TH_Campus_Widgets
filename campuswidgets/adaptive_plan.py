"""Offline planning rules and scheduling contracts shared by CampusWidgets features."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from .nutrition import DEFAULTS as NUTRITION_DEFAULTS, meal_slots

STRATEGIES = {"normal": "常规安排", "lighter": "适度减负", "recovery": "优先恢复"}
BLOCK_KINDS = {"study": "学习", "review": "复习", "meal": "用餐", "rest": "休息", "other": "生活"}
ASSIGNMENT_PREFIX = "assignment:"


@dataclass(frozen=True)
class Constraint:
    title: str
    start: datetime
    end: datetime
    hard: bool = True
    reason: str = ""


@dataclass(frozen=True)
class PlanTask:
    id: str
    title: str
    minutes: int
    priority: int
    deadline: datetime | None = None
    splittable: bool = True
    kind: str = "study"


@dataclass(frozen=True)
class PlanBlock:
    title: str
    kind: str
    start: datetime
    end: datetime
    task_id: str | None = None
    reason: str = ""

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
    personal_minutes: int = 30
    wake_time: time = time(7)
    breakfast_delay: int = 15
    meal_windows: tuple = meal_slots(NUTRITION_DEFAULTS)
    hydration_breaks: bool = False


@dataclass(frozen=True)
class Unscheduled:
    title: str
    minutes: int
    reason: str
    priority: int | None = None

    def text(self):
        labels = ("低", "普通", "高")
        rank = f" · 优先级{labels[self.priority]}" if self.priority is not None else ""
        return f"{self.title}{rank} · 未安排 {self.minutes} 分钟 · {self.reason}"


def strategy_limits(options, strategy):
    budget_factor, focus_factor, minimum_break = {
        "normal": (1, 1, 5), "lighter": (.75, .8, 8), "recovery": (.5, .6, 12)
    }[strategy]
    return (int(options.study_budget * budget_factor), max(5, int(options.focus_minutes * focus_factor)),
            max(options.break_minutes, minimum_break))


def overlapping(start, end, other_start, other_end):
    return start < other_end and other_start < end


def hard_conflicts(constraints):
    ordered = sorted((item for item in constraints if item.hard), key=lambda item: item.start)
    for index, left in enumerate(ordered):
        for right in ordered[index + 1:]:
            if right.start >= left.end:
                break
            if left.end > left.start and right.end > right.start:
                yield left, right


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


def plan_with_attendance(schedule, tasks, busy, day, now):
    """Try lower-attendance courses only if doing so reduces an urgent homework shortfall."""
    skipped = set()
    urgent = {task.id: task for task in tasks if task.id.startswith(ASSIGNMENT_PREFIX)
              and task.deadline and task.deadline.date() <= day}
    def shortage(blocks):
        return sum(task.minutes for task in urgent.values()) - sum(
            block.minutes for block in blocks if block.task_id in urgent)
    blocks, deficits = schedule(busy)
    for label, minimum in (("按需到课", 1), ("建议到课", 60)):
        for course in [item for item in busy if item.reason == label and item.end > now]:
            if shortage(blocks) < minimum:
                break
            candidate = [item for item in busy if item != course]
            trial, missing = schedule(candidate)
            if shortage(trial) < shortage(blocks) and any(
                    b.task_id in urgent and overlapping(b.start, b.end, course.start, course.end) for b in trial):
                skipped.add(course)
                busy, blocks, deficits = candidate, trial, missing
    return blocks, deficits, skipped


def build_plan(day, now, options, strategy, tasks, constraints, *, suggestions=(), nap_window=None, evening=()):
    """Schedule typed tasks around hard constraints and honor soft intervals by default."""
    if options.closes <= options.opens:
        raise ValueError("可用时间结束须晚于开始。")
    start = max(datetime.combine(day, options.opens), now.replace(second=0, microsecond=0)
                + timedelta(minutes=bool(now.second or now.microsecond)))
    end = datetime.combine(day, options.closes)
    budget, focus, break_minutes = strategy_limits(options, strategy)
    pause = timedelta(minutes=break_minutes)
    occupied = list(constraints)
    blocks, deficits = [], []

    def place(title, kind, length, first, last, reason):
        for left, right in free_slots(first, last, occupied):
            if right - left >= timedelta(minutes=length):
                block = PlanBlock(title, kind, left, left + timedelta(minutes=length), reason=reason)
                blocks.append(block)
                occupied.append(block)
                return
        deficits.append(Unscheduled(title, length, "偏好窗口内没有足够的连续空闲时间"))

    for candidate in evening:
        left = max(candidate.start, now.replace(microsecond=0))
        if left >= candidate.end or any(item.title == candidate.title and item.start == candidate.start
                                        and item.end == candidate.end for item in occupied):
            continue
        if any(overlapping(left, candidate.end, item.start, item.end) for item in occupied):
            deficits.append(Unscheduled(candidate.title, candidate.minutes, "与已有安排冲突，可手动调整"))
            continue
        block = PlanBlock(candidate.title, candidate.kind, left, candidate.end, reason=candidate.reason)
        blocks.append(block)
        occupied.append(block)
    for candidate in suggestions:
        if start <= candidate.start < candidate.end <= end and not any(
                overlapping(candidate.start, candidate.end, item.start, item.end) for item in occupied):
            blocks.append(candidate)
            occupied.append(candidate)
        else:
            deficits.append(Unscheduled(candidate.title, candidate.minutes, "建议时段超出可用时间或与已占用时段冲突"))
    if options.meals:
        for title, first, last, minutes in options.meal_windows:
            if any(item.title == title and item.start.date() == day for item in occupied):
                continue
            window = max(start, datetime.combine(day, first)), min(end, datetime.combine(day, last))
            if title == "早餐":
                ready = datetime.combine(day, options.wake_time) + timedelta(minutes=options.breakfast_delay)
                window = max(window[0], ready), window[1]
                if window[0] >= window[1] and start < datetime.combine(day, last):
                    deficits.append(Unscheduled(title, minutes, "起床准备后，早餐窗口没有足够时间"))
            if window[0] < window[1]:
                place(title, "meal", minutes, *window, f"软偏好：在用餐窗口内优先保留连续 {minutes} 分钟。")
    if options.hydration_breaks:
        for left, right in ((time(9), time(12)), (time(14), time(18))):
            first = max(start, datetime.combine(day, left))
            last = min(end, datetime.combine(day, right))
            if last - first >= timedelta(minutes=5) and not any(
                    item.title == "饮水休息" and first <= item.start < last for item in occupied):
                place("饮水休息", "rest", 5, first, last, "自定义饮水提醒已启用，预留可休息和饮水的时段。")
    if nap_window is not None and not any(item.title == "短睡眠" and item.start.date() == day for item in occupied):
        first, last = nap_window
        place("短睡眠", "rest", 20, max(start, first), min(end, last),
              "近期睡眠不足时可选的早下午短睡，保留原有课程和夜间睡眠时段。")
    if options.personal_minutes:
        place("个人时间", "other", options.personal_minutes, start, end,
              "软偏好：优先保留可用于兴趣、社交、运动或休息的连续时段。")

    priority_labels = ("低", "普通", "高")
    for task in sorted(tasks, key=lambda item: (item.deadline or datetime.max, -item.priority, item.title, item.id)):
        overdue_assignment = task.deadline and task.deadline <= now and task.id.startswith(ASSIGNMENT_PREFIX)
        cutoff = min(end, task.deadline) if task.deadline and not overdue_assignment else end
        remaining = task.minutes
        while remaining > 0 and budget > 0:
            selected = None
            for left, right in free_slots(start, cutoff, occupied):
                capacity = int((right - left).total_seconds() // 60)
                if task.id.startswith(ASSIGNMENT_PREFIX) and capacity < 30:
                    continue
                minutes = min(remaining, focus, budget, capacity) if task.splittable else remaining
                if not min(5, remaining, budget) <= minutes <= min(budget, capacity):
                    continue
                selected = left, minutes
                break
            if selected is None:
                break
            left, minutes = selected
            finish = left + timedelta(minutes=minutes)
            cutoff_label = f"{task.deadline:%m-%d %H:%M}" if task.deadline else "未设截止"
            if overdue_assignment:
                cutoff_label += " 已逾期，安排补做"
            allocation = "可拆分，单段目标上限" + str(focus) + "分钟" if task.splittable else "任务须连续完成"
            reason = (f"优先级{priority_labels[task.priority]} · {cutoff_label}。按截止时间和优先级排序后，"
                      f"选择可用的最早时段，避开保护与偏好时段。{allocation}。")
            block = PlanBlock(task.title, task.kind, left, finish, task.id, reason)
            blocks.append(block)
            occupied.append(block)
            remaining -= minutes
            budget -= minutes
            pause_end = min(end, finish + pause)
            pause_end = min((item.start for item in occupied if finish <= item.start < pause_end), default=pause_end)
            if pause_end - finish >= timedelta(minutes=1):
                rest = PlanBlock("专注后休息", "rest", finish, pause_end,
                                 reason=f"软偏好：为所选策略预留最多 {break_minutes} 分钟的休息。")
                occupied.append(rest)
                blocks.append(rest)
        if remaining:
            if task.deadline and task.deadline <= start and not overdue_assignment:
                reason = "截止时间早于可用时段"
            elif cutoff <= start:
                reason = "当天已无剩余可用时间"
            elif not budget or not task.splittable and budget < remaining:
                reason = "所选策略的学习预算不足"
            elif not task.splittable:
                reason = "截止前无足够连续空闲，任务不可拆分"
            elif any(free_slots(start, cutoff, occupied)):
                reason = ("作业需要至少 30 分钟的连续空档" if task.id.startswith(ASSIGNMENT_PREFIX)
                          else "剩余空档太短")
            else:
                reason = "截止前的可用时段已被硬约束或生活偏好占用"
            deficits.append(Unscheduled(task.title, remaining, reason, task.priority))
    return sorted(blocks, key=lambda block: block.start), deficits
