import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from campuswidgets.data import Store
from campuswidgets.retention import Retention


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(":memory:"))
        self.addCleanup(self.store.db.close)
        self.log = self.store.activity
        self.row = dict(name="步行", at="2026-12-11T23:50", minutes=30)
        self.day = date(2026, 12, 12)

    def test_split_and_optional(self):
        self.assertIsNone(self.log.save(self.row)["pulse"])
        self.log.save(dict(self.row, planned=True))
        days = self.log.summary(date(2026, 12, 11), self.day)
        self.assertEqual([v["minutes"] for v in days.values()], [10, 20])
        self.assertEqual(len(days[self.day]["sessions"]), 0)
        self.assertEqual(len(list(self.log.constraints(self.day))), 2)
        self.log.configure(dict(enabled=False))
        self.assertFalse(list(self.log.constraints(self.day)))

    def test_import_atomic(self):
        for bad in (dict(minutes=0), dict(intensity=11), dict(kcal="nan"), dict(at="bad")):
            with self.assertRaises(ValueError):
                self.log.import_data(dict(records=[self.row, {**self.row, **bad}]))
            self.assertEqual(self.log.rows(), [])

    def test_recovery_and_backup(self):
        row = self.log.save(self.row)
        self.log.delete(row)
        now = datetime.now()
        self.store.restore_recycled(self.store.recycle_items(Retention(), now)[0]["id"], Retention(), now)
        with TemporaryDirectory() as directory:
            file = Path(directory) / "data.json"
            self.store.export_json(file)
            self.log.delete(row)
            self.store.import_json(file)
            self.store.import_json(file)
        self.assertEqual(self.log.rows(), [row])
        self.assertTrue(self.log.claim("start"))
        self.assertFalse(self.log.claim("start"))

    def test_csv_and_reminders(self):
        import os
        from unittest.mock import patch, Mock
        from types import SimpleNamespace
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from campuswidgets.activity_page import ActivityPage
        app = QApplication.instance() or QApplication([])
        page = ActivityPage(SimpleNamespace(store=self.store))
        page.notify = Mock()
        page.options["alerts"].setChecked(True)
        page.options["breaks"].setChecked(True)
        page.apply()
        row = self.log.save(dict(self.row, planned=True, note="朋友, 骑行"))
        with TemporaryDirectory() as directory:
            file = str(Path(directory) / "test.csv")
            with patch("campuswidgets.activity_page.choose_file", return_value=file), \
                    patch("campuswidgets.activity_page.confirm", return_value=True):
                page.transfer("CSV")
                self.log.delete(row)
                page.transfer("import")
                self.assertEqual(self.log.rows(), [row])
        now = datetime.fromisoformat(row["at"])
        page.tick(now)
        page.tick(now)
        page.notify.assert_called_once_with("start", row["name"])
        page.on_break()
        page.notify.assert_called_with("rest")
        for i in range(20):
            page.options["enabled"].setChecked(bool(i % 2))
            page.apply()
            self.assertEqual(page.isTabEnabled(0), bool(i % 2))
            app.processEvents()
        page.close()
