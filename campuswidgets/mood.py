"""Private local check-ins. Missing scores stay unknown; all times are local."""
import base64
from collections import defaultdict
from datetime import date, datetime, time
import json
import sys
from uuid import uuid4

SCORES = {"mood": "心情", "stress": "压力", "energy": "精力", "sleepiness": "困倦", "fatigue": "疲劳"}
TAGS = {"tags": "情绪标签", "sources": "压力来源", "factors": "影响因素"}
LINKS = {"course": "课程", "exam": "考试与测验", "event": "事件", "todo": "待办",
         "sleep": "睡眠", "meal": "饮食", "activity": "运动"}
CUES = {"journal": "情绪记录", "rest": "休息", "check": "状态检查"}
DEFAULTS = dict(enabled=True, planning=False, pet=False, concealed=False, reminders=[])


def _windows_protect(raw, decrypt=False):
    """User-bound DPAPI, without prompts or a machine-wide key."""
    import ctypes as c
    from ctypes import wintypes as w

    class Blob(c.Structure):
        _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]

    buf = c.create_string_buffer(raw)
    source, result = Blob(len(raw), c.addressof(buf)), Blob()
    api = c.WinDLL("crypt32", use_last_error=True)
    operation = api.CryptUnprotectData if decrypt else api.CryptProtectData
    operation.argtypes = [c.POINTER(Blob), c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p, w.DWORD, c.POINTER(Blob)]
    operation.restype = w.BOOL
    if not operation(c.byref(source), None, None, None, None, 1, c.byref(result)):
        raise ValueError("Windows 无法保护或读取这条记录，请确认正在使用原 Windows 账户。")
    try:
        return c.string_at(result.data, result.size)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(result.data))


def seal(row):
    raw = json.dumps(row, ensure_ascii=False).encode()
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_windows_protect(raw)).decode("ascii")
    return "json:" + raw.decode()


def unseal(payload):
    if payload.startswith("dpapi:") and sys.platform == "win32":
        return json.loads(_windows_protect(base64.b64decode(payload[6:], validate=True), True))
    if payload.startswith("json:") and sys.platform != "win32":
        return json.loads(payload[5:])
    raise ValueError("该记录无法在当前环境解密，请使用原账户导出的 JSON 备份。")


def normalize(item):
    """Validate before saving or merging; never include personal input in errors."""
    try:
        stamp = datetime.fromisoformat(item["at"])
        if stamp.tzinfo or not 1900 <= stamp.year <= 9998:
            raise ValueError
        key = item.get("id", uuid4().hex)
        if not isinstance(key, str) or not key or len(key) > 128:
            raise ValueError
        row = dict(id=key, at=stamp.isoformat(timespec="seconds"), hidden=item.get("hidden", False))
        if type(row["hidden"]) is not bool:
            raise ValueError
        for field in SCORES:
            value = item.get(field)
            if value is not None and (type(value) is not int or not 0 <= value <= 10):
                raise ValueError
            row[field] = value
        for field in TAGS:
            values = item.get(field, [])
            if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
                raise ValueError
            row[field] = list(dict.fromkeys(v.strip() for v in values))
        for field in ("event", "note"):
            row[field] = item.get(field, "")
            if not isinstance(row[field], str):
                raise ValueError
        links = item.get("links", [])
        if not isinstance(links, list):
            raise ValueError
        row["links"] = []
        for link in links:
            if not isinstance(link, list) or len(link) != 2 or link[0] not in LINKS or not isinstance(link[1], str) or not link[1]:
                raise ValueError
            if link not in row["links"]:
                row["links"].append(link)
    except (TypeError, KeyError, ValueError, OverflowError, AttributeError):
        raise ValueError("请检查情绪记录时间、关联及自评分数（0–10，未知留空）。") from None
    if not (any(row[k] is not None for k in SCORES) or any(row[k] for k in TAGS)
            or row["note"].strip() or row["event"].strip() or row["links"]):
        raise ValueError("至少记录一项感受、备注或关联，也可以取消本次记录。")
    return row


def summarize(rows):
    """Aggregate independently per field. No private strings or invented days."""
    groups = defaultdict(list)
    for row in rows:
        groups[date.fromisoformat(row["at"][:10])].append(row)
    daily = {}
    for day, entries in sorted(groups.items()):
        series = {k: [r[k] for r in entries if r[k] is not None] for k in SCORES}
        daily[day] = dict(count=len(entries), samples={k: len(v) for k, v in series.items()},
                          **{k: sum(v) / len(v) if v else None for k, v in series.items()})
    return daily


