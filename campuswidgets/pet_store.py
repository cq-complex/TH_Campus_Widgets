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
from uuid import uuid4
from time import sleep

from . import __version__
from .pet_assets import (ACTIONS, ACTION_OFFSET, ACTION_SCALE, BUBBLE_GAP_DEFAULT, BUBBLE_GAP_RANGE, FORM_ID, SKIN_ID,
                         asset_hash, pet_skins, promotion_fallbacks, read_pet_lines)

STORE_SCHEMA = 1
SKIN_SCHEMA = 1
TUNING_SCHEMA = 1
TUNING_FILE = "tuning.json"
SKIN_FILE = "skin.json"
RENDER_DIR = "render"
SOURCE_SUFFIXES = {".webm", ".wav", ".png", ".json"}
CACHE_SUFFIXES = {".webp", ".json"}
MAX_BASELINE = 1020
VERSION_RE = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
ID_SEGMENT = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")


def redirected(path):
    return path.is_symlink() or path.is_junction()


def read_object(path):
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} 必须是 JSON 对象")
    return payload


def promotion_map(value):
    if not isinstance(value, dict) or any(
            not ID_SEGMENT.fullmatch(name) or base != f"base_{name}" for name, base in value.items()):
        raise ValueError("升变回退必须指向同形态的 base_<升变>")
    return value


def resource_staging(parent, prefix):
    """Create an exclusive sibling that will retain the parent's inherited Windows ACL.

    tempfile uses mode 0700, which on Windows can restrict a renamed directory
    to the creating token's owner and Administrators. Never reuse an existing path.
    """
    folder = Path(parent) / (prefix + uuid4().hex)
    folder.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    return folder


def replace_directory(source, target):
    for delay in (0.02, 0.05, 0.1, 0.2, 0.4):
        try:
            os.replace(source, target)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            sleep(delay)
    os.replace(source, target)


