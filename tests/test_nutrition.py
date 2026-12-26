import json
import unittest
from datetime import date, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory

from campuswidgets.adaptive_plan import PlanTask, PlanningOptions, build_plan
from campuswidgets.data import Store
from campuswidgets.nutrition import TYPES, associations, intake, known_totals
from campuswidgets.retention import Retention


class NutritionTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(":memory:"))
        self.addCleanup(self.store.db.close)
        self.journal = self.store.nutrition
        self.now = datetime(2035, 1, 2, 9)

    def test_snapshot_units_and_unknown_values(self):
        for base, unit, amount in ((100, "g", 50), (100, "mL", 50), (1, "份", .5), (2, "袋", 1)):
            with self.subTest(unit=unit):
                food = dict(name="样品", unit=unit, base=base, amount=amount, source="食品包装",
                            nutrients=[["能量", "kcal", 120], ["蛋白质", "g", None], ["钠", "mg", 0]])
                key = self.journal.save(TYPES[1], food)
                snapshot = next(row for row in self.journal.rows(TYPES[1]) if row["id"] == key)
                entry = self.journal.save(TYPES[0], dict(name="样品", kind="meal", at=self.now.isoformat(), items=[snapshot]))
                self.journal.save(TYPES[1], dict(food, id=key, nutrients=[["能量", "kcal", 500]]))
                stored = next(row for row in self.journal.rows(TYPES[0]) if row["id"] == entry)
                self.assertEqual(intake(stored["items"][0]), {("能量", "kcal"): 60, ("钠", "mg"): 0})
                values, coverage, total = known_totals([stored, dict(stored, items=[dict(snapshot, amount=None)])])
                self.assertNotIn(("蛋白质", "g"), values)
                self.assertEqual((coverage[("能量", "kcal")], total), (1, 2))

    def test_food_type_and_mixed_energy_are_preserved_in_a_selected_backup(self):
        kcal = dict(name="便当", food_type="bento", unit="份", base=1, amount=1,
                    nutrients=[["能量", "kcal", 100]])
        kj = dict(name="饮料", food_type="drink", unit="mL", base=100, amount=100,
                  nutrients=[["能量", "kJ", 418.4]])
        keys = [self.journal.save(TYPES[1], food) for food in (kcal, kj)]
        rows = self.journal.rows(TYPES[1])
        self.assertEqual({row["food_type"] for row in rows}, {"bento", "drink"})
        values, counts, _ = known_totals([dict(kind="meal", items=rows, caffeine=None)])
        self.assertAlmostEqual(values["能量", "kcal"], 200)
        self.assertEqual(counts["能量", "kcal"], 2)
        payload = {"version": 1, TYPES[1]: rows}
        self.journal.delete_many(TYPES[1], keys, self.now)
        self.assertFalse(self.journal.rows(TYPES[1]))
        self.assertEqual(len(self.store.recycle_items(Retention(), self.now)), 2)
        self.assertEqual(self.journal.import_data(payload), 2)
        self.assertEqual(self.journal.rows(TYPES[1]), rows)

    def test_cross_kind_conflict_does_not_overwrite_or_partially_import(self):
        key = self.journal.save(TYPES[1], {"name": "原食品"})
        entry = dict(id=key, name="重号记录", at=self.now.isoformat(), kind="water")
        with self.assertRaisesRegex(ValueError, "另一类"):
            self.journal.save(TYPES[0], entry)
        with self.assertRaisesRegex(ValueError, "另一类"):
            self.journal.import_data({"version": 1, TYPES[0]: [
                dict(entry, id="276e77a1-7427-4914-a972-55b45c55019a"), entry]})
        self.assertEqual(self.journal.rows(TYPES[0]), [])
        self.assertEqual(self.journal.rows(TYPES[1])[0]["name"], "原食品")
        self.assertEqual(self.journal.import_data({
            "version": 1, TYPES[1]: [dict(id=key, name="备份旧名称")]}), 0)
        self.assertEqual(self.journal.rows(TYPES[1])[0]["name"], "原食品")

    def test_full_backup_recycle_and_repeated_import(self):
        key = self.journal.save(TYPES[0], dict(name="茶", kind="drink", beverage="tea", ml=200, source="用户估算",
                                               caffeine=25, at=self.now.isoformat()))
        self.journal.delete(TYPES[0], key, self.now)
        item, = self.store.recycle_items(Retention(), self.now)
        self.store.restore_recycled(item["id"], Retention(), self.now)
        self.assertEqual(self.journal.rows(TYPES[0])[0]["caffeine"], 25)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "backup.json"
            self.store.export_json(path)
            target = Store(Path(":memory:"))
            self.addCleanup(target.db.close)
            target.import_json(path)
            target.import_json(path)
            self.assertEqual(target.nutrition.rows(TYPES[0]), self.journal.rows(TYPES[0]))
            payload = json.loads(path.read_text(encoding="utf8"))["nutrition"]
            payload[TYPES[1]] = [{}]
            with self.assertRaises(ValueError):
                target.nutrition.import_data(payload)

    def test_planning_and_insufficient_association_data(self):
        day = date(2035, 1, 2)
        options = PlanningOptions(opens=time(8), closes=time(20), personal_minutes=0,
                                  meal_windows=(("午餐", time(12), time(13), 45),), hydration_breaks=True)
        blocks, _ = build_plan(day, self.now, options, "normal", [PlanTask("task", "学习", 240, 1)], [])
        lunch, = [block for block in blocks if block.kind == "meal"]
        self.assertEqual((lunch.start.time(), lunch.minutes), (time(12), 45))
        self.assertEqual(sum(block.title == "饮水休息" for block in blocks), 2)
        self.assertIn("不足", associations([(1, 2)]))
        self.assertIn("n=7", associations([(index, index) for index in range(7)]))
