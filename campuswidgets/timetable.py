import json
from datetime import date, datetime, time, timedelta
from uuid import UUID, uuid4

from .attendance import ATTENDANCE, DEFAULT_ATTENDANCE, MAX_COURSE_LEAD, attendance_fields, attendance_for_week, checked_attendance
from .course_catalog import CourseCatalog, DEFAULT_COURSE_TYPE


DEFAULT_PERIODS = [
    ["08:00", "08:45"], ["08:55", "09:40"], ["10:00", "10:45"], ["10:55", "11:40"],
    ["14:00", "14:45"], ["14:55", "15:40"], ["16:00", "16:45"], ["16:55", "17:40"],
]
MAX_PERIODS = 24
MAX_WEEKS = 60


def valid_periods(periods):
    try:
        if not isinstance(periods, list) or not 1 <= len(periods) <= MAX_PERIODS:
            raise ValueError
        previous_end = time.min
        result = []
        for start, end in periods:
            start_time, end_time = time.fromisoformat(start), time.fromisoformat(end)
            if any(value.tzinfo or value.second or value.microsecond for value in (start_time, end_time)):
                raise ValueError
            if not previous_end <= start_time < end_time:
                raise ValueError
            result.append([start_time.isoformat(timespec="minutes"), end_time.isoformat(timespec="minutes")])
            previous_end = end_time
        return result
    except (TypeError, ValueError) as error:
        raise ValueError("每节的结束时间须晚于开始时间，节次间按时间排列且不能重叠。") from error


def identifier(value):
    return str(UUID(value)) if value else str(uuid4())


def field(value, required=False):
    if not isinstance(value, str) or len(value.strip()) > 120 or (required and not value.strip()):
        raise ValueError("请检查名称、教室和教师，名称为必填，最多 120 字。")
    return value.strip()


def week_number(term, day):
    week = (day - date.fromisoformat(term["start_date"])).days // 7 + 1
    return week if 1 <= week <= term["week_count"] else None


