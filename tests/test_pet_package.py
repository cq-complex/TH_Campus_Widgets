import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from campuswidgets.pet_cache import clean_cache, protected_actions
from campuswidgets.pet_package import install_package
from campuswidgets.pet_store import PetStore
from campuswidgets.theme_engine import ThemeEngine

PACKAGE = Path(__file__).resolve().parents[2] / "CampusWidgets_Pets/dist/0.1.0/CampusWidgets-Pets-0.1.0.thcwpet"

if (PACKAGE.parent / "standard-user" / PACKAGE.name).is_file():
    PACKAGE = PACKAGE.parent / "standard-user" / PACKAGE.name


MOON_PACKAGE = Path(__file__).resolve().parents[2] / "CampusWidgets_Pets/dist/0.1.1/CampusWidgets-Pets-0.1.1.thcwpet"


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = PetStore(self.root / "pets")

    @unittest.skipUnless(MOON_PACKAGE.exists(), "Requires local Pets 0.1.1")
    def test_moonlight_install_and_legacy_import(self):
        from datetime import date
        import json
        from build_windows import stage_runtime_themes
        themes = self.root / "themes"
        stage_runtime_themes(Path(__file__).resolve().parents[1] / "themes", themes)
        engine = ThemeEngine(themes)
        store = self.store
        if PACKAGE.exists():
            self.assertEqual(install_package(store, PACKAGE, engine, bool), 11)
            with patch.object(store, "load_skins", side_effect=ValueError("rollback")):
                with self.assertRaisesRegex(ValueError, "rollback"):
                    install_package(store, MOON_PACKAGE, engine, bool)
            self.assertEqual(len(store.scan()), 11)
        self.assertEqual(install_package(store, MOON_PACKAGE, engine, bool), 1 if PACKAGE.exists() else 12)
        key = "arknights/amiya/amiya/rippling_moonlight"
        skins = store.load_skins(engine)
        moon, caster = skins[key], skins["arknights/amiya/amiya/base"]
        self.assertEqual(moon.sound, caster.sound)
        self.assertEqual(moon.lines, caster.lines)
        self.assertEqual(moon.greeting(date(2026, 12, 23), False), caster.greeting(date(2026, 12, 23), False))
        self.assertEqual(len(moon.clips), 6)
        self.assertEqual(moon.action_defaults["special"][:3], (1.07, 299, 0))
        folder = store.scan()[key].folder
        meta = folder / "skin.json"
        old = json.loads(meta.read_text("utf8"))
        old["layout"] = {}
        meta.write_text(json.dumps(old), encoding="utf8")
        store.invalidate()
        self.assertEqual(store.load_skins(engine)[key].frames, moon.frames)
        store.set_tuning(key, {"actions": {"special": {"dx": 525}}})
        edited = store.load_skins(engine)[key]
        self.assertEqual(edited.frames["relax"][2:], moon.frames["relax"][2:])
        self.assertEqual(edited.frames["special"][0] - edited.anchor[0],
                         moon.frames["special"][0] - moon.anchor[0] + 226)
        store.reset_tuning_action(key, "special")
        self.assertEqual(store.load_skins(engine)[key].frames, moon.frames)

    def test_invalid(self):
        path = self.root / "invalid.thcwpet"
        path.write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            install_package(self.store, path, None, bool)

    def test_mixed(self):
        render = self.root / "render"
        render.mkdir()
        (render / "relax.webp").write_bytes(b"test")
        (self.root / "relax.webm").write_bytes(b"wrong")
        (render / "manifest.json").write_text('{"clips":{"relax":{"source_sha256":"wrong"}}}')
        with self.assertRaises(ValueError):
            clean_cache(self.root)
        self.assertTrue((render / "relax.webp").exists())

    @unittest.skipUnless(PACKAGE.exists(), "Requires local Pets 0.1.0")
    def test_offline(self):
        from build_windows import stage_runtime_themes
        themes = self.root / "themes"
        stage_runtime_themes(Path(__file__).resolve().parents[1] / "themes", themes)
        engine = ThemeEngine(themes)
        store = self.store
        store.ensure_folder()
        tuning = store.folder / "tuning.json"
        raw = b'{"schema_version":1,"skins":{"arknights/lappland/lappland/base":{"actions":{"sit":{"dy":115}}}}}'
        tuning.write_bytes(raw)
        with patch.object(store, "load_skins", side_effect=ValueError("rollback")):
            with self.assertRaisesRegex(ValueError, "rollback"):
                install_package(store, PACKAGE, engine, bool)
        self.assertFalse(store.scan())
        self.assertEqual(install_package(store, PACKAGE, engine, bool), 11)
        self.assertEqual(install_package(store, PACKAGE, engine, bool), 0)
        self.assertEqual(raw, tuning.read_bytes())
        skins = store.load_skins(engine)
        self.assertEqual(len(skins), 10)
        self.assertEqual(sum(len(protected_actions(r.folder)) for r in store.scan().values()), 49)
        for key, skin in skins.items():
            self.assertEqual(skin.sound.parent.name, {
                "refined_horrormare":"base", "summer_flower_fa017":"base",
                "medic__solo_around_the_world":"base_medic"
            }.get(key.split("/")[-1],key.split("/")[-1]))
            self.assertTrue(all(p.is_relative_to(store.folder) for p in skin.runtime_files()))
        from datetime import datetime, timedelta
        days = dict(angelina=(5, 14), lappland=(11, 11), amiya=(12, 23), exusiai=(12, 24))
        greetings = {}
        for key, skin in skins.items():
            now = datetime(2026, *days[key.split("/")[1]])
            self.assertEqual(skin.greeting(now - timedelta(seconds=1), False), skin.line("interact"))
            self.assertEqual(skin.greeting(now + timedelta(days=1), True), skin.line("interact_sleep"))
            lines = (skin.greeting(now, False), skin.greeting(now, False, 1), skin.greeting(now, True))
            self.assertEqual(len(set(lines)), 3)
            self.assertTrue(all("生日" in line for line in lines))
            self.assertEqual(greetings.setdefault(skin.sound, lines), lines)
        self.assertEqual(len(greetings), 8)
        self.assertEqual(len({line for lines in greetings.values() for line in lines}), 24)
        # Simulate a skin installed under a different Windows token.
        key = "arknights/lappland/lappland/base"
        locked = store.skin_folder(*key.split("/"))
        original = Path.iterdir
        def restricted(path):
            if path == locked:
                raise PermissionError(13, "Access denied", str(path))
            return original(path)
        with patch.object(Path, "iterdir", restricted), self.assertLogs(level="WARNING"):
            store.invalidate()
            self.assertNotIn(key, store.load_skins(engine))
            self.assertEqual(install_package(store, PACKAGE, engine, lambda names: False), 0)
            self.assertFalse(store.recovery_folder(locked).exists())
            self.assertEqual(install_package(store, PACKAGE, engine,
                                             lambda names: len(names) == 1 and names[0].startswith(".recovery/")), 1)
            self.assertEqual(store.locate_skin(key), store.recovery_folder(locked))
            self.assertEqual(store.load_skins(engine)[key].sound.parent, store.recovery_folder(locked))
        store.invalidate()
        self.assertEqual(store.locate_skin(key), locked)
        self.assertEqual(raw, tuning.read_bytes())
        with self.assertRaises(ValueError):
            store.clean_cache("arknights/amiya/amiya/base")
