import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from .adaptive_plan import ASSIGNMENT_PREFIX
from .adaptive_store import AdaptiveStore
from .attendance import DEFAULT_ATTENDANCE, attendance_fields, checked_attendance
from .course_catalog import DEFAULT_COURSE_TYPE, checked_course_type, normalized_name
from .event_options import (
    COLOR_FIELDS, KINDS, OPTION_FIELDS, EventOptionError, clean_repeat, countdown_day_target, next_occurrence, valid_link,
)
from .timetable import Timetable
from .todo import TodoStore
from .sleep_store import SleepStore
from .activity import ActivityStore
from .mood import MoodStore
from .life_goals import import_goals
from .nutrition import NutritionStore, TYPES as NUTRITION_TYPES

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
EXAM_KINDS = ("quiz", "exam")
LEADS = {300: "5 分钟", 600: "10 分钟", 900: "15 分钟", 1800: "30 分钟",
         3600: "1 小时", 86400: "1 天", 172800: "2 天"}
MAX_LEAD = 3650 * 86400 + 86399
DEMO = (
    (0, "线性代数", "08:30", "10:00", "理科楼 201"),
    (0, "学术英语", "14:00", "15:30", "外语楼 305"),
    (1, "计算机基础", "10:15", "11:45", "实验楼 102"),
    (2, "概率论", "09:00", "10:30", "理科楼 203"),
    (3, "大学物理", "13:30", "15:00", "实验楼 404"),
    (4, "设计导论", "10:00", "11:30", "艺术楼 210"),
    (5, "阅读讨论", "10:00", "11:00", "图书馆 302"),
    (6, "学习小组", "15:00", "16:00", "图书馆 202"),
)


