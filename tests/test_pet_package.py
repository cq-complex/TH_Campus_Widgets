import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from campuswidgets.pet_cache import clean_cache, protected_actions
from campuswidgets.pet_package import install_package
from campuswidgets.pet_store import PetStore
from campuswidgets.theme_engine import ThemeEngine

PACKAGE = Path(__file__).resolve().parents[2] / "CampusWidgets_Pets/dist/0.1.0/CampusWidgets-Pets-0.1.0.thcwpet"


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = PetStore(self.root / "pets")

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
        with self.assertRaises(ValueError):
            store.clean_cache("arknights/amiya/amiya/base")
