"""Read-only, sparse daily observations. Only numbers and dates leave this module."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from calendar import monthrange
from statistics import mean
import json

from .calendar_schedule import MAX_DAY_ENTRIES_PER_EVENT, event_occurrences
from .mood import SCORES
from .nutrition import TYPES, known_totals
from .sleep_analysis import sleep_summary

DAY = timedelta(days=1)
PERIODS = {"day": "日", "week": "周", "month": "月", "term": "学期", "year": "年", "custom": "自定义"}
GROUPS = {"sleep": "睡眠与作息", "food": "饮食", "water": "饮水", "caffeine": "咖啡因",
          "activity": "运动", "mood": "情绪与压力", "focus": "专注", "tasks": "待办", "plan": "日程",
          "campus": "校园安排"}


@dataclass(frozen=True)
class Period:
    first: date
    last: date

    def __post_init__(self):
        if self.last < self.first:
            raise ValueError("结束日期不能早于开始日期。")

    @property
    def length(self):
        return (self.last - self.first).days + 1

    @property
    def label(self):
        if self.first == self.last:
            return str(self.first)
        return f"{self.first} 至 {self.last}"

    def previous(self):
        return Period(self.first - self.length * DAY, self.first - DAY)


def period_for(mode, anchor, *, end=None, term=None):
    if mode == "day":
        return Period(anchor, anchor)
    if mode == "week":
        first = anchor - timedelta(days=anchor.weekday())
        return Period(first, first + 6 * DAY)
    if mode == "month":
        return Period(anchor.replace(day=1), anchor.replace(day=monthrange(anchor.year, anchor.month)[1]))
    if mode == "year":
        return Period(date(anchor.year, 1, 1), date(anchor.year, 12, 31))
    if mode == "term":
        if not term:
            raise ValueError("请先在课程页建立学期，或改用自定义日期。")
        first = date.fromisoformat(term["start_date"])
        return Period(first, first + timedelta(weeks=term["week_count"]) - DAY)
    if mode == "custom" and end is not None:
        return Period(anchor, end)
    raise ValueError("请选择有效的报告日期。")


@dataclass(frozen=True)
class Metric:
    group: str
    title: str
    unit: str
    additive: bool = False


METRICS = {
    "sleep": Metric("sleep", "实际睡眠", "小时", True),
    "night": Metric("sleep", "主睡眠", "小时"),
    "nap": Metric("sleep", "短睡眠", "分钟", True),
    "bed_shift": Metric("sleep", "入睡偏差", "分钟"),
    "wake_shift": Metric("sleep", "起床偏差", "分钟"),
    "tired": Metric("sleep", "醒后疲劳", "分"),
    "meals": Metric("food", "餐食记录", "条", True),
    "breakfast": Metric("food", "早餐记录", "条", True),
    "lunch": Metric("food", "午餐记录", "条", True),
    "dinner": Metric("food", "晚餐记录", "条", True),
    "kcal": Metric("food", "已知能量", "kcal", True),
    "protein": Metric("food", "已知蛋白质", "g", True),
    "water": Metric("water", "饮用水", "mL", True),
    "drinks": Metric("water", "其他饮品", "mL", True),
    "caffeine": Metric("caffeine", "已知咖啡因", "mg", True),
    "activity": Metric("activity", "实际运动", "分钟", True),
    "planned_activity": Metric("activity", "计划运动", "分钟", True),
    "sessions": Metric("activity", "运动开始", "次", True),
    "intensity": Metric("activity", "主观强度", "分"),
    **{k: Metric("mood", label, "分") for k, label in SCORES.items()},
    "focus": Metric("focus", "专注", "分钟", True),
    "break": Metric("focus", "番茄钟休息", "分钟", True),
    "tasks": Metric("tasks", "已完成待办", "项", True),
    "subtasks": Metric("tasks", "已完成子任务", "项", True),
    "due": Metric("tasks", "到期待办", "项", True),
    "on_time": Metric("tasks", "按时完成待办", "项", True),
    "lessons": Metric("campus", "计划上课", "次", True),
    "class_time": Metric("campus", "计划课内时间", "分钟", True),
    "exams": Metric("campus", "考试与测验", "次", True),
    "assignments": Metric("campus", "作业截止", "次", True),
    "events": Metric("campus", "其他事件开始", "次", True),
    "planned": Metric("plan", "已保存安排", "项", True),
    "done": Metric("plan", "已执行安排", "项", True),
    "execution": Metric("plan", "日程执行率", "%"),
    "study": Metric("plan", "计划学习", "分钟", True),
    "linked": Metric("plan", "日程关联专注", "分钟", True),
    "delay": Metric("plan", "完成时间偏差", "分钟"),
}
GOALS = ("sleep", "water", "activity")
NOTES = {
    "sleep": "以醒来日汇总全部长短睡眠，主睡眠取最长长睡眠。作息偏差为相对当前设定的分钟数，负值表示提前。",
    "food": "餐次按录入条数统计。营养只累计可计算的已知值，可能包含估算和部分记录。",
    "water": "饮用水与其他饮品分列。只累计已填写的容量。",
    "caffeine": "咖啡因按有数值的记录合计，可能来自估算，未记录的摄入量未知。",
    "activity": "时长按午夜拆分，次数与主观强度按开始日统计。计划与实记分列，不按名称推定完成。",
    "mood": "自评只含可见记录。先按天取各项均值，再按有记录的天数平均。",
    "focus": "仅计已结算的有效番茄钟时长，不含暂停与正在计时的片段。",
    "tasks": "主任务和子任务分别按勾选日计数，到期和按时完成仅统计主任务。包含本版起自动回收且仍在回收站的记录，手动删除、已清空或恢复为未完成的不计。",
    "campus": "按当前保留的课表与事件还原，非实际出勤。连堂算一次、只加课内分钟，重叠课程分别统计。重复事件按发生日统计，跨日只记开始日。空白不代表没有安排。",
    "plan": "按安排所属日统计，含尚未到点的已保存时段。执行率按完成标记，偏差为完成相对预计结束的分钟数。",
}


def enabled_groups(store, *, focus_enabled=True):
    nutrition = store.nutrition.config()
    mood = store.mood.config()
    enabled = {"sleep", "tasks", "plan", "campus"}
    if focus_enabled:
        enabled.add("focus")
    if store.activity.config()["enabled"]:
        enabled.add("activity")
    if mood["enabled"] and not mood["concealed"]:
        enabled.add("mood")
    for key in ("enabled", "water", "caffeine"):
        if nutrition[key]:
            enabled.add("food" if key == "enabled" else key)
    return tuple(key for key in GROUPS if key in enabled)


@dataclass
class Report:
    period: Period
    groups: tuple
    daily: dict = field(default_factory=dict)
    goals: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    def add(self, day, key, value):
        if value is not None and METRICS[key].group in self.groups and self.period.first <= day <= self.period.last:
            self.daily.setdefault(day, {})[key] = value

    def series(self, key):
        if METRICS[key].group not in self.groups:
            return {}
        return {day: row[key] for day, row in sorted(self.daily.items()) if key in row}

    def keys(self):
        available = {k for row in self.daily.values() for k in row}
        return [k for k, metric in METRICS.items() if k in available and metric.group in self.groups]

    def summary(self, key):
        series = self.series(key)
        if not series:
            return None
        values = series.values()
        return dict(days=len(series), average=mean(values), total=sum(values) if METRICS[key].additive else None,
                    low=min(values), high=max(values))

    def pairs(self, x, y, lag=0):
        """Pair observed days only. A lag of 1 pairs X with the next calendar day's Y."""
        left, right = self.series(x), self.series(y)
        return [(day, value, right[day + lag * DAY]) for day, value in left.items()
                if (not lag or day < self.period.last) and day + lag * DAY in right]

    def target_pairs(self, key):
        history = self.goals.get(key, {})
        return [(day, value, history[day]) for day, value in self.series(key).items() if history.get(day)]

    def subset(self, groups):
        """Filter before any export, including notes, targets and daily detail."""
        keep = tuple(k for k in self.groups if k in groups)
        result = Report(self.period, keep)
        for day, row in self.daily.items():
            for key, value in row.items():
                if key != "linked" or "focus" in keep:
                    result.add(day, key, value)
        result.goals = {k: v for k, v in self.goals.items() if k in keep}
        result.coverage = {k: v for k, v in self.coverage.items() if METRICS[k].group in keep}
        result.warnings = [(k, note) for k, note in self.warnings if k in keep]
        return result


