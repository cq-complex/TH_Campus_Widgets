"""Registered desktop companion skins and their immutable render caches."""

from dataclasses import dataclass, field
from hashlib import file_digest
import json
import logging
from pathlib import Path
import re
from string import Formatter

ACTIONS = ("relax", "move", "sit", "sleep", "interact", "special")
CACHE_SCHEMA = 1
DEFAULT_WALK_SPEED = 50
PET_TEXTS = {
    "event_reminder": "提醒一下，「{name}」安排在 {time}{place}。",
    "event_urgent": "「{name}」马上就要到了{place}。",
    "course_before": "「{name}」{time} 上课{place}，准备一下吧。",
    "course_start": "「{name}」上课了，开始听讲吧。",
    "course_ending": "「{name}」快下课了，记下还没弄懂的问题吧。",
    "course_end": "「{name}」下课了，休息一下吧。",
    "interact": "你好！我在这里陪你。",
    "bedtime": "快到 {time} 了，收拾一下准备休息吧。晚安！",
    "wake": "早上好！{time} 到了，慢慢起床吧。",
    "shortfall": "今天记录的总睡眠比个人目标少 {duration}。可以留一点时间休息。",
    "quota_red": "{window}额度只剩 {remaining}。先处理最急的任务吧。",
    "quota_near_reset": "{window}额度快到重置时间了。最近查询剩余 {remaining}（{status}），{time} 重置。",
    "quota_reset": "{window}额度已到重置时间，正在查询最新余量。",
    "rating_a": "今天记下了 {score} 分（A）。可以回想一下昨晚哪些习惯值得保留。",
    "rating_b": "今天记下了 {score} 分（B）。也记一记醒来后的实际感受吧。",
    "rating_c": "今天记下了 {score} 分（C）。先留一点时间缓一缓，过几天再看看趋势。",
    "rating_d": "今天记下了 {score} 分（D）。今天按自己的节奏来，累了就歇一会儿。",
}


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
    pixel_ratio: float = 1.0
    lines: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dialogue_files: tuple[Path, ...] = ()

    @property
    def label(self):
        return f"{self.name} · {self.outfit}"

    def line(self, cue, index=0, **values):
        choices = self.lines.get(cue, (PET_TEXTS[cue],))
        return choices[index % len(choices)].format(**values)

    def runtime_files(self):
        folder = self.thumbnail.parent
        files = [self.thumbnail, folder / "render" / "manifest.json", *self.clips.values()]
        if self.sound is not None:
            files.append(self.sound)
        files.extend(self.dialogue_files)
        return files


def read_pet_lines(path, *, strict):
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["schema_version"] != 1 or not isinstance(payload["lines"], dict):
            raise ValueError("Invalid companion dialogue format")
        result = {}
        for cue, variants in payload["lines"].items():
            if cue not in PET_TEXTS or not isinstance(variants, list) or not variants:
                raise ValueError(f"Invalid companion dialogue cue: {cue}")
            expected = {name for _, name, _, _ in Formatter().parse(PET_TEXTS[cue]) if name is not None}
            for line in variants:
                if not isinstance(line, str) or not line.strip():
                    raise ValueError(f"Invalid companion dialogue line: {cue}")
                fields = [(name, spec, conversion) for _, name, spec, conversion in Formatter().parse(line)
                          if name is not None]
                if {name for name, _, _ in fields} != expected or any(spec or conversion for _, spec, conversion in fields):
                    raise ValueError(f"Invalid companion dialogue fields: {cue}")
                line.format(**dict.fromkeys(expected, "示例"))
            result[cue] = tuple(variants)
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        if strict:
            raise ValueError(f"Cannot read {path}: {error}") from error
        logging.warning("Ignoring invalid companion dialogue %s: %s", path, error)
        return {}


def asset_hash(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def read_skin(theme, form, form_name, skin, outfit, *, strict, seat_y=None, walk_speed=DEFAULT_WALK_SPEED,
              locate_skin=None, verify_sources=True):
    if not all(re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)*", value) for value in (form, skin)):
        raise ValueError("Invalid companion form or skin ID")
    key = "/".join((theme.game, theme.id, form, skin))
    folder = locate_skin(key) if locate_skin else None
    if folder is None:
        folder = theme.folder / "pet" / form / skin
    thumbnail = folder / "default.png"
    if not thumbnail.is_file():
        raise ValueError(f"Missing companion thumbnail: {key}")
    render = folder / "render"
    size, anchor, clips, pixel_ratio = (160, 160), (80, 160), {}, 1.0
    try:
        metadata = json.loads((render / "manifest.json").read_text(encoding="utf-8"))
        width, height = metadata["size"]
        x, y = metadata["anchor"]
        ratio = metadata.get("pixel_ratio", 1)
        if (metadata["schema_version"] != CACHE_SCHEMA
                or any(type(n) is not int for n in (width, height, x, y))
                or not (1 <= width <= 1000 and 1 <= height <= 1020 and 0 <= x <= width and 0 < y <= height)
                or type(ratio) not in (float, int) or not 1 <= ratio <= 4
                or not isinstance(metadata["clips"], dict)):
            raise ValueError(f"Invalid companion render cache: {key}")
        size, anchor, pixel_ratio = (width, height), (x, y), ratio
    except (ValueError, OSError, KeyError, TypeError) as error:
        if strict:
            raise ValueError(f"Cannot read companion render cache for {key}: {error}") from error
        logging.warning("Cannot read companion render cache for %s: %s", key, error)
    else:
        for name in ACTIONS:
            cache = render / f"{name}.webp"
            entry = metadata["clips"].get(name)
            if entry is None:
                if strict and (name == "relax" or (verify_sources and (folder / f"{name}.webm").is_file())):
                    raise ValueError(f"Missing render cache entry: {key}/{name}")
                continue
            if strict and (not isinstance(entry, dict) or not cache.is_file()
                           or asset_hash(cache) != entry.get("cache_sha256")):
                raise ValueError(f"Missing or stale render cache: {key}/{name}")
            if strict and verify_sources:
                source = folder / f"{name}.webm"
                if not source.is_file() or asset_hash(source) != entry.get("source_sha256"):
                    raise ValueError(f"Missing or changed source animation: {key}/{name}")
            if isinstance(entry, dict) and cache.is_file():
                clips[name] = cache
    base_key = "/".join((theme.game, theme.id, form, "base"))
    base_folder = folder if skin == "base" else (
        (locate_skin(base_key) if locate_skin else None) or theme.folder / "pet" / form / "base")
    sound = folder / "interact.wav"
    own_voice = sound.is_file()
    if not own_voice:
        sound = base_folder / "interact.wav"
    dialogue_files = [base_folder / "dialogue.json"]
    if skin != "base" and own_voice:
        dialogue_files.append(folder / "dialogue.json")
    dialogue_files = tuple(path for path in dialogue_files if path.is_file())
    lines = {}
    for dialogue in dialogue_files:
        lines.update(read_pet_lines(dialogue, strict=strict))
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
                   sound if sound.is_file() else None, seat_y, walk_speed, pixel_ratio, lines, dialogue_files)


def pet_skins(engine, *, strict=False, locate_skin=None, verify_sources=True):
    """Index whole skins by ID; a provider may supply a complete skin folder for that ID."""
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
                                       walk_speed=speed, locate_skin=locate_skin, verify_sources=verify_sources)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    if strict:
                        raise
                    logging.warning("Skipping desktop companion %s/%s: %s", form, skin, error)
                else:
                    skins[record.id] = record
    return skins
