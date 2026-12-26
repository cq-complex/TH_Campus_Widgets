"""Persist confirmed time blocks, undo records and linked Pomodoro results."""

from datetime import datetime, timedelta
import json
from uuid import uuid4

from .adaptive_plan import ASSIGNMENT_PREFIX, BLOCK_KINDS, Constraint, overlapping
from .calendar_schedule import ScheduleEntry, day_bounds

class AdaptiveStore:
    def __init__(self, db, transaction, resolve_task):
        self.db = db
        self.transaction = transaction
        self.resolve_task = resolve_task
        self.active_focus_id = None
        db.executescript("""
            CREATE TABLE IF NOT EXISTS adaptive_blocks (
                id TEXT PRIMARY KEY, day TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL,
                start TEXT NOT NULL, end TEXT NOT NULL, task_id TEXT, origin TEXT NOT NULL,
                locked INTEGER NOT NULL, completed_at TEXT, reason TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS adaptive_day ON adaptive_blocks(day);
            CREATE TABLE IF NOT EXISTS adaptive_undo (
                revision INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL,
                added TEXT NOT NULL, removed TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS adaptive_focus (
                block_id TEXT REFERENCES adaptive_blocks(id) ON DELETE CASCADE,
                start TEXT NOT NULL, end TEXT NOT NULL, milliseconds INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS adaptive_focus_block ON adaptive_focus(block_id);
            CREATE TABLE IF NOT EXISTS adaptive_pause (
                id INTEGER PRIMARY KEY CHECK(id=1) REFERENCES pomodoro_pause(id) ON DELETE CASCADE,
                block_id TEXT REFERENCES adaptive_blocks(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS adaptive_notices (id TEXT PRIMARY KEY);
        """)
        if "reason" not in {row["name"] for row in db.execute("PRAGMA table_info(adaptive_blocks)")}:
            with self.transaction():
                db.execute("ALTER TABLE adaptive_blocks ADD COLUMN reason TEXT NOT NULL DEFAULT ''")

    def get(self, key):
        row = self.db.execute("SELECT * FROM adaptive_blocks WHERE id = ?", (key,)).fetchone()
        return dict(row) if row is not None else None

    def rows(self, day):
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM adaptive_blocks WHERE day = ? ORDER BY start, id", (day.isoformat(),))]

    def protected(self, row, now):
        if row["locked"] or row["completed_at"] or datetime.fromisoformat(row["start"]) <= now:
            return True
        key = row["id"]
        task = self.resolve_task(row["task_id"]) if row["task_id"] else None
        if task and task["completed_at"]:
            return True
        return key == self.active_focus_id or bool(self.db.execute("""
            SELECT EXISTS(SELECT 1 FROM adaptive_focus WHERE block_id = ?)
                OR EXISTS(SELECT 1 FROM adaptive_pause WHERE block_id = ?)
        """, (key, key)).fetchone()[0])

    def replannable(self, row, now):
        if row["origin"] != "auto" or self.protected(row, now):
            return False
        task = self.db.execute("SELECT allow_replan FROM todos WHERE id = ?", (row["task_id"],)).fetchone()
        return task is None or bool(task["allow_replan"])

    @staticmethod
    def as_constraint(row):
        reason = "用户锁定" if row["locked"] else "手动安排" if row["origin"] == "manual" else "已确认计划"
        return Constraint(row["title"], datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]), reason=reason)

    def _insert(self, row):
        self.db.execute("""
            INSERT INTO adaptive_blocks (id, day, title, kind, start, end, task_id, origin, locked, completed_at, reason)
            VALUES (:id, :day, :title, :kind, :start, :end, :task_id, :origin, :locked, :completed_at, :reason)
        """, {"reason": ""} | row)

    def _serialize(self, day, block, now, *, origin="auto", key=None):
        start, end = day_bounds(day)
        if not start <= block.start < block.end <= end or block.kind not in BLOCK_KINDS or not block.title.strip():
            raise ValueError("安排需要名称、有效类型，且起止时间须位于同一天并按先后排列。")
        if block.task_id:
            task = self.resolve_task(block.task_id)
            if not task or task["completed_at"]:
                raise ValueError("关联的作业或待办已完成、改期或移除，请重新生成。")
            due = task["deadline_at"] or task["due_at"]
            if due:
                deadline = datetime.fromisoformat(due)
                overdue = block.task_id.startswith(ASSIGNMENT_PREFIX) and deadline <= now
                if block.end > deadline and not overdue:
                    raise ValueError("安排超出关联任务的截止时间，请调整或重新生成。")
        return dict(id=key or str(uuid4()), day=day.isoformat(), title=block.title.strip()[:200],
                    kind=block.kind, start=block.start.isoformat(), end=block.end.isoformat(),
                    task_id=block.task_id, origin=origin, locked=0, completed_at=None, reason=block.reason[:500])

    def _check(self, rows, existing, constraints, allowed_soft=()):
        occupied = [*(item for item in constraints if item.hard or item not in allowed_soft),
                    *(self.as_constraint(row) for row in existing)]
        for row in rows:
            candidate = self.as_constraint(row)
            for item in occupied:
                if overlapping(candidate.start, candidate.end, item.start, item.end):
                    label = "硬约束" if item.hard else "软偏好"
                    raise ValueError(f"「{candidate.title}」和「{item.title}」时间冲突（{label}），请调整或重新生成。")
            occupied.append(candidate)

    def _write(self, day, added, removed):
        self.db.executemany("DELETE FROM adaptive_blocks WHERE id = ?", ((row["id"],) for row in removed))
        for row in added:
            self._insert(row)
        self.db.execute("INSERT INTO adaptive_undo(day, added, removed) VALUES (?, ?, ?)",
                        (day.isoformat(), json.dumps(added), json.dumps(removed)))

    def accept(self, day, blocks, now, constraints, *, replace_ids=(), allowed_soft=()):
        with self.transaction():
            current = self.rows(day)
            removed = [row for row in current if row["id"] in replace_ids]
            if len(removed) != len(set(replace_ids)) or any(not self.replannable(row, now) for row in removed):
                raise ValueError("已有安排已更改、锁定或开始，请重新生成。")
            if not blocks:
                raise ValueError("请至少勾选一项要保存的建议。")
            if any(block.start < now.replace(second=0, microsecond=0) for block in blocks):
                raise ValueError("建议的开始时间已过去，请重新生成。")
            added = [self._serialize(day, block, now) for block in blocks]
            self._check(added, (row for row in current if row["id"] not in replace_ids), constraints(), allowed_soft)
            self._write(day, added, removed)

    def edit(self, day, block, now, constraints, key=None, *, allowed_soft=()):
        with self.transaction():
            old = self.get(key) if key else None
            if key and (old is None or old["day"] != day.isoformat() or self.protected(old, now)):
                raise ValueError("锁定、已开始或已完成的安排不能移动。")
            if block.start < now.replace(second=0, microsecond=0):
                raise ValueError("请为手动安排选择尚未过去的时间。")
            row = self._serialize(day, block, now, origin="manual", key=key)
            self._check([row], (item for item in self.rows(day) if item["id"] != key), constraints(), allowed_soft)
            self._write(day, [row], [old] if old else [])

    def set_lock(self, key, enabled):
        with self.db:
            self.db.execute("UPDATE adaptive_blocks SET locked = ? WHERE id = ?", (int(enabled), key))

    def complete(self, key, now):
        with self.db:
            return self.db.execute(
                "UPDATE adaptive_blocks SET completed_at = ? WHERE id = ? AND completed_at IS NULL",
                (now.isoformat(), key)).rowcount == 1

    def undo(self, day, now, constraints):
        with self.transaction():
            revision = self.db.execute(
                "SELECT * FROM adaptive_undo WHERE day = ? ORDER BY revision DESC LIMIT 1", (day.isoformat(),)
            ).fetchone()
            if revision is None:
                raise ValueError("当天没有可撤销的操作。")
            added, removed = ([{"reason": ""} | row for row in json.loads(revision[key])] for key in ("added", "removed"))
            if any((row := self.get(item["id"])) != item or self.protected(row, now) for item in added):
                raise ValueError("本次操作中的安排已更改、锁定或开始，无法安全撤销。")
            ids = {item["id"] for item in added}
            if any(datetime.fromisoformat(row["start"]) < now for row in removed):
                raise ValueError("要恢复的安排已过去，无法撤销。")
            self._check(removed, (row for row in self.rows(day) if row["id"] not in ids), constraints())
            self.db.executemany("DELETE FROM adaptive_blocks WHERE id = ?", ((key,) for key in ids))
            for row in removed:
                self._insert(row)
            self.db.execute("DELETE FROM adaptive_undo WHERE revision = ?", (revision["revision"],))

    def focus(self, key):
        return self.db.execute("SELECT COALESCE(SUM(milliseconds),0) FROM adaptive_focus WHERE block_id = ?",
                               (key,)).fetchone()[0]

    def task_focus_minutes(self):
        return {key: ms // 60_000 for key, ms in self.db.execute("""
            SELECT task_id, SUM(ms) FROM (
                SELECT b.task_id, f.milliseconds AS ms FROM adaptive_focus f JOIN adaptive_blocks b
                  ON b.id=f.block_id WHERE b.task_id IS NOT NULL
                UNION ALL
                SELECT id, manual_focus_ms FROM todos WHERE manual_focus_ms>0
            ) GROUP BY task_id
        """)}

    def other_assignment_reservations(self, day, now):
        """Unconsumed time already booked for this homework on other days."""
        result = {}
        for row in self.db.execute("""
                SELECT id, task_id, start, end FROM adaptive_blocks
                WHERE day != ? AND task_id LIKE 'assignment:%' AND end > ? AND completed_at IS NULL
                """, (day.isoformat(), now.isoformat())):
            length = datetime.fromisoformat(row["end"]) - datetime.fromisoformat(row["start"])
            booked = max(0, int(length.total_seconds()) // 60 - self.focus(row["id"]) // 60000)
            key = row["task_id"]
            result[key] = result.get(key, 0) + booked
        return result

    def pending_assignment_blocks(self, day):
        return [row for row in self.rows(day) if row["task_id"] and row["task_id"].startswith(ASSIGNMENT_PREFIX)
                and not row["completed_at"] and self.task_is_open(row)]

    def task_is_open(self, row):
        if not row["task_id"]:
            return True
        task = self.resolve_task(row["task_id"])
        return bool(task and not task["completed_at"])

    def timeline(self, start, end):
        parameters = start.isoformat(), end.isoformat()
        for row in self.db.execute("SELECT * FROM adaptive_blocks WHERE end > ? AND start < ?", parameters):
            label = "手动安排" if row["origin"] == "manual" else "规划建议"
            if row["locked"]:
                label += " · 已锁定"
            yield ScheduleEntry(row["id"], row["title"], "plan_manual" if row["origin"] == "manual" else "plan_auto",
                                datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]),
                                " · ".join(filter(None, (label, row["reason"]))))
        for row in self.db.execute("""
            SELECT b.id, b.title, b.completed_at AS start, NULL AS end FROM adaptive_blocks b
                WHERE completed_at >= ? AND completed_at < ?
            UNION ALL
            SELECT b.id, b.title, f.start, f.end FROM adaptive_focus f JOIN adaptive_blocks b ON b.id = f.block_id
                WHERE f.end > ? AND f.start < ?
        """, (*parameters, *parameters)):
            finish = datetime.fromisoformat(row["end"]) if row["end"] else None
            yield ScheduleEntry(row["id"], ("实际专注 · " if finish else "已完成 · ") + row["title"], "plan_actual",
                                datetime.fromisoformat(row["start"]), finish, "实际记录")

    def notices(self, now):
        stamp = now.isoformat()
        recent = (now - timedelta(minutes=3)).isoformat()
        rows = self.db.execute("""
            SELECT b.* FROM adaptive_blocks b
                WHERE start > ? AND start <= ? AND end > ? AND b.completed_at IS NULL
                ORDER BY b.start
        """, (recent, stamp, stamp)).fetchall()
        with self.db:
            return [dict(row) for row in rows if self.task_is_open(row) and self.db.execute(
                "INSERT OR IGNORE INTO adaptive_notices VALUES (?)", (row["id"],)).rowcount]

    def claim_day(self, day):
        with self.db:
            return bool(self.db.execute("INSERT OR IGNORE INTO adaptive_notices VALUES (?)",
                                        ("day:" + day.isoformat(),)).rowcount)
