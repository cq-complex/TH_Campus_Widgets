"""Local food snapshots and statistics with explicit missing values."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, time, timedelta
from math import isfinite
from statistics import correlation
from uuid import UUID, uuid4
import json

from .life_goals import remember_goal

MEALS = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐", "snack": "加餐", "other": "其他"}
KINDS = {"meal": "饮食", "water": "饮用水", "drink": "其他饮品", "caffeine": "咖啡因"}
NUTRIENTS = {"能量": "kcal", "蛋白质": "g", "碳水化合物": "g", "脂肪": "g", "膳食纤维": "g",
             "糖": "g", "钠": "mg", "咖啡因": "mg"}
BEVERAGES = {"coffee": "咖啡", "tea": "茶", "energy": "能量饮料", "other": "其他"}
FOOD_TYPES = {"other": "其他", "main": "主食", "side": "菜品", "snack": "零食",
              "drink": "饮料", "bento": "便当", "fruit": "水果"}
KJ_PER_KCAL = 4.184
SOURCES = ("未知", "食品包装", "官方营养数据", "公开数据库", "用户估算")
MEAL_WINDOWS = {"breakfast": ("06:00", "10:00", 30), "lunch": ("11:30", "14:00", 30),
                "dinner": ("17:15", "20:00", 30)}
DEFAULTS = dict(enabled=True, water=True, caffeine=True, meals_alert=False, water_alert=False,
                break_alert=False, caffeine_alert=False, water_goal=0, quick_water=[150, 250, 500],
                water_interval=90, caffeine_hours=6, windows=MEAL_WINDOWS, targets={})
TYPES = ("nutrition_entry", "nutrition_food", "nutrition_combo")


def optional_number(value):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError("请输入有效数值。")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("请输入有效数值。") from error
    if not isfinite(number) or not 0 <= number <= 1e9:
        raise ValueError("数值需介于 0 与 10 亿之间。")
    return number


def clean_food(food):
    name = str(food.get("name", "")).strip()
    unit = str(food.get("unit", "")).strip()
    base = optional_number(food.get("base"))
    amount = optional_number(food.get("amount"))
    source = food.get("source", "未知")
    if not name or source not in SOURCES or (base is not None and (not unit or base <= 0)):
        raise ValueError("请填写名称、数据来源和有效的计量基准。")
    nutrients = []
    seen = set()
    for label, measure, value in food.get("nutrients", []):
        label, measure = str(label).strip(), str(measure).strip()
        if not label or not measure or (label, measure) in seen:
            raise ValueError("营养名称和单位不能为空或重复。")
        seen.add((label, measure))
        nutrients.append([label, measure, optional_number(value)])
    return dict(name=name, brand=str(food.get("brand", "")).strip(), unit=unit, base=base, amount=amount,
                source=source, reference=str(food.get("reference", "")).strip(), nutrients=nutrients,
                favorite=bool(food.get("favorite")),
                food_type=food.get("food_type") if food.get("food_type") in FOOD_TYPES else "other")


def clean_row(kind, row):
    key = str(UUID(row["id"])) if row.get("id") else str(uuid4())
    if kind == "nutrition_food":
        return dict(clean_food(row), id=key)
    name = str(row.get("name", "")).strip()
    if not name:
        raise ValueError("请填写名称。")
    items = [clean_food(item) for item in row.get("items", [])]
    if kind == "nutrition_combo":
        if not items:
            raise ValueError("组合至少需要一种食品。")
        return dict(id=key, name=name, items=items)
    classification = row.get("kind")
    meal = row.get("meal", "other")
    if kind != "nutrition_entry" or classification not in KINDS or meal not in MEALS:
        raise ValueError("记录类别无效。")
    stamp = datetime.fromisoformat(row["at"])
    if stamp.tzinfo is not None:
        raise ValueError("请使用本地时间。")
    return dict(id=key, name=name, kind=classification, meal=meal, at=stamp.isoformat(timespec="seconds"),
                beverage=row.get("beverage") if row.get("beverage") in BEVERAGES else "other",
                items=items, ml=optional_number(row.get("ml")), cost=optional_number(row.get("cost")),
                caffeine=optional_number(row.get("caffeine")), source=row.get("source") if row.get("source") in SOURCES else "未知",
                place=str(row.get("place", "")), note=str(row.get("note", "")))


def intake(food):
    if food["base"] is None or food["amount"] is None:
        return {}
    factor = food["amount"] / food["base"]
    return {(name, unit): value * factor for name, unit, value in food["nutrients"] if value is not None}


def known_totals(rows):
    values, counts = defaultdict(float), defaultdict(int)
    components = 0
    for row in rows:
        if row["kind"] == "meal" and not row["items"]:
            components += 1
        for item in row["items"]:
            components += 1
            nutrients = intake(item)
            energy_kj = nutrients.pop(("能量", "kJ"), None)
            if ("能量", "kcal") not in nutrients and energy_kj is not None:
                nutrients["能量", "kcal"] = energy_kj / KJ_PER_KCAL
            for key, value in nutrients.items():
                values[key] += value
                counts[key] += 1
        if row["caffeine"] is not None or (row["kind"] in ("caffeine", "drink") and not row["items"]):
            components += 1
            if row["caffeine"] is not None:
                key = ("咖啡因", "mg")
                values[key] += row["caffeine"]
                counts[key] += 1
    return dict(values), dict(counts), components


def associations(pairs):
    if len(pairs) < 7:
        return "配对记录不足（至少需 7 天）"
    try:
        x, y = zip(*pairs)
        return f"r={correlation(x, y):.2f} · n={len(pairs)}"
    except ValueError:
        return "样本无变化，无法计算关联"


def meal_slots(config):
    windows = []
    for key in MEAL_WINDOWS:
        start, end, length = config["windows"][key]
        windows.append((MEALS[key], time.fromisoformat(start), time.fromisoformat(end), length))
    return tuple(windows)


def clean_config(raw):
    if not isinstance(raw, dict):
        raise ValueError('饮食设置格式无效。')
    result = deepcopy(DEFAULTS)
    for key, value in raw.items():
        if key not in DEFAULTS:
            continue
        if isinstance(DEFAULTS[key], bool) and type(value) is not bool:
            raise ValueError("功能开关必须为布尔值。")
        result[key] = deepcopy(value)
    for key, minimum, maximum in (("water_goal", 0, 10000), ("water_interval", 15, 600), ("caffeine_hours", 0, 24)):
        n = result[key]
        if type(n) is not int or not minimum <= n <= maximum:
            raise ValueError("提醒或目标超出范围。")
    if (not isinstance(result["quick_water"], list) or len(result["quick_water"]) > 8
            or any(type(n) is not int or not 1 <= n <= 2000 for n in result["quick_water"])):
        raise ValueError("快捷饮水量须为 1 至 2000 毫升，最多 8 项。")
    if not isinstance(result["windows"], dict) or set(result["windows"]) != set(MEAL_WINDOWS):
        raise ValueError("请设置三餐窗口。")
    for _, start, end, length in meal_slots(result):
        if (type(length) is not int or not 1 <= length <= 180 or start.tzinfo or end.tzinfo
                or (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute) < length):
            raise ValueError("用餐窗口须能容纳用餐时长。")
    if not isinstance(result["targets"], dict):
        raise ValueError("营养参考范围无效。")
    targets = {}
    for name, bounds in result["targets"].items():
        if name not in NUTRIENTS or not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise ValueError("营养参考范围无效。")
        low, high = map(optional_number, bounds)
        if low is not None and high is not None and low > high:
            raise ValueError("营养参考下限须小于或等于上限。")
        targets[name] = [low, high]
    result["targets"] = targets
    return result


class NutritionStore:
    def __init__(self, db, transaction, archive):
        self.db, self.transaction, self.archive = db, transaction, archive
        db.executescript("""
            CREATE TABLE IF NOT EXISTS nutrition_rows (
                kind TEXT NOT NULL, id TEXT PRIMARY KEY, at TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS nutrition_kind_at ON nutrition_rows(kind, at);
            CREATE TABLE IF NOT EXISTS nutrition_config (id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS nutrition_notices (id TEXT PRIMARY KEY, at TEXT NOT NULL);
        """)

    def rows(self, kind, first=None, last=None):
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM nutrition_rows WHERE kind=? AND at>=? AND at<=? ORDER BY at DESC, id",
            (kind, first.isoformat() if first else "", last.isoformat() + "T23:59:59" if last else "\uffff"))]

    def _write(self, kind, row):
        result = self.db.execute("""
            INSERT INTO nutrition_rows(kind,id,at,payload) VALUES (?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET at=excluded.at, payload=excluded.payload
            WHERE nutrition_rows.kind=excluded.kind""",
            (kind, row["id"], row.get("at", ""), json.dumps(row, ensure_ascii=False)))
        if not result.rowcount:
            raise ValueError("此标识已用于另一类饮食数据，已取消写入。")

    def save(self, kind, row):
        row = clean_row(kind, row)
        with self.transaction():
            self._write(kind, row)
        return row["id"]

    def delete(self, kind, key, now):
        self.delete_many(kind, (key,), now)

    def delete_many(self, kind, keys, now):
        with self.transaction():
            for key in dict.fromkeys(keys):
                row = self.db.execute("SELECT payload FROM nutrition_rows WHERE kind=? AND id=?", (kind, key)).fetchone()
                if row:
                    record = json.loads(row[0])
                    self.archive(kind, record["name"], {"record": record}, now)
                    self.db.execute("DELETE FROM nutrition_rows WHERE id=?", (key,))

    def restore(self, kind, row):
        if self.db.execute("SELECT 1 FROM nutrition_rows WHERE id=?", (row["id"],)).fetchone():
            raise ValueError("已存在相同标识的饮食记录。")
        self._write(kind, clean_row(kind, row))

    def config(self):
        row = self.db.execute("SELECT payload FROM nutrition_config WHERE id=1").fetchone()
        return clean_config(json.loads(row[0])) if row else deepcopy(DEFAULTS)

    def set_config(self, config):
        config = clean_config(config)
        with self.transaction():
            remember_goal(self.db, "water", config["water_goal"])
            self.db.execute("INSERT OR REPLACE INTO nutrition_config VALUES (1,?)", (json.dumps(config, ensure_ascii=False),))

    def export(self):
        return dict(version=1, settings=self.config(), **{kind: self.rows(kind) for kind in TYPES})

    def import_data(self, payload):
        if not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] != 1:
            raise ValueError("饮食 JSON 版本无效。")
        added = 0
        try:
            with self.transaction():
                for kind in TYPES:
                    records = payload.get(kind, [])
                    if not isinstance(records, list) or any(not isinstance(row, dict) or not row.get("id") for row in records):
                        raise ValueError("导入记录须包含有效标识。")
                    for raw in records:
                        row = clean_row(kind, raw)
                        existing = self.db.execute("SELECT kind FROM nutrition_rows WHERE id=?", (row["id"],)).fetchone()
                        if existing and existing[0] != kind:
                            raise ValueError("导入标识已用于另一类饮食数据，已取消本次导入。")
                        if not existing:
                            self._write(kind, row)
                            added += 1
                if not self.db.execute("SELECT 1 FROM nutrition_config").fetchone() and "settings" in payload:
                    self.set_config(payload["settings"])
        except (TypeError, KeyError, AttributeError) as error:
            raise ValueError("饮食 JSON 字段无效。") from error
        return added

    def claim(self, key, now):
        with self.transaction():
            self.db.execute("DELETE FROM nutrition_notices WHERE at < ?", ((now - timedelta(days=8)).isoformat(),))
            return bool(self.db.execute("INSERT OR IGNORE INTO nutrition_notices VALUES (?,?)",
                                        (key, now.isoformat())).rowcount)
