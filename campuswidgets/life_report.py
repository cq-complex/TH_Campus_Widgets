"""Local numeric reports. The preview and files use the same privacy-filtered snapshot."""
from dataclasses import dataclass
from html import escape
import json
from statistics import mean

from .life_stats import GOALS, GROUPS, METRICS, NOTES
from .nutrition import associations

LIMITS = ("仅统计有记录的日期，空白不按零计算。设备、估算方法与记录完整度可能不同。"
          "相关性不代表因果，不作诊断或学习能力评价。")
PAIRS = (("caffeine", "night", 1), ("activity", "night", 1), ("sleep", "energy", 0),
         ("class_time", "focus", 0), ("class_time", "sleep", 1),
         ("activity", "fatigue", 0), ("water", "focus", 0), ("stress", "study", 0), ("stress", "focus", 0), ("focus", "execution", 0))


def number(value):
    if value is None:
        return "—"
    if 0 < abs(value) < 0.01:
        return "<0.01" if value > 0 else ">−0.01"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def association(report, x, y, lag):
    pairs = report.pairs(x, y, lag)
    relation = associations([(a, b) for _, a, b in pairs])
    return f"{METRICS[x].title} 与 {'次日' if lag else '当日'}{METRICS[y].title} · {len(pairs)} 对 · {relation}"


def suggestions(report):
    """Planning prompts only. No hidden data or character text enters these rules."""
    notes = []
    for key, prompt in (
        ("sleep", "可在自适应日程中先确认起床和准备时间，给晚间收尾留出空档。"),
        ("activity", "可检查运动时段与课程是否冲突，按实际情况调整计划，不必补练。"),
        ("water", "可核对漏记的饮水，按需启用休息时段的饮水提醒。"),
    ):
        pairs = report.target_pairs(key)
        below = sum(actual < goal for _, actual, goal in pairs)
        if len(pairs) >= 7 and below >= len(pairs) / 2:
            notes.append(f"{len(pairs)} 个可对照日中，{below} 天的{METRICS[key].title}记录低于当日目标。{prompt}")
    shift = report.series("bed_shift")
    if len(shift) >= 7:
        notes.append(f"入睡时刻与目前计划平均相差 {number(mean(abs(v) for v in shift.values()))} 分钟。"
                     "如果日程已变化，可重新核对作息设置。")
    done, planned = report.series("done"), report.series("planned")
    if planned:
        ratio = 100 * sum(done.values()) / sum(planned.values())
        notes.append(f"已勾选 {sum(done.values())} / {sum(planned.values())} 个安排（{number(ratio)}%），"
                     "包含尚未到点的安排。规划前可先核对完成标记。")
    if len(planned) >= 7:
        notes.append(f"有日程的 {len(planned)} 天平均安排学习 {number(mean(report.series('study').values()))} 分钟。"
                     "可以此为参考，在规划预览中调整可用时间，保留用餐和休息。")
    if not notes:
        notes.append("先从方便记录的项目开始。目标对照建议需至少 7 个同时有目标和记录的日期。")
    return notes


@dataclass(frozen=True)
class Privacy:
    dates: bool = False
    daily: bool = False
    mood: bool = False
    targets: bool = False
    relations: bool = False
    advice: bool = False


def snapshot(report, compare=None, privacy=Privacy()):
    """Allowlist only summaries. Filter before computing changes, notes or pairings."""
    groups = [k for k in report.groups if k != "mood" or privacy.mood]
    primary = report.subset(groups)
    reference = compare.subset(groups) if compare is not None else None

    def stamp(day, period):
        return day.isoformat() if privacy.dates else str(1 + (day - period.first).days)

    def section(source):
        span = source.period
        result = dict(days=span.length, period=span.label if privacy.dates else f"{span.length} 天",
                      recorded_days=len(source.daily), metrics={}, coverage={})
        for key in source.keys():
            result["metrics"][key] = dict(title=METRICS[key].title, unit=METRICS[key].unit, **source.summary(key))
        for key, entries in source.coverage.items():
            if entries:
                result["coverage"][key] = dict(title=METRICS[key].title,
                                               known=sum(x for x, _ in entries.values()),
                                               items=sum(y for _, y in entries.values()))
        if privacy.targets:
            result["targets"] = {}
            for key in GOALS:
                pairs = source.target_pairs(key)
                if pairs:
                    result["targets"][key] = dict(days=len(pairs), met=sum(v >= g for _, v, g in pairs),
                                                  actual=mean(v for _, v, _ in pairs),
                                                  target=mean(g for _, _, g in pairs))
        if privacy.daily:
            result["daily"] = {stamp(d, span): row for d, row in sorted(source.daily.items())}
            if privacy.targets:
                result["daily_targets"] = {k: {stamp(d, span): v for d, v in entries.items()}
                                            for k, entries in source.goals.items() if entries}
        return result

    result = dict(format="CampusWidgets.LifeReport.v1", groups=groups,
                  current=section(primary), limits=[LIMITS] + [NOTES[k] for k in groups])
    if reference is not None:
        result["reference"] = section(reference)
    for source in (primary, reference):
        if source:
            for _, note in source.warnings:
                if note not in result["limits"]:
                    result["limits"].append(note)
    if privacy.relations:
        result["relations"] = [association(primary, x, y, lag) for x, y, lag in PAIRS
                               if METRICS[x].group in groups and METRICS[y].group in groups]
    if privacy.advice:
        if not privacy.targets:
            primary.goals = {}
        result["suggestions"] = suggestions(primary)
    return result


