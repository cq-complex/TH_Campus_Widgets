"""Deprecated in 0.17.0. Remove in 0.18.0; use theme_engine."""

from .theme_engine import (
    ACCENTS, ENGINE, PRESETS, RETRAVELLER_THEMES, THEME_GROUPS, TONES, Accent,
    blend, course_attendance_text, event_reminder_text, interface_text, phrasing, theme_colors,
)

AVATAR_DIRECTORY = "character_avatar"
AVATAR_FILES = {key: f"{theme.game}/{theme.avatar.name}" for key, theme in ENGINE.themes.items() if theme.avatar}
DEFAULT_TEXT = ENGINE.themes["default"].normal

