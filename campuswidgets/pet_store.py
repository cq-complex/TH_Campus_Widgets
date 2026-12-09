"""Persistent local storage for desktop companion resources.

Resources live under `<data folder>/pets/<game>/<character>/pet/<form>/<skin>/`.
Every skin folder keeps its original files (WebM, WAV, PNG, dialogue.json), a
regenerable `render/` cache, and a `skin.json` metadata document. User tuning
is stored separately in `<pets>/tuning.json` so resource updates never touch it.

This module is Qt-free so the store logic can be tested headlessly.
"""

from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace

from . import __version__
from .pet_assets import (ACTIONS, FORM_ID, SKIN_ID, asset_hash, pet_skins, promotion_fallbacks, read_pet_lines)

STORE_SCHEMA = 1
SKIN_SCHEMA = 1
TUNING_SCHEMA = 1
TUNING_FILE = "tuning.json"
SKIN_FILE = "skin.json"
RENDER_DIR = "render"
SOURCE_SUFFIXES = {".webm", ".wav", ".png", ".json"}
CACHE_SUFFIXES = {".webp", ".json"}
VERSION_RE = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
ID_SEGMENT = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")


def is_version(value):
    return isinstance(value, str) and VERSION_RE.fullmatch(value) is not None


def atomic_write_json(path, payload):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def file_sha256(path):
    return asset_hash(path)


@dataclass
class SkinRecord:
    id: str
    game: str
    character: str
    form: str
    skin: str
    folder: Path
    metadata: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    @property
    def origin(self):
        return self.metadata.get("origin", "imported" if self.metadata else "unregistered")

    @property
    def form_name(self):
        return (self.metadata.get("display") or {}).get("character") or self.character

    @property
    def outfit(self):
        return (self.metadata.get("display") or {}).get("outfit") or self.skin

    @property
    def versions(self):
        return self.metadata.get("versions") or {}

    @property
    def has_sources(self):
        return any(self.folder.glob("*.webm"))

    def disk_usage(self):
        total = 0
        for path in self.folder.rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
        return total


@dataclass
class ImportItem:
    """One candidate skin discovered inside a user-selected resource folder."""
    source: Path
    game: str = ""
    character: str = ""
    form: str = ""
    skin: str = ""
    form_name: str = ""
    outfit: str = ""
    status: str = "new"
    reasons: list[str] = field(default_factory=list)
    unrecognized: list[str] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)
    removed_files: list[str] = field(default_factory=list)
    has_valid_cache: bool = False
    promotion_bases: dict = field(default_factory=dict)
    versions: dict = field(default_factory=dict)
    existing_id: str = ""

    @property
    def key(self):
        return f"{self.game}/{self.character}/{self.form}/{self.skin}"

    @property
    def label(self):
        return f"{self.form_name or self.form} · {self.outfit or self.skin}"

    @property
    def importable(self):
        return self.status != "invalid"


