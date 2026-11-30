"""Stable course categories and course-type metadata for the existing timetable."""

from uuid import UUID, uuid4

from .attendance import course_title

COURSE_TYPES = {"lecture": "正课", "tutorial": "习题课"}
DEFAULT_COURSE_TYPE = "lecture"


def normalized_name(name):
    return " ".join(course_title(name).split()).casefold()


def checked_course_type(record):
    value = record.get("course_type", DEFAULT_COURSE_TYPE)
    if not isinstance(value, str) or value not in COURSE_TYPES:
        raise ValueError("请选择有效的课程类型。")
    return value


class CourseCatalog:
    def __init__(self, db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS course_categories (
                id TEXT PRIMARY KEY, term_id TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1, redirect_id TEXT REFERENCES course_categories(id)
            );
            CREATE INDEX IF NOT EXISTS course_category_names ON course_categories(term_id, name_key, active);
            CREATE TABLE IF NOT EXISTS term_course_metadata (
                course_id TEXT PRIMARY KEY REFERENCES term_courses(id) ON DELETE CASCADE,
                category_id TEXT REFERENCES course_categories(id), course_type TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS legacy_course_types (
                course_id TEXT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE, course_type TEXT NOT NULL
            );
        """)
        with db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("""
                SELECT c.id, c.term_id, c.name FROM term_courses c
                LEFT JOIN term_course_metadata m ON m.course_id = c.id WHERE m.course_id IS NULL
                ORDER BY c.id
            """).fetchall()
            for row in old:
                self.save_metadata(dict(row), row["id"])

    def categories(self, term_id=None):
        return [dict(row) for row in self.db.execute("""
            SELECT c.id, c.term_id, c.name, t.name AS term_name FROM course_categories c
            JOIN terms t ON t.id = c.term_id WHERE c.active = 1 AND (? IS NULL OR c.term_id = ?)
            ORDER BY t.start_date DESC, c.name, c.id
        """, (term_id, term_id))]

    def raw_category(self, key):
        return self.db.execute("SELECT * FROM course_categories WHERE id = ?", (key,)).fetchone()

    def resolve(self, key, *, preserve_unknown=False):
        if not key:
            return None
        row = self.raw_category(key)
        if row is None and preserve_unknown:
            return key
        while row is not None and not row["active"]:
            row = self.raw_category(row["redirect_id"])
        return row["id"] if row is not None else None

    def category_for(self, term_id, name):
        name_key = normalized_name(name)
        for row in self.db.execute("""
            SELECT id FROM course_categories WHERE term_id = ? AND name_key = ?
            ORDER BY active DESC, id
        """, (term_id, name_key)):
            key = self.resolve(row["id"])
            if key:
                return key
        key = str(uuid4())
        self.db.execute("INSERT INTO course_categories (id, term_id, name, name_key) VALUES (?, ?, ?, ?)",
                        (key, term_id, course_title(name), name_key))
        return key

    def save_metadata(self, record, course_id, *, apply_to_category=False):
        term_id = record["term_id"]
        kind = checked_course_type(record)
        if "category_id" in record:
            key = self.resolve(record["category_id"])
            if key and self.raw_category(key)["term_id"] != term_id:
                raise ValueError("课程分类与课程所属学期不一致。")
        else:
            existing = self.db.execute("SELECT category_id FROM term_course_metadata WHERE course_id = ?",
                                       (course_id,)).fetchone()
            key = existing["category_id"] if existing is not None else self.category_for(term_id, record["name"])
        self.db.execute("INSERT OR REPLACE INTO term_course_metadata VALUES (?, ?, ?)", (course_id, key, kind))
        if key and apply_to_category:
            self.db.execute("UPDATE term_course_metadata SET course_type = ? WHERE category_id = ?", (kind, key))

    def set_legacy_type(self, ids, kind):
        if kind == DEFAULT_COURSE_TYPE:
            self.db.executemany("DELETE FROM legacy_course_types WHERE course_id = ?", ((key,) for key in ids))
        else:
            self.db.executemany("""
                INSERT OR REPLACE INTO legacy_course_types
                SELECT id, ? FROM courses WHERE id = ?
            """, ((kind, key) for key in ids))

    def change_category(self, source, target=None):
        src = self.raw_category(source)
        dst = self.raw_category(target) if target else None
        if not src or not src["active"] or (target and (
            not dst or not dst["active"] or src["term_id"] != dst["term_id"] or target == source
        )):
            raise ValueError("请选择同一学期内有效且不同的课程分类。")
        self.db.execute("UPDATE term_course_metadata SET category_id = ? WHERE category_id = ?", (target, source))
        self.db.execute("UPDATE course_categories SET active = 0, redirect_id = ? WHERE id = ?", (target, source))

    def import_categories(self, records):
        if not isinstance(records, list):
            raise ValueError("课程分类数据必须是数组。")
        for record in records:
            try:
                raw_key, raw_term = record["id"], record["term_id"]
                key, term_id = str(UUID(raw_key)), str(UUID(raw_term))
                name = record["name"].strip()
                if not name or len(name) > 120 or not self.db.execute(
                    "SELECT 1 FROM terms WHERE id = ?", (term_id,)
                ).fetchone():
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                raise ValueError("课程分类数据无效。") from error
            existing = self.raw_category(key)
            if existing and existing["term_id"] != term_id:
                raise ValueError("课程分类标识已属于另一个学期。")
            self.db.execute("INSERT OR IGNORE INTO course_categories (id, term_id, name, name_key) VALUES (?, ?, ?, ?)",
                            (key, term_id, name, normalized_name(name)))
