"""Catalog, theme resources and text resolution for CampusWidgets."""

from dataclasses import dataclass
import json
import logging
from pathlib import Path
from string import Formatter

from .migration import canonical_id

SCHEMA_VERSION = 1
RESOURCE_ROOT = Path(__file__).resolve().parents[2] / "themes"
EVENT_KINDS = ("quiz", "exam", "assignment", "personal", "school", "other")
DAY_PREFIX = "day:"
DEFAULT_DAY_THRESHOLD = 7
SAFE_TEXT = {
    "mood.saved": "记录已保存。", "mood.journal": "可以记下此刻的感受。",
    "mood.rest": "休息片刻吧。", "mood.check": "现在感觉怎么样？",
    "empty_courses": "这一天没有课程", "test_message": "这是一条测试提醒。",
    "event_reminder": "{kind} · {name} · {due}{place}", "event_place": " · 地点：{location}",
    "course_reminder": "上课 · {name} · {due}{location}", "countdown_title": "倒计时",
    "countdown_course_entry": "课程倒计时", "event_countdown.0": "{action}",
    "event_countdown.1": "{action}", "event_countdown.2": "{action}", "event_countdown.3": "{action}",
    "pomodoro.title": "番茄钟", "pomodoro.focus": "专注", "pomodoro.break": "休息",
    "pomodoro.focus_done": "专注结束。", "pomodoro.break_done": "休息结束。",
    "pomodoro.focus_note": "继续专注于当前任务。", "pomodoro.break_note": "离开屏幕，稍作休息。",
    "pomodoro.start": "开始", "pomodoro.pause": "暂停", "pomodoro.resume": "继续", "pomodoro.stop": "停止",
    "pomodoro.overlay": "在右下角显示番茄钟", "pomodoro.statistics": "单日统计",
    "pomodoro.totals": "专注 {focus}　休息 {break}", "pomodoro.stats_error": "读取统计失败。",
    "pomodoro.end_time": "本段{phase}结束时间 {clock}", "pomodoro.paused": "已暂停",
    "pomodoro.today_totals": "今日累计", "pomodoro.focus_total": "专注时间", "pomodoro.break_total": "休息时间",
    "pomodoro.summary_duration": "停止后显示今日累计",
    "timetable.week_view": "周视图",
}


@dataclass(frozen=True)
class Accent:
    label: str
    light: str
    dark: str


@dataclass(frozen=True)
class DialectInfo:
    name: str
    classification: str
    preview: str


@dataclass(frozen=True)
class Theme:
    id: str
    game: str
    name: str
    tone_name: str
    accent: str
    folder: Path
    normal: dict
    dialect: dict
    dialect_info: dict
    avatar: Path | None
    pets: dict
    pet_skins: dict
    counterpart: str | None


def read_document(path, *, versioned=False):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or (versioned and data.get("schema_version") != SCHEMA_VERSION):
        raise ValueError(f"Invalid theme document or schema: {path}")
    return data


def resource_path(folder, name):
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise ValueError(f"Missing or invalid theme resource: {path}")
    return path


def read_theme(root, game, key):
    if not key.isascii() or not key.replace("_", "").isalnum():
        raise ValueError(f"Invalid theme ID {key!r}")
    folder = root / game / key
    manifest = read_document(folder / "manifest.json", versioned=True)
    texts = read_document(folder / "texts.json")
    if (manifest["id"], manifest["game"]) != (key, game):
        raise ValueError(f"Theme manifest identity does not match {folder}")
    avatar = manifest.get("avatar")
    if avatar is not None and avatar not in ("avatar.png", "avatar.webp"):
        raise ValueError(f"Invalid avatar filename in {folder}: {avatar}")
    normal, dialect = texts["normal"], texts["dialect"]
    for section in (normal, dialect):
        if not isinstance(section, dict) or any(not isinstance(value, str) for value in section.values()):
            raise ValueError(f"Expected text maps in {folder}")
    skins = manifest.get("pet_skins", {})
    if not isinstance(skins, dict):
        raise ValueError(f"Expected desktop companion forms in {folder}")
    pets = {}
    for variant, files in manifest.get("pets", {}).items():
        pets[variant] = {
            state: resource_path(folder, path) for state, path in files.items()
            if variant not in skins or (folder / path).is_file()
        }
    return Theme(key, game, manifest["name"], manifest["tone_name"], manifest["accent"],
                 folder, normal, dialect, manifest.get("dialect", {}),
                 resource_path(folder, avatar) if avatar is not None else None,
                 pets, skins, manifest.get("counterpart"))


