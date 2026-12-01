"""Registered desktop companion skins and their immutable render caches."""

from dataclasses import dataclass
from hashlib import file_digest
import json
import logging
from pathlib import Path
import re

ACTIONS = ("relax", "move", "sit", "sleep", "interact", "special")
CACHE_SCHEMA = 1
DEFAULT_WALK_SPEED = 50


@dataclass(frozen=True)
class PetSkin:
    id: str
    name: str
    outfit: str
    thumbnail: Path
    size: tuple[int, int]
    anchor: tuple[int, int]
    clips: dict[str, Path]
    sound: Path | None
    seat_y: int | None = None
    walk_speed: int = DEFAULT_WALK_SPEED

    @property
    def label(self):
        return f"{self.name} · {self.outfit}"


def asset_hash(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def read_skin(theme, form, form_name, skin, outfit, *, strict, seat_y=None, walk_speed=DEFAULT_WALK_SPEED):
    if not all(re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)*", value) for value in (form, skin)):
        raise ValueError("Invalid companion form or skin ID")
    key = "/".join((theme.game, theme.id, form, skin))
    folder = theme.folder / "pet" / form / skin
    thumbnail = folder / "default.png"
    if not thumbnail.is_file():
        raise ValueError(f"Missing companion thumbnail: {key}")
    render = folder / "render"
    size, anchor, clips = (160, 160), (80, 160), {}
    try:
        metadata = json.loads((render / "manifest.json").read_text(encoding="utf-8"))
        width, height = metadata["size"]
        x, y = metadata["anchor"]
        if (metadata["schema_version"] != CACHE_SCHEMA
                or any(type(n) is not int for n in (width, height, x, y))
                or not (1 <= width <= 800 and 1 <= height <= 800 and 0 <= x <= width and 0 < y <= height)
                or not isinstance(metadata["clips"], dict)):
            raise ValueError(f"Invalid companion render cache: {key}")
        size, anchor = (width, height), (x, y)
    except (ValueError, OSError, KeyError, TypeError) as error:
        if strict:
            raise ValueError(f"Cannot read companion render cache for {key}: {error}") from error
        logging.warning("Cannot read companion render cache for %s: %s", key, error)
    else:
        for name in ACTIONS:
            source, cache = folder / f"{name}.webm", render / f"{name}.webp"
            entry = metadata["clips"].get(name)
            if not source.is_file():
                if strict and (name == "relax" or entry):
                    raise ValueError(f"Missing source animation: {key}/{name}")
                continue
            if strict and (not entry or not cache.is_file() or asset_hash(source) != entry.get("source_sha256")
                           or asset_hash(cache) != entry.get("cache_sha256")):
                raise ValueError(f"Missing or stale render cache: {key}/{name}")
            if entry and cache.is_file():
                clips[name] = cache
    sound = folder / "interact.wav"
    if seat_y is not None and (type(seat_y) is not int or not 0 < seat_y < size[1]):
        if strict:
            raise ValueError(f"Invalid companion seat anchor: {key}")
        logging.warning("Ignoring invalid companion seat anchor: %s", key)
        seat_y = None
    if type(walk_speed) is not int or not 10 <= walk_speed <= 200:
        if strict:
            raise ValueError(f"Invalid companion walking speed: {key}")
        walk_speed = DEFAULT_WALK_SPEED
    return PetSkin(key, form_name, outfit, thumbnail, size, anchor, clips,
                   sound if sound.is_file() else None, seat_y, walk_speed)


def pet_skins(engine, *, strict=False):
    skins = {}
    for theme in engine.themes.values():
        for form, definition in theme.pet_skins.items():
            if (not isinstance(definition, dict) or not isinstance(definition.get("name"), str)
                    or not isinstance(definition.get("skins"), dict)):
                if strict:
                    raise ValueError(f"Invalid companion form: {theme.id}/{form}")
                logging.warning("Skipping invalid companion form %s/%s", theme.id, form)
                continue
            for skin, metadata in definition["skins"].items():
                try:
                    outfit = metadata.get("name") if isinstance(metadata, dict) else metadata
                    seat_y = metadata.get("seat_y") if isinstance(metadata, dict) else None
                    speed = metadata.get("walk_speed", DEFAULT_WALK_SPEED) if isinstance(metadata, dict) else DEFAULT_WALK_SPEED
                    if not isinstance(outfit, str) or not outfit.strip():
                        raise ValueError("Missing companion outfit name")
                    record = read_skin(theme, form, definition["name"], skin, outfit, strict=strict, seat_y=seat_y,
                                       walk_speed=speed)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    if strict:
                        raise
                    logging.warning("Skipping desktop companion %s/%s: %s", form, skin, error)
                else:
                    skins[record.id] = record
    return skins
