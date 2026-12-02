import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtGui import QImage

from campuswidgets import theme_engine as themes
from campuswidgets.theme_engine.migration import canonical_id
from campuswidgets.theme_engine.validate import SLEEP_ANALYSIS_KEYS, validate
from campuswidgets.theme_rotation import RotationOptions


class ThemeEngineTests(unittest.TestCase):
    def test_avatar_only_directories_and_manifest_selected_webp(self):
        reserved = themes.RESOURCE_ROOT / "arknights" / "spuria"
        self.assertTrue((reserved / "avatar.png").is_file())
        self.assertIsNone(themes.ENGINE.theme("spuria"))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "arknights" / "sample"
            folder.mkdir(parents=True)
            manifest = dict(schema_version=1, id="sample", game="arknights", name="Sample",
                            tone_name="Sample", accent="blue", avatar="avatar.webp")
            (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (folder / "texts.json").write_text('{"normal": {}, "dialect": {}}', encoding="utf-8")
            image = QImage(4, 4, QImage.Format.Format_RGB32)
            image.fill(0)
            self.assertTrue(image.save(str(folder / "avatar.webp")))
            self.assertTrue(image.save(str(folder / "avatar.png")))
            loaded = themes.read_theme(root, "arknights", "sample")
            self.assertEqual(loaded.avatar.name, "avatar.webp")
            self.assertFalse(QImage(str(loaded.avatar)).isNull())

    def test_catalog_validation_and_personalized_coverage(self):
        issues, coverage = validate()
        self.assertEqual(issues, [])
        self.assertTrue(all(present == total for present, total in coverage.values()))
        for first, second in (("arknights_durin", "genshin_durin"),
                              ("stellasora_chixia", "wuwa_chixia"),
                              ("stellasora_firefly", "starrail_firefly")):
            self.assertNotEqual(themes.ENGINE.theme(first).folder, themes.ENGINE.theme(second).folder)
            self.assertNotEqual(themes.ENGINE.avatar_path(first).read_bytes(),
                                themes.ENGINE.avatar_path(second).read_bytes())
        self.assertIn("sleep", themes.ENGINE.theme("exusiai").pets["exusiai_the_new_covenant"])
        self.assertEqual(themes.PRESETS["morpheus"][1:], ("light_cyan", "morpheus"))
        self.assertEqual(themes.PRESETS["dorothy"][1:], ("yellow", "dorothy"))

    def test_every_legacy_theme_preserves_rendered_text(self):
        fixture = Path(__file__).parent / "fixtures" / "theme_0161.json"
        expected = json.loads(fixture.read_text(encoding="utf-8"))
        engine = themes.ENGINE
        self.assertTrue(set(expected) <= (set(engine.themes) | {f"{key}/dialect" for key in themes.DIALECTS}))
        for tone, digest in expected.items():
            with self.subTest(tone=tone):
                theme = engine.theme(tone)
                values = {key: f"<{key}>" for key in
                          ("name", "count", "clock", "kind", "due", "place", "location", "start", "weeks")}
                default = engine.themes["default"].normal
                output = {
                    "phrasing": {key: themes.text(tone, key, **values) for key in default if "." not in key
                                 and key not in ("countdown_day", "quota_reset")},
                    "interface": {key.removeprefix("interface."): themes.interface_text(tone, key.removeprefix("interface."))
                                  for key in theme.normal if key.startswith("interface.")},
                    "event": [themes.event_reminder_text(tone, dict(kind=kind, name="<name>",
                              due="2030-01-01T12:00:00", location=location), kind)
                              for kind in themes.EVENT_KINDS for location in ("", "<location>")],
                    "countdown": [themes.event_countdown_text(tone, kind, ending=ending, urgent=urgent)
                                  for kind in themes.EVENT_KINDS
                                  for ending in (False, True) for urgent in (False, True)],
                    "attendance": [themes.course_attendance_text(tone, phase, kind) for phase in ("start", "end")
                                   for kind in ("required", "recommended", "optional")],
                    "day": themes.day_caption(tone),
                    "widgets": [next(engine.candidates(tone, f"widget.{index}")) for index in range(3)],
                    "quota": [themes.text(tone, f"quota.{index}") for index in range(5)],
                    "quota_reset": themes.text(tone, "quota_reset"),
                    "reset": [themes.text(tone, f"reset_note.{index}") for index in range(3)],
                }
                actual = hashlib.sha256(json.dumps(output, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                self.assertEqual(actual, digest)

    def test_fallback_order_and_unknown_values(self):
        engine = themes.ENGINE
        self.assertEqual(engine.resolve("nian/dialect", "test_message"), themes.DIALECTS["nian"].preview)
        self.assertEqual(engine.resolve("nian/dialect", "test_title"), engine.resolve("nian", "test_title"))
        self.assertEqual(engine.resolve("nian/dialect", "pomodoro.focus"), "专注")
        self.assertEqual(engine.resolve("missing/dialect", "future.feature", fallback="备用"), "备用")
        self.assertEqual(engine.resolve("default", "next_course", fallback="备用"), "备用")

    def test_sleep_analysis_voices_cover_every_context_and_dialect(self):
        engine = themes.ENGINE
        introductions = set()
        for theme in engine.themes.values():
            with self.subTest(theme=theme.id):
                for key in SLEEP_ANALYSIS_KEYS:
                    self.assertTrue(theme.normal[key].strip())
                    if theme.dialect:
                        self.assertNotEqual(theme.normal[key], engine.resolve(f"{theme.id}/dialect", key))
                introductions.add(theme.normal["sleep.analysis.long"])
        self.assertEqual(len(introductions), len(engine.themes))

    def test_id_and_rotation_migration(self):
        self.assertEqual(canonical_id("territoriya/dialect"), "ukusik/dialect")
        self.assertNotIn("territoriya", themes.PRESETS)
        self.assertEqual(themes.text("territoriya", "test_message"), themes.text("ukusik", "test_message"))
        self.assertNotEqual(themes.ENGINE.avatar_path("territoriya"), themes.ENGINE.avatar_path("arknights_territoriya"))
        options = RotationOptions.load({"enabled": True, "presets": [
            "territoriya", "ukusik", "arknights_territoriya"]})
        self.assertEqual(set(options.presets), {"ukusik", "arknights_territoriya"})
        self.assertTrue(options.enabled)
