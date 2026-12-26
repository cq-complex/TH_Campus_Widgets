"""Local activity journal. Durations are minutes, dates use local wall time."""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta
import json

from .life_goals import remember_goal
from math import isfinite
from uuid import uuid4

from .adaptive_plan import Constraint
from .calendar_schedule import ScheduleEntry

DEFAULTS = dict(enabled=True, alerts=False, sedentary=False, breaks=False, interval=60, goal=0, presets=[])
FIELDS = ("id", "name", "at", "minutes", "planned", "km", "steps", "intensity", "pulse", "kcal", "note")
METRICS = {"km": "距离 (km)", "steps": "步数", "intensity": "主观强度 (1–10)",
           "pulse": "心率 (次/分)", "kcal": "估算消耗 (kcal)"}


def normalize(item):
    try:
        row = {key: item.get(key) for key in FIELDS}
        row["name"] = row["name"].strip()
        row["note"] = (row["note"] or "").strip()
        row["id"] = row["id"] or uuid4().hex
        at = datetime.fromisoformat(row["at"])
        if at.tzinfo or not 1900 <= at.year <= 9998 or not row["name"] or not isinstance(row["id"], str):
            raise ValueError
        row["at"] = at.isoformat(timespec="seconds")
        row["planned"] = {"true": True, "false": False, "none": False, "": False}[str(row["planned"]).lower()]
        for key in ("minutes", *METRICS):
            if key != "minutes" and row[key] in (None, ""):
                row[key] = None
                continue
            value = float(row[key])
            if not isfinite(value) or not 0 <= value <= 1e9:
                raise ValueError
            if key in ("minutes", "steps", "intensity", "pulse"):
                if not value.is_integer():
                    raise ValueError
                value = int(value)
            row[key] = value
        if not 1 <= row["minutes"] <= 1440 or (row["intensity"] is not None and not 1 <= row["intensity"] <= 10):
            raise ValueError
        return row
    except (TypeError, AttributeError, ValueError, KeyError, OverflowError) as exc:
        raise ValueError("请检查运动名称、日期、时长及各项数值。强度为 1–10，未知指标请留空。") from exc


def span(row):
    start = datetime.fromisoformat(row["at"])
    return start, start + timedelta(minutes=row["minutes"])


def daily_activity(rows, first, last):
    """Split time at midnight; count starts and optional measurements only once."""
    result = {}
    for row in rows:
        if row["planned"]:
            continue
        start, end = span(row)
        cursor = start
        while cursor < end:
            day = cursor.date()
            stop = min(end, datetime.combine(day + timedelta(days=1), datetime.min.time()))
            if first <= day <= last:
                item = result.setdefault(day, dict(types=Counter(), minutes=0, sessions=[]))
                minutes = (stop - cursor).total_seconds() / 60
                item["types"][row["name"]] += minutes
                item["minutes"] += minutes
                if cursor == start:
                    item["sessions"].append(row)
            cursor = stop
    return result


class ActivityStore:
    def __init__(self, db, transaction, archive):
        self.db, self.transaction, self.archive = db, transaction, archive
        db.executescript("""
            CREATE TABLE IF NOT EXISTS activities(id TEXT PRIMARY KEY, at TEXT, payload TEXT);
            CREATE INDEX IF NOT EXISTS activity_time ON activities(at);
            CREATE TABLE IF NOT EXISTS activity_settings(id INTEGER PRIMARY KEY, payload TEXT);
            CREATE TABLE IF NOT EXISTS activity_alerts(id TEXT PRIMARY KEY);
        """)

    def config(self):
        data = self.db.execute("SELECT payload FROM activity_settings WHERE id=1").fetchone()
        return {**deepcopy(DEFAULTS), **(json.loads(data[0]) if data else {})}

    def configure(self, config):
        if not isinstance(config, dict):
            raise ValueError("运动设置格式无效")
        options = {k: config.get(k, v) for k, v in DEFAULTS.items()}
        if (any(type(options[k]) is not type(v) for k, v in DEFAULTS.items())
                or not 1 <= options["interval"] <= 1440 or not 0 <= options["goal"] <= 1440
                or not all(isinstance(x, str) for x in options["presets"])):
            raise ValueError("运动设置格式无效")
        with self.transaction():
            remember_goal(self.db, "activity", options["goal"])
            self.db.execute("INSERT OR REPLACE INTO activity_settings VALUES(1,?)", (json.dumps(options),))

    def rows(self, first=date.min, last=date.max):
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT payload FROM activities WHERE at BETWEEN ? AND ? ORDER BY at DESC",
            (first.isoformat(), last.isoformat() + "T23:59:59"))]

    def save(self, item, *, insert=False):
        row = normalize(item)
        with self.transaction():
            old = self.db.execute("SELECT payload FROM activities WHERE id=?", (row["id"],)).fetchone()
            if old and insert and json.loads(old[0]) != row:
                raise ValueError("同 ID 运动记录存在冲突，未覆盖。")
            self.db.execute("INSERT OR REPLACE INTO activities VALUES(?,?,?)",
                            (row["id"], row["at"], json.dumps(row)))
        return row

    def delete(self, row):
        with self.transaction():
            if self.db.execute("DELETE FROM activities WHERE id=?", (row["id"],)).rowcount:
                self.archive("activity", row["name"], {"record": row}, datetime.now())

    def export(self):
        return dict(records=self.rows(), settings=self.config())

    def import_data(self, data):
        if not isinstance(data, dict) or not isinstance(data.get("records"), list):
            raise ValueError("运动数据缺少记录列表")
        with self.transaction():
            for row in data["records"]:
                self.save(row, insert=True)
            if "settings" in data:
                self.configure(data["settings"])

    def claim(self, key):
        with self.transaction():
            return self.db.execute("INSERT OR IGNORE INTO activity_alerts VALUES(?)", (key,)).rowcount

    def timeline(self, start, end):
        if not self.config()["enabled"]:
            return
        for row in self.rows(start.date() - timedelta(days=1), end.date()):
            a, b = span(row)
            if a < end and b > start:
                label = "计划运动" if row["planned"] else "实际运动"
                yield ScheduleEntry(row["id"], label + " · " + row["name"], "activity", a, b, row["note"])

    def constraints(self, day):
        start = datetime.combine(day, datetime.min.time())
        for entry in self.timeline(start, start + timedelta(days=1)):
            yield Constraint(entry.title, entry.start, entry.end, reason="运动时间")

    def summary(self, first, last):
        return daily_activity(self.rows(first - timedelta(days=1), last), first, last)
