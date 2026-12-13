import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication
from campuswidgets.data import Store
from campuswidgets.dreams import observations, redact, report
from campuswidgets.dream_page import DreamEditor
from campuswidgets.retention import Retention
from campuswidgets.theme_engine import ENGINE
from campuswidgets.window import CampusWindow


class DreamTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(":memory:"))
        self.addCleanup(self.store.db.close)
        self.sleep = self.store.sleep
        self.journal = self.sleep.dreams
        self.key = self.sleep.save(dict(type="short", start="2026-12-01T12:00:00",end="2026-12-01T12:30:00"))
        self.data = dict(recall="记得部分", nightmare="未知", woke="未知", parts=["私密"], tags="标签", impact=0)

    def test_denominator(self):
        self.assertIsNone(next(observations(self.sleep.records(), []))["recall"])
        a = self.journal.save(self.key,dict(self.data,recall="未回忆起"))
        self.assertFalse(next(observations(self.sleep.records(), [a]))["recall"])
        b = self.journal.save(self.key,self.data)
        obs = next(observations(self.sleep.records(),[a,b]))
        self.assertTrue(obs["recall"])
        self.assertIsNone(obs["nightmare"])
        self.assertEqual(obs["impact"],0)
        self.assertIn("1/1",report(self.sleep.records(),[a,b],{},[]))

    def test_backup(self):
        a = self.journal.save(self.key,self.data)
        updated = self.journal.save(self.key,dict(self.data,parts=["私密","追加"]),a)
        self.assertEqual(updated["created"], a["created"])
        self.assertNotIn("私密",str(redact([a])))
        self.assertNotIn("标签",str(redact([a],True)))
        with TemporaryDirectory() as d:
            p = Path(d)/"test.json"
            self.store.export_json(p)
            other = Store(Path(":memory:"))
            self.addCleanup(other.db.close)
            other.import_json(p)
            other.import_json(p)
            self.assertEqual(other.sleep.dreams.rows(),[updated])

    def test_recycle(self):
        row = self.journal.save(self.key,self.data)
        now = datetime.now()
        for remove in (lambda:self.journal.delete(row),lambda:self.sleep.delete(self.key,now)):
            remove()
            self.assertFalse(self.journal.rows())
            item = self.store.recycle_items(Retention(),now)[0]
            self.store.restore_recycled(item["id"],Retention(),now)
            self.assertEqual(self.journal.rows(),[row])

    def test_editor(self):
        app = QApplication.instance() or QApplication([])
        editor = DreamEditor(None,{})
        editor.body.setPlainText("🌙\n  梦境")
        cursor = editor.body.textCursor()
        cursor.setPosition(3)
        editor.body.setTextCursor(cursor)
        editor.split()
        self.assertEqual(editor.parts,["🌙\n","  梦境"])
        editor.selector.setCurrentIndex(0)
        editor.merge()
        self.assertEqual(editor.values()["parts"],["🌙\n  梦境"])
        editor.deleteLater()

    def test_migration(self):
        self.store.db.execute("DROP TABLE dreams")
        from campuswidgets.sleep_store import SleepStore
        upgraded = SleepStore(self.store.db,None,None)
        self.assertIn(self.key,upgraded.records())
        self.assertEqual(upgraded.dreams.rows(),[])

    def test_delivery(self):
        owner = Mock()
        owner.settings.value.return_value = "all"
        owner.desktop_pet = Mock(fullscreen_hidden=False, fullscreen_silent=False)
        owner.extra_pets = [Mock(fullscreen_hidden=False, fullscreen_silent=False)]
        self.assertEqual(len(CampusWindow.bubble_targets(owner)),2)
        self.assertEqual(CampusWindow.bubble_targets(owner,True),[owner.desktop_pet])
        self.assertEqual(ENGINE.resolve("amiya/dialect","dream.saved"),ENGINE.resolve("amiya","dream.saved"))
