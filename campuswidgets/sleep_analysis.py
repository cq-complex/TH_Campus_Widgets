"""Sleep journal calculations ported from Sleep_Health/sleep_tracker.py."""


from datetime import date, datetime, time, timedelta
import math
import re
from statistics import mean


METRICS = (
    ("average_heart_rate_bpm", "平均心率（次/分）"),
    ("average_spo2_percent", "平均血氧（%）"),
    ("average_respiratory_rate_per_min", "平均呼吸率（次/分）"),
    ("average_hrv_ms", "平均 HRV（毫秒）"),
)


STAGES = (
    ("rem_seconds", "快速眼动睡眠"),
    ("light_seconds", "浅睡眠"),
    ("deep_seconds", "深睡眠"),
)


BED_TIME = "time_in_bed_seconds"


DURATIONS = (*STAGES, (BED_TIME, "卧床时长"))


RATINGS = (("sleep_score", "睡眠评分"), ("user_percentile", "超过用户（%）"))


HRV_BASELINE = ("hrv_baseline_min_ms", "hrv_baseline_max_ms")

SCORE_GRADES = ((90, "a", "优（A）"), (80, "b", "良好（B）"), (60, "c", "一般（C）"), (0, "d", "有待提高（D）"))


def score_grade(score):
    return next((key, label) for minimum, key, label in SCORE_GRADES if score >= minimum)


LONG = "长睡眠"


SHORT = "短睡眠"


def parse_date(value):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value.strip()):
            raise ValueError
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError("请输入有效日期，格式为 YYYY-MM-DD。") from None


