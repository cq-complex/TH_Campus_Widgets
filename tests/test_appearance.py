import unittest

from campuswidgets.appearance import (
    ACCENTS, PRESETS, TONES, course_attendance_text, event_reminder_text, interface_text, phrasing, theme_colors,
)
from campuswidgets.data import KINDS, clean_record


class AppearanceTests(unittest.TestCase):
    def test_every_tone_distinguishes_attendance_and_course_phase(self):
        for tone in TONES:
            texts = {course_attendance_text(tone, phase, kind)
                     for phase in ("start", "end") for kind in ("required", "recommended", "optional")}
            self.assertEqual(len(texts), 6)
            self.assertTrue(all(texts))

    def test_kaltsit_preset_and_custom_application_copy(self):
        self.assertEqual(PRESETS["kaltsit"][1:], ("lime", "kaltsit"))
        self.assertEqual(ACCENTS["lime"].label, "黄绿色")
        self.assertNotEqual(interface_text("kaltsit", "设置"), interface_text("default", "设置"))
        self.assertTrue(phrasing("kaltsit", "countdown_urgent"))
        self.assertEqual(phrasing("default", "countdown_urgent"), "")

    def test_all_event_kinds_have_distinct_wording_and_keep_details(self):
        for tone in TONES:
            messages = set()
            for kind, label in KINDS.items():
                record = clean_record("events", dict(name="示例", kind=kind, due="2030-01-01T12:00:00", leads=[60]))
                text = event_reminder_text(tone, record, label)
                self.assertIn("示例", text)
                self.assertIn("2030-01-01 12:00:00", text)
                self.assertNotIn("东区礼堂", text)
                located = event_reminder_text(tone, dict(record, location="东区礼堂"), label)
                self.assertEqual(located.count("东区礼堂"), 1)
                messages.add(text)
            self.assertEqual(len(messages), len(KINDS))

    def test_school_activity_has_distinct_wording_across_tones(self):
        event = dict(name="社团招新", due="2030-01-01T12:00:00", kind="school", location="东区礼堂")
        messages = {event_reminder_text(tone, event, KINDS["school"]) for tone in TONES}
        self.assertEqual(len(messages), len(TONES))

    def test_haruka_preset_and_fallback_for_functional_labels(self):
        self.assertEqual(PRESETS["haruka"][1:], ("pink", "haruka"))
        self.assertEqual(interface_text("haruka", "学期管理"), "学期管理")
        self.assertTrue(phrasing("haruka", "countdown_urgent"))

    def test_new_presets_and_accent_swatches(self):
        expected = {"amiya": "sky_blue", "priestess": "purple", "exusiai": "red", "lemuen": "pink",
                    "angelina": "orange", "suzuran": "lavender", "pramanix": "snow_blue",
                    "texas": "blue_gray", "lappland": "gray", "silverash": "snow_blue",
                    "hooh": "teal", "hoshiguma": "green"}
        previews = set()
        for tone, color in expected.items():
            self.assertEqual(PRESETS[tone][1:], (color, tone))
            self.assertTrue(phrasing(tone, "countdown_urgent"))
            previews.add(phrasing(tone, "test_message"))
        self.assertEqual(len(previews), len(expected))
        additions = ("lavender", "orange", "snow_blue", "blue_gray", "gray", "sky_blue")
        for dark in (False, True):
            self.assertEqual(len({theme_colors(color, dark)["accent"] for color in additions}), len(additions))
