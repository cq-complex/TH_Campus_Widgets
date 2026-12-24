"""Local companion resource library: import, update, inheritance, tuning, cache, export."""

import json
from pathlib import Path
from shutil import copytree
from shutil import rmtree
from tempfile import TemporaryDirectory, mkdtemp
from types import SimpleNamespace
from unittest import main, TestCase
from unittest.mock import patch

from campuswidgets import __version__, pet_cache
from campuswidgets.pet_assets import pet_skins
from campuswidgets.pet_store import PetStore, atomic_write_json, file_sha256
from campuswidgets.theme_engine import ENGINE

TEXT = {"schema_version": 1, "lines": {"interact": ["内置文案。"]}}
TEXT_ALT = {"schema_version": 1, "lines": {"interact": ["本地改写文案。"]}}
OLD = {"resource_version": "0.20.0", "text_version": "0.20.0", "min_app_version": "0.20.0"}


def write_cache(folder, actions, *, size=(80, 80), anchor=(40, 72), ratio=2):
    render = folder / "render"
    render.mkdir(exist_ok=True)
    clips = {}
    for action in actions:
        source, cache = folder / f"{action}.webm", render / f"{action}.webp"
        cache.write_bytes(source.read_bytes() + b"|cache")
        clips[action] = {"source_sha256": file_sha256(source), "cache_sha256": file_sha256(cache)}
    payload = {"schema_version": 1, "size": list(size), "anchor": list(anchor),
               "pixel_ratio": ratio, "clips": clips}
    atomic_write_json(render / "manifest.json", payload)
    return payload