class ThemeEngine:
    def __init__(self, root=RESOURCE_ROOT, *, strict=False):
        catalog = read_document(root / "catalog.json", versioned=True)
        self.accents = {key: Accent(**values) for key, values in catalog["accents"].items()}
        self.themes = {}
        self.groups = {}
        for game in catalog["games"]:
            group = []
            for key in game["themes"]:
                try:
                    if key in self.themes:
                        raise ValueError(f"Duplicate theme ID: {key}")
                    theme = read_theme(root, game["id"], key)
                    if theme.accent not in self.accents:
                        raise ValueError(f"Unknown accent for {key}")
                except (OSError, ValueError, TypeError, KeyError) as error:
                    if strict:
                        raise
                    logging.warning("Skipping invalid theme %s: %s", key, error)
                    continue
                self.themes[key] = theme
                group.append(key)
            self.groups[game["name"]] = tuple(group)

    def theme(self, tone):
        return self.themes.get(canonical_id(tone).removesuffix("/dialect"))

    def candidates(self, tone, key, fallback=""):
        theme = self.theme(tone)
        if theme and canonical_id(tone).endswith("/dialect") and key in theme.dialect:
            yield theme.dialect[key]
        if theme and key in theme.normal:
            yield theme.normal[key]
        default = self.themes.get("default")
        if default and theme is not default and key in default.normal:
            yield default.normal[key]
        yield SAFE_TEXT.get(key, fallback)
        if key in SAFE_TEXT:
            yield fallback

    def resolve(self, tone, key, *, fallback="", append_if_absent=None, **values):
        for template in self.candidates(tone, key, fallback):
            try:
                line = template.format(**values)
                if append_if_absent:
                    markers, suffix = append_if_absent
                    fields = {field for _, field, _, _ in Formatter().parse(template)}
                    if not fields.intersection(markers):
                        line += suffix
                return line
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                continue
        return fallback

    def has_text(self, tone, key):
        theme = self.theme(tone)
        default = self.themes.get("default")
        return bool((theme and (key in theme.normal or
                                canonical_id(tone).endswith("/dialect") and key in theme.dialect))
                    or (default and key in default.normal))

    def avatar_path(self, tone):
        theme = self.theme(tone)
        return theme.avatar if theme else None


ENGINE = ThemeEngine()
ACCENTS = ENGINE.accents
THEME_GROUPS = ENGINE.groups
TONES = {key: theme.tone_name for key, theme in ENGINE.themes.items()}
PRESETS = {key: (theme.name, theme.accent, key) for key, theme in ENGINE.themes.items()}
DIALECTS = {key: DialectInfo(**theme.dialect_info, preview=theme.dialect.get("test_message", ""))
            for key, theme in ENGINE.themes.items() if theme.dialect_info}
RETRAVELLER_THEMES = {key: theme.counterpart for key, theme in ENGINE.themes.items()
                      if theme.game == "arknights" and theme.counterpart}
text = ENGINE.resolve
phrasing = text


def interface_text(tone, source):
    return text(tone, f"interface.{source}", fallback=source)


def event_reminder_text(tone, event, label):
    location = event.get("location", "")
    place = text(tone, "event_place", location=location) if location else ""
    key = f'{event["kind"]}_reminder'
    specialized = f'event_reminder.{event["kind"]}'
    if ENGINE.has_text(tone, specialized):
        key = specialized
    elif not ENGINE.has_text(tone, key):
        key = "event_reminder"
    return text(tone, key, kind=label, name=event["name"], due=event["due"].replace("T", " "),
                location=location, place=place, append_if_absent=(("place", "location"), place))


def course_attendance_text(tone, phase, attendance):
    index = 3 * (phase == "end") + {"required": 0, "recommended": 1, "optional": 2}.get(attendance, 1)
    return text(tone, f"attendance.{index}")


def event_countdown_text(tone, kind, *, ending, urgent):
    index = 2 * ending + urgent
    kind = kind if kind in EVENT_KINDS else "other"
    action = text(tone, f"event_action.{kind}.{index}")
    return text(tone, f"event_countdown.{index}", action=action)


def day_caption(tone):
    return text(tone, "countdown_day")


def blend(base, accent, weight):
    channels = ((int(base[i:i + 2], 16), int(accent[i:i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(a * (1 - weight) + b * weight):02x}" for a, b in channels)


def theme_colors(color, dark):
    choice = ACCENTS.get(color, ACCENTS["blue"])
    accent = choice.dark if dark else choice.light
    bg, foreground, field, mute, border, alt = (
        ("#171b24", "#f0f3fb", "#242936", "#b2bdd0", "#404858", "#272d3a") if dark
        else ("#ffffff", "#17233b", "#ffffff", "#50627c", "#d1d9e6", "#f8f9fc")
    )
    phases = {"focus": ("#ff9da7", "#ff9da7") if dark else ("#a72e47", "#d45a74"),
              "break": ("#85cefa", "#85cefa") if dark else ("#176497", "#367fb2")}
    pomodoro = {
        phase: dict(text=ink, fill=fill, bg=blend(field, fill, 0.13 if dark else 0.14))
        for phase, (ink, fill) in phases.items()
    }
    return dict(accent=accent, bg=blend(bg, accent, 0.05), text=foreground, field=field,
                muted=mute, border=blend(border, accent, 0.14), alt=blend(alt, accent, 0.09),
                pomodoro=pomodoro)