def parse_clock(value):
    value = value.strip()
    if not re.fullmatch(r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?", value):
        raise ValueError("时间格式应为 HH:MM 或 HH:MM:SS。")
    try:
        return time(*map(int, value.split(":")))
    except ValueError:
        raise ValueError(f"时间无效：{value}。") from None


def sleep_interval(day, start_text, end_text):
    start_clock, end_clock = parse_clock(start_text), parse_clock(end_text)
    if start_clock == end_clock:
        raise ValueError("起止时间相同，请输入一个大于 0 且小于 24 小时的区间。")
    try:
        start_day = day if start_clock < end_clock else day - timedelta(days=1)
    except OverflowError:
        raise ValueError("跨日区间的开始日期超出了可记录范围。") from None
    return datetime.combine(start_day, start_clock), datetime.combine(day, end_clock)


def seconds_between(start, end):
    return int((end - start).total_seconds())


def awakening_intervals(value, sleep_start, sleep_end):
    intervals = []
    for line_number, line in enumerate(value.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            clocks = re.split(r"[-–—～~－至]", line.strip())
            if len(clocks) != 2:
                raise ValueError("每行填写一个起止区间，例如 02:10-02:20。")
            start_clock, end_clock = map(parse_clock, clocks)
            start = datetime.combine(sleep_start.date(), start_clock)
            if start < sleep_start and sleep_start.date() != sleep_end.date():
                start += timedelta(days=1)
            end = datetime.combine(start.date(), end_clock)
            if end_clock < start_clock:
                end += timedelta(days=1)
            if not sleep_start <= start < end <= sleep_end:
                raise ValueError("清醒区间必须在睡眠起止时间内，且时长大于 0。")
            intervals.append((start, end))
        except OverflowError:
            raise ValueError(f"清醒区间第 {line_number} 行超出了日期范围。") from None
        except ValueError as error:
            raise ValueError(f"清醒区间第 {line_number} 行：{error}") from None

    intervals.sort()
    for previous, current in zip(intervals, intervals[1:]):
        if current[0] < previous[1]:
            raise ValueError("清醒区间有重叠，请合并或调整后再保存。")
    return intervals


def optional_number(value, label, maximum=None):
    if not value.strip():
        return None
    try:
        number = float(value)
    except ValueError:
        raise ValueError(f"{label}请输入数字。") from None
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{label}请输入非负的有限数字。")
    if maximum is not None and number > maximum:
        raise ValueError(f"{label}不能超过 {maximum}。")
    return number


def duration_seconds(values, label):
    hours_text, minutes_text = values
    if not hours_text.strip() and not minutes_text.strip():
        return None
    hours = optional_number(hours_text, f"{label}的小时数") or 0.0
    minutes = optional_number(minutes_text, f"{label}的分钟数") or 0.0
    if not hours.is_integer():
        raise ValueError(f"{label}的小时数请输入整数。")
    if minutes >= 60:
        raise ValueError(f"{label}的分钟数应小于 60。")
    return int(hours) * 3600 + round(minutes * 60)


def validate_hrv_baseline(lower, upper):
    if lower is None and upper is None:
        return
    if lower is None or upper is None:
        raise ValueError("请同时填写当日基准 HRV 的下限和上限。")
    for value in (lower, upper):
        if type(value) not in (int, float) or not 0 <= value < math.inf:
            raise ValueError("当日基准 HRV 必须为非负的有限数字。")
    if lower > upper:
        raise ValueError("当日基准 HRV 的下限不能大于上限。")


def make_record(day, kind, start_text, end_text, awake_text="", fields=None, durations=None):
    start, end = sleep_interval(day, start_text, end_text)
    record = {
        "type": "short" if kind == SHORT else "long",
        "start": start.isoformat(timespec="seconds"),
        "end": end.isoformat(timespec="seconds"),
    }
    if kind == SHORT:
        return record

    durations = durations or {}
    intervals = awakening_intervals(awake_text, start, end)
    span = seconds_between(start, end)
    awake = sum(seconds_between(first, last) for first, last in intervals)
    asleep = span - awake
    in_bed = duration_seconds(durations.get(BED_TIME, ("", "")), "卧床时长")
    if in_bed is None:
        in_bed = span
    else:
        if in_bed <= 0 or in_bed < asleep:
            raise ValueError("卧床时长必须大于 0，且不能短于实际睡眠时长。")
        record["time_in_bed_source"] = "manual"
    record.update(
        time_in_bed_seconds=in_bed,
        awake_seconds=awake,
        sleep_seconds=asleep,
        sleep_efficiency_percent=round(asleep / in_bed * 100, 2),
        awakening_count=len(intervals),
        awakenings=[
            {
                "start": first.isoformat(timespec="seconds"),
                "end": last.isoformat(timespec="seconds"),
                "duration_seconds": seconds_between(first, last),
            }
            for first, last in intervals
        ],
    )
    fields = fields or {}
    lower, upper = (
        optional_number(fields.get(key, ""), label)
        for key, label in zip(HRV_BASELINE, ("基准 HRV 下限", "基准 HRV 上限"))
    )
    validate_hrv_baseline(lower, upper)
    if lower is not None:
        record.update(zip(HRV_BASELINE, (lower, upper)))
    for key, label in METRICS:
        value = optional_number(
            fields.get(key, ""), label, maximum=100 if key == "average_spo2_percent" else None
        )
        if value is not None:
            record[key] = value
    for key, label in STAGES:
        duration = duration_seconds(durations.get(key, ("", "")), f"{label}时长")
        if duration is not None:
            if duration > min(span, in_bed):
                raise ValueError(f"{label}时长不能超过睡眠区间或卧床时长。")
            record[key] = duration
    return record


def records_for_range(records, start, end, ratings=None):
    if start > end:
        raise ValueError("结束日期不能早于开始日期。")
    first, last = start.isoformat(), end.isoformat()
    matches = [record for record in records.values() if first <= record["end"][:10] <= last]
    matches.sort(key=lambda record: (record["end"][:10], record["start"]))
    bounds = {"sleep_date": first} if start == end else {"start_date": first, "end_date": last}
    result = {**bounds, "records": matches}
    daily_ratings = {
        day: rating for day, rating in sorted((ratings or {}).items()) if first <= day <= last
    }
    if daily_ratings:
        result["daily_ratings"] = daily_ratings
    return result


def display_clock(timestamp):
    return timestamp[11:16] if timestamp[17:19] == "00" else timestamp[11:19]


def display_duration(seconds):
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if seconds:
        return f"{hours} 小时 {minutes} 分 {seconds} 秒"
    return f"{hours} 小时 {minutes} 分"


def sleep_breakdown(record):
    asleep, awake = record["sleep_seconds"], record["awake_seconds"]
    span = asleep + awake
    rows = []
    for key, label in (*STAGES, ("awake_seconds", "清醒")):
        duration = record.get(key)
        if duration is None:
            rows.append((label, "未填写", "—", "—"))
        else:
            sleep_ratio = f"{duration / asleep:.1%}" if key != "awake_seconds" and asleep else "——"
            rows.append((label, display_duration(duration), sleep_ratio, f"{duration / span:.1%}"))
    return rows


def sleep_continuity(record):
    start, end = (datetime.fromisoformat(record[key]) for key in ("start", "end"))
    previous = start
    longest_sleep = longest_awake = 0
    for interval in record["awakenings"]:
        first, last = (datetime.fromisoformat(interval[key]) for key in ("start", "end"))
        longest_sleep = max(longest_sleep, seconds_between(previous, first))
        longest_awake = max(longest_awake, seconds_between(first, last))
        previous = last
    return max(longest_sleep, seconds_between(previous, end)), longest_awake


def clock_spread(records, key):
    """Smallest clock-time arc containing all observations, including midnight."""
    clocks = sorted(
        stamp.hour * 3600 + stamp.minute * 60 + stamp.second
        for stamp in (datetime.fromisoformat(record[key]) for record in records)
    )
    gaps = [after - before for before, after in zip(clocks, clocks[1:])]
    gaps.append(86400 + clocks[0] - clocks[-1])
    return 86400 - max(gaps)


def clock_offset(clock, planned):
    seconds = clock.hour * 3600 + clock.minute * 60 + clock.second
    goal = planned.hour * 3600 + planned.minute * 60 + planned.second
    return (seconds - goal + 43200) % 86400 - 43200


def daily_sleep_totals(records):
    """Sum all recorded sleep by the local date on which each session ends."""
    totals = {}
    for row in records:
        day = row["end"][:10]
        totals[day] = totals.get(day, 0) + row["sleep_seconds"]
    return totals


def sleep_summary(records, ratings, first, last, target_seconds, *, bedtime=None, wake_time=None):
    """Summarize daily totals, longest main sessions, naps and missing days."""
    selected = records_for_range(records, first, last, ratings)
    totals = daily_sleep_totals(selected["records"])
    main, naps = {}, {}
    for row in selected["records"]:
        day = row["end"][:10]
        if row["type"] == "short":
            naps.setdefault(day, []).append(row["sleep_seconds"])
        elif day not in main or row["sleep_seconds"] > main[day]["sleep_seconds"]:
            main[day] = row
    nights = list(main.values())
    daily = {}
    for day in sorted(set(main) | set(naps) | set(selected.get("daily_ratings", {}))):
        row = main.get(day, {})
        point = dict(selected.get("daily_ratings", {}).get(day, {}), **row)
        if day in totals:
            point["daily_sleep_seconds"] = totals[day]
            if row:
                point["long_total_seconds"] = totals[day] - sum(naps.get(day, ()))
        if day in naps:
            point["nap_seconds"] = sum(naps[day])
        for field, plan in (("start", bedtime), ("end", wake_time)):
            if row and plan is not None:
                point[f"{field}_offset"] = clock_offset(datetime.fromisoformat(row[field]).time(), plan)
        daily[day] = point
    metrics = ("daily_sleep_seconds", "sleep_seconds", BED_TIME, "sleep_efficiency_percent", "awakening_count", "awake_seconds",
               "nap_seconds", "fatigue", "sleepiness", "start_offset", "end_offset",
               *HRV_BASELINE, *(key for key, _ in (*STAGES, *METRICS, *RATINGS)))
    averages = {}
    for key in metrics:
        values = [item[key] for item in daily.values() if key in item]
        if values:
            averages[key] = mean(values)
    durations = [row["sleep_seconds"] for row in nights]
    nap_durations = [seconds for items in naps.values() for seconds in items]
    return dict(daily=daily, recorded_days=len(totals), nights=len(nights), naps=len(nap_durations), averages=averages,
                shortest=min(durations, default=None), longest=max(durations, default=None),
                average_nap=mean(nap_durations) if nap_durations else None,
                naps_10_to_20=sum(600 <= seconds <= 1200 for seconds in nap_durations),
                below_goal=sum(seconds < target_seconds for seconds in totals.values()),
                goal_gap=sum(max(0, target_seconds - seconds) for seconds in totals.values()),
                bedtime_spread=clock_spread(nights, "start") if len(nights) > 1 else None,
                wake_spread=clock_spread(nights, "end") if len(nights) > 1 else None)


def sleep_guidance(summary):
    """Rules use recorded duration and schedule only. Wearable estimates are descriptive."""
    lines = []
    if summary["below_goal"]:
        lines.append(f"有 {summary['below_goal']}/{summary['recorded_days']} 个有记录的日期总睡眠低于个人目标，"
                     f"合计少于目标 {display_duration(summary['goal_gap'])}。可给接下来的夜晚留出更多睡眠时间。")
    elif not summary["recorded_days"]:
        lines.append("暂无睡眠记录。缺失日期不计入目标比较。")
    if any(summary[key] is not None and summary[key] > 3600 for key in ("bedtime_spread", "wake_spread")):
        lines.append("记录到的入睡或起床时间波动超过一小时。可以试着保持起床和就寝时间更一致。")
    if summary["naps"]:
        lines.append("若短睡眠影响夜间入睡，可试着把它安排在下午较早时段并缩短时长。")
    lines.extend(("多数成年人通常每晚需要至少 7 小时睡眠。规律作息、安静舒适的睡眠环境和减少临睡前的咖啡因有助于睡眠。",
                  "睡眠阶段、设备评分、心率、血氧、呼吸率和 HRV 用于查看记录与趋势。"
                  "这些估计不能用于诊断，也不能单独判断健康或学习能力。"))
    return lines


def hrv_position(record):
    value = record.get("average_hrv_ms")
    if value is None:
        return None
    lower, upper = (record.get(key) for key in HRV_BASELINE)
    if lower is None or upper is None:
        return "unknown"
    return "low" if value < lower else "high" if value > upper else "within"


def analysis_metric_voice(record, rating):
    cues = []
    if (score := rating.get("sleep_score")) is not None:
        cues.append(f"score_{score_grade(score)[0]}")
    if (position := hrv_position(record)) is not None:
        cues.append(f"hrv_{position}")
    return cues


def analysis_single_voice(record, rating, *, daily_total=None, target=None):
    cues = ["nap" if record["type"] == "short" else "long"]
    if record["awakening_count"]:
        cues.append("awake")
    if any(key in record for key, _ in (*STAGES, *METRICS)) or "sleep_score" in rating:
        cues.append("device")
    if daily_total is not None and target is not None and daily_total < target:
        cues.append("shortfall")
    return [*cues, *analysis_metric_voice(record, rating)]


def analysis_trend_voice(summary):
    cues = ["trend" if summary["recorded_days"] >= 2 else "sparse" if summary["daily"] else "empty"]
    if summary["below_goal"]:
        cues.append("below")
    if any(summary[key] is not None and summary[key] > 3600 for key in ("bedtime_spread", "wake_spread")):
        cues.append("irregular")
    rows = reversed(tuple(summary["daily"].values()))
    latest_score, latest_hrv = {}, {}
    for row in rows:
        if not latest_score and "sleep_score" in row:
            latest_score = row
        if not latest_hrv and "average_hrv_ms" in row:
            latest_hrv = row
        if latest_score and latest_hrv:
            break
    metrics = analysis_metric_voice(latest_hrv, latest_score)
    if metrics:
        cues.extend(("device", *metrics))
    return cues