def write_skin(folder, *, actions=("relax", "sit"), size=(80, 80), anchor=(40, 72), ratio=2,
               sound=True, text=None, cache=True):
    """Write one skin folder whose render cache hashes match its sources."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "default.png").write_bytes(f"png-{folder.name}".encode())
    for action in actions:
        (folder / f"{action}.webm").write_bytes(f"{folder.name}:{action}".encode())
    if sound:
        (folder / "interact.wav").write_bytes(f"wav-{folder.name}".encode())
    if text is not None:
        atomic_write_json(folder / "dialogue.json", text)
    if cache:
        write_cache(folder, actions, size=size, anchor=anchor, ratio=ratio)
    return folder


def fake_engine(themes=None):
    return SimpleNamespace(themes=dict(themes or {}))


class StoreTestCase(TestCase):
    def setUp(self):
        self.directories = []

    def tearDown(self):
        for folder in self.directories:
            rmtree(folder, ignore_errors=True)

    def temp(self):
        folder = Path(mkdtemp(prefix="cw-pet-store-"))
        self.directories.append(str(folder))
        return folder

    def import_items(self, store, root, *, game="local", character="cat", existing=None):
        items = store.inspect_import(root, game=game, character=character, existing_skins=existing or {})
        records = []
        for item in items:
            self.assertTrue(item.importable, f"{item.skin}: {item.reasons}")
            records.append(store.finalize_import(item, store.stage_import(item)))
        return items, records


class PermissionTests(StoreTestCase):
    def test_unreadable_resource_is_isolated_and_retryable(self):
        source = self.temp() / "local" / "cat"
        for skin in ("base", "outfit"):
            write_skin(source / "pet" / "form" / skin)
        store = PetStore(self.temp() / "pets")
        _, (base, other) = self.import_items(store, source)
        original = Path.iterdir
        for blocked in (base.folder, base.folder / "render", base.folder.parent,
                        base.folder.parents[1], base.folder.parents[3], store.folder):
            def restricted(path):
                if path == blocked:
                    raise PermissionError(13, "Access denied", str(path))
                return original(path)
            store.invalidate()
            with patch.object(Path, "iterdir", restricted), self.assertLogs(level="WARNING"):
                skins = store.load_skins(fake_engine())
                self.assertNotIn(base.id, skins, str(blocked))
                self.assertTrue(store.scan_errors)
                if blocked in (base.folder, base.folder / "render"):
                    self.assertIn(other.id, skins)
                    self.assertIsNone(store.locate_skin(base.id))
                    self.assertIn("无权", store.status(store.scan()[base.id]))
                    self.assertTrue(store.audit(skins))
                    with self.assertRaises(PermissionError):
                        store.delete_skin(base.id)
                    self.assertFalse(store.inspect_import(source, game="local", character="cat")[0].importable)
            store.invalidate()
            self.assertIn(base.id, store.load_skins(fake_engine()))
            self.assertFalse(store.scan_errors)

    def test_windows_install_directories_do_not_request_owner_only_acl(self):
        from campuswidgets.pet_store import resource_staging
        folder = self.temp()
        import os
        if os.name != "nt":
            self.skipTest("Windows directory creation modes")
        with patch.object(Path, "mkdir") as mkdir:
            resource_staging(folder, ".staging-")
            mkdir.assert_called_once_with(mode=0o777)


class ImportTests(StoreTestCase):
    def test_detect_root_identity_and_classification(self):
        root = self.temp() / "local" / "cat"
        pet = root / "pet"
        write_skin(pet / "form" / "base")
        write_skin(pet / "form" / "outfit", actions=("relax",), sound=False, text=TEXT_ALT)
        (pet / "form" / "broken").mkdir(parents=True)
        (pet / "form" / "Bad Name").mkdir()
        (pet / "form" / "base" / "readme.txt").write_text("notes", encoding="utf-8")
        store = PetStore(self.temp() / "pets")
        self.assertEqual(PetStore.detect_pet_root(root), pet)
        self.assertEqual(PetStore.detect_pet_root(pet), pet)
        self.assertEqual(store.derive_identity(root), ("local", "cat"))
        items = store.inspect_import(root, game="local", character="cat")
        self.assertEqual([item.skin for item in items], ["base", "broken", "outfit"])
        self.assertEqual([item.status for item in items], ["new", "invalid", "new"])
        self.assertEqual(items[1].reasons, ["没有可识别的动画、语音或文案文件"])
        self.assertEqual(items[0].unrecognized, ["readme.txt"])
        self.assertEqual(items[0].label, "form · base")
        self.assertEqual(items[1].label, "form · broken")
        self.assertEqual(items[2].files["dialogue.json"],
                         file_sha256(pet / "form" / "outfit" / "dialogue.json"))
        with self.assertRaisesRegex(ValueError, "小写字母"):
            store.inspect_import(root, game="Local Game", character="cat")
        empty = self.temp() / "empty"
        empty.mkdir()
        with self.assertRaisesRegex(ValueError, "pet/"):
            PetStore.detect_pet_root(empty)

    def test_import_stores_originals_and_labels_cache_separately(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base", text=TEXT)
        (pet / "form" / "base" / "escape.py").write_text("raise SystemExit", encoding="utf-8")
        (pet / "form" / "base" / "payload.json").write_text('{"a": 1}', encoding="utf-8")
        before = {path.name: file_sha256(path) for path in (pet / "form" / "base").iterdir() if path.is_file()}
        store = PetStore(self.temp() / "pets")
        items, records = self.import_items(store, pet)
        record = records[0]
        self.assertEqual(record.id, "local/cat/form/base")
        self.assertEqual(record.problems, [])
        self.assertEqual(store.status(record), "缓存就绪")
        self.assertEqual(record.metadata["identity"], {"game": "local", "character": "cat",
                                                       "form": "form", "skin": "base"})
        self.assertEqual(record.metadata["versions"], {"resource_version": __version__,
                                                       "text_version": __version__,
                                                       "min_app_version": __version__})
        self.assertFalse(record.metadata["cache_pending"])
        self.assertEqual(record.metadata["origin"], "imported")
        self.assertEqual(sorted(path.name for path in record.folder.iterdir()),
                         ["default.png", "dialogue.json", "interact.wav", "relax.webm", "render",
                          "sit.webm", "skin.json"])
        self.assertTrue((record.folder / "render" / "manifest.json").is_file())
        self.assertEqual(store.space(), record.disk_usage())
        self.assertGreater(store.space(), sum(path.stat().st_size for path in record.folder.iterdir()
                                              if path.is_file()))
        self.assertEqual({path.name: file_sha256(path) for path in (pet / "form" / "base").iterdir()
                          if path.is_file()}, before)
        self.assertEqual(items[0].unrecognized, ["escape.py", "payload.json"])
        self.assertEqual(sorted(record.metadata["source_files"]), sorted(items[0].files))

    def test_repeated_import_is_duplicate_and_bumps_no_version(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base", text=TEXT)
        store = PetStore(self.temp() / "pets")
        key = "local/cat/form/base"
        self.import_items(store, pet)
        record = store.record(key)
        atomic_write_json(record.folder / "skin.json", {**record.metadata, "versions": dict(OLD)})
        store.invalidate()
        items = store.inspect_import(pet, game="local", character="cat")
        self.assertEqual([(item.status, item.existing_id) for item in items], [("duplicate", key)])
        self.import_items(store, pet)
        reloaded = store.record(key)
        self.assertEqual(reloaded.metadata["versions"], dict(OLD))
        self.assertEqual(reloaded.metadata["text_sha256"], file_sha256(pet / "form" / "base" / "dialogue.json"))
        self.assertEqual(store.status(reloaded), "缓存就绪")

    def test_media_and_text_changes_version_separately(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base", text=TEXT)
        store = PetStore(self.temp() / "pets")
        key = "local/cat/form/base"
        self.import_items(store, pet)
        record = store.record(key)
        atomic_write_json(record.folder / "skin.json", {**record.metadata, "versions": dict(OLD)})
        store.invalidate()

        (pet / "form" / "base" / "dialogue.json").write_text(json.dumps(TEXT_ALT, ensure_ascii=False),
                                                             encoding="utf-8")
        items = self.import_items(store, pet)[0]
        self.assertEqual([item.status for item in items], ["update"])
        self.assertEqual(store.record(key).metadata["versions"],
                         {**OLD, "text_version": __version__})
        self.assertEqual(store.load_skins(fake_engine())[key].line("interact"), "本地改写文案。")

        (pet / "form" / "base" / "relax.webm").write_bytes(b"a different animation")
        write_cache(pet / "form" / "base", ("relax", "sit"))
        items = self.import_items(store, pet)[0]
        self.assertEqual(items[0].status, "update")
        self.assertEqual(store.record(key).metadata["versions"],
                         {**OLD, "resource_version": __version__, "text_version": __version__})
        self.assertEqual(store.tuning(key), {})

    def test_failed_finalize_preserves_the_previous_record(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base", text=TEXT)
        store = PetStore(self.temp() / "pets")
        key = "local/cat/form/base"
        self.import_items(store, pet)
        (pet / "form" / "base" / "render" / "sit.webp").write_bytes(b"corrupted on the way")
        item = store.inspect_import(pet, game="local", character="cat")[0]
        self.assertFalse(item.has_valid_cache)
        staging = store.stage_import(item)
        with self.assertRaisesRegex(ValueError, "动画缓存缺失"):
            store.finalize_import(item, staging)
        self.assertEqual(store.status(store.record(key)), "缓存就绪")
        self.assertEqual(store.locate_skin(key), store.record(key).folder)
        self.assertEqual(store.record(key).metadata["versions"],
                         {"resource_version": __version__, "text_version": __version__,
                          "min_app_version": __version__})

    def test_the_library_cannot_import_from_itself(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        store = PetStore(self.temp() / "pets")
        self.import_items(store, pet)
        with self.assertRaisesRegex(ValueError, "本地资源库"):
            store.inspect_import(store.folder, game="local", character="cat")
        with self.assertRaisesRegex(ValueError, "本地资源库"):
            store.inspect_import(store.folder / "local" / "cat" / "pet", game="local", character="cat")


class CacheTests(StoreTestCase):
    def test_failed_worker_only_cleans_staged_updates(self):
        from campuswidgets.pet_resources_dialog import PetResourcesDialog

        root = self.temp()
        installed = write_skin(root / "installed")
        staged = write_skin(root / "staged")
        dialog = SimpleNamespace(done_jobs=0, progress=SimpleNamespace(setValue=lambda value: None),
                                 failures=[], jobs={"installed": (None, installed),
                                                    "staged": (object(), staged)})
        PetResourcesDialog.on_completion(dialog, "installed", False, "conversion failed")
        PetResourcesDialog.on_completion(dialog, "staged", False, "conversion failed")
        self.assertTrue((installed / "relax.webm").is_file())
        self.assertFalse(staged.exists())
        self.assertEqual(len(dialog.failures), 2)

    def test_broken_cache_is_rejected_then_rebuilt(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        (pet / "form" / "base" / "render" / "relax.webp").write_bytes(b"stale")
        store = PetStore(self.temp() / "pets")
        item = store.inspect_import(pet, game="local", character="cat")[0]
        self.assertEqual(item.status, "new")
        self.assertFalse(item.has_valid_cache)
        self.assertIn("render 缓存与源文件不匹配", " ".join(item.reasons))
        staging = store.stage_import(item)
        self.assertFalse((staging / "render").exists())
        with self.assertRaisesRegex(ValueError, "动画缓存缺失"):
            store.finalize_import(item, staging)
        self.assertEqual(store.scan(), {})

        record = store.finalize_import(item, store.stage_import(item), pending=True)
        self.assertEqual(store.status(record), "缓存待生成")
        self.assertTrue(record.metadata["cache_pending"])
        self.assertIsNone(store.locate_skin(record.id))
        self.assertEqual([skin_id for skin_id, _ in store.audit({})], [record.id])
        self.assertIn("资源未被程序加载", " ".join(dict(store.audit({}))[record.id]))

        def rebuild(folder, ffmpeg, **kwargs):
            write_cache(folder, ("relax", "sit"))
            return json.loads((folder / "render" / "manifest.json").read_text(encoding="utf-8"))

        original, pet_cache.build_skin = pet_cache.build_skin, rebuild
        try:
            manifest = store.rebuild_cache(record.id, "ffmpeg-not-installed")
        finally:
            pet_cache.build_skin = original
        self.assertEqual(sorted(manifest["clips"]), ["relax", "sit"])
        self.assertEqual(store.status(store.record(record.id)), "缓存就绪")
        self.assertFalse(store.record(record.id).metadata["cache_pending"])
        self.assertEqual(store.audit(store.load_skins(fake_engine())), [])
        self.assertEqual(store.locate_skin(record.id), store.record(record.id).folder)

        freed = store.clean_cache(record.id)
        self.assertGreater(freed, 0)
        self.assertEqual(store.status(store.record(record.id)), "缓存待生成")
        self.assertFalse((store.record(record.id).folder / "render").exists())
        self.assertTrue((store.record(record.id).folder / "relax.webm").is_file())

    def test_pending_import_without_ffmpeg_falls_back_to_packaged(self):
        key = "arknights/exusiai/exusiai_the_new_covenant/base"
        packaged = pet_skins(ENGINE, strict=True)[key]
        pet = self.temp() / "exusiai" / "pet"
        write_skin(pet / "exusiai_the_new_covenant" / "base", actions=tuple(packaged.clips),
                   sound=False, text=TEXT_ALT, cache=False)
        store = PetStore(self.temp() / "pets")
        existing = pet_skins(ENGINE)
        item = store.inspect_import(pet, game="arknights", character="exusiai",
                                    existing_skins=existing)[0]
        self.assertEqual(item.status, "update")
        self.assertFalse(item.has_valid_cache)
        self.assertIn("将覆盖内置资源", " ".join(item.reasons))
        record = store.finalize_import(item, store.stage_import(item), pending=True)
        self.assertEqual(store.status(record), "缓存待生成")
        self.assertTrue(record.metadata["cache_pending"])
        loaded = store.load_skins(ENGINE)
        self.assertEqual(loaded[key].clips, packaged.clips)
        self.assertEqual(loaded[key].size, packaged.size)
        self.assertEqual(loaded[key].thumbnail, packaged.thumbnail)
        self.assertIn("动画缓存缺失或与素材不匹配", " ".join(store.audit(loaded)[0][1]))

    def test_identical_resources_reuse_the_existing_cache(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        store = PetStore(self.temp() / "pets")
        record = self.import_items(store, pet)[1][0]
        self.assertTrue(pet_cache.valid_cache(record.folder, ("relax", "sit")))
        self.assertEqual(pet_cache.plan_actions(record.folder).actions, ("relax", "sit"))
        manifest = pet_cache.build_skin(record.folder, "ffmpeg-not-installed", reuse_cache=True)
        self.assertEqual(sorted(manifest["clips"]), ["relax", "sit"])
        self.assertEqual(sorted(pet_cache.plan_actions(record.folder / "nowhere").actions), [])


class LocalSkinTests(StoreTestCase):
    def test_lappland_pending_skin_can_be_renamed_rebuilt_and_reimported(self):
        form = self.temp() / "pet" / "lappland"
        voice = form / "base"
        voice.mkdir(parents=True)
        (voice / "interact.wav").write_bytes(b"same form voice")
        atomic_write_json(voice / "dialogue.json", TEXT)
        skin = write_skin(form / "refined_horrormare", sound=False, cache=False)
        store = PetStore(self.temp() / "pets")
        base, = store.inspect_import(voice, game="arknights", character="lappland")
        store.finalize_import(base, store.stage_import(base))
        item, = store.inspect_import(skin, game="arknights", character="lappland")
        record = store.finalize_import(item, store.stage_import(item), pending=True)
        self.assertIn(record.id, store.scan())
        self.assertNotIn(record.id, store.load_skins(ENGINE))
        store.set_outfit_name(record.id, "典雅噩兆")
        (record.folder / "render").mkdir()
        store = PetStore(store.folder)
        self.assertFalse(store.record(record.id).problems)
        item, = store.inspect_import(skin, game="arknights", character="lappland")
        self.assertEqual(item.status, "update")
        with patch.object(pet_cache, "build_skin", side_effect=lambda folder, *_args, **_kw:
                          write_cache(folder, ("relax", "sit"))):
            store.rebuild_cache(record.id, "ffmpeg-not-installed")
        loaded = store.load_skins(ENGINE)[record.id]
        self.assertEqual(loaded.outfit, "典雅噩兆")
        self.assertIn("拉普兰德", loaded.name)
        self.assertEqual(loaded.sound, store.record(base.key).folder / "interact.wav")
        self.assertFalse(store.record(record.id).metadata["cache_pending"])
        self.assertEqual(store.inspect_import(skin, game="arknights", character="lappland")[0].status, "duplicate")
        store.set_display(record.id, {"character": "拉普兰德 · 自定义形态", "related_theme": "texas"})
        store.set_tuning(record.id, {"resource_scale": 1.65, "bubble_gap": -16})
        reloaded = PetStore(store.folder).load_skins(ENGINE)[record.id]
        self.assertEqual((reloaded.name, reloaded.theme_id, reloaded.resource_scale),
                         ("拉普兰德 · 自定义形态", "texas", 1.65))
        self.assertEqual(reloaded.sound, loaded.sound)
        self.assertEqual(reloaded.bubble_gap, -16)
        self.assertEqual(reloaded.native_sizes, loaded.native_sizes)

    def test_voice_only_base_supports_an_imported_skin_in_an_existing_form(self):
        pet = self.temp() / "pet"
        form = pet / "exusiai_the_new_covenant"
        voice = form / "base"
        voice.mkdir(parents=True)
        (voice / "interact.wav").write_bytes(b"same form voice")
        atomic_write_json(voice / "dialogue.json", TEXT)
        write_skin(form / "new_outfit", actions=("relax",), sound=False, text=TEXT_ALT)
        store = PetStore(self.temp() / "pets")
        self.import_items(store, pet, game="arknights", character="exusiai", existing=pet_skins(ENGINE))
        key = "arknights/exusiai/exusiai_the_new_covenant"
        inherited = store.load_skins(ENGINE)[key + "/new_outfit"]
        self.assertEqual(inherited.sound, store.record(key + "/base").folder / "interact.wav")
        self.assertEqual(inherited.lines["interact"], tuple(TEXT["lines"]["interact"]))

    def test_packaged_migration_retains_non_selectable_voice_dependencies(self):
        from build_windows import stage_runtime_themes
        from campuswidgets.theme_engine import ThemeEngine

        packaged = self.temp() / "themes"
        stage_runtime_themes(Path(__file__).resolve().parents[1] / "themes", packaged)
        self.assertFalse(list(packaged.glob("*/*/pet")))
        engine = ThemeEngine(Path(__file__).resolve().parents[1] / "themes")
        store = PetStore(self.temp() / "pets")
        # Reproduce the previous cache-only package, without development WebMs.
        from shutil import copy2
        for skin in pet_skins(engine).values():
            for source in skin.runtime_files():
                target = packaged / source.relative_to(Path(__file__).resolve().parents[1] / "themes")
                target.parent.mkdir(parents=True, exist_ok=True)
                copy2(source, target)
        engine = ThemeEngine(packaged)
        before = pet_skins(engine)
        self.assertTrue(before)
        for skin in before.values():
            store.migrate_builtin(skin, engine)
        self.assertFalse(store.pending_builtin(before))
        media_free = self.temp() / "themes"
        copytree(packaged, media_free, ignore=lambda _folder, names: {"pet"}.intersection(names))
        after = PetStore(store.folder).load_skins(ThemeEngine(media_free))
        self.assertEqual(before.keys(), after.keys())
        for key, skin in before.items():
            recovered = after[key]
            self.assertEqual(recovered.lines, skin.lines)
            self.assertEqual(recovered.sound.read_bytes(), skin.sound.read_bytes())
            self.assertEqual(recovered.clips.keys(), skin.clips.keys())
            self.assertTrue(all(path.is_relative_to(store.folder) for path in recovered.runtime_files()))
        key = "arknights/amiya/amiya/base"
        with self.assertRaisesRegex(ValueError, "唯一可播放副本"):
            store.clean_cache(key)
        self.assertTrue(store.cache_ready(key))

    def test_local_skin_shadows_packaged_and_falls_back_when_stale(self):
        key = "arknights/exusiai/exusiai_the_new_covenant/base"
        packaged = pet_skins(ENGINE, strict=True)[key]
        pet = self.temp() / "exusiai" / "pet" / "exusiai_the_new_covenant"
        write_skin(pet / "base", actions=tuple(packaged.clips), sound=False, text=TEXT_ALT)
        for action in packaged.clips:
            (pet / "base" / f"{action}.webm").write_bytes(f"local {action}".encode())
        write_cache(pet / "base", tuple(packaged.clips))
        store = PetStore(self.temp() / "pets")
        self.import_items(store, pet.parent, game="arknights", character="exusiai",
                          existing=pet_skins(ENGINE))
        with self.assertLogs(level="WARNING"):
            loaded = store.load_skins(ENGINE)
        self.assertEqual(loaded[key].line("interact"), "本地改写文案。")
        self.assertTrue(str(loaded[key].clips["relax"]).startswith(str(store.folder)))
        self.assertEqual(sorted(loaded[key].clips), sorted(packaged.clips))
        self.assertIn(loaded[key].thumbnail, list(store.folder.rglob("default.png")))
        self.assertEqual(store.audit(loaded), [])

        (store.record(key).folder / "relax.webm").write_bytes(b"changed after the cache was built")
        store.invalidate()
        self.assertEqual(store.status(store.record(key)), "缓存待生成")
        loaded = store.load_skins(ENGINE)
        self.assertEqual(loaded[key].clips["relax"], packaged.clips["relax"])
        self.assertEqual(loaded[key].thumbnail, packaged.thumbnail)
        self.assertEqual(loaded[key].size, packaged.size)
        self.assertIn("动画缓存缺失或与素材不匹配", " ".join(store.audit(loaded)[0][1]))

    def test_library_registers_a_local_only_character(self):
        pet = self.temp() / "cat" / "pet" / "form"
        write_skin(pet / "base", text=TEXT)
        write_skin(pet / "base_guard", actions=("relax",))
        write_skin(pet / "guard__outfit", actions=("sit",), sound=False)
        store = PetStore(self.temp() / "pets")
        items = store.inspect_import(pet.parent, game="local", character="cat")
        self.assertEqual(items[0].promotion_bases, {"guard": "base_guard"})
        self.import_items(store, pet.parent)
        declarations = store.declarations(fake_engine())
        self.assertEqual([(theme.game, theme.id, form) for theme, form, _ in declarations],
                         [("local", "cat", "form")])
        self.assertEqual(declarations[0][2]["promotion_bases"], {"guard": "base_guard"})
        skins = store.load_skins(fake_engine())
        self.assertEqual(sorted(skins), ["local/cat/form/base", "local/cat/form/base_guard",
                                         "local/cat/form/guard__outfit"])
        outfit = skins["local/cat/form/guard__outfit"]
        self.assertEqual({action: path.parents[1].name for action, path in outfit.clips.items()},
                         {"sit": "guard__outfit", "relax": "base_guard"})
        self.assertEqual(outfit.sound.parent.name, "base_guard")
        self.assertEqual(outfit.line("interact"), "内置文案。")
        self.assertEqual(outfit.label, "form · guard__outfit")
        self.assertEqual(store.dependents("local/cat/form/base"),
                         [store.record("local/cat/form/base_guard"),
                          store.record("local/cat/form/guard__outfit")])
        self.assertEqual([record.skin for record in store.dependents("local/cat/form/base_guard")],
                         ["guard__outfit"])
        self.assertEqual(store.integrity(outfit.id), [])
        self.assertEqual(store.status(store.record(outfit.id)), "缓存就绪")

    def test_two_local_forms_of_one_character_both_load(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form_a" / "base")
        write_skin(pet / "form_b" / "base", actions=("move",))
        store = PetStore(self.temp() / "pets")
        self.import_items(store, pet)
        with self.assertLogs(level="WARNING"):
            skins = store.load_skins(fake_engine())
        self.assertEqual(sorted(skins), ["local/cat/form_a/base", "local/cat/form_b/base"])
        self.assertEqual(sorted(skins["local/cat/form_b/base"].clips), ["move"])

    def test_packaged_skin_migration_copies_its_own_folder(self):
        skins = pet_skins(ENGINE, strict=True)
        store = PetStore(self.temp() / "pets")
        guard = skins["arknights/amiya/amiya/base_guard"]
        source = store.builtin_folder(guard, ENGINE)
        self.assertEqual(source.name, "base_guard")
        self.assertEqual(sorted(path.name for path in source.iterdir()), ["dialogue.json", "interact.wav"])
        record = store.migrate_builtin(guard, ENGINE)
        self.assertEqual(store.status(record), "仅语音与文案")
        self.assertEqual(record.problems, [])
        self.assertEqual(record.metadata["origin"], "builtin_migrated")
        self.assertFalse(record.metadata["has_sources"])
        self.assertEqual(record.metadata["versions"]["text_version"], "0.22.2")
        self.assertEqual(record.metadata["source_files"], ["dialogue.json", "interact.wav"])
        self.assertTrue(store.verify_copy(record, source))
        self.assertEqual(store.integrity(record.id), [])
        self.assertIsNone(store.migrate_builtin(guard, ENGINE))
        self.assertEqual(store.migrate_builtin(guard, ENGINE, overwrite=True).id, record.id)
        loaded = store.load_skins(ENGINE)
        self.assertEqual(loaded[guard.id].sound, record.folder / "interact.wav")
        self.assertEqual(loaded[guard.id].clips["relax"], guard.clips["relax"])
        self.assertEqual(loaded[guard.id].line("interact"), guard.line("interact"))
        self.assertEqual(store.pending_builtin(skins)[0][0], "arknights/amiya/amiya/base")
        with self.assertRaisesRegex(ValueError, "Unknown packaged companion"):
            store.builtin_skin_metadata(ENGINE, "arknights/amiya/amiya/nope")


class TuningTests(StoreTestCase):
    def test_tuning_lives_outside_resources_and_survives_updates(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        store = PetStore(self.temp() / "pets")
        key = "local/cat/form/base"
        self.import_items(store, pet)
        self.assertEqual(store.tuning(key), {})
        store.set_tuning(key, {"walk_speed": 120, "facing": -1, "actions": {
            "sit": {"scale": 1.4, "dx": -30, "dy": 40, "baseline": 60},
            "relax": {"baseline": 40, "scale": 9},
            "bogus": {"scale": 1.2}, "sleep": "no"}})
        self.assertEqual(store.tuning(key), {
            "walk_speed": 120, "facing": -1,
            "actions": {"sit": {"scale": 1.4, "dx": -30, "dy": 40, "baseline": 60},
                        "relax": {"baseline": 40}}})
        tuning_file = store.folder / "tuning.json"
        self.assertTrue(tuning_file.is_file())
        self.assertEqual(json.loads(tuning_file.read_text(encoding="utf-8"))["schema_version"], 1)
        self.assertFalse((store.record(key).folder / "tuning.json").exists())
        self.assertEqual(store.record(key).metadata["versions"], {"resource_version": __version__,
                                                                  "text_version": __version__,
                                                                  "min_app_version": __version__})

        skin = store.load_skins(fake_engine())[key]
        self.assertEqual((skin.walk_speed, skin.facing), (120, -1))
        self.assertEqual(skin.baselines, {"sit": skin.frames["sit"][1] + 84,
                                          "relax": skin.frames["relax"][1] + 40})

        (pet / "form" / "base" / "sit.webm").write_bytes(b"a new sit animation")
        write_cache(pet / "form" / "base", ("relax", "sit"))
        self.import_items(store, pet)
        self.assertEqual(store.tuning(key)["actions"]["sit"], {"scale": 1.4, "dx": -30, "dy": 40,
                                                               "baseline": 60})
        self.assertEqual(store.load_skins(fake_engine())[key].baselines["sit"],
                         store.load_skins(fake_engine())[key].frames["sit"][1] + 84)

        store.reset_tuning_action(key, "relax")
        self.assertEqual(sorted(store.tuning(key)["actions"]), ["sit"])
        store.set_tuning(key, {"actions": {"sit": {"baseline": 5000, "dy": 900, "dx": -1024, "scale": 2.5}}})
        self.assertEqual(PetStore(store.folder).tuning(key)["actions"]["sit"],
                         {"dy": 900, "dx": -1024, "scale": 2.5})
        store.set_tuning(key, {"actions": {"sit": {"baseline": 5000, "dy": 1025}}})
        self.assertNotIn("actions", store.tuning(key))
        store.reset_tuning(key)
        self.assertEqual(store.tuning(key), {})
        self.assertEqual(json.loads(tuning_file.read_text(encoding="utf-8"))["skins"], {})

    def test_tuning_transform_moves_the_action_within_the_shared_canvas(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        write_skin(pet / "form" / "tall", actions=("relax",), size=(80, 100), anchor=(40, 90))
        store = PetStore(self.temp() / "pets")
        self.import_items(store, pet)
        baseline = store.load_skins(fake_engine())["local/cat/form/base"]
        self.assertEqual((baseline.size, baseline.anchor, baseline.frames["relax"]),
                         ((80, 80), (40, 72), (0, 0, 80, 80)))
        store.set_tuning("local/cat/form/tall", {"actions": {"relax": {"scale": 2, "dx": 10, "dy": -20}}})
        tuned = store.load_skins(fake_engine())["local/cat/form/tall"]
        self.assertEqual(tuned.native_sizes["relax"], (80, 100))
        self.assertEqual((tuned.size, tuned.anchor), ((180, 200), (90, 200)))
        self.assertEqual(tuned.frames["relax"], (20, 0, 160, 200))


class DeleteTests(StoreTestCase):
    def test_delete_clears_record_tuning_and_empty_directories(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        store = PetStore(self.temp() / "pets")
        key = "local/cat/form/base"
        self.import_items(store, pet)
        store.set_tuning(key, {"walk_speed": 30})
        self.assertTrue(store.delete_skin(key))
        self.assertEqual(store.scan(), {})
        self.assertEqual(store.tuning(key), {})
        self.assertFalse((store.folder / "local").exists())
        self.assertTrue(store.folder.is_dir())
        self.assertEqual(store.space(), 0)
        self.assertEqual(store.load_skins(fake_engine()), {})
        with self.assertRaisesRegex(ValueError, "不存在"):
            store.delete_skin(key)

    def test_export_roundtrip_into_another_library(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base", text=TEXT_ALT)
        store = PetStore(self.temp() / "pets")
        record = self.import_items(store, pet)[1][0]
        backup = self.temp() / "backup"
        target = store.export_skin(record, backup)
        self.assertEqual(target.parts[-4:], ("cat", "pet", "form", "base"))
        metadata = json.loads((target / "skin.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(metadata["export"]["originals"]),
                         ["default.png", "dialogue.json", "interact.wav", "relax.webm", "sit.webm"])
        self.assertEqual(metadata["export"]["render_cache"], ["render/"])
        self.assertTrue(metadata["export"]["render_cache_regenerable"])
        self.assertEqual(sorted(path.name for path in target.iterdir()),
                         ["default.png", "dialogue.json", "interact.wav", "relax.webm", "render",
                          "sit.webm", "skin.json"])
        with self.assertRaisesRegex(ValueError, "已存在"):
            store.export_skin(record, backup)

        other = PetStore(self.temp() / "other")
        items, records = self.import_items(other, target.parent.parent)
        self.assertEqual([item.status for item in items], ["new"])
        self.assertEqual(other.status(records[0]), "缓存就绪")
        self.assertEqual(other.load_skins(fake_engine())["local/cat/form/base"].line("interact"),
                         "本地改写文案。")


class ManifestGuardTests(StoreTestCase):
    def test_invalid_manifest_cannot_replace_an_existing_skin(self):
        pet = self.temp() / "pet"
        skin = write_skin(pet / "form" / "base")
        store = PetStore(self.temp() / "pets")
        record, = self.import_items(store, pet)[1]
        atomic_write_json(skin / "skin.json", [])
        malformed, = store.inspect_import(pet, game="local", character="cat")
        self.assertFalse(malformed.importable)
        (skin / "skin.json").unlink()
        (skin / "relax.webm").write_bytes(b"incomplete update")
        item, = store.inspect_import(pet, game="local", character="cat")
        with self.assertRaisesRegex(ValueError, "已保留原有资源"):
            store.finalize_import(item, store.stage_import(item), pending=True)
        write_cache(skin, ("relax", "sit"))
        item, = store.inspect_import(pet, game="local", character="cat")
        with patch.object(store, "_build_skin_metadata", side_effect=ValueError("interrupted")):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                store.finalize_import(item, store.stage_import(item))
        self.assertEqual((record.folder / "relax.webm").read_bytes(), b"base:relax")
        self.assertTrue(store.cache_ready(record.id))

    def test_invalid_metadata_disables_only_that_skin(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        write_skin(pet / "form" / "other", actions=("relax",))
        store = PetStore(self.temp() / "pets")
        self.import_items(store, pet)
        broken = store.record("local/cat/form/base")
        (broken.folder / "skin.json").write_text("{not json", encoding="utf-8")
        future = store.record("local/cat/form/other")
        atomic_write_json(future.folder / "skin.json", {**future.metadata, "versions": {
            "resource_version": "0.20.0", "text_version": "0.20.0", "min_app_version": "99.0.0"}})
        store.invalidate()
        broken = store.record("local/cat/form/base")
        future = store.record("local/cat/form/other")
        self.assertEqual(store.status(broken), "已停用")
        self.assertIn("skin.json 无法读取", " ".join(store.record(broken.id).problems))
        self.assertIsNone(store.locate_skin(broken.id))
        loaded = store.load_skins(fake_engine())
        self.assertFalse(loaded)
        problems = dict(store.audit(loaded))
        self.assertIn("资源未被程序加载", " ".join(problems[broken.id]))
        self.assertIn("需要 CampusWidgets 99.0.0", " ".join(problems[future.id]))
        with TemporaryDirectory() as directory:
            stray = Path(directory) / "pet" / "form" / "sub"
            write_skin(stray, actions=("relax",))
            (stray / "relax.webm").write_bytes(b"nothing matches this")
            other = PetStore(self.temp() / "second")
            item = other.inspect_import(stray.parent.parent, game="local", character="cat")[0]
            self.assertFalse(item.has_valid_cache)
            self.assertIn("render 缓存与源文件不匹配", " ".join(item.reasons))

    def test_symlinks_and_stray_folders_are_ignored(self):
        pet = self.temp() / "cat" / "pet"
        write_skin(pet / "form" / "base")
        store = PetStore(self.temp() / "pets")
        self.import_items(store, pet)
        (store.folder / "notes.txt").write_text("x", encoding="utf-8")
        (store.folder / "local" / "cat" / "pet" / "form" / ".staging-base").mkdir()
        (store.folder / "Bad Game").mkdir()
        (store.folder / "local" / "cat" / "voice").mkdir()
        store.invalidate()
        self.assertEqual(sorted(store.scan()), ["local/cat/form/base"])
        self.assertEqual(sorted(store.load_skins(fake_engine())), ["local/cat/form/base"])
        self.assertEqual(store.audit(store.load_skins(fake_engine())), [])


class ConversionGeometryTests(TestCase):
    def test_encode_crops_from_the_legacy_centered_origin(self):
        captured = []

        class Process:
            returncode = 0

            def communicate(self, timeout=None):
                return b"", b""

            def terminate(self):
                pass

            def wait(self):
                return 0

        original, pet_cache.subprocess.Popen = pet_cache.subprocess.Popen, (
            lambda command, **kwargs: (captured.append(command), Process())[1])
        try:
            pet_cache.encode("ffmpeg", Path("relax.webm"), Path("relax.webp"),
                             offset=0, width=462, height=429, top=-10, quality=97)
        finally:
            pet_cache.subprocess.Popen = original
        filters = captured[0][captured[0].index("-vf") + 1]
        self.assertEqual(pet_cache.crop_left(462), 269)
        self.assertEqual(pet_cache.crop_left(462), pet_cache.SIZE // 2 - 462 // 2)
        self.assertIn("crop=462:429:269:990:exact=1", filters)
        self.assertIn("pad=iw:ih*3:0:1000:color=black@0", filters)
        self.assertIn("scale=1000:1000:flags=lanczos", filters)
        self.assertIn("-c:v", captured[0])
        self.assertIn("libwebp_anim", captured[0])

    def test_bounds_reports_a_single_visible_pixel(self):
        size = pet_cache.SIZE
        frame = bytes(size - 1) + b"\xff" + bytes(size * size - size)
        self.assertEqual(pet_cache.bounds(frame), (size - 1, 0, size, 1))
        self.assertIsNone(pet_cache.bounds(bytes(size * size)))
        self.assertEqual(pet_cache.valid_cache(Path("definitely-not-here"), ("relax",)), False)


if __name__ == "__main__":
    main(verbosity=2)
