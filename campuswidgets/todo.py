"""Local task lists with ordered siblings and parent completion."""

from datetime import datetime
from collections import defaultdict
from uuid import uuid4


class TodoStore:
    def __init__(self, db):
        self.db = db
        db.execute("""
            CREATE TABLE IF NOT EXISTS todos (
                id TEXT PRIMARY KEY, parent_id TEXT REFERENCES todos(id) ON DELETE CASCADE,
                title TEXT NOT NULL, position INTEGER NOT NULL, completed_at TEXT,
                due_at TEXT, course_id TEXT, exam_id TEXT
            )
        """)

    def rows(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM todos ORDER BY position, id")]

    def preview(self):
        by_parent = defaultdict(list)
        for row in self.rows():
            by_parent[row["parent_id"]].append(row)
        lines = []
        for task in by_parent[None]:
            children = by_parent[task["id"]]
            progress = f'{sum(bool(child["completed_at"]) for child in children)}/{len(children)}' if children else ""
            lines.append((task["title"], bool(task["completed_at"]), False, progress))
            lines.extend((child["title"], bool(child["completed_at"]), True, "") for child in children)
        return tuple(lines)

    def add(self, title, parent_id=None):
        title = self._title(title)
        key = str(uuid4())
        with self.db:
            if parent_id is not None and not self.db.execute(
                "SELECT 1 FROM todos WHERE id = ? AND parent_id IS NULL", (parent_id,)
            ).fetchone():
                raise ValueError("请选择一个任务来添加子任务。")
            self.db.execute("""
                INSERT INTO todos (id, parent_id, title, position)
                SELECT ?, ?, ?, COALESCE(MAX(position), -1) + 1 FROM todos WHERE parent_id IS ?
            """, (key, parent_id, title, parent_id))
        return key

    @staticmethod
    def _title(title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
            raise ValueError("任务名称须为 1 至 200 字。")
        return title.strip()

    def rename(self, key, title):
        with self.db:
            self.db.execute("UPDATE todos SET title = ? WHERE id = ?", (self._title(title), key))

    def complete(self, key, checked, now=None):
        if checked:
            stamp = (now or datetime.now()).isoformat(timespec="seconds")
            query = "UPDATE todos SET completed_at = COALESCE(completed_at, ?) WHERE id = ? OR parent_id = ?"
            values = (stamp, key, key)
        else:
            query = "UPDATE todos SET completed_at = NULL WHERE id = ? OR parent_id = ?"
            values = (key, key)
        with self.db:
            self.db.execute(query, values)

    def delete(self, key):
        with self.db:
            self.db.execute("DELETE FROM todos WHERE id = ?", (key,))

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
