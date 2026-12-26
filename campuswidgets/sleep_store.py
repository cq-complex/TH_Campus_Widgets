"""Local sleep journal and lossless legacy import."""

from copy import deepcopy
from datetime import datetime, timedelta
import json
from uuid import uuid4

from .dreams import Journal, validate
from .sleep_analysis import (
    BED_TIME, HRV_BASELINE, LONG, METRICS, RATINGS, SHORT, STAGES, make_record, optional_number, parse_date,
)


def json_data(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("缺少有效的睡眠起止时间。")
    result = datetime.fromisoformat(value)
    if result.tzinfo or result.microsecond:
        raise ValueError("请使用精确到秒的本地时间。")
    return result


def duration_fields(seconds):
    hours, rest = divmod(seconds, 3600)
    return str(hours), str(rest / 60)


def normalize_record(raw):
    if not isinstance(raw, dict) or raw.get("type") not in ("long", "short"):
        raise ValueError("无法识别睡眠记录类型。")
    start, end = (timestamp(raw.get(key)) for key in ("start", "end"))
    if not timedelta() < end - start < timedelta(days=1):
        raise ValueError("单次睡眠须大于零且短于 24 小时。")
    intervals = raw.get("awakenings", [])
    if not isinstance(intervals, list) or any(not isinstance(x, dict) for x in intervals):
        raise ValueError("清醒区间须为列表。")
    for item in intervals:
        if not start <= timestamp(item.get("start")) < timestamp(item.get("end")) <= end:
            raise ValueError("清醒区间超出睡眠范围。")
    clock = "%H:%M:%S"
    awake = "\n".join(f"{timestamp(x['start']):{clock}}-{timestamp(x['end']):{clock}}" for x in intervals)
    durations = {}
    for key, label in (*STAGES, (BED_TIME, "卧床时长")):
        value = raw.get(key)
        if value is not None:
            if type(value) is not int or value < 0 or value > 172800:
                raise ValueError(f"{label}须为有效的非负秒数。")
            if key != BED_TIME or raw.get("time_in_bed_source") == "manual" or value != (end - start).total_seconds():
                durations[key] = duration_fields(value)
    fields = {key: str(raw[key]) for key in (*HRV_BASELINE, *(key for key, _ in METRICS)) if raw.get(key) is not None}
    kind = SHORT if raw["type"] == "short" else LONG
    # Older naps have only timestamps. New naps can also carry the optional fields.
    computed = make_record(end.date(), LONG, start.strftime(clock), end.strftime(clock), awake, fields, durations)
    computed["type"] = raw["type"]
    result = {**raw, **computed}
    for key in ("fatigue", "sleepiness"):
        if key in raw:
            value = optional_number(str(raw[key]), key, 10)
            if value is None:
                raise ValueError("主观评分须为 0–10。")
            result[key] = value
    if "feeling" in raw and (not isinstance(raw["feeling"], str) or len(raw["feeling"]) > 4000):
        raise ValueError("睡眠感受须为不超过 4000 字的文本。")
    json_data(result)
    return result


def normalize_rating(day, raw):
    if parse_date(day).isoformat() != day or not isinstance(raw, dict):
        raise ValueError("每日评分格式无效。")
    for key, label in RATINGS:
        if key in raw and (type(raw[key]) not in (float, int) or optional_number(str(raw[key]), label, 100) is None):
            raise ValueError(f"{label}须为 0–100。")
    json_data(raw)
    return raw


class SleepStore:
    def __init__(self, db, transaction, archive):
        self.db, self.transaction, self.archive = db, transaction, archive
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sleep_journal (
                id TEXT PRIMARY KEY, start TEXT NOT NULL, end TEXT NOT NULL, payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sleep_journal_end ON sleep_journal(end);
            CREATE TABLE IF NOT EXISTS sleep_daily (day TEXT PRIMARY KEY, payload TEXT NOT NULL);
        """)

        self.dreams = Journal(self)

    def records(self, *, first=None, last=None):
        rows = self.db.execute("SELECT id, payload FROM sleep_journal WHERE end >= ? AND end <= ? ORDER BY end, start, id",
                               (first.isoformat() if first else "", last.isoformat() + "T23:59:59" if last else "\uffff"))
        return {row["id"]: json.loads(row["payload"]) for row in rows}

    def overlapping(self, start, end):
        rows = self.db.execute("SELECT id, payload FROM sleep_journal WHERE start < ? AND end > ? ORDER BY start",
                               (end.isoformat(), start.isoformat()))
        return {row["id"]: json.loads(row["payload"]) for row in rows}

    def ratings(self, first=None, last=None):
        return {row["day"]: json.loads(row["payload"]) for row in self.db.execute(
            "SELECT * FROM sleep_daily WHERE day BETWEEN ? AND ? ORDER BY day",
            (first.isoformat() if first else "", last.isoformat() if last else "9999-12-31"))}

    def _put(self, key, record):
        self.db.execute("INSERT INTO sleep_journal VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE "
                        "SET start=excluded.start, end=excluded.end, payload=excluded.payload",
                        (key, record["start"], record["end"], json_data(record)))

    def save(self, raw, key=None):
        record = normalize_record(raw)
        key = key or str(uuid4())
        with self.transaction():
            self._put(key, record)
        return key

    def save_rating(self, day, raw):
        raw = normalize_rating(day, raw)
        with self.transaction():
            self._put_rating(day, raw)

    def _put_rating(self, day, rating):
        self.db.execute("INSERT OR REPLACE INTO sleep_daily VALUES (?, ?)", (day, json_data(rating)))

    def delete(self, key, now, *, daily=False):
        with self.transaction():
            existing = self.ratings() if daily else self.records()
            if key not in existing:
                return
            row = existing[key]
            name = f"{key} 每日评分" if daily else f"{row['end'][:10]} {'长睡眠' if row['type'] == 'long' else '短睡眠'}"
            self.archive("sleep_daily" if daily else "sleep", name, dict(record=dict(id=key, value=row, dreams=[] if daily else self.dreams.rows(key))), now)
            if daily:
                self.db.execute("DELETE FROM sleep_daily WHERE day = ?", (key,))
            else:
                self.db.execute("DELETE FROM dreams WHERE sleep_id=?", (key,))
                self.db.execute("DELETE FROM sleep_journal WHERE id = ?", (key,))

    def restore(self, payload, *, daily=False):
        key, raw = payload["id"], payload["value"]
        if key in (self.ratings() if daily else self.records()):
            raise ValueError("原位置已有记录，回收站项目仍保留。")
        if daily:
            self._put_rating(key, normalize_rating(key, raw))
        else:
            self._put(key, normalize_record(raw))
            for item in payload.get("dreams", []):
                self.dreams.put(item)

    def export(self):
        return dict(records=self.records(), daily_ratings=self.ratings(), dreams=self.dreams.rows())

    def import_data(self, payload, *, preview=False):
        if not isinstance(payload, dict):
            raise ValueError("睡眠文件须为 JSON 对象。")
        rows = payload.get("records", payload)
        ratings = payload.get("daily_ratings", {})
        if not isinstance(rows, (dict, list)) or not isinstance(ratings, dict):
            raise ValueError("睡眠记录或每日评分格式无效。")
        existing, saved_ratings = self.records(), self.ratings()
        signatures = {json_data(row) for row in existing.values()}
        adds, updates, links = {}, {}, {}
        counts = dict(added=0, duplicate=0, ratings=0, conflicts=0, invalid=[], sample=[])
        for i, (source_id, raw) in enumerate(rows.items() if isinstance(rows, dict) else enumerate(rows), 1):
            try:
                candidate = deepcopy(raw)
                if isinstance(candidate, dict) and candidate.get("type") == "long" and HRV_BASELINE[0] not in candidate:
                    rating = ratings.get(str(candidate.get("end"))[:10], {})
                    if isinstance(rating, dict) and all(key in rating for key in HRV_BASELINE):
                        candidate.update({key: rating[key] for key in HRV_BASELINE})
                row = normalize_record(candidate)
                if any(key not in row or row[key] != value for key, value in raw.items()) and "_legacy_original" not in row:
                    row["_legacy_original"] = raw
                signature = json_data(row)
                if signature in signatures:
                    if existing.get(source_id) == row:
                        links[source_id] = source_id
                    else:
                        links[source_id] = next(k for k,v in {**existing, **adds}.items() if json_data(v) == signature)
                    counts["duplicate"] += 1
                    continue
                key = str(source_id) if isinstance(source_id, str) and source_id else str(uuid4())
                if key in existing or key in adds:
                    key = str(uuid4())
                    counts["conflicts"] += 1
                links[source_id] = key
                adds[key] = row
                signatures.add(signature)
            except (ValueError, TypeError, OverflowError) as error:
                counts["invalid"].append(f"记录 {i} · {error}")
        for day, raw in ratings.items():
            try:
                new = normalize_rating(day, raw)
                old = saved_ratings.get(day)
                if old is not None:
                    merged = {**new, **old}
                    conflicts = {key: value for key, value in new.items() if key in old and old[key] != value
                                 and key != "legacy_alternatives"}
                    alternatives = list(old.get("legacy_alternatives", []))
                    for variant in [*new.get("legacy_alternatives", []), *([conflicts] if conflicts else [])]:
                        if variant not in alternatives:
                            alternatives.append(variant)
                    if alternatives:
                        merged["legacy_alternatives"] = alternatives
                    if merged == old:
                        continue
                    if conflicts:
                        counts["conflicts"] += 1
                    new = merged
                updates[day] = new
            except (ValueError, TypeError, OverflowError) as error:
                counts["invalid"].append(f"每日评分 {day} · {error}")
        counts.update(added=len(adds), ratings=len(updates))
        counts["sample"] = [f"{row['start'].replace('T', ' ')} → {row['end'].replace('T', ' ')}  "
                            f"{LONG if row['type'] == 'long' else SHORT}"
                            for row in sorted(adds.values(), key=lambda item: item["end"], reverse=True)[:50]]
        dreams = []
        saved = {r["id"]:r for r in self.dreams.rows()}
        if not isinstance(payload.get("dreams", []), list):
            raise ValueError("梦境列表无效")
        for item in payload.get("dreams", []):
            try:
                validate(item)
                mapped = dict(item, sleep_id=links[item["sleep_id"]])
                if item["id"] in saved:
                    previous = saved[item["id"]]
                    if all(previous.get(k) == v for k,v in mapped.items()):
                        continue
                    mapped["id"] = str(uuid4())
                    counts["conflicts"] += 1
                saved[mapped["id"]] = mapped
                dreams.append(mapped)
            except (KeyError, ValueError):
                counts["invalid"].append("梦境格式或关联无效")
        counts["dreams"] = len(dreams)
        if not preview:
            if counts["invalid"]:
                raise ValueError("有未通过校验的项目，本次未导入。\n" + "\n".join(counts["invalid"][:10]))
            for key, row in adds.items():
                self._put(key, row)
            for day, row in updates.items():
                self._put_rating(day, row)
            for item in dreams:
                self.dreams.put(item)
        return counts