def _nutrition(store, report, first, last, enabled):
    grouped = defaultdict(list)
    sources = {"meal": "food", "water": "water", "drink": "water", "caffeine": "caffeine"}
    for row in store.nutrition.rows(TYPES[0], first, last):
        if sources[row["kind"]] in enabled:
            grouped[date.fromisoformat(row["at"][:10])].append(row)
    for day, rows in grouped.items():
        meals = [r for r in rows if r["kind"] == "meal"]
        if meals and "food" in report.groups:
            report.add(day, "meals", len(meals))
            for name in ("breakfast", "lunch", "dinner"):
                report.add(day, name, sum(r["meal"] == name for r in meals))
            values, counts, n = known_totals(meals)
            for key, nutrient in (("kcal", ("能量", "kcal")), ("protein", ("蛋白质", "g"))):
                report.add(day, key, values.get(nutrient))
                report.coverage.setdefault(key, {})[day] = (counts.get(nutrient, 0), n)
        if "water" in report.groups:
            for kind, key in (("water", "water"), ("drink", "drinks")):
                items = [r for r in rows if r["kind"] == kind]
                amounts = [r["ml"] for r in items if r["ml"] is not None]
                if items:
                    report.coverage.setdefault(key, {})[day] = (len(amounts), len(items))
                if amounts:
                    report.add(day, key, sum(amounts))
        if "caffeine" in report.groups:
            values, counts, n = known_totals(rows)
            report.add(day, "caffeine", values.get(("咖啡因", "mg")))
            if n:
                report.coverage.setdefault("caffeine", {})[day] = (counts.get(("咖啡因", "mg"), 0), n)


