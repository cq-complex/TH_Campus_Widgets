"""Deprecated in 0.17.0. Remove in 0.18.0; use theme_engine."""

from types import SimpleNamespace

from .theme_engine import DIALECTS as DIALECT_INFO, ENGINE, EVENT_KINDS
from .theme_engine.migration import canonical_id

DIALECTS = {}
for key, info in DIALECT_INFO.items():
    local = ENGINE.themes[key].dialect
    DIALECTS[key] = SimpleNamespace(**vars(info),
        countdown=tuple(local[f"countdown_{phase}"] for phase in ("note", "urgent")),
        events=tuple(local[f"event_reminder.{kind}"].split("。", 1)[-1] for kind in EVENT_KINDS),
        course=tuple(local[f"course_{phase}_urgent"] for phase in ("start", "end")),
        attendance=tuple(tuple(local[f"attendance.{i+j}"] for j in range(3)) for i in (0, 3)),
        widgets=tuple(local[f"widget.{i}"] for i in range(3)),
        quota=tuple(local[f"quota.{i}"] for i in range(5)), quota_reset=local["quota_reset"],
        clear=tuple(local[f"reset_note.{i}"] for i in range(3)) if "reset_note.0" in local else None)


def dialect_variant(tone):
    tone = canonical_id(tone)
    base = tone.removesuffix("/dialect")
    return base, DIALECTS.get(base) if base != tone else None

