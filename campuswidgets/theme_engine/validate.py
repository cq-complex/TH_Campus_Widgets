"""Validate packaged themes with python -m campuswidgets.theme_engine.validate."""

from pathlib import Path
import re
from string import Formatter

from . import EVENT_KINDS, RESOURCE_ROOT, ThemeEngine
from ..pet_assets import pet_skins

NO_FIELDS = """
empty_courses empty_events reminder_title course_reminder_title test_title test_message
countdown_title countdown_note countdown_urgent countdown_course_entry course_start_urgent
course_end_urgent term_list_empty countdown_day quota_reset quota.pace quota.peak quota.valley pomodoro.title pomodoro.focus
pomodoro.break pomodoro.focus_done pomodoro.break_done pomodoro.start pomodoro.pause
pomodoro.resume pomodoro.reset pomodoro.stop pomodoro.overlay pomodoro.statistics pomodoro.stats_error
pomodoro.focus_note pomodoro.break_note pomodoro.paused timetable.week_view
pomodoro.today_totals pomodoro.focus_total pomodoro.break_total pomodoro.summary_duration
pomodoro.progress_mode pomodoro.progress_increase pomodoro.progress_decrease pomodoro.progress_earn_rest
pomodoro.restore_default_durations sleep.schedule_has_classes sleep.schedule_no_classes sleep.schedule_error
routine.wake_time routine.enable_wake routine.wake_title
todo.tab todo.title todo.progress todo.completed todo.add todo.child todo.edit todo.delete todo.up todo.down todo.error
todo.show_overlay todo.hide_overlay todo.empty
""".split()
SLEEP_ANALYSIS_KEYS = {f"sleep.analysis.{name}" for name in (
    "long", "nap", "awake", "device", "empty", "sparse", "trend", "below", "irregular",
)}
SLEEP_CONTEXT_KEYS = {f"sleep.analysis.{name}" for name in (
    "shortfall", "score_a", "score_b", "score_c", "score_d", "hrv_low", "hrv_within", "hrv_high", "hrv_unknown",
)}
FIELDS = {key: frozenset() for key in NO_FIELDS}
FIELDS.update({key: frozenset() for key in SLEEP_ANALYSIS_KEYS | SLEEP_CONTEXT_KEYS})
FIELDS.update({
    key: frozenset(fields.split()) for key, fields in {
        "next_course": "name", "countdown_extra": "count", "clock_now": "clock", "clock_due": "clock",
        "event_place": "location", "course_reminder": "name due location", "reminder_more": "count",
        "course_end_clock": "name", "course_start_clock": "name", "completed_event": "name",
        "remove_event_question": "name", "remove_term_question": "name", "term_list_detail": "start weeks",
        "widget.0": "time", "pomodoro.totals": "focus break", "pomodoro.end_time": "phase clock",
        "timetable.current_period": "name", "sleep.schedule_today": "day", "sleep.schedule_tomorrow": "day",
        "routine.wake_greeting": "time", "routine.sleep_shortfall": "duration",
        "todo.confirm_delete": "name", "todo.confirm_item": "name",
        "plan.today": "count", "plan.start": "name", "plan.rest": "name", "plan.done": "name",
    }.items()
})
FIELDS.update({f"event_countdown.{i}": frozenset(("action",)) for i in range(4)})
for prefix, count in (("attendance", 6), ("widget", 3), ("quota", 5), ("reset_warning", 3), ("reset_note", 3),
                      *((f"event_action.{kind}", 4) for kind in EVENT_KINDS)):
    for index in range(count):
        FIELDS.setdefault(f"{prefix}.{index}", frozenset())
