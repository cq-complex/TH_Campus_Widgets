"""Local, sleep-linked dream observations. No inference from narrative text."""
from collections import Counter, defaultdict
from datetime import datetime
from statistics import mean, correlation, StatisticsError
from uuid import uuid4
import json
import re

RECALL = ("未填写", "未回忆起", "记得部分", "记得较完整")
TYPES = ("普通梦境", "愉快梦境", "噩梦", "奇异梦境", "清醒梦", "反复梦境")
ANSWER = ("未知", "是", "否")
FIELDS = {"title": "标题", "types": "类型", "during": "梦中情绪", "after": "醒后情绪",
          "tags": "私人标签", "when": "时间 / 顺序 / 关联（可空）"}


def tokens(value):
    return {x.strip() for x in re.split("[,，、]", value) if x.strip()}


def validate(row):
    if not isinstance(row, dict) or not all(isinstance(row.get(k, ""), str) for k in FIELDS):
        raise ValueError("梦境字段错误")
    for k, choices in (("recall", RECALL), ("woke", ANSWER), ("nightmare", ANSWER)):
        if row.get(k) not in choices:
            raise ValueError("未知梦境选项")
    for k in ("id", "sleep_id", "created", "modified"):
        if not isinstance(row.get(k), str) or not row[k]:
            raise ValueError("缺少梦境标识或时间")
    for k in ("clarity", "impact"):
        n = row.get(k)
        if n is not None and (type(n) is not int or not 0 <= n <= 10):
            raise ValueError("量表超出范围")
    parts = row.get("parts", [])
    if not isinstance(parts, list) or not all(isinstance(x, str) for x in parts):
        raise ValueError("无效片段")
    if "噩梦" in tokens(row.get("types", "")) and row["nightmare"] != "是":
        raise ValueError("噩梦标记冲突")


def redact(rows, body=False, tags=False):
    hidden = set() if body else {"parts", "title", "when"}
    if not tags:
        hidden.add("tags")
    return [{k: v for k, v in row.items() if k not in hidden} for row in rows]


class Journal:
    def __init__(self, sleep):
        self.sleep = sleep
        self.db = sleep.db
        self.db.execute("""CREATE TABLE IF NOT EXISTS dreams(
            id TEXT PRIMARY KEY, sleep_id TEXT NOT NULL REFERENCES sleep_journal(id), payload TEXT NOT NULL)""")

    def rows(self, key=None):
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT payload FROM dreams WHERE ? IS NULL OR sleep_id=?", (key, key))]

    def put(self, row, *, edit=False):
        validate(row)
        if not self.db.execute("SELECT 1 FROM sleep_journal WHERE id=?", (row["sleep_id"],)).fetchone():
            raise ValueError("请先恢复关联的睡眠记录。")
        old = self.db.execute("SELECT payload FROM dreams WHERE id=?", (row["id"],)).fetchone()
        if old and not edit:
            if json.loads(old[0]) == row:
                return False
            raise ValueError("同一梦境存在不同版本，已保留原记录。")
        if edit and (not old or json.loads(old[0])["sleep_id"] != row["sleep_id"]):
            raise ValueError("梦境关联已更改，请重新打开。")
        self.db.execute("INSERT OR REPLACE INTO dreams VALUES(?,?,?)",
                        (row["id"], row["sleep_id"], json.dumps(row, ensure_ascii=False)))
        return True

    def save(self, key, values, old=None):
        stamp = datetime.now().isoformat(timespec="seconds")
        row = dict(old or {"id": str(uuid4()), "created": stamp}, **values, sleep_id=key, modified=stamp)
        with self.sleep.transaction():
            self.put(row, edit=old is not None)
        return row

    def delete(self, row):
        with self.sleep.transaction():
            if self.db.execute("DELETE FROM dreams WHERE id=?", (row["id"],)).rowcount:
                self.sleep.archive("dream", "梦境记录", {"record": row}, datetime.now())


def observations(records, rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["sleep_id"]].append(row)
    for key, sleep in records.items():
        items = grouped[key]
        recall = [RECALL.index(r["recall"]) for r in items if r["recall"] != RECALL[0]]
        answers = [r["nightmare"] for r in items]
        yield dict(sleep_id=key, day=sleep["end"][:10], items=items,
                   recall=max(recall) > 1 if recall else None,
                   nightmare=True if "是" in answers else False if answers and set(answers) == {"否"} else None,
                   **{k: mean(v) if (v := [r[k] for r in items if r.get(k) is not None]) else None
                      for k in ("clarity", "impact")})


def report(records, rows, daily, activities):
    samples = list(observations(records, rows))
    items = [r for s in samples for r in s["items"]]
    lines = ["按睡眠次数统计，只计明确回答。未回忆起不代表没做梦。"]
    for k, label in (("recall", "回忆率"), ("nightmare", "噩梦频率")):
        valid = [s[k] for s in samples if s[k] is not None]
        rate = f"{sum(valid)}/{len(valid)}（{mean(valid):.0%}）" if valid else "无有效回答"
        lines.append(f"{label} {rate} · 未填或未知 {len(samples)-len(valid)}")
    lines.append(f"噩梦记录 {sum(r['nightmare']=='是' for r in items)} 条")
    for k in ("types", "during", "after", "tags"):
        counts = Counter(t for r in items for t in sorted(tokens(r.get(k, ""))))
        lines.append(FIELDS[k] + "  " + ("、".join(f"{t} ×{n}" for t, n in counts.most_common()) or "未记录"))
    lines.append("醒来日期 · 清晰度 / 影响（每次睡眠均值）")
    for s in samples:
        if s["items"]:
            lines.append(s["day"] + "  " + " / ".join("—" if s[k] is None else f"{s[k]:.1f}" for k in ("clarity","impact")))
    lines.append("醒来日关联 · Pearson r，仅表示相关，不代表因果或梦发生阶段。至少 7 个配对日且两项有变化。")
    metrics = {"daily_sleep_seconds":"睡眠", "rem_seconds":"REM", "sleep_score":"评分", "average_hrv_ms":"HRV",
               "fatigue":"疲劳", "regular":"入睡时刻偏差", "minutes":"运动时长", "intensity":"运动强度", "hour":"运动开始小时"}
    days = {d: dict(v) for d,v in daily.items()}
    for d, data in days.items():
        acts = [a for a in activities if not a["planned"] and a["at"][:10] == d]
        if acts:
            data["minutes"] = sum(a["minutes"] for a in acts)
            data["hour"] = mean(int(a["at"][11:13]) for a in acts)
            if vals := [a["intensity"] for a in acts if a.get("intensity") is not None]:
                data["intensity"] = mean(vals)
        for k in ("impact","clarity","nightmare"):
            if vals := [s[k] for s in samples if s["day"] == d and s[k] is not None]:
                data[k] = mean(vals)
    starts = [v["start_offset"] for v in days.values() if v.get("start_offset") is not None]
    for v in days.values():
        if v.get("start_offset") is not None:
            v["regular"] = abs(v["start_offset"] - mean(starts))
    for k, label in (("impact","影响"),("clarity","清晰度"),("nightmare","噩梦比例")):
        results = []
        for metric, name in metrics.items():
            pairs = [(v[k],v[metric]) for v in days.values() if v.get(k) is not None and v.get(metric) is not None]
            if len(pairs) >= 7:
                try:
                    results.append(f"{name} {correlation(*zip(*pairs)):+.2f}（{len(pairs)}日）")
                except StatisticsError:
                    pass
        lines.append(label + " · " + ("，".join(results) or "有效数据不足"))
    return "\n".join(lines)
