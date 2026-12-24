"""Registered desktop companion skins and their immutable render caches."""

from dataclasses import dataclass, field
from hashlib import file_digest
from functools import cache
import json
import logging
from pathlib import Path
import re
from string import Formatter

ACTIONS = ("relax", "move", "sit", "sleep", "interact", "special")
CACHE_SCHEMA = 1
DEFAULT_WALK_SPEED = 50
ACTION_SCALE = (0.25, 3.0)
ACTION_OFFSET = 1024
BUBBLE_GAP_DEFAULT = 4
BUBBLE_GAP_RANGE = (-100, 200)
FORM_ID = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
SKIN_ID = re.compile(r"[a-z0-9]+(?:_{1,2}[a-z0-9]+)*")
PET_TEXTS = {
    "event_reminder": "提醒一下，「{name}」安排在 {time}{place}。",
    "event_urgent": "「{name}」马上就要到了{place}。",
    "course_before": "「{name}」{time} 上课{place}，准备一下吧。",
    "course_start": "「{name}」上课了，开始听讲吧。",
    "course_ending": "「{name}」快下课了，记下还没弄懂的问题吧。",
    "course_end": "「{name}」下课了，休息一下吧。",
    "interact": "你好！我在这里陪你。",
    "interact_sleep": "已经到休息时间了。手头的事先放一放，快去睡吧。",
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


@cache
def birthday_voices():
    """Text supplement supplied by CampusWidgets Pets, independent of installed media."""
    try:
        data = json.loads(Path(__file__).with_name("pet_birthdays.json").read_text("utf-8"))
        if data["schema_version"] != 1:
            return {}
        return {f"{character}/{voice}": (entry["date"], tuple(lines["interact"]), lines["interact_sleep"])
                for character, entry in data["characters"].items()
                for voice, lines in entry["voices"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logging.warning("Birthday text supplement unavailable")
        return {}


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
    cache_files: tuple[Path, ...] = ()
    frames: dict[str, tuple[int, int, int, int]] = field(default_factory=dict)
    native_sizes: dict[str, tuple[int, int]] = field(default_factory=dict)
    facing: int = 1
    baselines: dict[str, int] = field(default_factory=dict)
    resource_scale: float = 1.0
    theme_id: str | None = None
    action_defaults: dict[str, tuple[float, int, int, int]] = field(default_factory=dict)
    bubble_gap: int = BUBBLE_GAP_DEFAULT

    @property
    def label(self):
        return f"{self.name} · {self.outfit}"

    def line(self, cue, index=0, **values):
        choices = self.lines.get(cue, (PET_TEXTS[cue],))
        return choices[index % len(choices)].format(**values)

    def greeting(self, now, sleeping, index=0):
        if self.sound is not None:
            # The resolved voice includes promotion and same-form costume inheritance.
            voice = self.id.rsplit("/", 1)[0] + "/" + self.sound.parent.name
            birthday = birthday_voices().get(voice)
            if birthday and now.strftime("%m-%d") == birthday[0] and birthday[1]:
                return birthday[2] if sleeping else birthday[1][index % len(birthday[1])]
        return self.line("interact_sleep" if sleeping else "interact", index)

    def runtime_files(self):
        files = [self.thumbnail, *self.cache_files]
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


def promotion_fallbacks(skin, promotion_bases):
    prefix, separator, _ = skin.partition("__")
    promoted_base = promotion_bases.get(prefix) if separator else None
    return tuple(dict.fromkeys(name for name in (promoted_base, "base") if name and name != skin))


VERSION_TEXT = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def check_version_metadata(skins, *, strict=False, where=""):
    """Resource and text revisions are optional, but must read as program versions."""
    for name, entry in (skins or {}).items():
        if not isinstance(entry, dict):
            continue
        for key in ("resource_version", "text_version"):
            value = entry.get(key)
            if value is None or (isinstance(value, str) and VERSION_TEXT.fullmatch(value)):
                continue
            if strict:
                raise ValueError(f"Invalid companion {key}: {where}/{name}")
            logging.warning("Ignoring invalid companion %s: %s/%s", key, where, name)


@dataclass(frozen=True)
class AnimationCache:
    manifest: Path
    size: tuple[int, int]
    anchor: tuple[int, int]
    pixel_ratio: float
    clips: dict[str, Path]


def read_animation_cache(folder, *, strict, verify_sources):
    render = folder / "render"
    manifest = render / "manifest.json"
    sources = {action: folder / f"{action}.webm" for action in ACTIONS}
    if not manifest.is_file() and not any(path.is_file() for path in sources.values()):
        return None
    try:
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
        width, height = metadata["size"]
        x, y = metadata["anchor"]
        ratio = metadata.get("pixel_ratio", 1)
        if (metadata["schema_version"] != CACHE_SCHEMA
                or any(type(n) is not int for n in (width, height, x, y))
                or not (1 <= width <= 1000 and 1 <= height <= 1020 and 0 <= x <= width and 0 < y <= height)
                or type(ratio) not in (float, int) or not 1 <= ratio <= 4
                or not isinstance(metadata["clips"], dict)):
            raise ValueError("Invalid animation dimensions or metadata")
        clips = {}
        for action, source in sources.items():
            cache = render / f"{action}.webp"
            entry = metadata["clips"].get(action)
            if entry is None:
                if strict and verify_sources and source.is_file():
                    raise ValueError(f"Missing render cache entry: {action}")
                continue
            if strict and (not isinstance(entry, dict) or not cache.is_file()
                           or asset_hash(cache) != entry.get("cache_sha256")):
                raise ValueError(f"Missing or stale render cache: {action}")
            if strict and verify_sources and (not source.is_file() or asset_hash(source) != entry.get("source_sha256")):
                raise ValueError(f"Missing or changed source animation: {action}")
            if isinstance(entry, dict) and cache.is_file():
                clips[action] = cache
        return AnimationCache(manifest, (width, height), (x, y), ratio, clips)
    except (ValueError, OSError, KeyError, TypeError) as error:
        if strict:
            raise ValueError(f"Cannot read companion render cache {manifest}: {error}") from error
        logging.warning("Cannot read companion render cache %s: %s", manifest, error)
        return None


def animation_layout(caches, transforms=None):
    """Place every action on one shared canvas; transforms scale and shift each clip."""
    if not caches:
        return (160, 160), (80, 160), 1.0, {}
    ratio = max(cache.pixel_ratio for cache in caches.values())
    transforms = transforms or {}
    extents = {}
    for action, cache in caches.items():
        zoom, dx, dy = transforms.get(action, (1, 0, 0))
        density = ratio / cache.pixel_ratio
        scale = density * zoom
        x, y = (round(value * scale) for value in cache.anchor)
        width, height = (round(value * scale) for value in cache.size)
        extents[action] = (round(dx * density) - x, round(dy * density) - y, width, height)
    half = max(max(-x, x + width) for x, _, width, _ in extents.values())
    top = min(y for _, y, _, _ in extents.values())
    bottom = max(y + height for _, y, _, height in extents.values())
    frames = {action: (half + x, y - top, width, height) for action, (x, y, width, height) in extents.items()}
    return (half * 2, bottom - top), (half, -top), ratio, frames


def validate_transform(value, *, scale_limit=(0.5, 1.5)):
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or type(value[0]) not in (int, float) or not scale_limit[0] <= value[0] <= scale_limit[1]
            or any(type(part) is not int or abs(part) > ACTION_OFFSET for part in value[1:])):
        return None
    return tuple(value)


def merge_tuning(declared, tuning, action, *, strict=False, strict_error=""):
    """Combine the declared transform of an action with per-action user tuning."""
    resolved = (1, 0, 0)
    if declared is not None:
        resolved = validate_transform(declared)
        if resolved is None:
            if strict:
                raise ValueError(f"Invalid companion special action transform: {strict_error}")
            logging.warning("Ignoring invalid companion special action transform: %s", strict_error)
            resolved = (1, 0, 0)
    overrides = {}
    if isinstance(tuning, dict):
        entry = tuning.get("actions", {}).get(action, {})
        if isinstance(entry, dict):
            overrides = {key: entry[key] for key in ("scale", "dx", "dy") if entry.get(key) is not None}
    if not overrides:
        return resolved
    scale, dx, dy = overrides.get("scale", resolved[0]), overrides.get("dx", resolved[1]), overrides.get("dy", resolved[2])
    merged = validate_transform((scale, dx, dy), scale_limit=ACTION_SCALE)
    if merged is None:
        logging.warning("Ignoring invalid companion tuning transform: %s/%s", strict_error, action)
        return resolved
    return merged


def read_skin(theme, form, form_name, skin, outfit, *, strict, seat_y=None, walk_speed=DEFAULT_WALK_SPEED,
              locate_skin=None, verify_sources=True, promotion_bases=None, skin_metadata=None, tuning=None,
              theme_id=None):
    if not FORM_ID.fullmatch(form) or not SKIN_ID.fullmatch(skin):
        raise ValueError("Invalid companion form or skin ID")
    prefix = "/".join((theme.game, theme.id, form))
    key = f"{prefix}/{skin}"
    base_path = theme.folder / "pet" / form if theme.folder is not None else None

    def bundled(name):
        return base_path / name if base_path is not None else None

    if promotion_bases:
        fallback = promotion_fallbacks(skin, promotion_bases)
    else:
        fallback = ("base",) if skin != "base" else ()
    folder_by_skin = {name: (locate_skin(f"{prefix}/{name}") if locate_skin else None) or bundled(name)
                      for name in (skin, *fallback)}
    own_folder = folder_by_skin[skin]
    visual_folders = {}
    for name in (folder_by_skin if promotion_bases else (skin,)):
        folder = folder_by_skin[name]
        visual_folders[name] = (folder if folder is not None and (folder / "render" / "manifest.json").is_file()
                                else bundled(name))
    thumbnails = (folder / "default.png" for folder in visual_folders.values() if folder is not None)
    thumbnail = next((path for path in thumbnails if path.is_file()), None)
    if thumbnail is None:
        raise ValueError(f"Missing companion thumbnail: {key}")
    clips, owners, caches, cache_files = {}, {}, {}, []
    for candidate, folder in visual_folders.items():
        if folder is None:
            continue
        cache = read_animation_cache(folder, strict=strict, verify_sources=verify_sources)
        if cache is None:
            continue
        if any(action not in clips for action in cache.clips):
            cache_files.extend((cache.manifest, *cache.clips.values()))
        for action, path in cache.clips.items():
            if action not in clips:
                clips[action] = path
                owners[action] = candidate
                caches[action] = cache
    if "relax" not in clips:
        if strict:
            raise ValueError(f"Missing relax animation: {key}")
        logging.warning("Missing relax animation: %s", key)
    tuning_actions = tuning.get("actions", {}) if isinstance(tuning, dict) else {}
    transforms = {}
    action_defaults = {}
    for action, cache in caches.items():
        declared = None
        if action == "special":
            metadata = (skin_metadata or {}).get(owners.get(action))
            declared = metadata.get("special_transform", [1, 0, 0]) if isinstance(metadata, dict) else [1, 0, 0]
        transforms[action] = merge_tuning(declared, tuning, action, strict=strict, strict_error=key)
        baseline = cache.anchor[1]
        if action == "sit":
            source = owners[action]
            definition = (skin_metadata or {}).get(source)
            declared_seat = definition.get("seat_y") if source != skin and isinstance(definition, dict) else seat_y
            if type(declared_seat) is int and 0 < declared_seat < cache.size[1]:
                baseline = declared_seat
        action_defaults[action] = (*(validate_transform(declared) or (1, 0, 0)), baseline)
    size, anchor, pixel_ratio, frames = animation_layout(caches, transforms)

    baselines = {}
    for action, cache in caches.items():
        entry = tuning_actions.get(action)
        raw = entry.get("baseline") if isinstance(entry, dict) else None
        if raw is None:
            continue
        if type(raw) is not int or not 0 < raw < cache.size[1]:
            if strict:
                raise ValueError(f"Invalid companion tuned baseline: {key}/{action}")
            logging.warning("Ignoring invalid companion tuned baseline: %s/%s", key, action)
            continue
        baselines[action] = frames[action][1] + round(raw * frames[action][3] / cache.size[1])

    voice_folders = tuple(folder for folder in folder_by_skin.values() if folder is not None)
    sound = None
    dialogue_candidates = voice_folders
    for index, folder in enumerate(voice_folders):
        path = folder / "interact.wav"
        if path.is_file():
            sound = path
            dialogue_candidates = voice_folders[index:]
            break
    else:
        if fallback and own_folder is not None:
            dialogue_candidates = voice_folders[1:]
    dialogue_files = tuple(path for folder in reversed(dialogue_candidates)
                           if (path := folder / "dialogue.json").is_file())
    lines = {}
    for dialogue in dialogue_files:
        lines.update(read_pet_lines(dialogue, strict=strict))

    sit_entry = tuning_actions.get("sit") if isinstance(tuning_actions, dict) else None
    sit_baseline = sit_entry.get("baseline") if isinstance(sit_entry, dict) else None
    if "sit" in caches:
        source = owners["sit"]
        if source != skin and sit_baseline is None:
            definition = (skin_metadata or {}).get(source)
            seat_y = definition.get("seat_y") if isinstance(definition, dict) else None
        cache = caches["sit"]
        raw = sit_baseline if sit_baseline is not None else seat_y
        if raw is not None:
            if type(raw) is int and 0 < raw < cache.size[1]:
                seat_y = frames["sit"][1] + round(raw * frames["sit"][3] / cache.size[1])
                if sit_baseline is not None:
                    baselines["sit"] = seat_y
            else:
                if strict:
                    raise ValueError(f"Invalid companion seat anchor: {key}")
                logging.warning("Ignoring invalid companion seat anchor: %s", key)
                seat_y = None
    else:
        seat_y = None
    tuned_speed = tuning.get("walk_speed") if isinstance(tuning, dict) else None
    if tuned_speed is not None:
        walk_speed = tuned_speed
    if type(walk_speed) is not int or not 10 <= walk_speed <= 200:
        if strict:
            raise ValueError(f"Invalid companion walking speed: {key}")
        walk_speed = DEFAULT_WALK_SPEED
    facing = tuning.get("facing") if isinstance(tuning, dict) else None
    resource_scale = tuning.get("resource_scale", 1.0) if isinstance(tuning, dict) else 1.0
    if type(resource_scale) not in (int, float) or not 0.5 <= resource_scale <= 3.0:
        resource_scale = 1.0
    bubble_gap = tuning.get("bubble_gap", BUBBLE_GAP_DEFAULT) if isinstance(tuning, dict) else BUBBLE_GAP_DEFAULT
    if type(bubble_gap) is not int or not BUBBLE_GAP_RANGE[0] <= bubble_gap <= BUBBLE_GAP_RANGE[1]:
        bubble_gap = BUBBLE_GAP_DEFAULT
    return PetSkin(key, form_name, outfit, thumbnail, size, anchor, clips, sound, seat_y, walk_speed,
                   pixel_ratio, lines, dialogue_files, tuple(dict.fromkeys(cache_files)), frames,
                   {action: cache.size for action, cache in caches.items()},
                   facing if facing in (1, -1) else 1, baselines, resource_scale, theme_id, action_defaults,
                   bubble_gap)


def pet_skins(engine, *, strict=False, locate_skin=None, verify_sources=True, extra=None, tuning=None):
    """Index whole skins by ID; a provider may supply a complete skin folder for that ID.

    `extra` yields (theme, form, definition) triples for locally managed forms that no
    packaged manifest declares; `tuning` maps a skin ID to per-action user adjustments.
    """
    skins = {}
    forms = {(theme.game, theme.id, form): (theme, definition) for theme in engine.themes.values()
             for form, definition in theme.pet_skins.items()}
    for theme, form, definition in extra or ():
        key = (theme.game, theme.id, form)
        if key in forms:
            original_theme, original = forms[key]
            entries = dict(original["skins"])
            for name, entry in definition["skins"].items():
                prior = entries.get(name, {})
                entries[name] = {**prior, **entry} if isinstance(prior, dict) else entry
            forms[key] = (original_theme, {**original, "skins": entries})
        else:
            forms[key] = (theme, definition)
    for (_, _, form), (theme, definition) in forms.items():
        if (not isinstance(definition, dict) or not isinstance(definition.get("name"), str)
                or not isinstance(definition.get("skins"), dict)):
            if strict:
                raise ValueError(f"Invalid companion form: {theme.id}/{form}")
            logging.warning("Skipping invalid companion form %s/%s", theme.id, form)
            continue
        promotions = definition.get("promotion_bases", {})
        if (not isinstance(promotions, dict) or any(
                not isinstance(name, str) or not FORM_ID.fullmatch(name) or not isinstance(base, str)
                or not FORM_ID.fullmatch(base) or base != f"base_{name}" for name, base in promotions.items())):
            if strict:
                raise ValueError(f"Invalid companion promotion bases: {theme.id}/{form}")
            logging.warning("Ignoring invalid companion promotion bases: %s/%s", theme.id, form)
            promotions = {}
        check_version_metadata(definition["skins"], strict=strict, where=f"{theme.id}/{form}")
        for skin, metadata in definition["skins"].items():
            try:
                outfit = metadata.get("name") if isinstance(metadata, dict) else metadata
                seat_y = metadata.get("seat_y") if isinstance(metadata, dict) else None
                speed = metadata.get("walk_speed", DEFAULT_WALK_SPEED) if isinstance(metadata, dict) else DEFAULT_WALK_SPEED
                form_name = definition["name"]
                catalog_theme = engine.themes.get(theme.id)
                theme_id = theme.id if catalog_theme is not None and catalog_theme.game == theme.game else None
                if isinstance(metadata, dict):
                    name = metadata.get("character_name")
                    if isinstance(name, str) and name.strip():
                        form_name = name
                    theme_id = metadata.get("related_theme", theme_id)
                if not isinstance(theme_id, str) or theme_id not in engine.themes:
                    theme_id = None
                if not isinstance(outfit, str) or not outfit.strip():
                    raise ValueError("Missing companion outfit name")
                record = read_skin(theme, form, form_name, skin, outfit, strict=strict, seat_y=seat_y,
                                   walk_speed=speed, locate_skin=locate_skin, verify_sources=verify_sources,
                                   promotion_bases=promotions, skin_metadata=definition["skins"],
                                   tuning=(tuning or {}).get(f"{theme.game}/{theme.id}/{form}/{skin}"), theme_id=theme_id)
            except (OSError, ValueError, KeyError, TypeError) as error:
                if strict:
                    raise
                logging.warning("Skipping desktop companion %s/%s: %s", form, skin, error)
            else:
                skins[record.id] = record
    return skins
