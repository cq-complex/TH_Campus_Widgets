import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from campuswidgets.data import Store
from campuswidgets.mood import LINKS, link_choices, normalize, summarize
from campuswidgets.mood_page import MoodPage
from campuswidgets.retention import Retention
from campuswidgets.theme_engine import ENGINE
from campuswidgets.widgets import WidgetsPanel


class MoodTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = Store(self.root / "sample.sqlite3")
        self.addCleanup(self.db.db.close)
        self.m = self.db.mood
        self.now = datetime(2026, 10, 10, 10, 11)
        self.day = self.now.date()
        self.example = dict(at=self.now.isoformat(), stress=8, fatigue=7, mood=0, note="私人文字",
                            tags=["阴天", "不安"], event="私人事件", sources=["琐事"], factors=["天气"])

    def test_validation(self):
        for bad in (dict(mood=True), dict(stress=-1), dict(energy=11), dict(at="bad"),
                    dict(tags="no"), dict(links=[["not-a-kind", "abc"]]), dict(hidden="true")):
            with self.assertRaises(ValueError):
                normalize(dict(self.example, **bad))
        with self.assertRaises(ValueError):
            normalize({"at": self.now.isoformat()})
        self.assertEqual(normalize({"at": self.now.isoformat(), "energy": 0})["energy"], 0)

    def test_multiple_and_missing(self):
        self.m.save(self.example)
        self.m.save(dict(at=self.now.isoformat(), energy=0, mood=7))
        self.m.save(dict(at=self.now.isoformat(), mood=10, hidden=True))
        self.m.save(dict(at="2026-10-09T23:59:59", mood=10))
        self.assertEqual(len(self.m.rows(self.day, self.day)), 2)
        summary = self.m.summary(self.day, self.day)[self.day]
        self.assertEqual((summary["mood"], summary["stress"], summary["energy"]), (3.5, 8, 0))
        self.assertEqual(summary["samples"]["stress"], 1)
        self.assertIsNone(summary["sleepiness"])
        self.assertNotIn("私人", str(summary))
        self.assertEqual(summarize([]), {})
        self.m.configure(dict(enabled=False))
        self.assertFalse(self.m.summary(date.min, date.max))
        self.assertEqual(len(self.m.rows(include_hidden=True)), 4)

    def test_private_storage_and_restore(self):
        row = self.m.save(self.example)
        payload = self.db.db.execute("SELECT payload FROM mood_entries").fetchone()[0]
        if os.name == "nt":
            self.assertTrue(payload.startswith("dpapi:"))
            self.assertNotIn("私人文字", payload)
        self.m.delete(row["id"])
        self.assertFalse(self.m.rows())
        now = datetime.now()
        item, = self.db.recycle_items(Retention(), now)
        self.assertEqual(item["kind"], "mood")
        self.assertNotIn("私人事件", str(item))
        self.assertEqual(self.db.recycled_details(item["id"], Retention(), now)["record"], payload)
        self.db.restore_recycled(item["id"], Retention(), now)
        self.assertEqual(self.m.rows(), [row])
        self.assertFalse(self.db.recycle_items(Retention(), now))

    def test_no_overwrite_on_conflict(self):
        a = self.m.save(self.example)
        self.m.delete(a["id"])
        b = self.m.save(dict(a, energy=1))
        item, = self.db.recycle_items(Retention(), datetime.now())
        with self.assertRaises(ValueError):
            self.db.restore_recycled(item["id"], Retention(), datetime.now())
        self.assertEqual(self.m.rows(), [b])
        self.assertEqual(len(self.db.recycle_items(Retention(), datetime.now())), 1)
        with self.assertRaises(ValueError):
            self.m.import_data(dict(schema_version=1, records=[dict(a, id="new"), a]))
        self.assertEqual(self.m.rows(), [b])

    def test_associations_edit_and_orphan(self):
        task = self.db.todos.add("待办")
        self.db.add_demo()
        choices = {kind: dict(link_choices(self.db, kind)) for kind in LINKS}
        self.assertIn(task, choices["todo"])
        self.assertTrue(choices["course"])
        refs = [[kind, "missing"] for kind in LINKS] + [["todo", task]]
        row = self.m.save(dict(self.example, links=refs))
        self.m.save(dict(row, stress=3))
        self.assertEqual(self.m.rows()[0]["links"], refs)
        self.m.delete(row["id"])
        self.assertEqual(self.db.todos.get(task)["title"], "待办")

    def test_json_scope_and_history(self):
        visible = self.m.save(self.example)
        self.m.save(dict(self.example, hidden=True, note="私密隐藏"))
        dst = self.root / "export.json"
        self.db.export_json(dst)
        self.assertNotIn("mood", json.loads(dst.read_text("utf8")))
        self.db.import_json(dst)
        self.assertNotIn("私人", str(self.m.export()))
        self.assertEqual(self.m.export()["daily"][self.day.isoformat()]["count"], 1)
        self.assertFalse(self.m.export(last=self.day-timedelta(days=1), private=True)["records"])
        self.db.export_json(dst, include_mood=True)
        self.assertNotIn("私密隐藏", dst.read_text("utf8"))
        other = Store(self.root / "restored.sqlite3")
        self.addCleanup(other.db.close)
        other.import_json(dst)
        self.assertEqual(other.mood.rows(include_hidden=True), [visible])
        self.db.export_json(dst, include_mood=True, include_hidden=True)
        other.import_json(dst)
        self.assertEqual(len(other.mood.rows(include_hidden=True)), 2)
        self.assertEqual(other.mood.rows(), [visible])

    def test_planner_opt_in_and_override_inputs(self):
        self.m.save(self.example)
        self.assertFalse(self.m.planning_hint(self.day, self.now))
        self.m.configure(dict(planning=True))
        for scores in (dict(stress=7), dict(energy=3), dict(fatigue=7)):
            self.m.save(dict(at=self.now.isoformat(), **scores))
            self.assertTrue(self.m.planning_hint(self.day, self.now))
        self.m.save(dict(at="2026-10-10T11:12", energy=10))
        self.m.save(dict(at=self.now.isoformat(), hidden=True, energy=10))
        self.assertTrue(self.m.planning_hint(self.day, self.now))
        self.assertFalse(self.m.planning_hint(self.day, self.now+timedelta(hours=2)))
        self.assertFalse(self.m.planning_hint(self.day, self.now+timedelta(days=1)))
        self.m.configure(dict(planning=True, concealed=True))
        self.assertFalse(self.m.planning_hint(self.day, self.now))
        self.assertFalse(self.db.adaptive.rows(self.day))

    def test_prompts_single_and_no_leak(self):
        self.m.save(self.example)
        self.assertFalse(self.m.claim(self.now))
        alarms = [["check", "10:11"], ["rest", "10:11"], ["journal", "10:11"]]
        self.m.configure(dict(pet=True, reminders=alarms))
        owner = Mock(fullscreen_silent=False)
        owner.copy_text.side_effect = lambda key: ENGINE.resolve("chen/dialect", key)
        obj = SimpleNamespace(owner=owner, store=self.m, last_minute=None)
        MoodPage.tick(obj, self.now)
        MoodPage.tick(obj, self.now+timedelta(seconds=12))
        owner.notify.assert_called_once()
        owner.pet_text.assert_called_once()
        self.assertNotIn("私人", str(owner.mock_calls))
        self.assertTrue(owner.pet_text.call_args.kwargs["single"])
        fresh = Store(self.root / "sample.sqlite3")
        self.addCleanup(fresh.db.close)
        self.assertFalse(fresh.mood.claim(self.now))
        self.assertEqual(len(fresh.mood.claim(self.now+timedelta(days=1))), 3)
        self.m.configure(dict(enabled=False, reminders=alarms))
        self.assertFalse(self.m.claim(self.now+timedelta(days=2)))

    def test_legacy_api_and_theme_coverage(self):
        self.assertFalse(hasattr(WidgetsPanel, "sleep_box"))
        for t in ENGINE.themes.values():
            for section in [t.normal] + ([t.dialect] if t.dialect else []):
                for cue in ("check", "journal", "rest", "saved"):
                    self.assertTrue(section["mood." + cue])
