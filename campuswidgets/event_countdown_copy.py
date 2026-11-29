"""Deprecated in 0.17.0. Remove in 0.18.0; use theme_engine."""

from .theme_engine import ENGINE, event_countdown_text

VOICES = {key: tuple(theme.normal[f"event_countdown.{i}"] for i in range(4))
          for key, theme in ENGINE.themes.items() if "event_countdown.0" in theme.normal}
DIALECT_VOICES = {key: tuple(theme.dialect[f"event_countdown.{i}"] for i in range(4))
                  for key, theme in ENGINE.themes.items() if "event_countdown.0" in theme.dialect}

