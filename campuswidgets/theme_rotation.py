from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from random import choice

from .theme_engine import PRESETS
from .theme_engine.migration import canonical_presets
from .retention import RETENTION_FIELDS, Retention

MODES = {"custom": "自定义间隔", "daily": "每天 00:00", "weekly": "每周 00:00",
         "hourly": "每小时整点", "minutely": "每分钟整点"}


@dataclass(frozen=True)
class RotationOptions:
    enabled: bool = False
    mode: str = "daily"
    weekly_day: int = 0
    interval: Retention = Retention(days=0, minutes=30)
    presets: tuple[str, ...] = ()

    @classmethod
    def load(cls, raw):
        if not isinstance(raw, dict):
            return cls()
        period = raw.get("interval")
        period = period if isinstance(period, dict) else {}
        fields = {}
        for key, _, maximum in RETENTION_FIELDS:
            value = period.get(key, 0)
            fields[key] = min(max(0, value), maximum) if type(value) is int else 0
        saved = canonical_presets(raw.get("presets"))
        presets = tuple(key for key in PRESETS if key in saved)
        mode = raw.get("mode")
        mode = mode if isinstance(mode, str) and mode in MODES else "daily"
        enabled = raw.get("enabled") is True and len(presets) >= 2 and (mode != "custom" or any(fields.values()))
        return cls(enabled, mode, 6 if raw.get("weekly_day") == 6 else 0, Retention(**fields), presets)


def next_rotation(options, now, anchor):
    if options.mode == "custom":
        interval = options.interval
        delta = timedelta(days=interval.days, hours=interval.hours, minutes=interval.minutes, seconds=interval.seconds)
        if not interval.months:
            if not delta:
                raise ValueError("轮换间隔必须大于零。")
            count = max(1, (now - anchor) // delta + 1)
            return anchor + delta * count

        def occurrence(count):
            try:
                return Retention(months=interval.months * count, days=0).expires(anchor) + delta * count
            except (ValueError, OverflowError):
                return datetime.max

        low, high = 0, 1
        while occurrence(high) <= now and now < datetime.max:
            low, high = high, high * 2
        while high - low > 1:
            middle = (low + high) // 2
            if occurrence(middle) <= now:
                low = middle
            else:
                high = middle
        return occurrence(high)
    if options.mode == "minutely":
        return now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if options.mode == "hourly":
        return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = ((options.weekly_day - now.weekday()) % 7 or 7) if options.mode == "weekly" else 1
    return midnight + timedelta(days=days)


class ThemeRotation:
    def __init__(self, settings, now):
        self.settings = settings
        state = settings.value("theme_rotation", {})
        state = state if isinstance(state, dict) else {}
        self.options = RotationOptions.load(state.get("options"))
        self.anchor = self.read_time(state.get("anchor")) or now
        self.due = self.read_time(state.get("due")) if self.options.enabled else None
        if self.options.enabled and self.due is None:
            self.due = next_rotation(self.options, now, self.anchor)

    @staticmethod
    def read_time(value):
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
                return parsed if parsed.tzinfo is None else None
            except ValueError:
                pass
        return None

    def save(self):
        self.settings.setValue("theme_rotation", {
            "options": asdict(self.options), "anchor": self.anchor.isoformat(),
            "due": self.due.isoformat() if self.due else "",
        })

    def configure(self, options, now):
        self.options, self.anchor = options, now
        self.due = next_rotation(options, now, now) if options.enabled else None
        self.save()

    def sets(self):
        raw = self.settings.value("theme_rotation_sets", {})
        return {name: RotationOptions.load(value) for name, value in raw.items()} if isinstance(raw, dict) else {}

    def save_set(self, name, options=None):
        sets = self.sets()
        if options is None:
            sets.pop(name, None)
        else:
            sets[name] = options
        self.settings.setValue("theme_rotation_sets", {name: asdict(options) for name, options in sets.items()})
        self.settings.sync()

    def poll(self, now, current):
        if self.due is None or now < self.due:
            return None
        self.due = next_rotation(self.options, now, self.anchor)
        if self.due <= now:
            self.due = None
        self.save()
        available = [key for key in self.options.presets if PRESETS[key][1:] != current]
        return choice(available) if available else None