class MoodStore:
    def __init__(self, db, transaction, archive):
        self.db, self.transaction, self.archive = db, transaction, archive
        db.executescript("""
            CREATE TABLE IF NOT EXISTS mood_entries(
                id TEXT PRIMARY KEY, at TEXT NOT NULL, hidden INTEGER NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS mood_time ON mood_entries(at);
            CREATE TABLE IF NOT EXISTS mood_settings(id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS mood_alerts(stamp TEXT PRIMARY KEY);
        """)

    def config(self):
        row = self.db.execute("SELECT payload FROM mood_settings WHERE id=1").fetchone()
        return {**DEFAULTS, "reminders": [], **(json.loads(row[0]) if row else {})}

    def configure(self, config):
        opts = {k: config.get(k, v) for k, v in DEFAULTS.items()}
        try:
            if not all(type(opts[k]) is type(v) for k, v in DEFAULTS.items()):
                raise ValueError
            for cue, clock in opts["reminders"]:
                if cue not in CUES or time.fromisoformat(clock).strftime("%H:%M") != clock:
                    raise ValueError
            opts["reminders"] = [list(pair) for pair in sorted(set(map(tuple, opts["reminders"])))]
        except (TypeError, ValueError):
            raise ValueError("请检查状态提醒时间。") from None
        with self.transaction():
            self.db.execute("INSERT OR REPLACE INTO mood_settings VALUES(1,?)", (json.dumps(opts),))

    def claim(self, now):
        cfg = self.config()
        if not cfg["enabled"] or cfg["concealed"]:
            return []
        due = [cue for cue, clock in cfg["reminders"] if clock == now.strftime("%H:%M")]
        if not due:
            return []
        with self.transaction():
            return [cue for cue in due if self.db.execute(
                "INSERT OR IGNORE INTO mood_alerts VALUES(?)", (f"{now:%Y-%m-%dT%H:%M}/{cue}",)).rowcount]

    def has_records(self):
        return self.db.execute("SELECT 1 FROM mood_entries LIMIT 1").fetchone() is not None

    def rows(self, first=date.min, last=date.max, *, include_hidden=False):
        return [unseal(r[0]) for r in self.db.execute(
            "SELECT payload FROM mood_entries WHERE at BETWEEN ? AND ? AND (hidden=0 OR ?) ORDER BY at DESC,rowid DESC",
            (first.isoformat(), last.isoformat() + "T23:59:59", include_hidden))]

    def save(self, item, *, insert=False):
        row = normalize(item)
        with self.transaction():
            existing = self.db.execute("SELECT payload FROM mood_entries WHERE id=?", (row["id"],)).fetchone()
            if existing and insert:
                if unseal(existing[0]) != row:
                    raise ValueError("同一标识已有不同的情绪记录，本次导入或恢复已取消。")
                return row
            self.db.execute("INSERT OR REPLACE INTO mood_entries VALUES(?,?,?,?)",
                            (row["id"], row["at"], row["hidden"], seal(row)))
        return row

    def delete(self, key):
        with self.transaction():
            old = self.db.execute("SELECT payload FROM mood_entries WHERE id=?", (key,)).fetchone()
            if old:
                self.archive("mood", "私人记录", {"record": old[0]}, datetime.now())
                self.db.execute("DELETE FROM mood_entries WHERE id=?", (key,))

    def restore(self, payload):
        self.save(unseal(payload), insert=True)

    def export(self, first=date.min, last=date.max, *, private=False, include_hidden=False):
        rows = self.rows(first, last, include_hidden=include_hidden and private)
        if not private:
            return {"daily": {d.isoformat(): values for d, values in summarize(rows).items()}}
        return {"schema_version": 1, "records": rows}

    def import_data(self, data):
        if (not isinstance(data, dict) or data.get("schema_version") != 1
                or not isinstance(data.get("records"), list)):
            raise ValueError("请使用情绪记录完整备份。统计摘要不能用于恢复。")
        with self.transaction():
            for row in data["records"]:
                if not isinstance(row, dict) or not row.get("id"):
                    raise ValueError("情绪备份缺少记录标识。")
                self.save(row, insert=True)

    def summary(self, first, last):
        cfg = self.config()
        if not cfg["enabled"] or cfg["concealed"]:
            return {}
        return summarize(self.rows(first, last))

    def planning_hint(self, day, now):
        """Only today's most recent explicit check-in, never the note or inferred mood."""
        cfg = self.config()
        if not (cfg["enabled"] and cfg["planning"]) or cfg["concealed"] or day != now.date():
            return ""
        result = self.db.execute("SELECT payload FROM mood_entries WHERE at BETWEEN ? AND ? AND hidden=0 "
                                 "ORDER BY at DESC,rowid DESC LIMIT 1", (day.isoformat(), now.isoformat())).fetchone()
        if not result:
            return ""
        try:
            row = unseal(result[0])
        except ValueError:
            return ""
        signals = [SCORES[k] for k in ("stress", "fatigue", "energy") if row[k] is not None
                   and (row[k] <= 3 if k == "energy" else row[k] >= 7)]
        if signals:
            return "今天最近一次自评触发了减负偏好（压力或疲劳 ≥ 7，或精力 ≤ 3）。可手选其他策略。"
        return ""


def link_choices(store, kind):
    """Stable references only. Missing targets may return after recycling or import."""
    if kind == "course":
        terms = {r["id"]: r["name"] for r in store.timetable.terms()}
        for r in store.timetable.records():
            yield r["id"], f"{r['name']} · {terms.get(r['term_id'], '')} · 周{r['weekday']+1} 第{r['first_period']}节"
        for r in store.courses():
            yield r["id"], f"{r['name']} · {r['start']}"
    elif kind in ("event", "exam"):
        for r in store.events():
            if (r["kind"] in ("quiz", "exam")) == (kind == "exam"):
                yield r["id"], f"{r['due'][:16].replace('T', ' ')} · {r['name']}"
    elif kind == "todo":
        for r in store.todos.rows():
            yield r["id"], r["title"]
    elif kind == "sleep":
        for key, r in reversed(store.sleep.records().items()):
            yield key, f"{r['start'].replace('T', ' ')} 至 {r['end'].replace('T', ' ')}"
    else:
        rows = store.activity.rows() if kind == "activity" else store.nutrition.rows("nutrition_entry")
        for r in rows:
            yield r["id"], f"{r['at'][:16].replace('T', ' ')} · {r['name']}"
