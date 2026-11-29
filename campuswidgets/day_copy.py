"""Deprecated in 0.17.0. Remove in 0.18.0; use theme_engine."""

from .theme_engine import DAY_PREFIX, DEFAULT_DAY_THRESHOLD, ENGINE, day_caption

DAY_COPY = {key: theme.normal["countdown_day"] for key, theme in ENGINE.themes.items()
            if "countdown_day" in theme.normal}
DIALECT_DAY_COPY = {key: theme.dialect["countdown_day"] for key, theme in ENGINE.themes.items()
                    if "countdown_day" in theme.dialect}