class PetStore:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._tuning = None

    # ------------------------------------------------------------------ paths
    def character_folder(self, game, character):
        return self.folder / game / character

    def skin_folder(self, game, character, form, skin):
        return self.character_folder(game, character) / "pet" / form / skin

    def ensure_folder(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        return self.folder

    # ----------------------------------------------------------------- tuning
    def _load_tuning(self):
        if self._tuning is None:
            payload = {}
            path = self.folder / TUNING_FILE
            if path.is_file():
                try:
                    loaded = read_json(path)
                    if isinstance(loaded, dict) and loaded.get("schema_version") == TUNING_SCHEMA:
                        payload = loaded
                except (OSError, ValueError) as error:
                    logging.warning("Ignoring unreadable pet tuning store %s: %s", path, error)
            payload.setdefault("skins", {})
            self._tuning = payload
        return self._tuning

    def _save_tuning(self):
        atomic_write_json(self.folder / TUNING_FILE, self._tuning)

    def tuning_map(self):
        return {key: value for key, value in self._load_tuning()["skins"].items()
                if isinstance(value, dict)}

    def tuning(self, skin_id):
        return self._load_tuning()["skins"].get(skin_id) or {}

    def _clean_tuning(self, value):
        if not isinstance(value, dict):
            return None
        result = {}
        if value.get("walk_speed") is not None:
            if isinstance(value["walk_speed"], int) and 10 <= value["walk_speed"] <= 200:
                result["walk_speed"] = value["walk_speed"]
        if value.get("facing") in (1, -1):
            result["facing"] = value["facing"]
        actions = {}
        for action, entry in (value.get("actions") or {}).items():
            if action not in ACTIONS or not isinstance(entry, dict):
                continue
            cleaned = {}
            scale = entry.get("scale")
            if isinstance(scale, (int, float)) and 0.5 <= scale <= 2.0:
                cleaned["scale"] = scale
            for key in ("dx", "dy", "baseline"):
                number = entry.get(key)
                if isinstance(number, int) and abs(number) <= 250:
                    cleaned[key] = number
            if cleaned:
                actions[action] = cleaned
        if actions:
            result["actions"] = actions
        return result or None

    def set_tuning(self, skin_id, value):
        skins = self._load_tuning()["skins"]
        cleaned = self._clean_tuning(value or {})
        if cleaned is None:
            skins.pop(skin_id, None)
        else:
            skins[skin_id] = cleaned
        self._save_tuning()

    def reset_tuning_action(self, skin_id, action):
        skins = self._load_tuning()["skins"]
        entry = skins.get(skin_id)
        if entry and isinstance(entry.get("actions"), dict):
            entry["actions"].pop(action, None)
            if not entry["actions"]:
                entry.pop("actions")
            if entry in (None, {}, {"walk_speed": None, "facing": None}):
                skins.pop(skin_id, None)
        self._save_tuning()

    def reset_tuning(self, skin_id):
        self._load_tuning()["skins"].pop(skin_id, None)
        self._save_tuning()

    # ------------------------------------------------------------------- scan
    def scan(self):
        records = {}
        if not self.folder.is_dir():
            return records
        for game_dir in sorted(self.folder.iterdir()):
            if game_dir.name == TUNING_FILE.removesuffix(".json") or not game_dir.is_dir() or game_dir.is_symlink():
                continue
            for character_dir in sorted(game_dir.iterdir()):
                pet = character_dir / "pet"
                if not character_dir.is_dir() or character_dir.is_symlink() or not pet.is_dir():
                    continue
                for form_dir in sorted(pet.iterdir()):
                    if not form_dir.is_dir() or form_dir.is_symlink():
                        continue
                    for skin_dir in sorted(form_dir.iterdir()):
                        if not skin_dir.is_dir() or skin_dir.is_symlink():
                            continue
                        record = self._record_from_folder(game_dir.name, character_dir.name,
                                                          form_dir.name, skin_dir.name)
                        records[record.id] = record
        return records

    def _record_from_folder(self, game, character, form, skin):
        folder = self.skin_folder(game, character, form, skin)
        skin_id = f"{game}/{character}/{form}/{skin}"
        problems = []
        metadata = {}
        for name_ok, label in ((FORM_ID, "form"), (SKIN_ID, "skin")):
            if not name_ok.fullmatch(locals()[label]):
                problems.append(f"目录名不符合资源命名规范：{label} {locals()[label]!r}")
        path = folder / SKIN_FILE
        if path.is_file():
            try:
                metadata = read_json(path)
                if not isinstance(metadata, dict) or metadata.get("schema_version") != SKIN_SCHEMA:
                    raise ValueError("schema_version mismatch")
                identity = metadata.get("identity") or {}
                expected = {"game": game, "character": character, "form": form, "skin": skin}
                if identity != expected:
                    problems.append(f"skin.json 标识与目录不一致：{identity}")
                versions = metadata.get("versions") or {}
                for key in ("resource_version", "text_version", "min_app_version"):
                    if versions.get(key) is not None and not is_version(versions[key]):
                        problems.append(f"skin.json 版本字段无效：{key}")
            except (OSError, ValueError) as error:
                metadata = {}
                problems.append(f"skin.json 无法读取：{error}")
        else:
            problems.append(f"缺少 {SKIN_FILE}")
        record = SkinRecord(skin_id, game, character, form, skin, folder, metadata, problems)
        if not (folder / "default.png").is_file():
            record.problems.append("缺少 default.png 预览图")
        render = folder / RENDER_DIR
        if render.is_dir() and not (render / "manifest.json").is_file():
            record.problems.append("render 缓存清单缺失")
        return record

    def record(self, skin_id):
        game, character, form, skin = skin_id.split("/", 3)
        return self._record_from_folder(game, character, form, skin)

    # ------------------------------------------------------------ integration
    def locate_skin(self, key):
        """Provider for read_skin: return the local folder for a skin ID when present."""
        record = self.scan().get(key)
        if record is not None and record.folder.is_dir() and not record.problems:
            return record.folder
        return None

    def declarations(self, engine):
        """Local form declarations for skins no packaged manifest registers."""
        builtin = {(theme.game, theme.id, form) for theme in engine.themes.values()
                   for form in theme.pet_skins}
        declarations = []
        for record in self.scan().values():
            if record.problems:
                continue
            key = (record.game, record.character, record.form)
            if key in builtin:
                continue
            declarations.append((record.game, record.character, record))
        grouped = {}
        for game, character, record in declarations:
            grouped.setdefault((game, character), []).append(record)
        result = []
        for (game, character), records in sorted(grouped.items()):
            form = records[0].form
            skins = {}
            promotions = {}
            for record in sorted(records, key=lambda item: item.skin):
                layout = record.metadata.get("layout") or {}
                entry = {"name": record.outfit}
                if layout.get("seat_y") is not None:
                    entry["seat_y"] = layout["seat_y"]
                if layout.get("walk_speed") is not None:
                    entry["walk_speed"] = layout["walk_speed"]
                if layout.get("special_transform") is not None:
                    entry["special_transform"] = layout["special_transform"]
                skins[record.skin] = entry
                form_config = record.metadata.get("form_config") or {}
                if form_config.get("promotion_bases"):
                    promotions = form_config["promotion_bases"]
            result.append((SimpleNamespace(folder=self.character_folder(game, character),
                                           game=game, id=character), form,
                           {"name": records[0].form_name, "skins": skins,
                            "promotion_bases": promotions or {}}))
        return result

    def load_skins(self, engine):
        """Full skin index: packaged themes plus locally managed forms."""
        return pet_skins(engine, locate_skin=self.locate_skin, tuning=self.tuning_map(),
                         extra=self.declarations(engine))

    # ------------------------------------------------------------------ audit
    def audit(self, loaded_skins):
        """Compare local entries against the loaded skin index; returns problem lists."""
        problems = []
        for skin_id, record in self.scan().items():
            messages = list(record.problems)
            if skin_id not in loaded_skins:
                messages.append("资源未被程序加载（缺失、损坏或格式不兼容）")
            minimum = record.versions.get("min_app_version")
            if minimum and is_version(minimum) and is_version(__version__) \
                    and tuple(map(int, minimum.split("."))) > tuple(map(int, __version__.split("."))):
                messages.append(f"需要 CampusWidgets {minimum} 或更新版本")
            if messages:
                problems.append((skin_id, messages))
        return problems

    # -------------------------------------------------------------- migration
    def builtin_skin_metadata(self, engine, skin_id):
        """Assemble skin.json fields for a packaged skin from its manifest."""
        game, character, form, skin = skin_id.split("/", 3)
        theme = engine.themes.get(character)
        if theme is None or theme.game != game:
            raise ValueError(f"Unknown packaged companion: {skin_id}")
        definition = theme.pet_skins.get(form) or {}
        entry = definition.get("skins", {}).get(skin)
        if not isinstance(entry, dict):
            raise ValueError(f"Unknown packaged companion: {skin_id}")
        layout = {key: entry[key] for key in ("seat_y", "walk_speed", "special_transform")
                  if entry.get(key) is not None}
        return {
            "schema_version": SKIN_SCHEMA,
            "identity": {"game": game, "character": character, "form": form, "skin": skin},
            "display": {"character": definition.get("name", form), "outfit": entry.get("name", skin)},
            "form_config": {"promotion_bases": definition.get("promotion_bases", {}) or {}},
            "layout": layout,
            "versions": {key: entry[key] for key in ("resource_version", "text_version", "min_app_version")
                         if entry.get(key) is not None},
        }

    def migrate_builtin(self, skin, engine, *, overwrite=False):
        """Copy one packaged skin (with its render cache and any sources) into the store."""
        source = skin.thumbnail.parent
        game, character, form, skin_name = skin.id.split("/", 3)
        target = self.skin_folder(game, character, form, skin_name)
        if target.exists() and not overwrite:
            return None
        metadata = self.builtin_skin_metadata(engine, skin.id)
        metadata["origin"] = "builtin_migrated"
        metadata["builtin_version"] = __version__
        metadata["imported_at"] = datetime.now().isoformat(timespec="seconds")
        metadata["has_sources"] = any(source.glob("*.webm"))
        self.ensure_folder()
        shutil.rmtree(target, ignore_errors=True) if target.exists() else None
        shutil.copytree(source, target)
        self._prune_unrecognized(target, source)
        atomic_write_json(target / SKIN_FILE, metadata)
        return self._record_from_folder(game, character, form, skin_name)

    @staticmethod
    def _prune_unrecognized(target, source):
        """Remove files the packaged stage may carry but the store does not need."""
        for path in sorted(target.rglob("*")):
            relative = path.relative_to(target)
            if path.is_dir():
                continue
            allowed = (SOURCE_SUFFIXES if relative.parent == Path(".") else CACHE_SUFFIXES)
            if path.suffix.lower() not in allowed:
                path.unlink()

    # ----------------------------------------------------------- import flows
    @staticmethod
    def detect_pet_root(source):
        source = Path(source)
        if not source.is_dir():
            raise ValueError("请选择一个文件夹")
        candidates = (source / "pet", source)
        for pet in candidates:
            if not pet.is_dir():
                continue
            forms = [child for child in sorted(pet.iterdir())
                     if child.is_dir() and FORM_ID.fullmatch(child.name)]
            if forms and any(self._skin_dirs(form) for form in forms):
                return pet
        raise ValueError("所选文件夹不符合 pet/<形态>/<服装>/ 结构")

    @staticmethod
    def _skin_dirs(form_dir):
        return [child for child in sorted(form_dir.iterdir())
                if child.is_dir() and SKIN_ID.fullmatch(child.name)]

    def inspect_import(self, source, *, game, character, existing_skins=None):
        """Classify every skin folder under a user-selected pet folder."""
        root = self.detect_pet_root(source)
        items = []
        local = self.scan()
        for form_dir in sorted(root.iterdir()):
            if not form_dir.is_dir() or not FORM_ID.fullmatch(form_dir.name):
                continue
            skin_dirs = self._skin_dirs(form_dir)
            promotion_bases = self.derive_promotion_bases(form_dir, skin_dirs)
            for skin_dir in skin_dirs:
                item = self._inspect_skin(form_dir, skin_dir, game=game, character=character,
                                          promotion_bases=promotion_bases, local=local,
                                          existing_skins=existing_skins or {})
                items.append(item)
        return items

    def derive_promotion_bases(self, form_dir, skin_dirs):
        declared = {}
        for skin_dir in skin_dirs:
            path = skin_dir / SKIN_FILE
            if not path.is_file():
                continue
            try:
                config = (read_json(path).get("form_config") or {}).get("promotion_bases") or {}
            except (OSError, ValueError):
                continue
            if isinstance(config, dict) and config:
                declared = {name: base for name, base in config.items()
                            if isinstance(name, str) and isinstance(base, str)}
                break
        if declared:
            return declared
        derived = {}
        names = {child.name[len("base_"):] for child in skin_dirs
                 if child.name.startswith("base_") and child.name != "base"}
        for name in sorted(names):
            if ID_SEGMENT.fullmatch(name):
                derived[name] = f"base_{name}"
        return derived

    def _inspect_skin(self, form_dir, skin_dir, *, game, character, promotion_bases, local, existing_skins):
        item = ImportItem(source=skin_dir, game=game, character=character,
                          form=form_dir.name, skin=skin_dir.name,
                          promotion_bases=dict(promotion_bases))
        if not (skin_dir / "default.png").is_file():
            item.status = "invalid"
            item.reasons.append("缺少 default.png")
        webm = list(skin_dir.glob("*.webm"))
        wav = list(skin_dir.glob("*.wav"))
        if not webm and not wav:
            item.status = "invalid"
            item.reasons.append("没有可用的动画或语音文件")
        for action in ACTIONS:
            if not any(path.stem == action for path in webm):
                continue
        dialogue = skin_dir / "dialogue.json"
        if dialogue.is_file():
            try:
                read_pet_lines(dialogue, strict=True)
            except ValueError as error:
                item.status = "invalid"
                item.reasons.append(f"dialogue.json 无效：{error}")
        known = [path for path in sorted(skin_dir.iterdir()) if path.is_file()
                 and path.suffix.lower() in SOURCE_SUFFIXES]
        item.unrecognized = [path.name for path in sorted(skin_dir.iterdir())
                             if path.is_file() and path.suffix.lower() not in SOURCE_SUFFIXES]
        for path in known:
            item.files[path.name] = file_sha256(path)
        render = skin_dir / RENDER_DIR
        if render.is_dir():
            manifest = render / "manifest.json"
            if manifest.is_file():
                try:
                    metadata = read_json(manifest)
                    if metadata.get("schema_version") == 1 and isinstance(metadata.get("clips"), dict):
                        item.has_valid_cache = self._cache_matches(skin_dir, metadata)
                        if not item.has_valid_cache:
                            item.reasons.append("render 缓存与源文件不匹配，将重新生成或停用动画")
                    else:
                        item.reasons.append("render/manifest.json 格式无效，将忽略缓存")
                except (OSError, ValueError):
                    item.reasons.append("render/manifest.json 无法读取，将忽略缓存")
            else:
                item.reasons.append("render 目录缺少清单，将重新生成或停用动画")
        skin_meta = {}
        meta_path = skin_dir / SKIN_FILE
        if meta_path.is_file():
            try:
                skin_meta = read_json(meta_path)
            except (OSError, ValueError) as error:
                item.reasons.append(f"skin.json 无法读取：{error}")
        display = skin_meta.get("display") or {}
        item.form_name = display.get("character") or ""
        item.outfit = display.get("outfit") or ""
        item.versions = skin_meta.get("versions") or {}
        key = f"{game}/{character}/{item.form}/{item.skin}"
        if item.form in local and item.skin in local[item.form].split("/")[-1:] + [item.skin]:
            pass
        if key in local:
            item.existing_id = key
            item.status = "duplicate" if self._import_is_duplicate(item, local[key]) else "update"
        elif key in existing_skins:
            item.existing_id = key
            item.status = "update"
            item.reasons.append("将覆盖内置资源（本地优先）")
        if item.status == "new" and not item.form_name:
            item.form_name = item.form
        if item.status == "new" and not item.outfit:
            item.outfit = item.skin
        return item

    @staticmethod
    def _cache_matches(skin_dir, metadata):
        for action, entry in metadata["clips"].items():
            source = skin_dir / f"{action}.webm"
            cache = skin_dir / RENDER_DIR / f"{action}.webp"
            if not isinstance(entry, dict) or not cache.is_file():
                return False
            if source.is_file() and file_sha256(source) != entry.get("source_sha256"):
                return False
            if file_sha256(cache) != entry.get("cache_sha256"):
                return False
        return True

    def _import_is_duplicate(self, item, record):
        existing = {}
        for path in sorted(record.folder.iterdir()):
            if path.is_file() and path.suffix.lower() in SOURCE_SUFFIXES:
                existing[path.name] = file_sha256(path)
        return existing == item.files and not item.removed_files

    def stage_import(self, item):
        """Copy the candidate into a staging folder inside the store for conversion."""
        target_parent = self.skin_folder(item.game, item.character, item.form)
        target_parent.mkdir(parents=True, exist_ok=True)
        staging = target_parent / f".staging-{item.skin}"
        shutil.rmtree(staging, ignore_errors=True) if staging.exists() else None
        staging.mkdir()
        for name in item.files:
            shutil.copy2(item.source / name, staging / name)
        render = item.source / RENDER_DIR
        if item.has_valid_cache and render.is_dir():
            shutil.copytree(render, staging / RENDER_DIR)
        return staging

    def finalize_import(self, item, staging, *, force=False):
        """Swap the staged folder into place after conversion, preserving originals on failure."""
        webm = list(staging.glob("*.webm"))
        if webm and not self._cache_matches(staging, read_json(staging / RENDER_DIR / "manifest.json")):
            if not force:
                raise ValueError("转换后的缓存未通过校验，已保留原有资源")
            raise ValueError("缓存校验未通过，不允许强制替换")
        target = self.skin_folder(item.game, item.character, item.form, item.skin)
        backup = target.with_name(f".backup-{item.skin}")
        had_target = target.exists()
        self.ensure_folder()
        if had_target:
            os.replace(target, backup)
        try:
            metadata = self._build_skin_metadata(item, staging, target if had_target else None)
            atomic_write_json(staging / SKIN_FILE, metadata)
            self._prune_unrecognized(staging, staging)
            os.replace(staging, target)
        except OSError:
            if had_target and backup.exists() and not target.exists():
                os.replace(backup, target)
            raise
        finally:
            shutil.rmtree(backup, ignore_errors=True)
        return self._record_from_folder(item.game, item.character, item.form, item.skin)

    def _build_skin_metadata(self, item, staging, previous):
        previous_meta = {}
        if previous is not None:
            path = previous / SKIN_FILE
            if path.is_file():
                try:
                    previous_meta = read_json(path)
                except (OSError, ValueError):
                    previous_meta = {}
        versions = dict(item.versions) if item.versions else {}
        if item.existing_id and previous_meta:
            versions = dict(previous_meta.get("versions") or {}) or versions
            changed_resource = self._resource_changes(item, previous_meta, staging)
            if changed_resource:
                versions["resource_version"] = __version__
            else:
                versions.setdefault("resource_version", __version__)
            versions["text_version"] = __version__ if self._text_changed(item, previous_meta) \
                else versions.get("text_version") or __version__
        else:
            versions.setdefault("resource_version", __version__)
            versions.setdefault("text_version", __version__)
        versions.setdefault("min_app_version", __version__)
        versions = {key: value for key, value in versions.items() if value}
        metadata = {
            "schema_version": SKIN_SCHEMA,
            "identity": {"game": item.game, "character": item.character,
                         "form": item.form, "skin": item.skin},
            "display": {"character": item.form_name or item.form,
                        "outfit": item.outfit or item.skin},
            "form_config": {"promotion_bases": item.promotion_bases or {}},
            "layout": {},
            "versions": versions,
            "origin": "builtin_migrated" if (previous_meta or {}).get("origin") == "builtin_migrated"
                      else "imported",
            "imported_at": datetime.now().isoformat(timespec="seconds"),
            "has_sources": bool(list(staging.glob("*.webm"))),
            "source_files": sorted(item.files),
        }
        return metadata

    def _resource_changes(self, item, previous_meta, staging):
        previous_files = set(previous_meta.get("source_files") or [])
        current = set(item.files)
        if previous_files != current:
            return True
        record = self.record(item.existing_id) if item.existing_id else None
        folder = record.folder if record and record.folder.is_dir() else None
        if folder is None:
            return True
        for name in current:
            path = folder / name
            if not path.is_file() or file_sha256(path) != item.files[name]:
                return True
        return False

    def _text_changed(self, item, previous_meta):
        record = self.record(item.existing_id) if item.existing_id else None
        previous_hash = (previous_meta.get("text_sha256")
                         if isinstance(previous_meta, dict) else None)
        current_hash = item.files.get("dialogue.json")
        if previous_hash is None:
            return True
        return previous_hash != current_hash

    # ----------------------------------------------------------------- export
    def export_skin(self, record, destination):
        """Copy a skin folder (originals plus clearly labelled cache) to a user directory."""
        target_root = Path(destination) / record.game / record.character / "pet" / record.form
        target = target_root / record.skin
        if target.exists():
            raise ValueError(f"目标目录已存在：{target}")
        target_root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(record.folder, target)
        metadata = dict(record.metadata)
        metadata.setdefault("schema_version", SKIN_SCHEMA)
        metadata["identity"] = {"game": record.game, "character": record.character,
                                "form": record.form, "skin": record.skin}
        metadata.setdefault("display", {"character": record.form_name, "outfit": record.outfit})
        originals = sorted(path.name for path in Path(target).iterdir()
                           if path.is_file() and path.name != SKIN_FILE
                           and path.suffix.lower() in SOURCE_SUFFIXES)
        metadata["export"] = {
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "originals": originals,
            "render_cache": ["render/"] if (target / RENDER_DIR).is_dir() else [],
            "render_cache_regenerable": True,
        }
        atomic_write_json(target / SKIN_FILE, metadata)
        return target

    # ----------------------------------------------------------------- delete
    def dependents(self, skin_id):
        """Local skins of the same form whose fallback chain uses the given skin."""
        target_game, target_character, target_form, target_skin = skin_id.split("/", 3)
        result = []
        for record in self.scan().values():
            if (record.game, record.character, record.form) != (target_game, target_character, target_form):
                continue
            if record.skin == target_skin:
                continue
            promotions = (record.metadata.get("form_config") or {}).get("promotion_bases") or {}
            if target_skin in promotion_fallbacks(record.skin, promotions):
                result.append(record)
        return result

    def delete_skin(self, skin_id):
        record = self.scan().get(skin_id)
        if record is None or not record.folder.is_dir():
            raise ValueError("本地资源不存在或已删除")
        shutil.rmtree(record.folder)
        self.reset_tuning(skin_id)
        for parent in (record.folder.parent, record.folder.parent.parent.parent, record.folder.parent.parent.parent.parent):
            try:
                parent.rmdir()
            except OSError:
                break
        return True

    # ------------------------------------------------------------------ cache
    def clean_cache(self, skin_id):
        from .pet_cache import clean_cache
        record = self.scan().get(skin_id)
        if record is None:
            return 0
        return clean_cache(record.folder)

    def integrity(self, skin_id):
        """Verify a local skin's files; returns a list of problems (empty = intact)."""
        record = self.scan().get(skin_id)
        if record is None or not record.folder.is_dir():
            return ["资源不存在"]
        problems = []
        if not (record.folder / "default.png").is_file():
            problems.append("缺少 default.png")
        manifest_path = record.folder / RENDER_DIR / "manifest.json"
        clips = {}
        if manifest_path.is_file():
            try:
                metadata = read_json(manifest_path)
                clips = metadata.get("clips") or {}
                for action, entry in clips.items():
                    cache = record.folder / RENDER_DIR / f"{action}.webp"
                    if not cache.is_file() or file_sha256(cache) != entry.get("cache_sha256"):
                        problems.append(f"缓存文件缺失或哈希不一致：{action}")
                    source = record.folder / f"{action}.webm"
                    if source.is_file() and file_sha256(source) != entry.get("source_sha256"):
                        problems.append(f"原始动画与缓存记录不一致：{action}")
            except (OSError, ValueError) as error:
                problems.append(f"缓存清单无法读取：{error}")
        else:
            problems.append("缺少 render/manifest.json")
        return problems