def comparison_lines(data):
    current = data["current"]["metrics"]
    other = data.get("reference", {}).get("metrics", {})
    for key, metric in METRICS.items():
        if key not in current and key not in other:
            continue
        a, b = current.get(key, {}), other.get(key, {})
        delta = a["average"] - b["average"] if a and b else None
        yield [metric.title + f"（{metric.unit}）", a.get("days", "—"), number(a.get("average")),
               number(a.get("total")), b.get("days", "—"), number(b.get("average")),
               ("+" if delta and delta > 0 else "") + number(delta)]


def html_report(data):
    """Offline HTML: no active content, external resources or names from a personal journal."""
    out = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>生活有迹</title>'
           '<style>body{font-family:"Microsoft YaHei UI",sans-serif;line-height:1.6;max-width:960px;'
           'margin:10px auto;padding:0 12px}p{margin:6px 0}h1{margin:0;font-size:1.45em}table{border-collapse:collapse;width:100%}'
           'td,th{border-bottom:1px solid #999;padding:5px;text-align:right}th:first-child,td:first-child'
           '{text-align:left}h2{font-size:1.1em}</style></head><body><h1>生活有迹</h1>']

    def table(headers, rows):
        out.append('<table width="100%" cellspacing="0" cellpadding="5"><tr>')
        out.extend(f"<th>{escape(x)}</th>" for x in headers)
        out.append("</tr>")
        for row in rows:
            out.append("<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in row) + "</tr>")
        out.append("</table>")

    def line(text):
        out.append("<p>" + escape(text) + "</p>")

    line(" · ".join(GROUPS[k] for k in data["groups"]))
    for section, label in (("current", "本期"), ("reference", "对照")):
        if section in data:
            point = data[section]
            line(f"{label} {point['period']}　有记录 {point['recorded_days']} / {point['days']} 天")
    line(data["limits"][0])
    rows = list(comparison_lines(data))
    if rows:
        size = 7 if "reference" in data else 4
        table(["指标", "天数", "日均", "合计", "对照天数", "对照日均", "日均差"][:size], [row[:size] for row in rows])
    else:
        line("所选项目在这段时间没有可用记录。")
    for section, label in (("current", "本期"), ("reference", "对照")):
        if section not in data:
            continue
        point = data[section]
        if point["coverage"]:
            line(f"{label}已知项 / 总项　" + "　".join(f"{v['title']} {v['known']}/{v['items']}"
                                                     for v in point["coverage"].values()))
        if point.get("targets"):
            out.append(f"<h2>{label}目标对照</h2>")
            table(["指标", "有效天数", "达到天数", "日均实际", "日均目标"],
                  [[f"{METRICS[k].title}（{METRICS[k].unit}）", t["days"], t["met"], number(t["actual"]), number(t["target"])]
                   for k, t in point["targets"].items()])
        if point.get("daily"):
            out.append(f"<h2>{label}每日数据</h2>")
            for stamp, fields in point["daily"].items():
                details = []
                for key, value in fields.items():
                    target = point.get("daily_targets", {}).get(key, {}).get(stamp)
                    goal = f" / 目标 {number(target)}" if target else ""
                    details.append(f"{METRICS[key].title} {number(value)}{goal} {METRICS[key].unit}")
                line((stamp if "-" in stamp else f"第 {stamp} 天") + "　" + " · ".join(details))
    for key, title in (("relations", "历史关联"), ("suggestions", "回顾与安排"), ("limits", "统计说明")):
        if data.get(key):
            out.append(f"<h2>{title}</h2>")
            for sentence in data[key]:
                line(sentence)
    out.append("</body></html>")
    return "\n".join(out)


def render(data, kind):
    if kind == "json":
        return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if kind == "html":
        return html_report(data)
    raise ValueError("不支持的文件格式。")