def _tasks(store, report, first):
    """Count current tasks and automatic archives once. Never read titles into reports."""
    daily = defaultdict(lambda: defaultdict(int))

    def count(task):
        completed = task["completed_at"]
        if completed:
            day = date.fromisoformat(completed[:10])
            daily[day]["subtasks" if task["parent_id"] else "tasks"] += 1
        deadline = task.get("deadline_at") or task.get("due_at")
        if deadline and not task["parent_id"]:
            day = date.fromisoformat(deadline[:10])
            daily[day]["due"] += 1
            daily[day]["on_time"] += int(bool(completed and datetime.fromisoformat(completed) <= datetime.fromisoformat(deadline)))

    for row in store.db.execute("SELECT completed_at, parent_id, due_at, deadline_at FROM todos"):
        count(dict(row))
    for row in store.db.execute("SELECT payload FROM recycle_bin WHERE kind='todo' AND deleted_at>=? "
                                "AND json_extract(payload,'$.automatic')=1", (first.isoformat(),)):
        bundle = json.loads(row[0])
        for task in (bundle["record"], *bundle["children"]):
            count(task)
    for day, point in daily.items():
        for key, value in point.items():
            report.add(day, key, value)


def _campus(store, report, first, last):
    """Expand the current timetable without a query for each day or course."""
    terms = {row["id"]: row for row in store.timetable.terms()}
    ranges = {}
    counts = defaultdict(lambda: defaultdict(int))
    for key, term in terms.items():
        start = date.fromisoformat(term["start_date"])
        ranges[key] = (start, start + DAY * (term["week_count"]*7 - 1))

    def minutes(slot):
        a, b = (time.fromisoformat(v) for v in slot)
        return (b.hour - a.hour)*60 + b.minute - a.minute

    for course in store.timetable.records():
        key = course["term_id"]
        start, stop = ranges[key]
        if stop < first or start > last:
            continue
        length = sum(map(minutes, terms[key]["periods"][course["first_period"]-1:course["last_period"]]))
        for week in course["weeks"]:
            day = start + DAY * (7*(week-1) + course["weekday"])
            if first <= day <= last:
                counts[day]["lessons"] += 1
                counts[day]["class_time"] += length
    # Legacy weekly classes only apply outside dated terms, matching the timeline.
    for course in store.courses():
        length = minutes((course["start"], course["end"]))
        for offset in range((course["weekday"] - first.weekday()) % 7, report.period.length, 7):
            day = first + DAY * offset
            if not any(a <= day <= b for a, b in ranges.values()):
                counts[day]["lessons"] += 1
                counts[day]["class_time"] += length

    start = datetime.combine(first, time.min)
    end = datetime.combine(last, time.max)
    dense = False
    for event in store.events():
        key = {"exam": "exams", "quiz": "exams", "assignment": "assignments"}.get(event["kind"], "events")
        # The calendar iterator has a per-call guard. Continue from its sentinel date
        # so a daily series is never silently truncated at 250 for an annual report.
        cursor = start
        seen = defaultdict(int)
        while cursor < end:
            for n, item in enumerate(event_occurrences(event, cursor, end, starts_only=True)):
                day = item.start.date()
                if seen[day] >= MAX_DAY_ENTRIES_PER_EVENT:
                    dense = True
                    cursor = datetime.combine(day, time.max)
                    break
                if n >= MAX_DAY_ENTRIES_PER_EVENT:
                    cursor = item.start
                    break
                counts[day][key] += 1
                seen[day] += 1
            else:
                break
    if dense:
        report.warnings.append(("campus", "存在高频重复事件，部分日期仅统计前 250 次。"))
    for day, metrics in counts.items():
        for key, value in metrics.items():
            report.add(day, key, value)


