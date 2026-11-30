import re
from difflib import SequenceMatcher
from unicodedata import normalize

ATTENDANCE = {"required": "必须到课", "recommended": "建议到课", "optional": "按需到课"}
DEFAULT_ATTENDANCE = "recommended"
MAX_COURSE_LEAD = 86400
COURSE_CODE_SUFFIX = re.compile(r"\(([a-z]+\d+[a-z]*)(?:[.\-]\d+)?\)\s*$", re.IGNORECASE)


def parse_weeks(text, count):
    weeks = set()
    for part in re.split(r"[,，、]", text):
        match = re.fullmatch(r"\s*(\d{1,2})(?:\s*[-~～–]\s*(\d{1,2}))?\s*", part)
        if match is None:
            raise ValueError("请输入周次，例如 1-4,6,8。")
        first = int(match[1])
        last = int(match[2] or match[1])
        if not 1 <= first <= last <= count:
            raise ValueError(f"周次须在第 1 至 {count} 周，区间起点不能晚于终点。")
        weeks.update(range(first, last + 1))
    return sorted(weeks)


def attendance_for_week(record, week):
    return record.get("attendance_weeks", {}).get(str(week), record.get("attendance", DEFAULT_ATTENDANCE))


def checked_attendance(record):
    choice = record.get("attendance", DEFAULT_ATTENDANCE)
    if not isinstance(choice, str) or choice not in ATTENDANCE:
        raise ValueError("请选择有效的到课类型。")
    return choice


def attendance_fields(row):
    record = dict(row)
    if record.get("attendance") is None:
        record.pop("attendance", None)
    return record


def course_identity(name):
    name = normalize("NFKC", name).casefold()
    code = COURSE_CODE_SUFFIX.search(name)
    title = name[:code.start()] if code else name
    return "".join(char for char in title if char.isalnum()), code[1] if code else None


def course_title(name):
    name = normalize("NFKC", name).strip()
    code = COURSE_CODE_SUFFIX.search(name)
    return (name[:code.start()].strip() or name) if code else name


def similar_courses(name, records, exclude=None):
    target, code = course_identity(name)
    matches = []
    for record in records:
        if record["id"] == exclude:
            continue
        candidate, candidate_code = course_identity(record["name"])
        if (target and target == candidate or code and code == candidate_code or
                min(len(target), len(candidate)) >= 4 and SequenceMatcher(None, target, candidate).ratio() >= 0.86):
            matches.append(record)
    return matches
