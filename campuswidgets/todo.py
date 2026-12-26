"""Local task lists with ordered siblings and parent completion."""

from datetime import datetime, timedelta
from collections import defaultdict
from uuid import uuid4

DEFAULT_RECYCLE_DELAY = 24 * 3600
DEFAULT_OVERLAY_HIDE_DELAY = 3
MAX_RECYCLE_HOURS = 999
MAX_RECYCLE_DELAY = MAX_RECYCLE_HOURS * 3600 + 3599


class TodoStore:
    def __init__(self, db, transaction, archive):
        self.db = db
        self.transaction = transaction
        self.archive = archive
        db.execute("""
            CREATE TABLE IF NOT EXISTS todos (
                id TEXT PRIMARY KEY, parent_id TEXT REFERENCES todos(id) ON DELETE CASCADE,
                title TEXT NOT NULL, position INTEGER NOT NULL, completed_at TEXT,
                due_at TEXT, course_id TEXT, exam_id TEXT
            )
        """)
        with transaction():
            columns = {row["name"] for row in db.execute("PRAGMA table_info(todos)")}
            additions = {"manual_focus_ms": "INTEGER NOT NULL DEFAULT 0",
                         "starts_at": "TEXT", "study_scope": "TEXT", "deadline_at": "TEXT",
                         "priority": "INTEGER NOT NULL DEFAULT 1", "estimate_minutes": "INTEGER NOT NULL DEFAULT 25",
                         "splittable": "INTEGER NOT NULL DEFAULT 1", "allow_replan": "INTEGER NOT NULL DEFAULT 1"}
            for column, definition in additions.items():
                if column not in columns:
                    db.execute(f"ALTER TABLE todos ADD COLUMN {column} {definition}")

    def rows(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM todos ORDER BY position, id")]

    def get(self, key):
        row = self.db.execute("SELECT * FROM todos WHERE id = ?", (key,)).fetchone()
        return dict(row) if row is not None else None

    def preview(self, *, now=None, hide_after=None):
        by_parent = defaultdict(list)
        for row in self.rows():
            by_parent[row["parent_id"]].append(row)
        lines = []
        cutoff = now - timedelta(seconds=hide_after) if now is not None and hide_after is not None else None

        def visible(task):
            stamp = task["completed_at"]
            return not stamp or cutoff is None or datetime.fromisoformat(stamp) > cutoff

        for task in by_parent[None]:
            children = by_parent[task["id"]]
            shown = [child for child in children if visible(child)]
            if not visible(task) and not shown:
                continue
            progress = f'{sum(bool(child["completed_at"]) for child in children)}/{len(children)}' if children else ""
            lines.append((task["id"], task["title"], bool(task["completed_at"]), None, progress))
            lines.extend((child["id"], child["title"], bool(child["completed_at"]), task["id"], "") for child in shown)
        return tuple(lines)

    def add(self, title, parent_id=None, *, course_id=None):
        with self.db:
            if course_id and not self.db.execute(
                "SELECT 1 FROM course_categories WHERE active=1 AND id=?", (course_id,)
            ).fetchone():
                raise ValueError("关联课程已变更，请重新选择。")
            if parent_id:
                parent = self.get(parent_id)
                course_id = parent["course_id"] if parent else None
            return self._insert(title, parent_id, course_id=course_id)

    def single_open_task(self, key):
        return bool(self.db.execute("""
            SELECT 1 FROM todos t WHERE t.id=? AND t.completed_at IS NULL
              AND t.study_scope IS NULL AND NOT EXISTS(SELECT 1 FROM todos c WHERE c.parent_id=t.id)
        """, (key,)).fetchone())

    def _insert(self, title, parent_id, *, due_at=None, course_id=None, exam_id=None, starts_at=None, study_scope=None):
        title = self._title(title)
        key = str(uuid4())
        if parent_id is not None and not self.db.execute(
            "SELECT 1 FROM todos WHERE id = ? AND parent_id IS NULL", (parent_id,)
        ).fetchone():
            raise ValueError("请选择一个任务来添加子任务。")
        self.db.execute("""
            INSERT INTO todos (id, parent_id, title, position, due_at, course_id, exam_id, starts_at, study_scope)
            SELECT ?, ?, ?, COALESCE(MAX(position), -1) + 1, ?, ?, ?, ?, ? FROM todos WHERE parent_id IS ?
        """, (key, parent_id, title, due_at, course_id, exam_id, starts_at, study_scope, parent_id))
        return key

    def add_study_plan(self, exam, scope, blocks):
        fields = {"course_id": exam.get("category_id"), "exam_id": exam["id"]}
        root = self._insert(f'备考 · {exam["name"]}', None, due_at=exam["due"], study_scope=scope, **fields)
        for index, block in enumerate(blocks, start=1):
            topic = " ".join((block.topic or scope).split())[:165]
            key = self._insert(f'复习 {index} · {topic}', root, starts_at=block.start.isoformat(timespec="seconds"),
                               due_at=block.end.isoformat(timespec="seconds"), **fields)
            self.db.execute("UPDATE todos SET estimate_minutes = ?, deadline_at = ?, allow_replan = 0 WHERE id = ?",
                            (block.minutes, exam["due"], key))
        return root

    @staticmethod
    def _title(title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
            raise ValueError("任务名称须为 1 至 200 字。")
        return title.strip()

    def set_planning(self, key, *, priority, estimate_minutes, deadline_at, splittable, allow_replan):
        if type(priority) is not int or priority not in range(3) or type(estimate_minutes) is not int or not 0 <= estimate_minutes <= 1440:
            raise ValueError("优先级或预计时长无效。")
        if deadline_at is not None:
            deadline_at = datetime.fromisoformat(deadline_at)
            if deadline_at.tzinfo is not None:
                raise ValueError("截止时间须为本地时间。")
            deadline_at = deadline_at.isoformat(timespec="seconds")
        with self.db:
            self.db.execute("""UPDATE todos SET priority=?, estimate_minutes=?, deadline_at=?, splittable=?, allow_replan=?
                               WHERE id=?""", (priority, estimate_minutes, deadline_at, int(splittable),
                                              int(allow_replan), key))

    def rename(self, key, title):
        with self.db:
            self.db.execute("UPDATE todos SET title = ? WHERE id = ?", (self._title(title), key))

    def complete(self, key, checked, now=None):
        if checked:
            stamp = (now or datetime.now()).isoformat()
            query = "UPDATE todos SET completed_at = COALESCE(completed_at, ?) WHERE id = ? OR parent_id = ?"
            values = (stamp, key, key)
        else:
            query = "UPDATE todos SET completed_at = NULL WHERE id = ? OR parent_id = ?"
            values = (key, key)
        with self.db:
            self.db.execute(query, values)

    def delete(self, key, now=None):
        with self.transaction():
            task = self.db.execute("SELECT * FROM todos WHERE id = ?", (key,)).fetchone()
            if task is not None:
                children = self.db.execute(
                    "SELECT * FROM todos WHERE parent_id = ? ORDER BY position, id", (key,)
                )
                self._archive_task(dict(task), [dict(row) for row in children], now or datetime.now())

    def _archive_task(self, task, children, now, *, automatic=False):
        self.archive("todo", task["title"], dict(record=task, children=children, automatic=automatic), now)
        self.db.execute("DELETE FROM todos WHERE id = ?", (task["id"],))

    def recycle_completed(self, delay_seconds, now):
        cutoff = (now - timedelta(seconds=delay_seconds)).isoformat()
        eligible = "completed_at <= ?"
        if not self.db.execute(f"SELECT 1 FROM todos WHERE {eligible} LIMIT 1", (cutoff,)).fetchone():
            return False
        with self.transaction():
            ready = {row["id"] for row in self.db.execute(f"SELECT id FROM todos WHERE {eligible}", (cutoff,))}
            by_parent = defaultdict(list)
            for row in self.rows():
                by_parent[row["parent_id"]].append(row)
            archived = False
            for task in by_parent[None]:
                children = by_parent[task["id"]]
                if task["id"] in ready and all(child["id"] in ready for child in children):
                    self._archive_task(task, children, now, automatic=True)
                    archived = True
                else:
                    for child in children:
                        if child["id"] in ready:
                            self._archive_task(child, [], now, automatic=True)
                            archived = True
            return archived

    def restore(self, task, children):
        parent = task["parent_id"]
        if parent and not self.db.execute(
            "SELECT 1 FROM todos WHERE id = ? AND parent_id IS NULL", (parent,)
        ).fetchone():
            parent = None
        rows = (dict(task, parent_id=parent), *children)
        self.db.executemany("""
            INSERT INTO todos (id, parent_id, title, position, due_at, course_id, exam_id, starts_at, study_scope,
                               deadline_at, priority, estimate_minutes, splittable, allow_replan, manual_focus_ms)
            VALUES (:id, :parent_id, :title, :position, :due_at, :course_id, :exam_id, :starts_at, :study_scope,
                    :deadline_at, :priority, :estimate_minutes, :splittable, :allow_replan, :manual_focus_ms)
        """, ({"starts_at": None, "study_scope": None, "deadline_at": None, "priority": 1,
                "estimate_minutes": 25, "splittable": 1, "allow_replan": 1, "manual_focus_ms": 0} | row for row in rows))

    def move(self, key, offset):
        with self.db:
            current = self.db.execute("SELECT parent_id FROM todos WHERE id = ?", (key,)).fetchone()
            if current is None:
                return
            siblings = [row["id"] for row in self.db.execute(
                "SELECT id FROM todos WHERE parent_id IS ? ORDER BY position, id", (current["parent_id"],))]
            index = siblings.index(key)
            target = index + offset
            if 0 <= target < len(siblings):
                siblings[index], siblings[target] = siblings[target], siblings[index]
                self.db.executemany("UPDATE todos SET position = ? WHERE id = ?", enumerate(siblings))
