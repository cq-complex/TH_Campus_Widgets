"""Build and commit review blocks using the user's existing schedule and todos."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from .calendar_schedule import day_schedule
from .data import EXAM_KINDS

MAX_DAYS = 366


@dataclass(frozen=True)
class ReviewBlock:
    start: datetime
    end: datetime
    topic: str = ""

    @property
    def minutes(self):
        return int((self.end - self.start).total_seconds() // 60)


def busy_times(store, day, tasks, terms, events):
    entries, dense = day_schedule(store, day, terms=terms, events=events)
    if dense:
        raise ValueError("当天存在过于密集的重复事件，无法可靠确定空闲时间。请选择其他日期。")
    fixed = [(entry.start, entry.end or entry.start + timedelta(minutes=1)) for entry in entries]
    planned = [(datetime.fromisoformat(row["starts_at"]), datetime.fromisoformat(row["due_at"]))
               for row in tasks if row["starts_at"] and row["due_at"] and not row["completed_at"]]
    saved = [(entry.start, entry.end) for entry in store.adaptive.timeline(
        datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=1), datetime.min.time()))
             if entry.kind in ("plan_auto", "plan_manual")]
    return sorted(fixed + planned + saved)


def minute_ceiling(instant):
    minute = instant.replace(second=0, microsecond=0)
    return minute if minute == instant else minute + timedelta(minutes=1)


def calculate_review(store, exam, scope, first_day, opens, closes, weekdays, minutes, block_minutes, now):
    deadline = datetime.fromisoformat(exam["due"])
    first_day = max(first_day, now.date())
    if deadline <= now or first_day > deadline.date():
        raise ValueError("请选择尚未开始的考试，并在考试前安排复习。")
    if (deadline.date() - first_day).days >= MAX_DAYS:
        raise ValueError("请将复习起始日期设在考试前 366 天以内。")
    if opens >= closes or not weekdays or not 1 <= block_minutes <= 180 or minutes <= 0:
        raise ValueError("请设置有效的可用时间、星期及学习时长。")
    topics = [part.strip() for part in scope.replace("；", "\n").splitlines() if part.strip()]
    if not topics:
        raise ValueError("请填写复习范围。")
    tasks, terms = store.todos.rows(), store.timetable.terms()
    events = [row for row in store.events() if not row.get("completed") or row.get("repeat")]
    remaining, blocks = minutes, []
    day = first_day
    while day <= deadline.date() and remaining:
        if day.weekday() in weekdays:
            cursor = minute_ceiling(max(now, datetime.combine(day, opens)))
            end = min(deadline, datetime.combine(day, closes))
            if cursor < end:
                busy = busy_times(store, day, tasks, terms, events)
                for start, finish in [*busy, (end, end)]:
                    if finish <= cursor:
                        continue
                    free = ReviewBlock(cursor, min(start, end)).minutes
                    while free > 0 and remaining > 0:
                        amount = min(free, remaining, block_minutes)
                        stop = cursor + timedelta(minutes=amount)
                        elapsed = minutes - remaining
                        first = elapsed * len(topics) // minutes
                        last = ((elapsed + amount) * len(topics) + minutes - 1) // minutes
                        blocks.append(ReviewBlock(cursor, stop, "、".join(topics[first:last])))
                        cursor, remaining, free = stop, remaining - amount, free - amount
                    cursor = minute_ceiling(max(cursor, finish))
                    if cursor >= end or not remaining:
                        break
        day += timedelta(days=1)
    return blocks, remaining


def save_review(store, exam, scope, blocks, now):
    scope = scope.strip()
    if not scope or len(scope) > 500 or not blocks:
        raise ValueError("请填写 1 至 500 字的复习范围，并先生成包含复习时段的预览。")
    deadline = datetime.fromisoformat(exam["due"])
    with store._write_transaction():
        records = store.events(event_id=exam["id"])
        if (not records or records[0]["kind"] not in EXAM_KINDS or records[0].get("completed")
                or any(records[0].get(key) != exam.get(key) for key in ("due", "kind", "category_id"))):
            raise ValueError("考试信息已有变化，请重新打开备考作战并生成预览。")
        tasks, terms = store.todos.rows(), store.timetable.terms()
        if any(row["parent_id"] is None and row["study_scope"] and row["exam_id"] == exam["id"]
               and row["due_at"] == exam["due"] for row in tasks):
            raise ValueError("该次考试已有备考计划。现有计划可在「已保存」或待办清单中查看。")
        events = [row for row in store.events() if not row.get("completed") or row.get("repeat")]
        busy_by_day = {}
        previous_end = now
        for block in blocks:
            day = block.start.date()
            if (not previous_end <= block.start < block.end <= deadline or block.end.date() != day
                    or not 1 <= block.minutes <= 180):
                raise ValueError("预览中的复习时段已失效，请重新生成。")
            if day not in busy_by_day:
                busy_by_day[day] = busy_times(store, day, tasks, terms, events)
            if any(start < block.end and end > block.start for start, end in busy_by_day[day]):
                raise ValueError("预览之后日程发生冲突，请重新生成。")
            previous_end = block.end
        return store.todos.add_study_plan(records[0], scope, blocks)
