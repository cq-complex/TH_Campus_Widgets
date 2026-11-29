"""Saved theme IDs remain readable independently of the 0.17 compatibility API."""

DEPRECATED_IDS = {"territoriya": "ukusik"}


def canonical_id(value):
    if not isinstance(value, str):
        return "default"
    base, suffix = (value[:-8], "/dialect") if value.endswith("/dialect") else (value, "")
    return DEPRECATED_IDS.get(base, base) + suffix


def canonical_presets(values):
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(dict.fromkeys(canonical_id(value) for value in values if isinstance(value, str)))