def clean_record(group, record, version=2):
    if not isinstance(record, dict):
        raise ValueError("每条记录必须是 JSON 对象。")
    try:
        record_id = str(UUID(str(record["id"]))) if "id" in record else str(uuid4())
        name = record["name"]
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ValueError
        name = name.strip()
        if group == "courses":
            weekday, start, end, room = (record[key] for key in ("weekday", "start", "end", "room"))
            start_time, end_time = time.fromisoformat(start), time.fromisoformat(end)
            if (type(weekday) is not int or weekday not in range(7)
                    or not isinstance(room, str) or len(room.strip()) > 120
                    or not start_time < end_time or start_time.tzinfo or end_time.tzinfo
                    or any((start_time.second, start_time.microsecond, end_time.second, end_time.microsecond))):
                raise ValueError
            course = dict(id=record_id, name=name, weekday=weekday, start=start_time.isoformat(timespec="minutes"),
                          end=end_time.isoformat(timespec="minutes"), room=room.strip())
            teacher = record.get("teacher", "")
            if not isinstance(teacher, str) or len(teacher.strip()) > 120:
                raise ValueError
            if teacher.strip():
                course["teacher"] = teacher.strip()
            attendance = checked_attendance(record)
            if attendance != DEFAULT_ATTENDANCE:
                course["attendance"] = attendance
            course_type = checked_course_type(record)
            if course_type != DEFAULT_COURSE_TYPE:
                course["course_type"] = course_type
            return course
        kind, due, leads = (record[key] for key in ("kind", "due", "leads"))
        due = datetime.fromisoformat(due)
        if (kind not in KINDS or due.tzinfo is not None or due.microsecond or due.year < 1900
                or not isinstance(leads, list)):
            raise ValueError
        if version == 1:
            if any(type(lead) is not int or lead not in (1440, 60, 30, 10) for lead in leads):
                raise ValueError
            leads = [lead * 60 for lead in leads]
        if any(type(lead) is not int or not 0 < lead <= MAX_LEAD for lead in leads):
            raise ValueError
        event = dict(id=record_id, name=name, kind=kind, due=due.isoformat(timespec="seconds"),
                     leads=sorted(set(leads), reverse=True))
        if kind in EXAM_KINDS and record.get("category_id"):
            event["category_id"] = str(UUID(str(record["category_id"])))
        if kind == "quiz" and record.get("quiz_course_id"):
            event["quiz_course_id"] = str(UUID(str(record["quiz_course_id"])))
        if kind == "assignment" and record.get("submission_course_id"):
            event["submission_course_id"] = str(UUID(str(record["submission_course_id"])))
        location = record.get("location", "")
        if not isinstance(location, str) or len(location.strip()) > 160:
            raise ValueError
        if location.strip():
            event["location"] = location.strip()
        url = record.get("url", "")
        if not isinstance(url, str) or (url.strip() and not valid_link(url.strip())):
            raise EventOptionError("链接须为有效的 http 或 https 地址。")
        if url.strip():
            event["url"] = url.strip()
        if record.get("end"):
            end = datetime.fromisoformat(record["end"])
            if end.tzinfo is not None or end.microsecond or end <= due:
                raise EventOptionError("结束时间须晚于开始时间。")
            event["end"] = end.isoformat(timespec="seconds")
        for key in COLOR_FIELDS:
            if key in record:
                value = record[key]
                if type(value) is not int or not 0 <= value <= 86400:
                    raise EventOptionError("倒计时变色时间须在 0 到 24 小时之间。")
                event[key] = value
        if record.get("repeat") is not None:
            event["repeat"] = clean_repeat(record["repeat"])
            anchor = datetime.fromisoformat(record.get("repeat_anchor", event["due"]))
            if anchor.tzinfo is not None or anchor.microsecond or anchor.year < 1900 or anchor > due:
                raise EventOptionError("重复规则的起始时间有误。")
            event["repeat_anchor"] = anchor.isoformat(timespec="seconds")
        for option in ("delete_on_final", "countdown"):
            enabled = record.get(option, False)
            if type(enabled) is not bool:
                raise ValueError
            if option == "countdown" and enabled and not leads and "end" not in event:
                raise ValueError
            if enabled and (option != "delete_on_final" or "repeat" not in event or event["repeat"].get("count")):
                event[option] = True
        for field, kinds, lower, upper in (("travel_minutes", ("personal", "school"), 0, 1440),
                                           ("assignment_minutes", ("assignment",), 1, 60000)):
            if event["kind"] in kinds and field in record:
                value = record[field]
                if type(value) is not int or not lower <= value <= upper:
                    raise EventOptionError(f"预计时长须为 {lower} 至 {upper} 分钟。")
                event[field] = value
        priority = record.get("reminder_priority", "normal")
        if priority not in ("normal", "high"):
            raise EventOptionError("提醒优先级须为普通或高。")
        if priority == "high":
            event["reminder_priority"] = priority
        important = record.get("planner_important", False)
        if type(important) is not bool:
            raise EventOptionError("作息规划设置须为布尔值。")
        if important:
            event["planner_important"] = True
        allow_route = record.get("allow_route", False)
        if type(allow_route) is not bool:
            raise EventOptionError("路线查询设置须为布尔值。")
        if allow_route and event.get("countdown") and event.get("location"):
            event["allow_route"] = True
        if record.get("completed", False) is True:
            event["completed"] = True
        return event
    except EventOptionError:
        raise
    except (KeyError, TypeError, ValueError) as error:
        message = "请检查名称、星期、教室与上课时间，结束时间须晚于开始时间。"
        if group == "events":
            message = "请检查事件信息。启用「倒计时提醒」时，至少需要设置一个提前提醒。"
        raise ValueError(message) from error


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        try:
            self.initialize()
        except Exception:
            self.db.close()
            raise

    def initialize(self):
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS courses (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, weekday INTEGER NOT NULL,
                start TEXT NOT NULL, end TEXT NOT NULL, room TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS wake_greetings (day TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS course_teachers (
                course_id TEXT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
                teacher TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                due TEXT NOT NULL, leads TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS events_due ON events(due);
            CREATE TABLE IF NOT EXISTS dispatched (
                event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                due TEXT NOT NULL, lead INTEGER NOT NULL,
                PRIMARY KEY(event_id, due, lead)
            );
            CREATE TABLE IF NOT EXISTS event_auto_delete (
                event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS event_countdowns (
                event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS countdown_snapshots (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, due TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS event_completions (
                event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE, due TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS event_locations (
                event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE, location TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS event_options (
                event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
                ends TEXT,
                details TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS countdown_days (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, target TEXT NOT NULL,
                show_on_desktop INTEGER NOT NULL DEFAULT 0, repeat_rule TEXT
            );
            CREATE TABLE IF NOT EXISTS countdown_locations (
                snapshot_id TEXT PRIMARY KEY REFERENCES countdown_snapshots(id) ON DELETE CASCADE, location TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS recycle_bin (
                id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, name TEXT NOT NULL,
                deleted_at TEXT NOT NULL, payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS restored_event_deadlines (
                event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE, due TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS life_goals (
                kind TEXT NOT NULL, day TEXT NOT NULL, amount INTEGER NOT NULL,
                PRIMARY KEY (kind, day)
            );
            CREATE TABLE IF NOT EXISTS pomodoro_daily (
                day TEXT NOT NULL, phase TEXT NOT NULL CHECK (phase IN ('focus', 'break')),
                milliseconds INTEGER NOT NULL CHECK (milliseconds >= 0),
                PRIMARY KEY (day, phase)
            );
            CREATE TABLE IF NOT EXISTS pomodoro_pause (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                phase TEXT NOT NULL CHECK (phase IN ('focus', 'break')),
                seconds REAL NOT NULL CHECK (seconds > 0 AND seconds <= 10800)
            );
            CREATE TABLE IF NOT EXISTS pomodoro_pause_focus (
                id INTEGER PRIMARY KEY REFERENCES pomodoro_pause(id) ON DELETE CASCADE,
                minutes INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 180)
            );
            CREATE TABLE IF NOT EXISTS pomodoro_pause_study (
                id INTEGER PRIMARY KEY REFERENCES pomodoro_pause(id) ON DELETE CASCADE,
                study_task_id TEXT NOT NULL, auto_complete INTEGER NOT NULL
            );
        """)
        with self._write_transaction():
            day_columns = {row["name"] for row in self.db.execute("PRAGMA table_info(countdown_days)")}
            if "show_on_desktop" not in day_columns:
                self.db.execute("ALTER TABLE countdown_days ADD COLUMN show_on_desktop INTEGER NOT NULL DEFAULT 0")
            if "repeat_rule" not in day_columns:
                self.db.execute("ALTER TABLE countdown_days ADD COLUMN repeat_rule TEXT")
        self._upgrade_reminder_units()
        self.timetable = Timetable(self.db)
        self.todos = TodoStore(self.db, self._write_transaction, self._archive)
        self.sleep = SleepStore(self.db, self._write_transaction, self._archive)
        self.mood = MoodStore(self.db, self._write_transaction, self._archive)
        self.activity = ActivityStore(self.db, self._write_transaction, self._archive)
        self.nutrition = NutritionStore(self.db, self._write_transaction, self._archive)
        self.adaptive = AdaptiveStore(self.db, self._write_transaction, self.planning_task)

    def planning_task(self, key):
        if not key.startswith(ASSIGNMENT_PREFIX):
            return self.todos.get(key)
        event_id, _, due = key.removeprefix(ASSIGNMENT_PREFIX).partition("@")
        events = self.events(event_id=event_id)
        if not events or events[0]["kind"] != "assignment" or events[0]["due"] != due:
            return None
        event = events[0]
        return dict(id=key, title=event["name"], deadline_at=due, due_at=None,
                    completed_at=due if event.get("completed") else None)

    def claim_wake_greeting(self, day):
        with self.db:
            result = self.db.execute("INSERT OR IGNORE INTO wake_greetings VALUES (?)", (day.isoformat(),))
            return result.rowcount == 1

    def add_pomodoro_time(self, phase, portions):
        with self.db:
            self._add_pomodoro_time(phase, portions)

    def _add_pomodoro_time(self, phase, portions):
        self.db.executemany("""
            INSERT INTO pomodoro_daily VALUES (?, ?, ?)
            ON CONFLICT(day, phase) DO UPDATE SET milliseconds = milliseconds + excluded.milliseconds
        """, ((day.isoformat(), phase, elapsed) for day, elapsed in portions.items()))

    def save_pomodoro_progress(self, segments, phase, paused, *, focus_minutes=None,
                               study_task_id=None, auto_complete=False, plan_block_id=None):
        with self.db:
            for segment_phase, portions, *link in segments:
                self._add_pomodoro_time(segment_phase, portions)
                if link and link[0]:
                    key, start, end = link[0]
                    self.db.execute("""INSERT INTO adaptive_focus (block_id, start, end, milliseconds)
                                       SELECT id, ?, ?, ? FROM adaptive_blocks WHERE id = ?""",
                                    (start, end, sum(portions.values()), key))
                elif segment_phase == "focus" and len(link) > 1 and link[1]:
                    # A scheduled block already contributes via adaptive_focus. Attribute
                    # standalone time to the task at segment end, not the timer's next link.
                    self.db.execute("UPDATE todos SET manual_focus_ms=manual_focus_ms+? WHERE id=?",
                                    (sum(portions.values()), link[1]))
            if paused:
                self.db.execute("INSERT OR REPLACE INTO pomodoro_pause VALUES (1, ?, ?)", (phase, paused))
                if phase == "focus":
                    if focus_minutes is not None:
                        self.db.execute("INSERT INTO pomodoro_pause_focus VALUES (1, ?)", (focus_minutes,))
                    if study_task_id:
                        self.db.execute("INSERT INTO pomodoro_pause_study VALUES (1, ?, ?)",
                                        (study_task_id, auto_complete))
                    if plan_block_id:
                        self.db.execute("INSERT INTO adaptive_pause SELECT 1, id FROM adaptive_blocks WHERE id=?",
                                        (plan_block_id,))
            else:
                self.db.execute("DELETE FROM pomodoro_pause WHERE id = 1")

    def pomodoro_pause(self):
        return self.db.execute("SELECT phase, seconds FROM pomodoro_pause WHERE id = 1").fetchone()

    def pomodoro_focus_minutes(self):
        row = self.db.execute("SELECT minutes FROM pomodoro_pause_focus WHERE id = 1").fetchone()
        return row["minutes"] if row else None

    def pomodoro_focus_task(self):
        return self.db.execute("SELECT study_task_id, auto_complete FROM pomodoro_pause_study WHERE id = 1").fetchone()

    def pomodoro_plan_block(self):
        row = self.db.execute("SELECT block_id FROM adaptive_pause WHERE id=1").fetchone()
        return row["block_id"] if row else None

    def goal_history(self, key, last):
        return [(date.fromisoformat(row[0]), row[1] / 60 if key == "sleep" else row[1])
                for row in self.db.execute("SELECT day, amount FROM life_goals WHERE kind=? AND day<=? ORDER BY day DESC",
                                           (key, last.isoformat()))]

    def pomodoro_totals(self, day):
        return dict(self.db.execute("SELECT phase, milliseconds FROM pomodoro_daily WHERE day = ?",
                                    (day.isoformat(),)).fetchall())

    def _upgrade_reminder_units(self):
        if self.db.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("PRAGMA user_version").fetchone()[0] >= 2:
                return
            for row in self.db.execute("SELECT id, due, leads FROM events").fetchall():
                due = datetime.fromisoformat(row["due"]).isoformat(timespec="seconds")
                leads = [lead * 60 for lead in json.loads(row["leads"])]
                self.db.execute("UPDATE events SET due = ?, leads = ? WHERE id = ?",
                                (due, json.dumps(leads), row["id"]))
            history = self.db.execute("SELECT event_id, due, lead FROM dispatched").fetchall()
            self.db.execute("DELETE FROM dispatched")
            self.db.executemany("INSERT INTO dispatched VALUES (?, ?, ?)", (
                (row["event_id"], datetime.fromisoformat(row["due"]).isoformat(timespec="seconds"), row["lead"] * 60)
                for row in history
            ))
            self.db.execute("PRAGMA user_version = 2")

    def courses(self, weekday=None):
        query = """SELECT c.*, a.attendance, t.teacher, k.course_type FROM courses c LEFT JOIN course_attendance a
                   ON a.scope = 'legacy' AND a.course_id = c.id
                   LEFT JOIN course_teachers t ON t.course_id = c.id
                   LEFT JOIN legacy_course_types k ON k.course_id = c.id"""
        params = ()
        if weekday is not None:
            query += " WHERE weekday = ?"
            params = (weekday,)
        courses = [attendance_fields(row) for row in self.db.execute(query + " ORDER BY weekday, start, name, id", params)]
        for course in courses:
            if course["teacher"] is None:
                course.pop("teacher")
            if course["course_type"] is None:
                course.pop("course_type")
        return courses

    def set_legacy_teachers(self, ids, teacher):
        if teacher:
            self.db.executemany("""INSERT INTO course_teachers SELECT id, ? FROM courses WHERE id = ?
                                   ON CONFLICT(course_id) DO UPDATE SET teacher=excluded.teacher""",
                                ((teacher, course_id) for course_id in ids))
        else:
            self.db.executemany("DELETE FROM course_teachers WHERE course_id = ?", ((course_id,) for course_id in ids))

    def events(self, after=None, *, event_id=None, repeating_at=None):
        query = """
            SELECT events.*, locations.location, options.details AS event_details,
                EXISTS(SELECT 1 FROM event_auto_delete WHERE event_id = events.id) AS delete_on_final,
                EXISTS(SELECT 1 FROM event_countdowns WHERE event_id = events.id) AS countdown,
                EXISTS(SELECT 1 FROM event_completions WHERE event_id = events.id AND due = events.due) AS completed
            FROM events LEFT JOIN event_locations locations ON locations.event_id = events.id
            LEFT JOIN event_options options ON options.event_id = events.id
        """
        params = ()
        if after is not None:
            query += " WHERE due > ?"
            params = (after.isoformat(timespec="seconds"),)
        elif event_id is not None:
            query += " WHERE events.id = ?"
            params = (event_id,)
        elif repeating_at is not None:
            query += """ WHERE events.due <= ? AND options.ends > ?
                         AND json_extract(options.details, '$.repeat') IS NOT NULL"""
            cutoff = repeating_at.isoformat(timespec="seconds")
            params = (cutoff, cutoff)
        results = []
        for row in self.db.execute(query + " ORDER BY due, name, id", params):
            event = dict(row, leads=json.loads(row["leads"]))
            event.update(json.loads(event.pop("event_details") or "{}"))
            if event["location"] is None:
                event.pop("location")
            for option in ("delete_on_final", "countdown", "completed"):
                if event.pop(option):
                    event[option] = True
            results.append(event)
        return results

    def _upsert(self, group, record):
        if group == "courses":
            self.db.execute("""
                INSERT INTO courses VALUES (:id, :name, :weekday, :start, :end, :room)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, weekday=excluded.weekday,
                    start=excluded.start, end=excluded.end, room=excluded.room
            """, record)
            self.timetable.set_attendance("legacy", (record["id"],), checked_attendance(record))
            self.set_legacy_teachers((record["id"],), record.get("teacher", ""))
            self.timetable.catalog.set_legacy_type((record["id"],), checked_course_type(record))
        elif group == "events":
            self.db.execute("""
                INSERT INTO events VALUES (:id, :name, :kind, :due, :leads)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, kind=excluded.kind,
                    due=excluded.due, leads=excluded.leads
            """, dict(record, leads=json.dumps(record["leads"])))
            options = {key: record[key] for key in OPTION_FIELDS if key in record}
            category_id = self.timetable.catalog.resolve(options.pop("category_id", None))
            if category_id:
                options["category_id"] = category_id
            if options:
                self.db.execute("INSERT OR REPLACE INTO event_options VALUES (?, ?, ?)",
                                (record["id"], record.get("end"), json.dumps(options, ensure_ascii=False)))
            else:
                self.db.execute("DELETE FROM event_options WHERE event_id = ?", (record["id"],))
            if record.get("location"):
                self.db.execute("INSERT OR REPLACE INTO event_locations VALUES (?, ?)",
                                (record["id"], record["location"]))
            else:
                self.db.execute("DELETE FROM event_locations WHERE event_id = ?", (record["id"],))
            for option, table in (("delete_on_final", "event_auto_delete"), ("countdown", "event_countdowns")):
                if record.get(option):
                    self.db.execute(f"INSERT OR IGNORE INTO {table} VALUES (?)", (record["id"],))
                else:
                    self.db.execute(f"DELETE FROM {table} WHERE event_id = ?", (record["id"],))
            self.db.execute("DELETE FROM countdown_snapshots WHERE id = ?", (record["id"],))
            if record.get("delete_on_final"):
                self.db.execute("DELETE FROM restored_event_deadlines WHERE event_id = ? AND due != ?",
                                (record["id"], record["due"]))
            else:
                self.db.execute("DELETE FROM restored_event_deadlines WHERE event_id = ?", (record["id"],))
            if record.get("completed"):
                self.db.execute("INSERT OR REPLACE INTO event_completions VALUES (?, ?)", (record["id"], record["due"]))
            else:
                self.db.execute("DELETE FROM event_completions WHERE event_id = ?", (record["id"],))
        else:
            raise ValueError("未知记录类型。")

    def save(self, group, record, related_ids=(), related_fields=("attendance",), *, apply_type=False):
        validated = clean_record(group, record)
        with self.db:
            self._upsert(group, validated)
            if group == "courses" and related_ids:
                if "room" in related_fields:
                    self.db.executemany("UPDATE courses SET room = ? WHERE id = ?",
                                        ((validated["room"], course_id) for course_id in related_ids))
                if "teacher" in related_fields:
                    self.set_legacy_teachers(related_ids, validated.get("teacher", ""))
                if "attendance" in related_fields:
                    self.timetable.set_attendance("legacy", related_ids, checked_attendance(validated))
            if group == "courses" and apply_type:
                category = normalized_name(validated["name"])
                matches = [row["id"] for row in self.courses() if normalized_name(row["name"]) == category]
                self.timetable.catalog.set_legacy_type(matches, checked_course_type(validated))

    def delete(self, group, record_id, now=None):
        if group not in ("courses", "events", "term_courses"):
            raise ValueError("未知记录类型。")
        if group == "events":
            with self._write_transaction():
                records = self.events(event_id=record_id)
                if records:
                    self._trash_event(records[0], now or datetime.now())
        else:
            with self.db:
                self.db.execute(f"DELETE FROM {group} WHERE id = ?", (record_id,))

    def delete_records(self, group, records, now=None):
        if group not in ("courses", "events"):
            raise ValueError("未知记录类型。")
        now = now or datetime.now()
        with self._write_transaction():
            for record in records:
                if group == "events":
                    if record.get("legacy_countdown"):
                        for snapshot in self._legacy_snapshots("snapshots.id = ? AND snapshots.due = ?",
                                                               (record["id"], record["due"])):
                            self._trash_legacy(snapshot, now)
                    else:
                        self.delete(group, record["id"], now)
                else:
                    table = "term_courses" if "term_id" in record else "courses"
                    self.db.execute(f"DELETE FROM {table} WHERE id = ?", (record["id"],))

    @contextmanager
    def _write_transaction(self):
        if not self.db.in_transaction:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                yield
            return
        self.db.execute("SAVEPOINT recycle_write")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK TO recycle_write")
            raise
        finally:
            self.db.execute("RELEASE recycle_write")

    def _archive(self, kind, name, payload, now):
        self.db.execute("INSERT INTO recycle_bin (kind, name, deleted_at, payload) VALUES (?, ?, ?, ?)",
                        (kind, name, now.isoformat(timespec="seconds"), json.dumps(payload, ensure_ascii=False)))

    def _trash_event(self, event, now):
        history = [row["lead"] for row in self.db.execute(
            "SELECT lead FROM dispatched WHERE event_id = ? AND due = ?", (event["id"], event["due"])
        )]
        self._archive("event", event["name"], dict(record=event, history=history), now)
        self.db.execute("DELETE FROM events WHERE id = ?", (event["id"],))

    def delete_term(self, term_id, now=None):
        with self._write_transaction():
            term = next((item for item in self.timetable.terms() if item["id"] == term_id), None)
            if term is None:
                return
            courses = self.timetable.records(term_id)
            offsets = [tuple(row) for row in self.db.execute("""
                SELECT course_id, starts, offset FROM course_notice_offsets WHERE scope = 'term'
                    AND course_id IN (SELECT id FROM term_courses WHERE term_id = ?)
            """, (term_id,))]
            notices = [tuple(row) for row in self.db.execute("""
                SELECT course_id, day FROM course_notices
                    WHERE course_id IN (SELECT id FROM term_courses WHERE term_id = ?)
            """, (term_id,))]
            self._archive("term", term["name"], dict(record=term, courses=courses, offsets=offsets, notices=notices),
                          now or datetime.now())
            self.timetable.remove_term(term_id)

    def change_course_category(self, source, target=None):
        with self._write_transaction():
            self.timetable.catalog.change_category(source, target)
            if target:
                self.db.execute("""
                    UPDATE event_options SET details = json_set(details, '$.category_id', ?)
                    WHERE json_extract(details, '$.category_id') = ?
                """, (target, source))
            else:
                self.db.execute("""
                    UPDATE event_options SET details = json_remove(details, '$.category_id')
                    WHERE json_extract(details, '$.category_id') = ?
                """, (source,))
            self.db.execute("UPDATE todos SET course_id = ? WHERE course_id = ?", (target, source))

    def recycle_items(self, retention, now):
        items = []
        expired = []
        for row in self.db.execute("SELECT id, kind, name, deleted_at FROM recycle_bin ORDER BY deleted_at DESC, id DESC"):
            expires = retention.expires(datetime.fromisoformat(row["deleted_at"]))
            if expires <= now:
                expired.append((row["id"],))
            else:
                items.append(dict(row, expires_at=expires.isoformat(timespec="seconds")))
        if expired:
            with self.db:
                self.db.executemany("DELETE FROM recycle_bin WHERE id = ?", expired)
        return items

    def recycled_details(self, item_id, retention, now):
        row = self.db.execute("SELECT payload, deleted_at FROM recycle_bin WHERE id = ?", (item_id,)).fetchone()
        if row is None or retention.expires(datetime.fromisoformat(row["deleted_at"])) <= now:
            raise ValueError("该回收站项目已过期或已恢复。")
        return json.loads(row["payload"])

    def restore_recycled(self, item_id, retention, now):
        with self._write_transaction():
            row = self.db.execute("SELECT * FROM recycle_bin WHERE id = ?", (item_id,)).fetchone()
            if row is None or retention.expires(datetime.fromisoformat(row["deleted_at"])) <= now:
                raise ValueError("该回收站项目已过期或已恢复。")
            payload = json.loads(row["payload"])
            record, kind = payload["record"], row["kind"]
            if kind == "todo":
                for task in (record, *payload["children"]):
                    task["course_id"] = self.timetable.catalog.resolve(task["course_id"], preserve_unknown=True)
                self.todos.restore(record, payload["children"])
            elif kind == "mood":
                self.mood.restore(record)
            elif kind == "activity":
                self.activity.save(record, insert=True)
            elif kind in NUTRITION_TYPES:
                self.nutrition.restore(kind, record)
            elif kind == "dream":
                self.sleep.dreams.put(record)
            elif kind in ("sleep", "sleep_daily"):
                self.sleep.restore(record, daily=kind == "sleep_daily")
            elif kind == "term":
                existing_courses = {course["id"] for course in self.timetable.records()}
                if any(term["id"] == record["id"] for term in self.timetable.terms()) or any(
                    course["id"] in existing_courses for course in payload["courses"]
                ):
                    raise ValueError("已有课程或学期使用了相同的标识，回收站项目仍保留。")
                self.timetable.save_term(record)
                for course in payload["courses"]:
                    self.timetable.save_course(course)
                self.db.executemany("INSERT INTO course_notices VALUES (?, ?)", payload["notices"])
                self.db.executemany("INSERT INTO course_notice_offsets VALUES ('term', ?, ?, ?)", payload["offsets"])
            else:
                if self.events(event_id=record["id"]):
                    raise ValueError("已有事件使用了相同的标识，回收站项目仍保留。")
                self._upsert("events", clean_record("events", record))
                self.db.executemany("INSERT INTO dispatched VALUES (?, ?, ?)", (
                    (record["id"], record["due"], lead) for lead in payload["history"]
                ))
                if record.get("delete_on_final") and datetime.fromisoformat(record.get("end") or record["due"]) <= now:
                    self.db.execute("INSERT INTO restored_event_deadlines VALUES (?, ?)", (record["id"], record["due"]))
            self.db.execute("DELETE FROM recycle_bin WHERE id = ?", (item_id,))

    def discard_recycled(self, item_id):
        with self.db:
            self.db.execute("DELETE FROM recycle_bin WHERE id = ?", (item_id,))

    def add_demo(self):
        with self.db:
            for weekday, name, start, end, room in DEMO:
                record = dict(id=str(UUID(int=weekday * 24 * 60 + int(start[:2]) * 60 + int(start[3:]))),
                              weekday=weekday, name=name, start=start, end=end, room=room)
                self.db.execute("""
                    INSERT OR IGNORE INTO courses VALUES (:id, :name, :weekday, :start, :end, :room)
                """, record)

    def import_json(self, path):
        payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] not in (1, 2, 3, 4):
            raise ValueError("需要 version 为 1 至 4 的 CampusWidgets JSON 文件。")
        records = {}
        for group in ("courses", "events"):
            rows = payload.get(group)
            if not isinstance(rows, list):
                raise ValueError(f"缺少 {group} 数组。")
            records[group] = [clean_record(group, row, payload["version"]) for row in rows]
            if len({row["id"] for row in records[group]}) != len(rows):
                raise ValueError(f"{group} 中有重复的记录 ID。")
        with self._write_transaction():
            if payload["version"] >= 3:
                self.timetable.import_data(payload.get("timetable"))
            for group, rows in records.items():
                for row in rows:
                    self._upsert(group, row)
            if payload["version"] == 4:
                days = payload.get("countdown_days", [])
                if not isinstance(days, list):
                    raise ValueError("倒数日数据必须是数组。")
                for row in days:
                    if not isinstance(row, dict):
                        raise ValueError("倒数日记录必须是对象。")
                    self._save_day(row.get("name"), row.get("target"), row.get("id"),
                                   show_on_desktop=row.get("show_on_desktop", False), repeat=row.get("repeat"))
            if "sleep" in payload:
                self.sleep.import_data(payload["sleep"])
            if "mood" in payload:
                self.mood.import_data(payload["mood"])
            if "life_goals" in payload:
                import_goals(self.db, payload["life_goals"])
            if "activity" in payload:
                self.activity.import_data(payload["activity"])
            if "nutrition" in payload:
                self.nutrition.import_data(payload["nutrition"])
        return len(records["courses"]), len(records["events"])

    def export_json(self, path, *, include_mood=False, include_hidden=False):
        destination = Path(path)
        if destination.exists() and (destination.name.casefold() == "sleep_records.json"
                                     or any(part.casefold() == "sleep_health" for part in destination.resolve().parts)):
            raise ValueError("请选择新文件，保留旧睡眠程序的原始数据。")
        payload = dict(version=4, courses=self.courses(), events=self.events(), timetable=self.timetable.export_data(),
                       countdown_days=self.countdown_days())
        sleep = self.sleep.export()
        if any(sleep.values()):
            payload["sleep"] = sleep
        if include_mood:
            payload["mood"] = self.mood.export(private=True, include_hidden=include_hidden)
        history = [dict(r) for r in self.db.execute("SELECT * FROM life_goals ORDER BY day,kind")]
        if history:
            payload["life_goals"] = history
        payload["activity"] = self.activity.export()
        payload["nutrition"] = self.nutrition.export()
        destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def course_quiz_records(self, course_id):
        if not course_id:
            return []
        keys = self.db.execute("SELECT event_id FROM event_options WHERE json_extract(details, '$.quiz_course_id') = ?",
                               (course_id,))
        rows = sorted((self.events(event_id=row[0])[0] for row in keys), key=lambda item: item["due"])
        series = next((item for item in rows if item.get("repeat", {}).get("mode") == "dates"), None)
        if series:
            return [series]
        if not rows:
            return []
        first = rows[0]
        times = (first["due"][11:], first.get("end", "")[11:])
        return [row for row in rows if (row["due"][11:], row.get("end", "")[11:]) == times]

    def add_course_quizzes(self, term, course, weeks, starts, ends, previous=(), *, priority="normal"):
        """Keep a single event with the exact dates, including gaps between teaching weeks."""
        first = term["periods"][course["first_period"] - 1][0]
        last = term["periods"][course["last_period"] - 1][1]
        if not weeks or not set(weeks) <= set(course["weeks"]) or not first <= starts < ends <= last:
            raise ValueError("小测周次和时段须在该课程的上课范围内。")
        days = [date.fromisoformat(term["start_date"]) + timedelta(weeks=week - 1, days=course["weekday"])
                for week in sorted(set(weeks))]
        dates = [f"{day}T{starts}:00" for day in days]
        previous = previous or self.course_quiz_records(course["id"])
        old = next((row for row in previous if row.get("repeat", {}).get("mode") == "dates"), None)
        if old is None and previous:
            old = previous[0]
        rule = clean_repeat({"mode": "dates", "dates": dates})
        event = dict(old or {}, kind="quiz", name=f"{course['name'][:115]} · 小测",
                     quiz_course_id=course["id"], category_id=course.get("category_id"), location=course["room"],
                     repeat=rule, repeat_anchor=dates[0])
        if not old:
            event["reminder_priority"] = priority
        event.setdefault("leads", [600])
        event.setdefault("countdown", True)
        if not old or old.get("repeat") != rule:
            event.pop("completed", None)
            first_date = old["due"][:10] if old else days[0].isoformat()
            due = next((stamp for stamp in dates if stamp[:10] >= first_date), dates[-1])
        else:
            due = old["due"]
        event.update(due=due, end=f"{due[:10]}T{ends}:00")
        event = clean_record("events", event)
        self._upsert("events", event)
        for row in previous:
            if row["id"] != event["id"]:
                self._trash_event(row, datetime.now())

    def claim_reminders(self, now):
        reminders = []
        with self.db:
            upcoming = self.events(after=now)
            for ongoing in self.events(repeating_at=now):
                following = self.event_occurrence_after(ongoing, now)
                if following:
                    upcoming.append(following)
            for event in upcoming:
                if event.get("completed"):
                    continue
                due = datetime.fromisoformat(event["due"])
                elapsed = [lead for lead in event["leads"] if due - now <= timedelta(seconds=lead)]
                if not elapsed:
                    continue
                current = min(elapsed)
                handled = {row["lead"] for row in self.db.execute(
                    "SELECT lead FROM dispatched WHERE event_id = ? AND due = ?", (event["id"], event["due"])
                )}
                for lead in set(elapsed) - handled:
                    result = self.db.execute("INSERT OR IGNORE INTO dispatched VALUES (?, ?, ?)",
                                             (event["id"], event["due"], lead))
                    if result.rowcount and lead == current:
                        reminders.append(event)
        return reminders

    def delete_due_events(self, now, final_notices=None):
        cutoff = now.isoformat(timespec="seconds")
        due_query = """
            SELECT events.id FROM events LEFT JOIN event_options options ON options.event_id = events.id
            WHERE COALESCE(options.ends, events.due) <= ?
                AND events.id NOT IN (SELECT event_id FROM restored_event_deadlines)
                AND (json_extract(options.details, '$.repeat.mode') IS NOT 'dates' OR NOT EXISTS (
                    SELECT 1 FROM event_completions WHERE event_id = events.id AND due = events.due))
                AND (json_extract(options.details, '$.repeat') IS NOT NULL
                     OR events.id IN (SELECT event_id FROM event_auto_delete))
        """
        if not (self.db.execute(due_query + " LIMIT 1", (cutoff,)).fetchone()
                or self.db.execute("SELECT 1 FROM countdown_snapshots WHERE due <= ? LIMIT 1", (cutoff,)).fetchone()):
            return 0
        with self._write_transaction():
            due_ids = self.db.execute(due_query, (cutoff,)).fetchall()
            legacy = self._legacy_snapshots("snapshots.due <= ?", (cutoff,))
            for row in due_ids:
                event, = self.events(event_id=row["id"])
                if event.get("repeat"):
                    self.advance_event(event, now, final_notices)
                else:
                    self._trash_event(event, now)
            for row in legacy:
                self._trash_legacy(row, now)
        return len(due_ids) + len(legacy)

    def _trash_legacy(self, row, now):
        record = dict(id=row["id"], name=row["name"], due=row["due"], location=row["location"] or "",
                      kind="other", leads=[])
        self._archive("legacy", row["name"], dict(record=record, history=[]), now)
        self.db.execute("DELETE FROM countdown_snapshots WHERE id = ?", (row["id"],))

    def recover_legacy_event(self, record, now=None):
        validated = clean_record("events", record)
        now = now or datetime.now()
        with self._write_transaction():
            rows = self._legacy_snapshots("snapshots.id = ?", (validated["id"],))
            if self.events(event_id=validated["id"]):
                raise ValueError("该事件已恢复，请重新打开编辑窗口。")
            self._upsert("events", validated)
            self.db.execute("DELETE FROM recycle_bin WHERE kind = 'legacy' AND json_extract(payload, '$.record.id') = ?",
                            (validated["id"],))
            if validated.get("delete_on_final") and datetime.fromisoformat(validated.get("end") or validated["due"]) <= now:
                self.db.execute("INSERT INTO restored_event_deadlines VALUES (?, ?)", (validated["id"], validated["due"]))
            if rows and rows[0]["due"] == validated["due"] and validated.get("countdown"):
                remaining = (datetime.fromisoformat(validated["due"]) - now).total_seconds()
                self.db.executemany("INSERT OR IGNORE INTO dispatched VALUES (?, ?, ?)", (
                    (validated["id"], validated["due"], lead) for lead in validated["leads"] if lead >= remaining
                ))

    def legacy_countdown_events(self, now):
        rows = self._legacy_snapshots("snapshots.due > ?", (now.isoformat(timespec="seconds"),))
        return [dict(row, legacy_countdown=True, location=row["location"] or "") for row in rows]

    def _legacy_snapshots(self, condition, params):
        return self.db.execute("""
            SELECT snapshots.id, snapshots.name, snapshots.due, locations.location FROM countdown_snapshots snapshots
            LEFT JOIN countdown_locations locations ON locations.snapshot_id = snapshots.id
            WHERE """ + condition, params).fetchall()

    def active_countdowns(self, now):
        cutoff = now.isoformat(timespec="seconds")
        rows = self.db.execute("""
            SELECT events.id, events.name, events.due, locations.location, events.kind, options.details FROM event_countdowns
            JOIN events ON events.id = event_countdowns.event_id
            LEFT JOIN event_locations locations ON locations.event_id = events.id
            LEFT JOIN event_options options ON options.event_id = events.id
            WHERE COALESCE(options.ends, events.due) > ? AND NOT EXISTS (
                SELECT 1 FROM event_completions WHERE event_id = events.id AND due = events.due
            ) AND ((options.ends IS NOT NULL AND events.due <= ?) OR EXISTS (
                SELECT 1 FROM dispatched
                JOIN json_each(events.leads) configured ON configured.value = dispatched.lead
                WHERE event_id = events.id AND dispatched.due = events.due
            ))
            UNION ALL
            SELECT snapshots.id, snapshots.name, snapshots.due, locations.location, 'other', NULL FROM countdown_snapshots snapshots
            LEFT JOIN countdown_locations locations ON locations.snapshot_id = snapshots.id
            WHERE snapshots.due > ?
            ORDER BY due, name, id
        """, (cutoff, cutoff, cutoff))
        result = []
        for row in rows:
            event = {key: row[key] for key in row.keys() if row[key] is not None and key != "details"}
            options = json.loads(row["details"] or "{}")
            event.update({key: options[key] for key in ("url", "allow_route", "end", "travel_minutes", *COLOR_FIELDS) if key in options})
            result.append(event)
        return result

    @staticmethod
    def event_occurrence_after(event, after):
        start = datetime.fromisoformat(event["due"])
        duration = datetime.fromisoformat(event["end"]) - start if event.get("end") else timedelta()
        anchor = datetime.fromisoformat(event.get("repeat_anchor", event["due"]))
        following = next_occurrence(anchor, max(start, after), event["repeat"])
        if following is not None:
            try:
                occurrence = dict(event, due=following.isoformat(timespec="seconds"))
                if duration:
                    occurrence["end"] = (following + duration).isoformat(timespec="seconds")
                occurrence.pop("completed", None)
                return occurrence
            except OverflowError:
                pass

    def advance_event(self, event, now, final_notices=None):
        start = datetime.fromisoformat(event["due"])
        end = datetime.fromisoformat(event.get("end") or event["due"])
        after = now - (end - start) if now > end else start
        following = self.event_occurrence_after(event, after)
        if following:
            self._upsert("events", following)
            self.db.execute("DELETE FROM dispatched WHERE event_id = ? AND due < ?", (event["id"], following["due"]))
            return
        if event["repeat"].get("count"):
            # On wake-up the stored occurrence can be older than the final one.
            while (following := self.event_occurrence_after(event, datetime.fromisoformat(event["due"]))) is not None:
                event = following
            if final_notices is not None:
                final_notices.append(event)
            if event.get("delete_on_final"):
                self._trash_event(event, now)
                return
        if event["repeat"]["mode"] != "dates":
            event.pop("repeat")
            event.pop("repeat_anchor", None)
        event["completed"] = True
        self._upsert("events", event)

    def countdown_days(self, *, desktop_only=False, today=None):
        where = " WHERE show_on_desktop = 1" if desktop_only else ""
        days = []
        for row in self.db.execute("SELECT * FROM countdown_days" + where + " ORDER BY target, name, id"):
            record = dict(row)
            rule = record.pop("repeat_rule")
            if rule is not None:
                record["repeat"] = json.loads(rule)
            record["show_on_desktop"] = bool(record["show_on_desktop"])
            if today is not None:
                target = countdown_day_target(date.fromisoformat(record["target"]), today, record.get("repeat"))
                record["display_target"] = target.isoformat()
            days.append(record)
        return days

    def _save_day(self, name, target, key=None, *, show_on_desktop=False, repeat=None):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120 or not isinstance(target, str):
            raise ValueError("请填写倒数日名称和日期。")
        if type(show_on_desktop) is not bool:
            raise ValueError("倒数日的浮窗选项必须是布尔值。")
        rule = json.dumps(clean_repeat(repeat, date_only=True)) if repeat is not None else None
        self.db.execute("""
            INSERT OR REPLACE INTO countdown_days (id, name, target, show_on_desktop, repeat_rule) VALUES (?, ?, ?, ?, ?)
        """, (str(UUID(str(key))) if key else str(uuid4()), name.strip(), date.fromisoformat(target).isoformat(),
              show_on_desktop, rule))

    def save_day(self, name, target, key=None, *, show_on_desktop=False, repeat=None):
        with self.db:
            self._save_day(name, target, key, show_on_desktop=show_on_desktop, repeat=repeat)

    def hide_day_on_desktop(self, key):
        with self.db:
            self.db.execute("UPDATE countdown_days SET show_on_desktop = 0 WHERE id = ?", (key,))

    def delete_day(self, key):
        self.delete_days((key,))

    def delete_days(self, keys):
        with self.db:
            self.db.executemany("DELETE FROM countdown_days WHERE id = ?", ((key,) for key in keys))

    def complete_countdown(self, event_id, due, now=None):
        with self._write_transaction():
            now = now or datetime.now()
            for row in self._legacy_snapshots("snapshots.id = ? AND snapshots.due = ?", (event_id, due)):
                self._trash_legacy(row, now)
            events = self.events(event_id=event_id)
            if events and events[0]["due"] == due and events[0].get("repeat"):
                self.advance_event(events[0], now)
            elif events and events[0]["due"] == due and events[0].get("delete_on_final"):
                self._trash_event(events[0], now)
            else:
                self.db.execute("""
                    INSERT OR REPLACE INTO event_completions
                    SELECT id, due FROM events WHERE id = ? AND due = ?
                """, (event_id, due))


def next_course(courses, now):
    return next((course for course in courses
                 if time.fromisoformat(course["start"]) > now.time()), None)
