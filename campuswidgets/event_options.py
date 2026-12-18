from bisect import bisect_right
from calendar import monthrange
from datetime import datetime, time, timedelta
from urllib.parse import quote, urlencode, urlsplit

KINDS = {"quiz": "课程测验", "exam": "考试", "assignment": "作业截止", "personal": "个人活动",
         "school": "学校活动", "other": "其他"}
REPEAT_MODES = {"daily": "每天", "weekdays": "每周指定星期", "weekly": "每周",
                "weeks": "每隔 X 周", "monthly": "每月", "yearly": "每年", "custom": "自定义间隔"}
INTERVAL_FIELDS = (("years", "年", 100), ("months", "月", 11), ("days", "日", 3660),
                   ("hours", "时", 23), ("minutes", "分", 59), ("seconds", "秒", 59))
DATE_INTERVAL_FIELDS = INTERVAL_FIELDS[:3]
COLOR_FIELDS = ("start_color_seconds", "end_color_seconds")
OPTION_FIELDS = ("url", "allow_route", "end", *COLOR_FIELDS, "repeat", "repeat_anchor", "category_id",
                 "submission_course_id", "planner_important", "reminder_priority", "travel_minutes", "assignment_minutes", "quiz_course_id")


class EventOptionError(ValueError):
    pass


def route_url(event):
    location = event.get("location")
    if event.get("allow_route") is not True or not isinstance(location, str) or not location.strip():
        return ""
    query = urlencode({"querytype": "s", "wd": location.strip()}, quote_via=quote, errors="replace")
    return f"https://map.baidu.com/search?{query}"


def valid_link(value):
    if (not isinstance(value, str) or not value or len(value) > 2048 or "\\" in value
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        return False
    try:
        parsed = urlsplit(value)
        _ = parsed.port
        return parsed.scheme in ("http", "https") and bool(parsed.hostname) and parsed.username is None
    except ValueError:
        return False


def clean_repeat(raw, *, date_only=False):
    if not date_only and isinstance(raw, dict) and raw.get("mode") == "dates":
        dates = raw.get("dates")
        if not isinstance(dates, list) or not 1 <= len(dates) <= 60:
            raise EventOptionError("小测日期须为 1 至 60 项。")
        try:
            stamps = [datetime.fromisoformat(value) for value in dates]
            if any(stamp.tzinfo is not None or stamp.microsecond or stamp.year < 1900 for stamp in stamps):
                raise ValueError
        except (TypeError, ValueError) as error:
            raise EventOptionError("小测日期无效。") from error
        ordered = sorted({stamp.isoformat(timespec="seconds") for stamp in stamps})
        return {"mode": "dates", "dates": ordered, "count": len(ordered)}
    if not isinstance(raw, dict) or not isinstance(raw.get("mode"), str) or raw["mode"] not in REPEAT_MODES:
        raise EventOptionError("请选择有效的重复规则。")
    mode = raw["mode"]
    result = {"mode": mode}
    if mode == "weekdays":
        days = raw.get("weekdays")
        if not isinstance(days, list) or not days or any(type(day) is not int or not 0 <= day <= 6 for day in days):
            raise EventOptionError("请至少选择一个重复星期。")
        result["weekdays"] = sorted(set(days))
    elif mode == "weeks":
        weeks = raw.get("weeks")
        if type(weeks) is not int or not 1 <= weeks <= 520:
            raise EventOptionError("重复周数须为 1–520。")
        result["weeks"] = weeks
    elif mode == "custom":
        for key, _, maximum in INTERVAL_FIELDS:
            value = raw.get(key, 0)
            if type(value) is not int or not 0 <= value <= maximum:
                raise EventOptionError("重复间隔超出范围。")
            result[key] = value
        if date_only:
            if any(result[key] for key, _, _ in INTERVAL_FIELDS[3:]):
                raise EventOptionError("倒数日的重复间隔须以年、月、日设置。")
            for key, _, _ in INTERVAL_FIELDS[3:]:
                result.pop(key)
        if not any(value for key, value in result.items() if key != "mode"):
            raise EventOptionError("重复间隔必须大于零。")
    if not date_only and "count" in raw:
        count = raw["count"]
        if type(count) is not int or not 1 <= count <= 9999:
            raise EventOptionError("重复总次数须为 1–9999（含首次）。")
        result["count"] = count
    return result


def next_occurrence(anchor, after, rule):
    """First repeat strictly after after, anchored to the original event."""
    mode = rule["mode"]
    if mode == "dates":
        dates = rule["dates"]
        index = bisect_right(dates, max(anchor, after).isoformat(timespec="seconds"))
        return datetime.fromisoformat(dates[index]) if index < len(dates) else None
    count = rule.get("count")
    try:
        if mode == "weekdays":
            first = max(anchor, after)
            for offset in range(8):
                candidate = datetime.combine(first.date() + timedelta(days=offset), anchor.time())
                if candidate > first and candidate.weekday() in rule["weekdays"]:
                    if count:
                        elapsed = (candidate.date() - anchor.date()).days
                        weeks, tail = divmod(elapsed, 7)
                        repeats = weeks * len(rule["weekdays"]) + sum(
                            (anchor.weekday() + i) % 7 in rule["weekdays"] for i in range(1, tail + 1))
                        if repeats >= count:
                            return None
                    return candidate
            return None

        months = {"monthly": 1, "yearly": 12}.get(mode, 0)
        delta = timedelta(days=1 if mode == "daily" else 7 * rule.get("weeks", 1)
                          if mode in ("weekly", "weeks") else 0)
        if mode == "custom":
            months = 12 * rule.get("years", 0) + rule.get("months", 0)
            delta = timedelta(**{key: rule.get(key, 0) for key in ("days", "hours", "minutes", "seconds")})
        if not months:
            index = max(1, ((after - anchor) // delta) + 1)
            return None if count and index >= count else anchor + delta * index

        def occurrence(index):
            year, month = divmod(anchor.year * 12 + anchor.month - 1 + months * index, 12)
            month += 1
            if year > 9999:
                return None
            try:
                return anchor.replace(year=year, month=month, day=min(anchor.day, monthrange(year, month)[1])) + delta * index
            except OverflowError:
                return None

        low, high = 0, 1
        while (candidate := occurrence(high)) is not None and candidate <= after:
            low, high = high, high * 2
        while high - low > 1:
            middle = (low + high) // 2
            candidate = occurrence(middle)
            if candidate is None or candidate > after:
                high = middle
            else:
                low = middle
        return None if count and high >= count else occurrence(high)
    except OverflowError:
        return None


def countdown_day_target(anchor, today, rule):
    """Resolve the next date without changing the user's original date."""
    if not rule:
        return anchor
    matches = rule["mode"] != "weekdays" or anchor.weekday() in rule["weekdays"]
    if anchor > today and matches:
        return anchor
    following = next_occurrence(datetime.combine(anchor, time.min), datetime.combine(today, time.min), rule)
    return following.date() if following is not None else anchor