class Timetable:
    def __init__(self, db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS terms (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, start_date TEXT NOT NULL,
                week_count INTEGER NOT NULL, periods TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS term_courses (
                id TEXT PRIMARY KEY, term_id TEXT NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
                name TEXT NOT NULL, weekday INTEGER NOT NULL, weeks TEXT NOT NULL,
                first_period INTEGER NOT NULL, last_period INTEGER NOT NULL,
                room TEXT NOT NULL, teacher TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS term_courses_day ON term_courses(term_id, weekday);
            CREATE TABLE IF NOT EXISTS timetable_defaults (id INTEGER PRIMARY KEY CHECK(id = 1), periods TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS course_notices (
                course_id TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(course_id, day)
            );
            CREATE TABLE IF NOT EXISTS course_attendance (
                scope TEXT NOT NULL, course_id TEXT NOT NULL, attendance TEXT NOT NULL,
                PRIMARY KEY(scope, course_id)
            );
            CREATE TABLE IF NOT EXISTS course_notice_offsets (
                scope TEXT NOT NULL, course_id TEXT NOT NULL, starts TEXT NOT NULL, offset INTEGER NOT NULL,
                PRIMARY KEY(scope, course_id, starts, offset)
            );
            CREATE TABLE IF NOT EXISTS term_attendance_weeks (
                course_id TEXT NOT NULL REFERENCES term_courses(id) ON DELETE CASCADE,
                week INTEGER NOT NULL, attendance TEXT NOT NULL, PRIMARY KEY(course_id, week)
            );
            CREATE TRIGGER IF NOT EXISTS clear_term_course_preferences AFTER DELETE ON term_courses BEGIN
                DELETE FROM course_attendance WHERE scope = 'term' AND course_id = OLD.id;
                DELETE FROM course_notice_offsets WHERE scope = 'term' AND course_id = OLD.id;
            END;
            CREATE TRIGGER IF NOT EXISTS clear_legacy_course_preferences AFTER DELETE ON courses BEGIN
                DELETE FROM course_attendance WHERE scope = 'legacy' AND course_id = OLD.id;
                DELETE FROM course_notice_offsets WHERE scope = 'legacy' AND course_id = OLD.id;
            END;
        """)
        self.catalog = CourseCatalog(db)

    def defaults(self):
        row = self.db.execute("SELECT periods FROM timetable_defaults").fetchone()
        return json.loads(row["periods"]) if row else [period.copy() for period in DEFAULT_PERIODS]

    def save_defaults(self, periods):
        periods = valid_periods(periods)
        self.db.execute("INSERT OR REPLACE INTO timetable_defaults VALUES (1, ?)", (json.dumps(periods),))

    def terms(self):
        return [dict(row, periods=json.loads(row["periods"]))
                for row in self.db.execute("SELECT * FROM terms ORDER BY start_date DESC, name, id")]

    def save_term(self, record):
        try:
            start = date.fromisoformat(record["start_date"])
            term_id = identifier(record.get("id"))
            week_count = record["week_count"]
            if start.weekday() != 0 or type(week_count) is not int or not 1 <= week_count <= MAX_WEEKS:
                raise ValueError
            start + timedelta(weeks=week_count)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"请选择第 1 周的周一，周数须为 1 至 {MAX_WEEKS}。") from error
        periods = valid_periods(record["periods"])
        for course in self.records(term_id):
            if course["last_period"] > len(periods) or max(course["weeks"]) > week_count:
                raise ValueError("已有课程使用了要移除的节次或周次，请先修改相应课程。")
        self.db.execute("""
            INSERT INTO terms VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, start_date=excluded.start_date,
                week_count=excluded.week_count, periods=excluded.periods
        """, (term_id, field(record["name"], required=True), start.isoformat(), week_count, json.dumps(periods)))
        return term_id

    def records(self, term_id=None, weekday=None):
        query = """SELECT c.*, a.attendance, m.category_id, m.course_type,
                   (SELECT json_group_object(week, attendance) FROM term_attendance_weeks WHERE course_id = c.id)
                   AS attendance_weeks FROM term_courses c LEFT JOIN course_attendance a
                   ON a.scope = 'term' AND a.course_id = c.id
                   LEFT JOIN term_course_metadata m ON m.course_id = c.id"""
        params = []
        if term_id is not None:
            query += " WHERE term_id = ?"
            params.append(term_id)
            if weekday is not None:
                query += " AND weekday = ?"
                params.append(weekday)
        results = []
        for row in self.db.execute(query + " ORDER BY weekday, first_period, last_period, name, id", params):
            course = dict(attendance_fields(row), weeks=json.loads(row["weeks"]))
            if not course.get("course_type") or course["course_type"] == DEFAULT_COURSE_TYPE:
                course.pop("course_type", None)
            overrides = json.loads(course.pop("attendance_weeks"))
            if overrides:
                course["attendance_weeks"] = overrides
            results.append(course)
        return results

    def set_attendance(self, scope, ids, attendance):
        for course_id in ids:
            if attendance == DEFAULT_ATTENDANCE:
                self.db.execute("DELETE FROM course_attendance WHERE scope = ? AND course_id = ?", (scope, course_id))
            else:
                self.db.execute("INSERT OR REPLACE INTO course_attendance VALUES (?, ?, ?)",
                                (scope, course_id, attendance))

    def delete_term(self, term_id):
        with self.db:
            self.remove_term(term_id)

    def remove_term(self, term_id):
        self.db.execute("""
            DELETE FROM course_notices WHERE course_id IN (SELECT id FROM term_courses WHERE term_id = ?)
        """, (term_id,))
        self.db.execute("DELETE FROM terms WHERE id = ?", (term_id,))

    def save_course(self, record, related_ids=(), related_fields=("attendance",), *, apply_type=False):
        attendance = checked_attendance(record)
        try:
            term = next((term for term in self.terms() if term["id"] == record["term_id"]), None)
            weekday, first, last = (record[key] for key in ("weekday", "first_period", "last_period"))
            weeks = record["weeks"]
            course_id = identifier(record.get("id"))
            if (term is None or any(type(value) is not int for value in (weekday, first, last))
                    or not 0 <= weekday <= 6 or not 1 <= first <= last <= len(term["periods"])
                    or not isinstance(weeks, list) or not weeks
                    or any(type(week) is not int or not 1 <= week <= term["week_count"] for week in weeks)):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError("请检查学期、星期、上课周次和起止节次。") from error
        overrides = record.get("attendance_weeks", {})
        if (not isinstance(overrides, dict) or any(key not in set(map(str, weeks)) or not isinstance(value, str)
                                                   or value not in ATTENDANCE for key, value in overrides.items())):
            raise ValueError("到课类型的生效周次必须在课程的上课周次内。")
        self.db.execute("""
            INSERT INTO term_courses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET
                term_id=excluded.term_id, name=excluded.name, weekday=excluded.weekday, weeks=excluded.weeks,
                first_period=excluded.first_period, last_period=excluded.last_period, room=excluded.room,
                teacher=excluded.teacher
        """, (course_id, term["id"], field(record["name"], required=True), weekday,
              json.dumps(sorted(set(weeks))), first, last, field(record["room"]), field(record["teacher"])))
        self.catalog.save_metadata(dict(record, name=field(record["name"], required=True)), course_id,
                                   apply_to_category=apply_type)
        self.set_attendance("term", (course_id,), attendance)
        self.db.execute("DELETE FROM term_attendance_weeks WHERE course_id = ?", (course_id,))
        self.db.executemany("INSERT INTO term_attendance_weeks VALUES (?, ?, ?)", (
            (course_id, int(week), label) for week, label in overrides.items() if label != attendance
        ))
        for column in ("room", "teacher"):
            if column in related_fields:
                self.db.executemany(f"UPDATE term_courses SET {column} = ? WHERE id = ? AND term_id = ?",
                                    ((field(record[column]), selected, term["id"]) for selected in related_ids))
        if "attendance" in related_fields:
            if isinstance(related_ids, dict):
                self.apply_attendance_weeks(term["id"], related_ids, attendance)
            else:
                self.set_attendance("term", related_ids, attendance)

        return course_id

    def apply_attendance_weeks(self, term_id, selections, attendance):
        for course in self.records(term_id):
            selected = selections.get(course["id"])
            if selected is None:
                continue
            selected = set(selected)
            full = set(course["weeks"])
            if not selected or not selected <= full:
                raise ValueError(f'「{course["name"]}」的应用周次须在实际开课周次内。')
            if selected == full:
                self.set_attendance("term", (course["id"],), attendance)
                self.db.execute("DELETE FROM term_attendance_weeks WHERE course_id = ?", (course["id"],))
            else:
                self.db.executemany("INSERT OR REPLACE INTO term_attendance_weeks VALUES (?, ?, ?)",
                                    ((course["id"], week, attendance) for week in selected))

    def day_courses(self, term, week, weekday):
        if week is None:
            return []
        periods = term["periods"]
        return [dict(row, start=periods[row["first_period"] - 1][0], end=periods[row["last_period"] - 1][1],
                     attendance=attendance_for_week(row, week))
                for row in self.records(term["id"], weekday) if week in row["weeks"]]

    def course_countdown(self, now, term, legacy_courses):
        occurrences = []
        if term:
            first_day = date.fromisoformat(term["start_date"])
            periods = term["periods"]
            for course in self.records(term["id"]):
                for week in course["weeks"]:
                    day = first_day + timedelta(weeks=week - 1, days=course["weekday"])
                    if day >= now.date():
                        occurrences.append((day, dict(course, attendance=attendance_for_week(course, week)),
                                            periods[course["first_period"] - 1][0],
                                            periods[course["last_period"] - 1][1]))
        else:
            for offset in range(8):
                day = now.date() + timedelta(days=offset)
                for course in legacy_courses(day.weekday()):
                    occurrences.append((day, course, course["start"], course["end"]))
        running, upcoming = [], []
        for day, course, start, end in occurrences:
            starts = datetime.combine(day, time.fromisoformat(start))
            ends = datetime.combine(day, time.fromisoformat(end))
            if starts > now:
                upcoming.append((starts, course, starts))
            elif ends > now:
                running.append((ends, course, starts))
        result = []
        for phase, candidates in (("end", running), ("start", upcoming)):
            if candidates:
                target, course, starts = min(candidates, key=lambda entry: (entry[0], entry[1]["name"], entry[1]["id"]))
                result.append(dict(name=course["name"], phase=phase, due=target.isoformat(timespec="seconds"),
                                   room=course.get("room", ""), teacher=course.get("teacher", ""),
                                   attendance=course.get("attendance", DEFAULT_ATTENDANCE)))
                if phase == "end":
                    result[-1]["interval_start"] = starts.isoformat(timespec="seconds")
        return result

    def claim_notices(self, now, offsets, legacy_courses, legacy_offset=0):
        largest = max((lead for leads in offsets.values() for lead in leads), default=0)
        if not 0 < largest <= MAX_COURSE_LEAD:
            return []
        last = now + timedelta(seconds=largest)
        notices = []
        terms = self.terms()
        for day in dict.fromkeys((now.date(), last.date())):
            active = [(term, week_number(term, day)) for term in terms]
            active = [(term, week) for term, week in active if week is not None]
            courses = [row for term, week in active for row in self.day_courses(term, week, day.weekday())]
            if not active:
                courses = legacy_courses(day.weekday())
            for course in courses:
                start = datetime.combine(day, time.fromisoformat(course["start"]))
                if not now < start <= last:
                    continue
                attendance = course.get("attendance", DEFAULT_ATTENDANCE)
                elapsed = {lead for lead in offsets.get(attendance, ()) if start - now <= timedelta(seconds=lead)}
                if not elapsed:
                    continue
                key = ("term" if active else "legacy", course["id"], start.isoformat())
                done = {row[0] for row in self.db.execute("""
                    SELECT offset FROM course_notice_offsets WHERE scope = ? AND course_id = ? AND starts = ?
                """, key)}
                if legacy_offset and self.db.execute("SELECT 1 FROM course_notices WHERE course_id = ? AND day = ?",
                                                     (course["id"], day.isoformat())).fetchone():
                    done.update(lead for lead in elapsed if lead >= legacy_offset)
                current = min(elapsed)
                for lead in elapsed - done:
                    inserted = self.db.execute("INSERT OR IGNORE INTO course_notice_offsets VALUES (?, ?, ?, ?)",
                                               (*key, lead)).rowcount
                    if inserted and lead == current:
                        notices.append(dict(course, starts_at=start, lead=lead, attendance=attendance))
        return sorted(notices, key=lambda row: row["starts_at"])

    def export_term(self, term_id):
        term = next((t for t in self.terms() if t["id"] == term_id), None)
        if term is None:
            raise ValueError("请选择有效学期")
        timetable = dict(terms=[term], courses=self.records(term_id), categories=self.catalog.categories(term_id))
        return dict(version=4, courses=[], events=[], timetable=timetable)

    def export_data(self):
        return dict(defaults=self.defaults(), terms=self.terms(), courses=self.records(),
                    categories=self.catalog.categories())

    def import_data(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("JSON 缺少学期课表。")
        for key, save in (("terms", self.save_term), ("courses", self.save_course)):
            if key == "courses":
                self.catalog.import_categories(payload.get("categories", []))
            records = payload.get(key)
            if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
                raise ValueError("学期课表记录格式错误。")
            ids = set()
            for row in records:
                try:
                    record_id = identifier(row.get("id"))
                    if record_id in ids:
                        raise ValueError
                    ids.add(record_id)
                    save(dict(row, id=record_id))
                except (KeyError, AttributeError, TypeError) as error:
                    raise ValueError("学期课表记录格式错误。") from error
        if "defaults" in payload:
            self.save_defaults(payload["defaults"])