EVENT_FIELDS = frozenset(("name", "due", "kind", "place", "location"))
REQUIRED = set(FIELDS) | {"event_reminder", "school_reminder"}
PERSONAL = {key for key in REQUIRED if key.startswith(("attendance.", "event_countdown.", "widget.", "quota."))}
PERSONAL.update(("test_message", "empty_courses", "countdown_day", "quota_reset"))
PERSONAL.update(("pomodoro.focus_note", "pomodoro.break_note", "pomodoro.focus_done", "pomodoro.break_done"))
PERSONAL.update(("sleep.schedule_has_classes", "sleep.schedule_no_classes"))
PERSONAL.add("routine.wake_greeting")
PERSONAL.add("routine.sleep_shortfall")
PERSONAL.update(SLEEP_ANALYSIS_KEYS)
LIFE_KEYS = {"life.day", "life.week", "life.period"}
FIELDS.update({key: frozenset() for key in LIFE_KEYS})
REQUIRED.update(LIFE_KEYS)
PERSONAL.update(LIFE_KEYS)
MOOD_KEYS = {"mood.saved", "mood.journal", "mood.check", "mood.rest"}
FIELDS.update({key: frozenset() for key in MOOD_KEYS})
REQUIRED.update(MOOD_KEYS)
PERSONAL.update(MOOD_KEYS)
DREAM_KEYS = {f"dream.{key}" for key in ("saved","pleasant","nightmare","fuzzy","update","care")}
FIELDS.update({key: frozenset() for key in DREAM_KEYS})
REQUIRED.update(DREAM_KEYS)
PERSONAL.update(DREAM_KEYS)
NUTRITION_KEYS = {f"nutrition.{cue}" for cue in ("breakfast", "lunch", "dinner", "water", "rest", "caffeine")}
FIELDS.update({key: frozenset() for key in NUTRITION_KEYS})
REQUIRED.update(NUTRITION_KEYS)
PERSONAL.update(NUTRITION_KEYS)
PLAN_KEYS = {key for key in REQUIRED if key.startswith('plan.')}
PERSONAL.update(PLAN_KEYS)


def placeholders(key, template):
    fields = set()
    for _, field, spec, conversion in Formatter().parse(template):
        if field is not None:
            if spec or conversion or not field.isidentifier():
                raise ValueError("unsupported placeholder syntax")
            fields.add(field)
    if key == "event_reminder" or key in {f"{kind}_reminder" for kind in EVENT_KINDS} or key in {
        f"event_reminder.{kind}" for kind in EVENT_KINDS
    }:
        if not {"name", "due"} <= fields <= EVENT_FIELDS:
            raise ValueError(f"incorrect reminder fields: {fields}")
    elif key.startswith("interface.") and key.removeprefix("interface.").strip():
        if fields:
            raise ValueError("interface text must have no placeholders")
    elif key not in FIELDS or fields != FIELDS[key]:
        raise ValueError(f"unknown key or incorrect fields: {fields}")


def validate(root=RESOURCE_ROOT):
    engine = ThemeEngine(Path(root), strict=True)
    default = engine.themes.get("default")
    failures = []
    try:
        pet_skins(engine, strict=True)
    except (OSError, ValueError, TypeError, KeyError) as error:
        failures.append(str(error))
    coverage = {}
    if not default or (missing := REQUIRED - default.normal.keys()):
        failures.append(f"Default theme missing: {sorted(missing if default else REQUIRED)}")
    expected = {theme.folder.resolve() for theme in engine.themes.values()}
    discovered = {path.parent.resolve() for path in Path(root).glob("*/*/manifest.json")}
    if expected != discovered:
        failures.append(f"Unregistered theme packages: {sorted(map(str, discovered - expected))}")
    for key, accent in engine.accents.items():
        if not all(re.fullmatch(r"#[0-9a-fA-F]{6}", value) for value in (accent.light, accent.dark)):
            failures.append(f"Invalid palette: {key}")
    for theme in engine.themes.values():
        if theme.id != "default" and not theme.avatar:
            failures.append(f"Missing avatar: {theme.id}")
        if theme.counterpart:
            counterpart = engine.themes.get(theme.counterpart)
            if not counterpart or counterpart.counterpart != theme.id or counterpart.game == theme.game:
                failures.append(f"Invalid counterpart: {theme.id}")
        if bool(theme.dialect_info) != bool(theme.dialect):
            failures.append(f"Dialect manifest and text disagree: {theme.id}")
        for section, strings in (("normal", theme.normal), ("dialect", theme.dialect)):
            if section == "normal" or strings:
                coverage[(theme.id, section)] = len(PERSONAL & strings.keys()), len(PERSONAL)
                missing = (SLEEP_ANALYSIS_KEYS | MOOD_KEYS | PLAN_KEYS | {"quota.pace"}) - strings.keys()
                if missing:
                    failures.append(f"{theme.id}/{section}: missing contextual text: {sorted(missing)}")
            for key, template in strings.items():
                try:
                    placeholders(key, template)
                except ValueError as error:
                    failures.append(f"{theme.id}/{section}/{key}: {error}")
    return failures, coverage


def main():
    try:
        issues, coverage = validate()
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(error)
        return 1
    for (theme, section), (present, total) in coverage.items():
        print(f"{theme}/{section}: {present}/{total} personalized keys")
    for issue in issues:
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
