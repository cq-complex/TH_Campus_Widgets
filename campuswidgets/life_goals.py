"""Effective-dated preferences. The existing settings remain authoritative."""
from datetime import date

LIMITS = {"sleep": 1440, "activity": 1440, "water": 10000}


def remember_goal(db, key, amount, day=None):
    """Record only settings actually saved, in minutes or mL. The last save of a day wins."""
    stamp = (day or date.today()).isoformat()
    latest = db.execute("SELECT amount FROM life_goals WHERE kind=? AND day<=? ORDER BY day DESC LIMIT 1",
                        (key, stamp)).fetchone()
    if not latest or latest[0] != amount:
        db.execute("INSERT OR REPLACE INTO life_goals(kind, day, amount) VALUES(?,?,?)", (key, stamp, amount))


def import_goals(db, rows):
    if not isinstance(rows, list):
        raise ValueError("目标历史格式无效。")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("目标历史记录须为对象。")
        key, amount = row.get("kind"), row.get("amount")
        day = date.fromisoformat(str(row.get("day"))).isoformat()
        if (type(key) is not str or key not in LIMITS or type(amount) is not int
                or not int(key == "sleep") <= amount <= LIMITS[key] or day > date.today().isoformat()):
            raise ValueError("请检查目标历史的类型、日期及数值。")
        previous = db.execute("SELECT amount FROM life_goals WHERE kind=? AND day=?", (key, day)).fetchone()
        if previous and previous[0] != amount:
            raise ValueError("相同日期的目标历史冲突，未覆盖本地数据。")
        db.execute("INSERT OR IGNORE INTO life_goals(kind, day, amount) VALUES(?,?,?)", (key, day, amount))
