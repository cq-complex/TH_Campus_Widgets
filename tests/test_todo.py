from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from campuswidgets.data import Store
from campuswidgets.retention import Retention
from campuswidgets.routine import pending_wake_greeting
from campuswidgets.theme_engine import DIALECTS, TONES, text


class TodoAndRoutineTests(unittest.TestCase):
    def test_parent_cascades_completion_and_preserves_existing_stamps(self):
        todo = self.store.todos
        parent = todo.add("Parent")
        a = todo.add("A", parent)
        b = todo.add("B", parent)
        unrelated = todo.add("Other")
        old = datetime(2030, 1, 7, 7)
        now = old.replace(hour=8)
        todo.complete(a, True, old)
        todo.complete(parent, True, now)
        stamps = {row["id"]: row["completed_at"] for row in todo.rows()}
        self.assertEqual(stamps, {parent: now.isoformat(), a: old.isoformat(),
                                  b: now.isoformat(), unrelated: None})
        self.assertEqual(todo.preview()[0], (parent, "Parent", True, None, "2/2"))
        todo.complete(parent, False)
        self.assertTrue(all(row["completed_at"] is None for row in todo.rows()))
        self.assertEqual(todo.preview()[0], (parent, "Parent", False, None, "0/2"))

    def test_completed_task_recycles_at_cutoff_and_restores_its_subtasks(self):
        todo = self.store.todos
        parent = todo.add("Parent")
        child = todo.add("Child", parent)
        completed = datetime(2030, 1, 1, 23, 58, 20, 200000)
        todo.complete(parent, True, completed)
        delay = 3600 + 120 + 7
        cutoff = completed + timedelta(seconds=delay)
        with closing(Store(self.path).db) as other_db:
            stamp = other_db.execute("SELECT completed_at FROM todos WHERE id = ?", (parent,)).fetchone()[0]
            self.assertEqual(stamp, completed.isoformat())
        self.assertFalse(todo.recycle_completed(delay, cutoff - timedelta(milliseconds=1)))
        self.assertTrue(todo.recycle_completed(delay, cutoff))
        self.assertEqual(todo.rows(), [])
        item, = self.store.recycle_items(Retention(), cutoff)
        self.assertEqual((item["kind"], item["name"]), ("todo", "Parent"))
        self.store.restore_recycled(item["id"], Retention(), cutoff)
        self.assertEqual({row["id"]: row["parent_id"] for row in todo.rows()}, {parent: None, child: parent})
        self.assertFalse(todo.recycle_completed(delay, cutoff))
        self.assertTrue(all(row["completed_at"] is None for row in todo.rows()))

    def test_reopened_subtask_keeps_parent_active_and_deleted_subtask_can_be_restored(self):
        todo = self.store.todos
        parent = todo.add("Parent")
        child = todo.add("Child", parent)
        other = todo.add("Reopened", parent)
        now = datetime(2030, 1, 1, 23, 58, 20)
        todo.complete(parent, True, now)
        todo.complete(other, False)
        self.assertTrue(todo.recycle_completed(0, now))
        self.assertFalse(todo.recycle_completed(0, now))
        self.assertEqual({row["id"] for row in todo.rows()}, {parent, other})
        item, = self.store.recycle_items(Retention(), now)
        self.store.restore_recycled(item["id"], Retention(), now)
        todo.delete(child, now)
        item, = self.store.recycle_items(Retention(), now)
        self.store.restore_recycled(item["id"], Retention(), now)
        self.assertEqual(next(row for row in todo.rows() if row["id"] == child)["parent_id"], parent)

    def test_overlay_hides_completed_rows_before_recycle_and_keeps_visible_children(self):
        todo = self.store.todos
        parent = todo.add("Parent")
        child = todo.add("Child", parent)
        now = datetime(2030, 1, 31, 23, 59, 59)
        todo.complete(parent, True, now)
        self.assertEqual(len(todo.preview(now=now + timedelta(seconds=2), hide_after=3)), 2)
        after_hide = now + timedelta(seconds=3)
        self.assertEqual(todo.preview(now=after_hide, hide_after=3), ())
        self.assertFalse(todo.recycle_completed(10, after_hide))
        self.assertEqual(len(todo.rows()), 2)
        todo.complete(child, False)
        self.assertEqual([row[0] for row in todo.preview(now=after_hide, hide_after=3)], [parent, child])
        self.assertFalse(todo.recycle_completed(10, now + timedelta(seconds=10)))
        todo.complete(child, True, now)
        self.assertTrue(todo.recycle_completed(10, now + timedelta(seconds=10)))

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "tasks.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.db.close)

    def test_children_order_completion_and_cascade(self):
        todo = self.store.todos
        first = todo.add("备考")
        second = todo.add("整理")
        a = todo.add("第一章", first)
        b = todo.add("第二章", first)
        todo.move(second, -1)
        todo.move(b, -1)
        todo.rename(a, "第一章笔记")
        now = datetime(2030, 2, 10, 8, 1, 3)
        todo.complete(a, True, now)
        todo.complete(a, True, now.replace(hour=10))
        other = Store(self.path)
        try:
            rows = other.todos.rows()
            self.assertEqual([row["id"] for row in rows if row["parent_id"] is None], [second, first])
            children = [row for row in rows if row["parent_id"] == first]
            self.assertEqual([row["id"] for row in children], [b, a])
            self.assertEqual(children[-1]["title"], "第一章笔记")
            self.assertEqual(children[-1]["completed_at"], now.isoformat())
            self.assertIsNone(next(row for row in rows if row["id"] == first)["completed_at"])
            other.todos.complete(a, False)
            self.assertTrue(all(row["completed_at"] is None for row in other.todos.rows()))
            other.todos.delete(first)
            self.assertEqual([row["id"] for row in other.todos.rows()], [second])
        finally:
            other.db.close()

    def test_wake_crosses_midnight_and_persists_one_claim_per_date(self):
        morning = date(2030, 2, 10)
        for bedtime in (time(23, 30), time(1, 30)):
            self.assertIsNone(pending_wake_greeting(datetime(2030, 2, 10, 0, 15), bedtime, time(7)))
            occurrence = pending_wake_greeting(datetime(2030, 2, 10, 8, 4), bedtime, time(7))
            self.assertEqual(occurrence, datetime(2030, 2, 10, 7))
            self.assertIsNone(pending_wake_greeting(datetime(2030, 2, 10, 10), bedtime, time(7)))
        self.assertTrue(self.store.claim_wake_greeting(morning))
        other = Store(self.path)
        try:
            self.assertFalse(other.claim_wake_greeting(morning))
            self.assertTrue(other.claim_wake_greeting(date(2030, 2, 11)))
            self.assertFalse(other.claim_wake_greeting(morning))
        finally:
            other.db.close()

    def test_wake_copy_is_distinct_including_dialects(self):
        variants = (*TONES, *(f"{tone}/dialect" for tone in DIALECTS))
        messages = [text(tone, "routine.wake_greeting", time="07:30") for tone in variants]
        self.assertEqual(len(set(messages)), len(variants))
        self.assertTrue(all("07:30" in message for message in messages))