def daily_execution(store, first, last, *, focus=True, plan=True):
    """Sparse daily totals shared by nutrition trends and life reports. At most two reads."""
    result = defaultdict(dict)
    bounds = (first.isoformat(), last.isoformat())
    if focus:
        for row in store.db.execute("SELECT day, phase, milliseconds FROM pomodoro_daily WHERE day BETWEEN ? AND ?",
                                    bounds):
            result[date.fromisoformat(row["day"])][row["phase"]] = row["milliseconds"] / 60000
    if not plan:
        return dict(result)
    daily = defaultdict(list)
    linked = ("(SELECT SUM(milliseconds) FROM adaptive_focus WHERE block_id=b.id)" if focus else "NULL")
    for row in store.db.execute(f"""
            SELECT b.day, b.kind, b.start, b.end, b.completed_at, {linked} AS ms
            FROM adaptive_blocks b WHERE b.day BETWEEN ? AND ?""", bounds):
        daily[date.fromisoformat(row["day"])].append(row)
    for day, rows in daily.items():
        study = [r for r in rows if r["kind"] in ("study", "review")]
        delays = [(datetime.fromisoformat(r["completed_at"]) - datetime.fromisoformat(r["end"])).total_seconds()/60
                  for r in rows if r["completed_at"]]
        point = result[day]
        point.update(planned=len(rows), done=len(delays), execution=len(delays)*100 / len(rows))
        point["study"] = sum((datetime.fromisoformat(r["end"]) - datetime.fromisoformat(r["start"])).total_seconds()
                             for r in study) / 60
        if any(r["ms"] is not None for r in study):
            point["linked"] = sum(r["ms"] or 0 for r in study) / 60000
        if delays:
            point["delay"] = mean(delays)
    return dict(result)


def collect(store, period, groups=None, *, sleep_goal=480, bedtime=None, wake_time=None, focus_enabled=True):
    """Aggregate existing stores without initiating reminders, recycling, network access or writes."""
    enabled = enabled_groups(store, focus_enabled=focus_enabled)
    report = Report(period, tuple(k for k in enabled if groups is None or k in groups))
    selected = set(report.groups)
    first, last = period.first, period.last
    if "sleep" in selected:
        sleep = sleep_summary(store.sleep.records(first=first, last=last), store.sleep.ratings(first, last),
                              first, last, sleep_goal*60, bedtime=bedtime, wake_time=wake_time)
        for stamp, row in sleep["daily"].items():
            day = date.fromisoformat(stamp)
            for key, source, divisor in (("sleep", "daily_sleep_seconds", 3600), ("night", "sleep_seconds", 3600),
                                         ("nap", "nap_seconds", 60), ("tired", "fatigue", 1),
                                         ("bed_shift", "start_offset", 60), ("wake_shift", "end_offset", 60)):
                if row.get(source) is not None:
                    report.add(day, key, row[source] / divisor)
    if selected & {"food", "water", "caffeine"}:
        _nutrition(store, report, first, last, enabled)
    if "activity" in selected:
        from .activity import daily_activity
        rows = store.activity.rows(first - DAY if first > date.min else first, last)
        for day, data in daily_activity(rows, first, last).items():
            report.add(day, "activity", data["minutes"])
            report.add(day, "sessions", len(data["sessions"]))
            intensity = [r["intensity"] for r in data["sessions"] if r["intensity"] is not None]
            if intensity:
                report.add(day, "intensity", mean(intensity))
        planned = [dict(row, planned=False) for row in rows if row["planned"]]
        for day, data in daily_activity(planned, first, last).items():
            report.add(day, "planned_activity", data["minutes"])
    if "mood" in selected:
        try:
            points = store.mood.summary(first, last)
        except ValueError:
            report.warnings.append(("mood", "本机无法读取该时段的部分自评，已跳过情绪分析。"))
        else:
            for day, row in points.items():
                for key in SCORES:
                    report.add(day, key, row[key])
    if "campus" in selected:
        _campus(store, report, first, last)
    if "tasks" in selected:
        _tasks(store, report, first)
    if {"focus", "plan"} & selected:
        execution = daily_execution(store, first, last, focus="focus" in selected, plan="plan" in selected)
        for day, point in execution.items():
            for key, value in point.items():
                report.add(day, key, value)
    for key in GOALS:
        if key not in selected:
            continue
        changes = store.goal_history(key, last)
        target = None
        points = {}
        for day in report.series(key):
            while changes and changes[-1][0] <= day:
                _, target = changes.pop()
            if target:
                points[day] = target
        report.goals[key] = points
    return report