def install_directory(staging, target):
    backup = target.with_name(staging.name.replace(".staging-", ".backup-", 1))
    if target.exists():
        replace_directory(target, backup)
    try:
        replace_directory(staging, target)
    except BaseException:
        if backup.exists() and not target.exists():
            replace_directory(backup, target)
        raise
    else:
        shutil.rmtree(backup, ignore_errors=True)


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
    layout: dict = field(default_factory=dict)
    existing_id: str = ""
    association: dict = field(default_factory=dict)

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
        self.scan_errors = {}
        self.denied = set()
        self._tuning = None
        self._records = None
        self._cache_ok = None

    # ------------------------------------------------------------------ paths
    def character_folder(self, game, character):
        return self.folder / game / character

    def skin_folder(self, game, character, form, skin):
        return self.character_folder(game, character) / "pet" / form / skin

    def ensure_folder(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        return self.folder

    def invalidate(self):
        """Drop the cached directory walk after any write to the store."""
        self._records = None
        self._cache_ok = None

    # ----------------------------------------------------------------- tuning
    def _load_tuning(self):
        if self._tuning is None:
            payload = {}
            path = self.folder / TUNING_FILE
            try:
                if path.is_file():
                    loaded = read_json(path)
                    if (isinstance(loaded, dict) and loaded.get("schema_version") == TUNING_SCHEMA
                            and isinstance(loaded.get("skins"), dict)):
                        payload = loaded
            except (OSError, ValueError) as error:
                logging.warning("Ignoring unreadable pet tuning store %s: %s", path, error)
            payload.setdefault("schema_version", TUNING_SCHEMA)
            payload.setdefault("skins", {})
            self._tuning = payload
        return self._tuning

    def _save_tuning(self):
        self.ensure_folder()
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
        scale = value.get("resource_scale")
        if type(scale) in (int, float) and 0.5 <= scale <= 3.0 and scale != 1.0:
            result["resource_scale"] = scale
        gap = value.get("bubble_gap")
        if (type(gap) is int and BUBBLE_GAP_RANGE[0] <= gap <= BUBBLE_GAP_RANGE[1]
                and gap != BUBBLE_GAP_DEFAULT):
            result["bubble_gap"] = gap
        actions = {}
        entries = value.get("actions")
        for action, entry in (entries.items() if isinstance(entries, dict) else ()):
            if action not in ACTIONS or not isinstance(entry, dict):
                continue
            cleaned = {}
            scale = entry.get("scale")
            if type(scale) in (int, float) and ACTION_SCALE[0] <= scale <= ACTION_SCALE[1]:
                cleaned["scale"] = scale
            for key in ("dx", "dy"):
                number = entry.get(key)
                if type(number) is int and abs(number) <= ACTION_OFFSET:
                    cleaned[key] = number
            baseline = entry.get("baseline")
            if isinstance(baseline, int) and 0 < baseline <= MAX_BASELINE:
                cleaned["baseline"] = baseline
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
            if not entry:
                skins.pop(skin_id, None)
        self._save_tuning()

    def reset_tuning(self, skin_id):
        self._load_tuning()["skins"].pop(skin_id, None)
        self._save_tuning()

    # ------------------------------------------------------------------- scan
    def _scan_error(self, path, error):
        reason = "当前账户无权访问" if isinstance(error, PermissionError) else "无法读取"
        if isinstance(error, PermissionError):
            self.denied.add(path)
        self.scan_errors[path] = reason
        logging.warning("Skipping unreadable companion directory %s: %s", path, error)
        return reason

    def _directories(self, parent):
        try:
            children = sorted(parent.iterdir())
        except FileNotFoundError:
            return
        except OSError as error:
            self._scan_error(parent, error)
            return
        for child in children:
            try:
                if not child.name.startswith(".") and child.is_dir() and not redirected(child):
                    yield child
            except OSError as error:
                self._scan_error(child, error)

    def recovery_folder(self, original):
        """A package copy for this exact ID, used only while the original denies access."""
        path = self.folder / ".recovery" / original.relative_to(self.folder)
        self._check_target(path)
        return path

    def _scan_skin(self, identity, skin):
        try:
            return self._record_from_folder(*identity)
        except OSError as error:
            reason = self._scan_error(skin, error)
            if isinstance(error, PermissionError):
                try:
                    alternate = self.recovery_folder(skin)
                    if alternate.is_dir():
                        return self._record_from_folder(*identity, folder=alternate)
                except (OSError, ValueError) as recovery_error:
                    logging.warning("Skipping unusable recovery copy: %s", recovery_error)
            return SkinRecord("/".join(identity), *identity, skin, problems=[reason])

    def scan(self):
        """Every local skin record, keyed by skin ID. Cached until the next write."""
        if self._records is None:
            records = {}
            self.scan_errors.clear()
            self.denied.clear()
            for game in self._directories(self.folder):
                if not ID_SEGMENT.fullmatch(game.name):
                    continue
                for character in self._directories(game):
                    pet = character / "pet"
                    if not ID_SEGMENT.fullmatch(character.name) or redirected(pet):
                        continue
                    for form in self._directories(pet):
                        for skin in self._directories(form):
                            identity = (game.name, character.name, form.name, skin.name)
                            record = self._scan_skin(identity, skin)
                            records[record.id] = record
            self._records = records
        return self._records

    def _record_from_folder(self, game, character, form, skin, *, folder=None):
        folder = folder or self.skin_folder(game, character, form, skin)
        skin_id = f"{game}/{character}/{form}/{skin}"
        problems = []
        metadata = {}
        for name_ok, label in ((FORM_ID, "form"), (SKIN_ID, "skin")):
            if not name_ok.fullmatch(locals()[label]):
                problems.append(f"目录名不符合资源命名规范：{label} {locals()[label]!r}")
        path = folder / SKIN_FILE
        # Directory access must be checked even when is_file() suppresses access errors.
        children = list(folder.iterdir())
        if any(redirected(child) for child in children):
            return SkinRecord(skin_id, game, character, form, skin, folder, problems=["资源包含重定向路径"])
        if path in children:
            try:
                metadata = read_object(path)
                if metadata.get("schema_version") != SKIN_SCHEMA:
                    raise ValueError("schema_version mismatch")
                identity = metadata.get("identity") or {}
                expected = {"game": game, "character": character, "form": form, "skin": skin}
                if identity != expected:
                    problems.append(f"skin.json 标识与目录不一致：{identity}")
                versions = metadata.get("versions") or {}
                if any(not isinstance(metadata.get(key, {}), dict)
                       for key in ("display", "versions", "form_config", "layout")):
                    raise ValueError("skin.json 字段应为对象")
                promotion_map(metadata.get("form_config", {}).get("promotion_bases", {}))
                for key in ("resource_version", "text_version", "min_app_version"):
                    if versions.get(key) is not None and not is_version(versions[key]):
                        problems.append(f"skin.json 版本字段无效：{key}")
            except PermissionError:
                raise
            except (OSError, ValueError) as error:
                metadata = {}
                problems.append(f"skin.json 无法读取：{error}")
        else:
            problems.append(f"缺少 {SKIN_FILE}")
        record = SkinRecord(skin_id, game, character, form, skin, folder, metadata, problems)
        render = folder / RENDER_DIR
        if render in children and any(redirected(child) for child in render.iterdir()):
            record.problems.append("资源包含重定向路径")
        return record

    def record(self, skin_id):
        game, character, form, skin = skin_id.split("/", 3)
        return self._scan_skin((game, character, form, skin), self.skin_folder(game, character, form, skin))

    # ------------------------------------------------------------ integration
    def cache_ready(self, skin_id):
        """True when the stored render cache matches every stored source."""
        if self._cache_ok is None:
            self._cache_ok = {}
        if skin_id not in self._cache_ok:
            from .pet_cache import valid_cache
            record = self.scan().get(skin_id)
            actions = ()
            if record is not None and not record.problems:
                actions = tuple(action for action in ACTIONS if (record.folder / f"{action}.webm").is_file())
                self._cache_ok[skin_id] = valid_cache(record.folder, actions, allow_cache_only=True)
            else:
                self._cache_ok[skin_id] = False
        return self._cache_ok[skin_id]

    def status(self, record):
        """One-line resource state used by the library table and the audit list."""
        if record.folder in self.scan_errors:
            return self.scan_errors[record.folder]
        if record.problems or self.requires_newer_app(record):
            return "已停用"
        if self.cache_ready(record.id):
            return "缓存就绪"
        if not record.has_sources and not (record.folder / RENDER_DIR).exists():
            return "仅语音与文案" if (record.folder / "interact.wav").is_file() else "缺少素材"
        return "缓存待生成"

    def locate_skin(self, key):
        """Provider for read_skin: return the local folder for a skin ID when usable.

        A local entry only shadows the packaged resources while it is intact and
        its render cache matches its sources; otherwise the packaged copy wins.
        """
        record = self.scan().get(key)
        if record is None or record.problems or not record.folder.is_dir():
            return None
        if self.requires_newer_app(record):
            return None
        if (record.has_sources or (record.folder / RENDER_DIR).exists()) and not self.cache_ready(key):
            return None
        return record.folder

    @staticmethod
    def requires_newer_app(record):
        minimum = record.versions.get("min_app_version")
        return is_version(minimum) and tuple(map(int, minimum.split("."))) > tuple(map(int, __version__.split(".")))

    def declarations(self, engine):
        """Local form declarations for skins no packaged manifest registers."""
        builtin = {(theme.game, theme.id, form): theme for theme in engine.themes.values()
                   for form in theme.pet_skins}
        declarations = []
        for record in self.scan().values():
            key = (record.game, record.character, record.form)
            if self.locate_skin(record.id) is None:
                continue
            declared = key in builtin and record.skin in builtin[key].pet_skins[record.form]["skins"]
            if not declared and not self.cache_ready(record.id):
                continue
            declarations.append((key, record))
        grouped = {}
        for key, record in declarations:
            grouped.setdefault(key, []).append(record)
        result = []
        for (game, character, form), records in sorted(grouped.items()):
            skins = {}
            promotions = {}
            for record in sorted(records, key=lambda item: item.skin):
                layout = record.metadata.get("layout") or {}
                # Early imports predate the package layout. Apply only to the matching
                # rendered asset, below explicit skin metadata and user overrides.
                if record.id == "arknights/amiya/amiya/rippling_moonlight" and not layout.get("special_transform"):
                    try:
                        manifest = json.loads((record.folder / RENDER_DIR / "manifest.json").read_text("utf-8"))
                        if manifest["clips"]["special"]["cache_sha256"] == (
                                "64100522a287dfcf04ff5ae95cc6086fee20481283a6105e63e0636dd13a60d3"):
                            layout = {"special_transform": [1.07, 299, 0], "seat_y": 372, **layout}
                    except (OSError, ValueError, KeyError, TypeError):
                        pass
                entry = {"name": record.outfit}
                display = record.metadata.get("display", {})
                if display.get("character") and display["character"] not in (form, character):
                    entry["character_name"] = display["character"]
                if "related_theme" in display:
                    entry["related_theme"] = display["related_theme"]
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
            theme = builtin.get((game, character, form)) or SimpleNamespace(folder=None, game=game, id=character)
            related = engine.themes.get(character)
            form_name = related.name if related is not None and related.game == game else form
            result.append((theme, form,
                           {"name": form_name, "skins": skins,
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
            if record.folder in self.scan_errors:
                problems.append((skin_id, messages))
                continue
            if (record.has_sources or (record.folder / RENDER_DIR).exists()) and not self.cache_ready(skin_id):
                messages.append("动画缓存缺失或与素材不匹配，已回退内置素材" if skin_id in loaded_skins
                                else "动画缓存缺失或与素材不匹配")
            if skin_id not in loaded_skins and self.status(record) != "仅语音与文案":
                messages.append("资源未被程序加载（缺失、损坏或格式不兼容）")
            if self.requires_newer_app(record):
                messages.append(f"需要 CampusWidgets {record.versions['min_app_version']} 或更新版本")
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
            support = {"base", *definition.get("promotion_bases", {}).values()}
            if skin not in support or not (theme.folder / "pet" / form / skin).is_dir():
                raise ValueError(f"Unknown packaged companion: {skin_id}")
            entry = {}
        layout = {key: entry[key] for key in ("seat_y", "walk_speed", "special_transform")
                  if entry.get(key) is not None}
        return {
            "schema_version": SKIN_SCHEMA,
            "identity": {"game": game, "character": character, "form": form, "skin": skin},
            "display": {"character": definition.get("name", form), "outfit": entry.get("name", skin)},
            "form_config": {"promotion_bases": definition.get("promotion_bases", {}) or {}},
            "layout": layout,
            "versions": {key: value for key, value in (
                ("resource_version", entry.get("resource_version")), ("text_version", entry.get("text_version")),
                ("min_app_version", entry.get("min_app_version", definition.get("min_app_version")))) if value},
        }

    def builtin_folder(self, skin, engine):
        """Packaged folder that declares this skin, which may differ from the thumbnail owner.

        Inherited skins (Amiya's `base_guard` for instance) borrow their preview image
        from the parent skin, so the thumbnail location cannot be trusted here.
        """
        game, character, form, skin_name = skin.id.split("/", 3)
        theme = engine.themes.get(character)
        if theme is not None and theme.game == game:
            own = Path(theme.folder) / "pet" / form / skin_name
            if own.is_dir():
                return own
        return skin.thumbnail.parent

    def migrate_builtin(self, skin, engine, *, overwrite=False):
        """Copy one packaged skin (with its render cache and any sources) into the store."""
        source = self.builtin_folder(skin, engine)
        game, character, form, skin_name = skin.id.split("/", 3)
        theme = engine.themes[character]
        form_root = theme.folder / "pet" / form
        registered = theme.pet_skins[form]["skins"]
        for folder in sorted({path.parent for path in skin.runtime_files() if path.parent.parent == form_root}):
            if folder != source and folder.name not in registered:
                self._migrate_folder(folder, engine, game, character, form, folder.name)
        return self._migrate_folder(source, engine, game, character, form, skin_name, overwrite=overwrite)

    def _migrate_folder(self, source, engine, game, character, form, skin_name, *, overwrite=False):
        target = self.skin_folder(game, character, form, skin_name)
        self._check_target(target)
        if target.exists() and not overwrite:
            return None
        key = f"{game}/{character}/{form}/{skin_name}"
        metadata = self.builtin_skin_metadata(engine, key)
        metadata["origin"] = "builtin_migrated"
        metadata["builtin_version"] = __version__
        metadata["imported_at"] = datetime.now().isoformat(timespec="seconds")
        metadata["has_sources"] = any(source.glob("*.webm"))
        dialogue = source / "dialogue.json"
        if dialogue.is_file():
            metadata["text_sha256"] = file_sha256(dialogue)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = resource_staging(target.parent, f".staging-{skin_name}-")
        try:
            shutil.copytree(source, staging, dirs_exist_ok=True)
            self._prune_unrecognized(staging)
            metadata["source_files"] = sorted(path.name for path in source.iterdir()
                                               if path.is_file() and self.recognized(path))
            atomic_write_json(staging / SKIN_FILE, metadata)
            candidate = SkinRecord(key, game, character, form, skin_name, staging, metadata)
            from .pet_cache import valid_cache
            if not self.verify_copy(candidate, source) or ((staging / RENDER_DIR).is_dir() and not valid_cache(
                    staging, (), allow_cache_only=True)):
                raise ValueError(f"内置素材迁移校验失败：{key}")
            self._install_staged(staging, target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self.invalidate()
        return self.record(key)

    def verify_copy(self, record, source):
        """Check that every copied original byte-matches its packaged source file."""
        for name in sorted(record.metadata.get("source_files") or []):
            origin, copied = Path(source) / name, record.folder / name
            if not origin.is_file() and not copied.is_file():
                continue
            if not origin.is_file() or not copied.is_file() or file_sha256(origin) != file_sha256(copied):
                return False
        return not record.problems

    def pending_builtin(self, skins):
        """Packaged skins that are not yet stored (or whose stored copy is unusable)."""
        local = self.scan()
        result = []
        for skin_id, skin in sorted(skins.items()):
            record = local.get(skin_id)
            prefix = skin_id.rsplit("/", 1)[0] + "/"
            missing_dependency = any(
                (key := prefix + path.parent.name) not in skins and self.locate_skin(key) is None
                for path in (*skin.dialogue_files, *([skin.sound] if skin.sound else [])))
            if record is None or self.locate_skin(skin_id) is None or missing_dependency:
                result.append((skin_id, skin, record))
        return result

    @staticmethod
    def _prune_unrecognized(target):
        """Remove files the packaged stage may carry but the store does not need."""
        for path in sorted(Path(target).rglob("*")):
            relative = path.relative_to(target)
            if path.is_dir():
                continue
            allowed = (SOURCE_SUFFIXES if relative.parent == Path(".") else CACHE_SUFFIXES)
            if path.suffix.lower() not in allowed:
                path.unlink()

    # ----------------------------------------------------------- import flows
    @classmethod
    def detect_pet_root(cls, source):
        source = Path(source)
        if not source.is_dir():
            raise ValueError("请选择一个文件夹")
        candidates = (source / "pet", source)
        for pet in candidates:
            if not pet.is_dir():
                continue
            forms = [child for child in sorted(pet.iterdir())
                     if child.is_dir() and FORM_ID.fullmatch(child.name)]
            if forms and any(cls._skin_dirs(form) for form in forms):
                return pet
        raise ValueError("所选文件夹不符合 pet/<形态>/<服装>/ 结构")

    @staticmethod
    def _skin_dirs(form_dir):
        return [child for child in sorted(form_dir.iterdir())
                if child.is_dir() and SKIN_ID.fullmatch(child.name)]

    @staticmethod
    def recognized(path):
        """True for files the companion engine can actually use."""
        name = path.name
        if name in {"default.png", "interact.wav", "dialogue.json", SKIN_FILE}:
            return True
        return path.suffix.lower() == ".webm" and path.stem in ACTIONS

    @staticmethod
    def derive_identity(source):
        """Read a plausible game/character pair out of a user-selected resource path."""
        source = Path(source).resolve()
        for parent in (source, *source.parents):
            if parent.name == "pet":
                character, game = parent.parent.name, parent.parent.parent.name
            elif parent.parent is not None and (parent / "pet").is_dir():
                character, game = parent.name, parent.parent.name
            else:
                continue
            if ID_SEGMENT.fullmatch(character or ""):
                return (game if ID_SEGMENT.fullmatch(game or "") else "local", character)
        return "local", ""

    def inspect_import(self, source, *, game, character, existing_skins=None):
        """Classify every skin folder under a user-selected pet folder."""
        if not ID_SEGMENT.fullmatch(game or "") or not ID_SEGMENT.fullmatch(character or ""):
            raise ValueError("游戏与角色标识只能由小写字母、数字和下划线组成")
        source = Path(source)
        direct_skin = (source.parent.parent.name == "pet" and FORM_ID.fullmatch(source.parent.name)
                       and SKIN_ID.fullmatch(source.name) and source.is_dir())
        root = source.parent.parent if direct_skin else self.detect_pet_root(source)
        resolved = root.resolve()
        if root.absolute() != resolved:
            raise ValueError("导入来源包含重定向路径")
        store = self.folder.resolve() if self.folder.exists() else None
        if store is not None and (store == resolved or store in resolved.parents
                                  or resolved in store.parents):
            raise ValueError("不能把本地资源库自身作为导入来源")
        items = []
        local = self.scan()
        for form_dir in sorted(root.iterdir()):
            if not form_dir.is_dir() or redirected(form_dir) or not FORM_ID.fullmatch(form_dir.name):
                continue
            if direct_skin and form_dir != source.parent:
                continue
            skin_dirs = self._skin_dirs(form_dir)
            promotion_bases = self.derive_promotion_bases(form_dir, skin_dirs)
            for skin_dir in skin_dirs:
                if direct_skin and skin_dir != source:
                    continue
                item = self._inspect_skin(form_dir, skin_dir, game=game, character=character,
                                          promotion_bases=promotion_bases, local=local,
                                          existing_skins=existing_skins or {})
                items.append(item)
        return items

    def derive_promotion_bases(self, form_dir, skin_dirs):
        declared = {}
        for skin_dir in skin_dirs:
            path = skin_dir / SKIN_FILE
            if redirected(skin_dir) or redirected(path) or not path.is_file():
                continue
            try:
                config = (read_object(path).get("form_config") or {}).get("promotion_bases") or {}
                config = promotion_map(config)
            except (OSError, ValueError, AttributeError):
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
        if redirected(skin_dir) or any(redirected(child) for child in skin_dir.iterdir()):
            item.status = "invalid"
            item.reasons.append("素材目录或文件包含重定向路径")
            return item
        dialogue = skin_dir / "dialogue.json"
        if dialogue.is_file():
            try:
                read_pet_lines(dialogue, strict=True)
            except ValueError as error:
                item.status = "invalid"
                item.reasons.append(f"dialogue.json 无效：{error}")
        known = [path for path in sorted(skin_dir.iterdir()) if path.is_file()
                 and path.name != SKIN_FILE and self.recognized(path)]
        item.unrecognized = [path.name for path in sorted(skin_dir.iterdir())
                             if path.is_file() and not self.recognized(path)]
        for path in known:
            item.files[path.name] = file_sha256(path)
        render = skin_dir / RENDER_DIR
        if render.is_dir():
            if any(redirected(child) for child in render.iterdir()):
                item.status = "invalid"
                item.reasons.append("动画缓存包含重定向路径")
                return item
            item.has_valid_cache = self._cache_matches(skin_dir)
            if not item.has_valid_cache:
                item.reasons.append("render 缓存与源文件不匹配或格式无效，将忽略缓存")
        if not any(name.endswith(".webm") for name in item.files) and not item.has_valid_cache:
            if not ({"interact.wav", "dialogue.json"} & item.files.keys()):
                item.status = "invalid"
                item.reasons.append("没有可识别的动画、语音或文案文件")
        elif not (skin_dir / "default.png").is_file() and not promotion_bases:
            item.status = "invalid"
            item.reasons.append("缺少 default.png")
        skin_meta = {}
        meta_path = skin_dir / SKIN_FILE
        if meta_path.is_file():
            try:
                skin_meta = read_object(meta_path)
                if skin_meta.get("schema_version") != SKIN_SCHEMA:
                    raise ValueError("schema_version 无效")
                identity = {"game": game, "character": character, "form": item.form, "skin": item.skin}
                if skin_meta.get("identity", identity) != identity:
                    raise ValueError("资源标识与导入目标不一致")
                if any(not isinstance(skin_meta.get(key, {}), dict)
                       for key in ("display", "versions", "form_config", "layout")):
                    raise ValueError("skin.json 字段应为对象")
                declared = promotion_map(skin_meta.get("form_config", {}).get("promotion_bases", {}))
                if declared and declared != promotion_bases:
                    raise ValueError("同一形态的升变回退配置不一致")
                if any(not is_version(v) for v in skin_meta.get("versions", {}).values()):
                    raise ValueError("版本字段无效")
            except (OSError, ValueError) as error:
                item.status = "invalid"
                item.reasons.append(f"skin.json 无法读取：{error}")
                return item
        display = skin_meta.get("display") or {}
        item.form_name = display.get("character") or ""
        item.outfit = display.get("outfit") or ""
        if "related_theme" in display:
            item.association["related_theme"] = display["related_theme"]
        item.versions = skin_meta.get("versions") or {}
        item.layout = skin_meta.get("layout") or {}
        minimum = item.versions.get("min_app_version")
        if minimum and tuple(map(int, minimum.split("."))) > tuple(map(int, __version__.split("."))):
            item.status = "invalid"
            item.reasons.append(f"需要 CampusWidgets {minimum} 或更新版本")
        if not item.importable:
            return item
        key = f"{game}/{character}/{item.form}/{item.skin}"
        if self.skin_folder(game, character, item.form, item.skin) in self.scan_errors:
            item.status = "invalid"
            item.reasons.append("原目录不可读，已保留原素材。")
            return item
        if key in local:
            item.existing_id = key
            item.status = "duplicate" if self._import_is_duplicate(item, local[key]) else "update"
        elif key in existing_skins:
            item.existing_id = key
            item.status = "update"
            item.reasons.append("将覆盖内置资源（本地优先）")
        return item

    @staticmethod
    def _cache_matches(skin_dir):
        from .pet_cache import valid_cache
        actions = [action for action in ACTIONS if (skin_dir / f"{action}.webm").is_file()]
        return valid_cache(skin_dir, actions, allow_cache_only=True)

    def _import_is_duplicate(self, item, record):
        if record.problems:
            return False
        existing = {}
        for path in sorted(record.folder.iterdir()):
            if (path.is_file() and path.name != SKIN_FILE and self.recognized(path)
                    and path.suffix.lower() in SOURCE_SUFFIXES):
                existing[path.name] = file_sha256(path)
        if item.layout and item.layout != record.metadata.get("layout", {}):
            return False
        if item.association and item.association != {
                k: record.metadata.get("display", {}).get(k) for k in item.association}:
            return False
        if (item.has_valid_cache or record.has_sources) and not self.cache_ready(record.id):
            return False
        return existing == item.files and not item.removed_files

    def stage_import(self, item):
        """Copy the candidate into a staging folder inside the store for conversion."""
        if not item.importable:
            raise ValueError("该素材未通过导入预览校验")
        target_parent = self.character_folder(item.game, item.character) / "pet" / item.form
        self._check_target(target_parent)
        target_parent.mkdir(parents=True, exist_ok=True)
        staging = resource_staging(target_parent, f".staging-{item.skin}-")
        try:
            for name, expected in item.files.items():
                source = item.source / name
                if redirected(source) or source.resolve().parent != item.source.absolute():
                    raise ValueError("素材路径已改变")
                shutil.copy2(source, staging / name)
                if file_sha256(staging / name) != expected:
                    raise ValueError("素材在预览后已改变，请重新导入")
            render = item.source / RENDER_DIR
            if item.has_valid_cache:
                destination = staging / RENDER_DIR
                destination.mkdir()
                for name in ("manifest.json", *(f"{action}.webp" for action in ACTIONS)):
                    path = render / name
                    if path.is_file():
                        if redirected(path) or path.resolve().parent != render.absolute():
                            raise ValueError("动画缓存路径已改变")
                        shutil.copy2(path, destination / name)
                if not self._cache_matches(staging):
                    raise ValueError("动画缓存在预览后已改变，请重新导入")
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return staging

    def _check_target(self, target):
        root = self.folder.absolute()
        target = target.absolute()
        if not target.is_relative_to(root) or any(redirected(path) for path in (target, *target.parents)
                                                   if path.is_relative_to(root)):
            raise ValueError("资源库目标路径包含重定向")

    def _install_staged(self, staging, target):
        self._check_target(target)
        if target in self.scan_errors:
            raise PermissionError(f"原目录不可读，不能覆盖：{target}")
        install_directory(staging, target)

    def previous_metadata(self, skin_id):
        record = self.scan().get(skin_id)
        return dict(record.metadata) if record is not None else {}

    def finalize_import(self, item, staging, *, pending=False):
        """Swap the staged folder into place after conversion, preserving originals on failure."""
        if not pending and (list(staging.glob("*.webm")) or (staging / RENDER_DIR).exists()) \
                and not self._cache_matches(staging):
            raise ValueError("动画缓存缺失或未通过校验，已保留原有资源")
        target = self.skin_folder(item.game, item.character, item.form, item.skin)
        if pending and target.exists():
            raise ValueError("更新需要先生成动画缓存，已保留原有资源")
        previous = self.previous_metadata(item.key)
        changed_resource = bool(item.existing_id) and self._resource_changes(item)
        changed_text = bool(item.existing_id) and self._text_changed(item, previous)
        metadata = self._build_skin_metadata(item, staging, previous,
                                             changed_resource=changed_resource,
                                             changed_text=changed_text, pending=pending)
        atomic_write_json(staging / SKIN_FILE, metadata)
        self._install_staged(staging, target)
        self.invalidate()
        return self._record_from_folder(item.game, item.character, item.form, item.skin)

    def _build_skin_metadata(self, item, staging, previous_meta, *, changed_resource, changed_text, pending=False):
        versions = dict(previous_meta.get("versions") or {}) if previous_meta else {}
        if not versions:
            versions = dict(item.versions)
        if changed_resource or not versions.get("resource_version"):
            versions["resource_version"] = __version__
        if changed_text or not versions.get("text_version"):
            versions["text_version"] = __version__
        versions.setdefault("min_app_version", __version__)
        versions = {key: value for key, value in versions.items() if value}
        metadata = {
            "schema_version": SKIN_SCHEMA,
            "identity": {"game": item.game, "character": item.character,
                         "form": item.form, "skin": item.skin},
            "display": {**previous_meta.get("display", {}),
                        "character": item.form_name or previous_meta.get("display", {}).get("character") or item.form,
                        "outfit": item.outfit or previous_meta.get("display", {}).get("outfit") or item.skin,
                        **item.association},
            "form_config": {"promotion_bases": item.promotion_bases or {}},
            "layout": {**(previous_meta.get("layout") or {}), **item.layout},
            "versions": versions,
            "cache_pending": bool(pending),
            "origin": "builtin_migrated" if (previous_meta or {}).get("origin") == "builtin_migrated"
                      else "imported",
            "imported_at": datetime.now().isoformat(timespec="seconds"),
            "has_sources": bool(list(staging.glob("*.webm"))),
            "source_files": sorted(item.files),
            "text_sha256": item.files.get("dialogue.json"),
        }
        return metadata

    def set_outfit_name(self, skin_id, name):
        self.set_display(skin_id, {"outfit": name})

    def set_display(self, skin_id, fields):
        record = self.scan().get(skin_id)
        if record is None or record.problems or self.requires_newer_app(record):
            raise ValueError("此资源的清单无法编辑")
        self._check_target(record.folder / SKIN_FILE)
        metadata = dict(record.metadata)
        display = dict(metadata.get("display", {}))
        if "outfit" in fields:
            display["outfit"] = fields["outfit"].strip() or record.skin
        if "character" in fields:
            display["character"] = fields["character"].strip() or record.form
        if "related_theme" in fields:
            related = fields["related_theme"]
            if related == "":
                display.pop("related_theme", None)
            else:
                display["related_theme"] = related
        metadata["display"] = display
        atomic_write_json(record.folder / SKIN_FILE, metadata)
        self.invalidate()

    def _resource_changes(self, item):
        previous_meta = self.previous_metadata(item.key)
        previous_files = {name for name in (previous_meta.get("source_files") or [])
                          if name not in {SKIN_FILE, "dialogue.json"}}
        current = {name for name in item.files if name != "dialogue.json"}
        if previous_files != current:
            return True
        record = self.scan().get(item.key)
        folder = record.folder if record is not None and record.folder.is_dir() else None
        if folder is None:
            return True
        for name in current:
            path = folder / name
            if not path.is_file() or file_sha256(path) != item.files[name]:
                return True
        return False

    def _text_changed(self, item, previous_meta):
        current_hash = item.files.get("dialogue.json")
        previous_hash = previous_meta.get("text_sha256")
        if previous_hash is None:
            record = self.scan().get(item.key)
            stored = record.folder / "dialogue.json" if record is not None else None
            if stored is not None and stored.is_file():
                previous_hash = file_sha256(stored)
        return previous_hash != current_hash

    # ----------------------------------------------------------------- export
    def export_skin(self, record, destination):
        """Copy a skin folder (originals plus clearly labelled cache) to a user directory."""
        target_root = Path(destination) / record.game / record.character / "pet" / record.form
        target = target_root / record.skin
        if target.exists():
            raise ValueError(f"目标目录已存在：{target}")
        if target.resolve().is_relative_to(self.folder.resolve()):
            raise ValueError("请把备份导出到资源库以外的目录")
        self._check_target(record.folder)
        files = tuple(record.folder.rglob("*"))
        if any(redirected(path) for path in files):
            raise ValueError("素材包含重定向路径，无法安全导出")
        target_root.mkdir(parents=True, exist_ok=True)
        metadata = dict(record.metadata)
        metadata.setdefault("schema_version", SKIN_SCHEMA)
        metadata["identity"] = {"game": record.game, "character": record.character,
                                "form": record.form, "skin": record.skin}
        metadata.setdefault("display", {"character": record.form_name, "outfit": record.outfit})
        originals = sorted(path.name for path in record.folder.iterdir()
                           if path.is_file() and path.name != SKIN_FILE and self.recognized(path))
        render = record.folder / RENDER_DIR
        regenerable = all((record.folder / f"{clip.stem}.webm").is_file() for clip in render.glob("*.webp"))
        metadata["export"] = {
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "originals": originals,
            "render_cache": ["render/"] if render.is_dir() else [],
            "render_cache_regenerable": regenerable,
        }
        staging = resource_staging(target_root, ".export-")
        try:
            for name in originals:
                shutil.copy2(record.folder / name, staging / name)
            if render.is_dir():
                (staging / RENDER_DIR).mkdir()
                for name in ("manifest.json", *(f"{action}.webp" for action in ACTIONS)):
                    if (render / name).is_file():
                        shutil.copy2(render / name, staging / RENDER_DIR / name)
            atomic_write_json(staging / SKIN_FILE, metadata)
            staging.rename(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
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
        self._check_target(record.folder)
        if self.skin_folder(*skin_id.split("/")) in self.scan_errors:
            raise PermissionError("原目录不可读，已保留素材与微调。")
        shutil.rmtree(record.folder)
        self.reset_tuning(skin_id)
        self.invalidate()
        self._prune_empty(record.folder.parent)
        return True

    def _prune_empty(self, folder):
        """Remove directories left empty by a deletion, stopping at the store root."""
        while folder != self.folder and folder.is_dir():
            try:
                next(folder.iterdir())
            except StopIteration:
                folder.rmdir()
            except OSError:
                return
            else:
                return
            folder = folder.parent

    # ------------------------------------------------------------------ cache
    def _mark_cache(self, skin_id, *, pending):
        """Keep the install state recorded in skin.json in step with the cache on disk."""
        record = self.scan().get(skin_id)
        if record is None or not record.metadata.get("identity"):
            return
        atomic_write_json(record.folder / SKIN_FILE, {**record.metadata, "cache_pending": pending})
        self.invalidate()

    def clean_cache(self, skin_id):
        from .pet_cache import clean_cache
        record = self.scan().get(skin_id)
        if record is None:
            return 0
        render = record.folder / RENDER_DIR
        if render.is_dir() and any(not (record.folder / f"{clip.stem}.webm").is_file()
                                   for clip in render.glob("*.webp")):
            raise ValueError("缓存包含原始动画缺失的动作，保留唯一可播放副本")
        self._check_target(render)
        freed = clean_cache(record.folder)
        self._mark_cache(skin_id, pending=bool(record.has_sources) and freed > 0)
        self.invalidate()
        return freed

    def rebuild_cache(self, skin_id, ffmpeg, **kwargs):
        """Regenerate one local skin's render cache from its own sources."""
        from .pet_cache import build_skin
        record = self.scan().get(skin_id)
        if record is None or record.problems or self.requires_newer_app(record):
            raise ValueError("本地资源不存在或已删除")
        manifest = build_skin(record.folder, ffmpeg, **kwargs)
        self.finish_rebuild(skin_id)
        return manifest

    def finish_rebuild(self, skin_id):
        self.invalidate()
        if not self.cache_ready(skin_id):
            raise ValueError("重建后的动画缓存未通过校验")
        self._mark_cache(skin_id, pending=False)

    def space(self):
        """Total bytes held by the local companion library."""
        return sum(record.disk_usage() for record in self.scan().values())

    def integrity(self, skin_id):
        """Verify a local skin's files; returns a list of problems (empty = intact)."""
        record = self.scan().get(skin_id)
        if record is None or not record.folder.is_dir():
            return ["资源不存在"]
        problems = []
        if record.has_sources and not (record.folder / "default.png").is_file():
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
        elif record.has_sources:
            problems.append("缺少 render/manifest.json")
        return problems
