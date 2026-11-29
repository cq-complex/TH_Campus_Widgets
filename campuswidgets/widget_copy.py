"""Deprecated in 0.17.0. Remove in 0.18.0; use theme_engine."""

from .theme_engine import ENGINE, text

WIDGET_COPY = {key: tuple(next(ENGINE.candidates(key, f"widget.{i}")) for i in range(3))
               for key in ENGINE.themes}
QUOTA_VOICES = {key: tuple(text(key, f"quota.{i}") for i in range(5)) for key in ENGINE.themes}
QUOTA_RESET_VOICES = {key: text(key, "quota_reset") for key in ENGINE.themes}

