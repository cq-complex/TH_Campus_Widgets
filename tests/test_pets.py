import json
import unittest
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path
from random import Random
from shutil import copy2
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from PySide6.QtCore import QRect, QSettings
from PySide6.QtGui import QColor, QImage, QImageReader

from campuswidgets.pet_assets import PET_TEXTS, asset_hash, pet_skins, promotion_fallbacks, read_pet_lines, read_skin
from campuswidgets.pet_motion import DragMotion, Platform, ShimejiMotion, fall_step, follow_platform, projectile_step, resolve_overlay, window_platforms
from campuswidgets.pet_notices import PetNoticeClock
from campuswidgets.pet_state import PetOptions, PetState, in_sleep_period, walk_step
from campuswidgets.pet_window import DesktopPet, walking_area
from campuswidgets.pet_dialog import crop_pet_thumbnail
from campuswidgets.theme_engine import ENGINE


class DesktopPetTests(unittest.TestCase):
    EXUSIAI = "arknights/exusiai/exusiai_the_new_covenant/"
    SUMMER = "arknights/angelina/angelina/summer_flower_fa017"
    MELLOW = "arknights/angelina/angelina_the_mellow_wish/base"
    AMIYA = "arknights/amiya/amiya/"

    def test_bubble_anchor_ignores_transparent_canvas_padding(self):
        frame = QImage(8, 20, QImage.Format.Format_ARGB32)
        frame.fill(0)
        frame.setPixelColor(4, 0, QColor(255, 255, 255, 12))
        frame.setPixelColor(4, 8, QColor(255, 255, 255, 255))
        frame.setPixelColor(4, 16, QColor(255, 255, 255, 255))
        pet = SimpleNamespace(frame=frame, clip="run", bubble_rows={},
                              skin=SimpleNamespace(frames={"move": (0, 20, 16, 40)}, size=(32, 80)),
                              frameGeometry=lambda: QRect(10, 100, 64, 160))
        self.assertEqual(DesktopPet.bubble_anchor(pet), QRect(10, 172, 64, 36))
        self.assertEqual(pet.bubble_rows, {"move": (8, 17)})

    def test_shimeji_cursor_and_fixed_motion_steps(self):
        motion = ShimejiMotion()
        motion.begin_drag(0, 100, 100)
        motion.sample_cursor(0.04, 132, 84)
        self.assertEqual(motion.launch_velocity(), (400, -200))
        motion.sample_cursor(0.08, 132, 84)
        self.assertEqual(motion.launch_velocity(), (200, -100))
        motion.sample_cursor(0.48, 132, 84)
        self.assertEqual(motion.launch_velocity(), (0, 0))
        bounds = dict(left=0, right=500, ceiling=0, floor=300)
        self.assertEqual(motion.advance(100, 100, 400, -200, 0.02, (), **bounds),
                         (100, 100, 400, -200, False))
        dx, dy = motion.display_position(100, 100, 400, -200, (), **bounds)
        self.assertAlmostEqual(dx, 107.6)
        self.assertAlmostEqual(dy, 97.4)
        x, y, vx, vy, landed = motion.advance(100, 100, 400, -200, 0.02, (), **bounds)
        self.assertAlmostEqual(x, 115.2)
        self.assertAlmostEqual(y, 94.8)
        self.assertEqual((vx, vy, landed), (380, -130, False))
        edge = Platform(80, 120, 150)
        motion.advance(100, 148, 0, 250, 0.02, (edge,), **bounds)
        self.assertEqual(motion.display_position(100, 148, 0, 250, (edge,), **bounds), (100, 150))
        motion.remainder = 0.0
        self.assertEqual(motion.advance(100, 100, 0, 0, 0.04, (edge,), **bounds),
                         (100, 102, 0, 50, False))
        self.assertEqual(motion.advance(100, 148, 0, 250, 0.04, (edge,), **bounds),
                         (100, 150, 0, 0, True))
        self.assertEqual(motion.advance(100, 297, 0, 250, 0.04, (), **bounds),
                         (100, 300, 0, 0, True))

    def test_birthday_switches_on_click_at_local_midnight(self):
        from unittest.mock import Mock, patch

        skins = pet_skins(ENGINE, strict=True)
        pet = SimpleNamespace(options=SimpleNamespace(bubbles=True), timer=Mock(), fullscreen_hidden=False,
                              fullscreen_silent=False, greeting_index=0, sleeping_hours=lambda now: False,
                              show_bubble=Mock(), agenda=lambda now: "")
        with patch("campuswidgets.pet_window.datetime") as clock:
            for day, prefix in ((23, self.AMIYA), (24, self.EXUSIAI)):
                clock.now.return_value = datetime(2026, 12, day)
                for key, skin in skins.items():
                    pet.skin = skin
                    DesktopPet.speak(pet, "interact")
                    self.assertEqual("生日" in pet.show_bubble.call_args.args[0], key.startswith(prefix))
        unknown = replace(skins[self.AMIYA + "base"], id="other/amiya/amiya/base")
        self.assertEqual(unknown.greeting(datetime(2026, 12, 23), False), unknown.line("interact"))

    def test_sleep_interactions_cover_each_skin_under_its_voice_inheritance(self):
        skins = pet_skins(ENGINE, strict=True)
        for skin in skins.values():
            self.assertIn("interact_sleep", skin.lines, skin.id)
            self.assertNotEqual(skin.line("interact_sleep"), skin.line("interact"))
        summer = skins[self.SUMMER]
        inherited = read_pet_lines(summer.sound.parent / "dialogue.json", strict=True)
        self.assertEqual(summer.lines["interact_sleep"], inherited["interact_sleep"])

    def test_all_skins_have_their_own_transparent_animations_and_shared_canvas(self):
        skins = pet_skins(ENGINE, strict=True)
        expected = {self.EXUSIAI + "base": (310, 50, False), self.EXUSIAI + "the_legend_seeker": (485, 30, True),
                    self.SUMMER: (323, 30, True), self.MELLOW: (343, 50, False),
                    self.AMIYA + "base": (362, 50, False), self.AMIYA + "base_guard": (362, 50, False),
                    self.AMIYA + "medic__solo_around_the_world": (752, 50, True)}
        self.assertEqual(set(skins), set(expected))
        self.assertEqual(skins[self.EXUSIAI + "base"].label, "新约能天使 · 默认服装")
        self.assertEqual(skins[self.EXUSIAI + "the_legend_seeker"].label, "新约能天使 · 寻翼之歌")
        for skin in skins.values():
            self.assertEqual(skin.thumbnail.name, "default.png")
            self.assertEqual(skin.anchor[0] * 2, skin.size[0])
            seat, speed, special = expected[skin.id]
            self.assertEqual(skin.seat_y, seat)
            self.assertEqual(skin.pixel_ratio, 2.5)
            self.assertEqual(skin.walk_speed, speed)
            self.assertEqual(skin.sound.name, "interact.wav")
            self.assertEqual("special" in skin.clips, special)
            for action, path in skin.clips.items():
                with self.subTest(skin=skin.outfit, action=action):
                    self.assertEqual(path.parent.parent, skin.thumbnail.parent)
                    reader = QImageReader(str(path))
                    self.assertTrue(reader.supportsAnimation())
                    self.assertGreater(reader.imageCount(), 1)
                    first = reader.read()
                    self.assertEqual((first.width(), first.height()), skin.native_sizes[action])
                    self.assertTrue(first.hasAlphaChannel())
                    self.assertEqual(first.pixelColor(0, 0).alpha(), 0)
                    self.assertGreater(reader.nextImageDelay(), 0)
                    self.assertFalse(reader.read().isNull())

    def test_dialogue_is_complete_distinct_and_validated_per_skin(self):
        skins = pet_skins(ENGINE, strict=True)
        base, seeker = (skins[self.EXUSIAI + name] for name in ("base", "the_legend_seeker"))
        for skin in skins.values():
            self.assertEqual(set(skin.lines), set(PET_TEXTS))
        for cue in ("bedtime", "wake"):
            self.assertEqual(len({skin.line(cue, time="07:00") for skin in skins.values()}), len(skins))
        for cue in PET_TEXTS:
            values = dict(name="课程", time="08:00", place="教室", duration="30 分钟", score="75",
                          window="5 小时", remaining="10%", status="即将用尽")
            self.assertNotEqual(base.line(cue, **values), seeker.line(cue, **values))
        self.assertNotEqual(seeker.line("interact", 0), seeker.line("interact", 1))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "dialogue.json"
            path.write_text('{"schema_version":1,"lines":{"event_urgent":["{wrong}"]}}', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_pet_lines(path, strict=True)
            with self.assertLogs(level="WARNING"):
                self.assertEqual(read_pet_lines(path, strict=False), {})

    def test_countdown_turns_red_once_and_supersedes_a_simultaneous_reminder(self):
        clock = PetNoticeClock()
        due = datetime(2026, 12, 2, 12)
        row = dict(id="one", name="作业", due=due.isoformat(), location="教室")
        threshold = lambda _: 60
        before = list(clock.event_cues(due - timedelta(minutes=5), [row], [], threshold))
        urgent = list(clock.event_cues(due - timedelta(seconds=60), [row], [row], threshold))
        self.assertEqual([cue for cue, _ in before + urgent], ["event_reminder", "event_urgent"])
        self.assertEqual(urgent[0][1]["place"], " · 教室")
        self.assertFalse(list(clock.event_cues(due - timedelta(seconds=59), [], [row], threshold)))
        self.assertFalse(list(clock.event_cues(due, [], [row], threshold)))
        next_day = due + timedelta(days=1)
        next_row = dict(row, due=next_day.isoformat())
        self.assertEqual([cue for cue, _ in clock.event_cues(
            next_day - timedelta(seconds=60), [], [next_row], threshold)], ["event_urgent"])

    def test_course_boundaries_cross_midnight_and_keep_simultaneous_courses(self):
        clock = PetNoticeClock()
        start = datetime(2026, 12, 2)
        rows = [dict(id=str(i), name=str(i), start="00:00", end="00:30", room="R") for i in range(2)]
        legacy = lambda weekday: rows if weekday == start.weekday() else []
        leads = dict(start=60, end=60)
        for time_offset, expected in ((-60, "course_before"), (0, "course_start"),
                                      (29 * 60, "course_ending"), (30 * 60, "course_end")):
            now = start + timedelta(seconds=time_offset)
            self.assertEqual([cue for cue, _ in clock.course_cues(now, None, None, legacy, leads)], [expected] * 2)
            self.assertFalse(list(clock.course_cues(now + timedelta(seconds=1), None, None, legacy, leads)))
        future = start + timedelta(hours=3)
        self.assertFalse(list(clock.course_cues(future, None, None, legacy, leads)))

    def test_absent_optional_files_allow_thumbnail_fallback(self):
        with TemporaryDirectory() as target:
            folder = Path(target)
            skin = folder / "pet" / "form" / "outfit"
            skin.mkdir(parents=True)
            (skin / "default.png").write_bytes(b"placeholder")
            theme = SimpleNamespace(folder=folder, game="game", id="test")
            with self.assertLogs(level="WARNING"):
                record = read_skin(theme, "form", "Form", "outfit", "Outfit", strict=False)
            self.assertEqual(record.clips, {})
            self.assertIsNone(record.sound)

    def test_resource_provider_can_load_a_complete_runtime_skin_without_sources(self):
        packaged = pet_skins(ENGINE)[self.EXUSIAI + "base"]
        theme = ENGINE.themes["exusiai"]
        with TemporaryDirectory() as directory:
            target = Path(directory)
            for file in packaged.runtime_files():
                copy = target / file.relative_to(packaged.thumbnail.parent)
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy2(file, copy)
            requested = []

            def locate(key):
                requested.append(key)
                return target

            args = (theme, "exusiai_the_new_covenant", packaged.name, "base", packaged.outfit)
            runtime = read_skin(*args, strict=True, verify_sources=False, locate_skin=locate)
            self.assertEqual(requested, [packaged.id])
            self.assertEqual(set(runtime.clips), set(packaged.clips))
            self.assertEqual(runtime.anchor, packaged.anchor)
            self.assertFalse(list(target.rglob("*.webm")))
            with self.assertRaisesRegex(ValueError, "source animation"):
                read_skin(*args, strict=True, locate_skin=locate)

    def test_skin_without_own_sound_loads_only_same_form_default_dialogue_and_voice(self):
        skins = pet_skins(ENGINE, strict=True)
        summer, mellow = skins[self.SUMMER], skins[self.MELLOW]
        base = summer.thumbnail.parent.parent / "base"
        self.assertEqual(summer.sound, base / "interact.wav")
        self.assertEqual(summer.lines, read_pet_lines(base / "dialogue.json", strict=True))
        self.assertIn(base / "dialogue.json", summer.runtime_files())
        self.assertIn(summer.sound, summer.runtime_files())
        self.assertNotEqual(summer.sound, mellow.sound)
        self.assertNotIn("arknights/angelina/angelina/base", skins)

    def test_amiya_audio_only_promotion_and_medic_skin_use_distinct_fallbacks(self):
        skins = pet_skins(ENGINE, strict=True)
        caster, guard, solo = (skins[self.AMIYA + key] for key in ("base", "base_guard", "medic__solo_around_the_world"))
        self.assertNotIn(self.AMIYA + "base_medic", skins)
        self.assertEqual(guard.label, "阿米娅 · 默认服装（近卫）")
        self.assertEqual(solo.label, "阿米娅 · 寰宇独奏")
        self.assertEqual((guard.thumbnail, guard.clips, guard.frames, guard.seat_y),
                         (caster.thumbnail, caster.clips, caster.frames, caster.seat_y))
        self.assertEqual(caster.sound.parent.name, "base")
        self.assertEqual(guard.sound.parent.name, "base_guard")
        self.assertEqual(solo.sound.parent.name, "base_medic")
        self.assertEqual(solo.thumbnail.parent.name, "medic__solo_around_the_world")
        self.assertTrue(all(path.parent.parent == solo.thumbnail.parent for path in solo.clips.values()))
        self.assertEqual(solo.lines, read_pet_lines(solo.sound.with_name("dialogue.json"), strict=True))
        self.assertNotEqual(caster.line("interact"), guard.line("interact"))
        self.assertNotEqual(guard.line("interact"), solo.line("interact"))
        x, y, width, height = solo.frames["relax"]
        self.assertEqual((x - solo.anchor[0], y - solo.anchor[1], width, height), (-497, -712, 994, 731))
        x, y, width, height = solo.frames["special"]
        self.assertEqual((x - solo.anchor[0], y - solo.anchor[1], width, height), (-481, -854, 1193, 877))

    def test_partial_promotion_assets_prefer_local_then_promotion_then_caster(self):
        promotions = {"guard": "base_guard", "medic": "base_medic"}
        self.assertEqual(promotion_fallbacks("base_medic", promotions), ("base",))
        self.assertEqual(promotion_fallbacks("guard__outfit", promotions), ("base_guard", "base"))
        self.assertEqual(promotion_fallbacks("newsgirl", promotions), ("base",))
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            root = folder / "pet" / "amiya"
            for name, size, anchor, ratio, actions in (
                ("base", (80, 80), (40, 72), 2, ("relax", "move", "sit")),
                ("base_medic", (120, 100), (60, 90), 2, ("move", "sleep")),
                ("medic__outfit", (80, 75), (40, 70), 1, ("sit",)),
            ):
                render = root / name / "render"
                render.mkdir(parents=True)
                clips = {}
                for action in actions:
                    cache = render / f"{action}.webp"
                    cache.write_bytes(f"{name}:{action}".encode())
                    clips[action] = {"cache_sha256": asset_hash(cache)}
                metadata = dict(schema_version=1, size=size, anchor=anchor, pixel_ratio=ratio, clips=clips)
                (render / "manifest.json").write_text(json.dumps(metadata), encoding="utf-8")
            (root / "base" / "default.png").touch()
            (root / "base" / "interact.wav").touch()
            theme = SimpleNamespace(folder=folder, game="arknights", id="amiya")
            skin = read_skin(theme, "amiya", "阿米娅", "medic__outfit", "测试", seat_y=55,
                             strict=True, promotion_bases=promotions, verify_sources=False)
            self.assertEqual({action: path.parent.parent.name for action, path in skin.clips.items()},
                             {"sit": "medic__outfit", "sleep": "base_medic", "move": "base_medic", "relax": "base"})
            self.assertEqual(skin.thumbnail.parent.name, "base")
            self.assertEqual(skin.sound.parent.name, "base")
            self.assertEqual(skin.size, (160, 150))
            self.assertEqual(skin.anchor, (80, 140))
            self.assertEqual(skin.frames["relax"], (40, 68, 80, 80))
            self.assertEqual(skin.frames["sit"], (0, 0, 160, 150))
            self.assertEqual(skin.native_sizes["sit"], (80, 75))
            self.assertEqual(skin.seat_y, 110)
            self.assertEqual({path.parent.parent.name for path in skin.runtime_files() if path.name == "manifest.json"},
                             {"base", "base_medic", "medic__outfit"})

    def test_sleep_transitions_follow_clock_idle_time_and_user_input(self):
        bedtime, wake = time(23, 30), time(7, 15)
        self.assertFalse(in_sleep_period(time(23, 29), bedtime, wake))
        self.assertTrue(in_sleep_period(bedtime, bedtime, wake))
        self.assertTrue(in_sleep_period(time(0, 10), bedtime, wake))
        self.assertFalse(in_sleep_period(wake, bedtime, wake))
        self.assertTrue(in_sleep_period(time(3), time(2), wake))
        self.assertFalse(in_sleep_period(time(4), wake, wake))
        available = {"relax", "sleep", "interact"}
        options = PetOptions(sleep_idle=30)
        pet = PetState(100, Random(0))
        pet.tick(129, True, options, available)
        self.assertEqual(pet.state, "relax")
        pet.tick(130, True, options, available)
        self.assertEqual(pet.state, "sleep")
        self.assertTrue(pet.request("interact", 131, available))
        self.assertFalse(pet.request("interact", 132, available))
        pet.tick(160, True, options, available)
        self.assertEqual(pet.state, "interact")
        pet.animation_ended(161)
        self.assertEqual(pet.state, "relax")
        pet.tick(162, True, options, available)
        self.assertEqual(pet.state, "sleep")
        pet.tick(164, False, options, available)
        self.assertEqual(pet.state, "relax")

    def test_automatic_actions_and_optional_action_fallback(self):
        pet = PetState(0, Random(1))
        available = {"relax", "move", "sit", "special", "sleep"}
        options = PetOptions()
        pet.tick(17, False, replace(options, auto_walk=True), available)
        self.assertEqual(pet.state, "move")
        pet.tick(18, False, options, available)
        self.assertEqual(pet.state, "relax")
        pet.tick(36, False, replace(options, auto_sit=True), available)
        self.assertEqual(pet.state, "sit")
        pet.tick(70, False, options, available)
        self.assertEqual(pet.state, "relax")
        pet.tick(170, False, replace(options, auto_special=True), available)
        self.assertEqual(pet.state, "special")
        pet.animation_ended(184)
        self.assertEqual(pet.state, "relax")
        pet.tick(202, False, replace(options, auto_special=True), available - {"special"})
        self.assertEqual(pet.state, "relax")
        self.assertFalse(pet.request("interact", 203, available))
        self.assertTrue(pet.request("sleep", 204, available))
        pet.tick(205, False, options, available)
        self.assertEqual(pet.state, "sleep")
        self.assertTrue(pet.request("relax", 206, available))

    def test_roaming_respects_the_work_area_and_reflects_at_both_edges(self):
        screen = QRect(-1920, 0, 1920, 1080)
        bottom = QRect(-1920, 0, 1920, 1032)
        left = QRect(-1880, 0, 1880, 1080)
        top = QRect(-1920, 44, 1920, 1036)
        self.assertEqual(walking_area(screen, bottom, 123)[2], 1032)
        self.assertEqual(walking_area(screen, left, 123)[2], 1080)
        self.assertEqual(walking_area(screen, top, 123)[2], 1080)
        obstacle = QRect(-300, 600, 285, 430)
        low, high, floor = walking_area(screen, bottom, 123, obstacle, 145)
        self.assertLess(high + 145, obstacle.left())
        self.assertEqual(floor, 1032)
        wide_overlay = QRect(-1912, 750, 1904, 280)
        self.assertLess(walking_area(screen, bottom, 123, wide_overlay, 145)[2], wide_overlay.top())
        self.assertEqual(walk_step(95, 1, 10, 0, 100), (95, -1))
        self.assertEqual(walk_step(5, -1, 10, 0, 100), (5, 1))
        self.assertEqual(walk_step(20, 1, 80, 0, 100), (100, -1))
        self.assertEqual(walk_step(0, 1, 100, 0, 0), (0, 1))

    def test_seated_bounds_leave_room_for_legs_and_avoid_the_countdown(self):
        screen, work = QRect(0, 0, 1920, 1080), QRect(0, 0, 1920, 1032)
        legs_overlap = QRect(1600, 1040, 300, 36)
        _, right, floor = walking_area(screen, work, 150, legs_overlap, 150, contact_height=110)
        self.assertEqual(floor, 1032)
        self.assertLess(right + 150, legs_overlap.left())
        wide = QRect(0, 930, 1920, 150)
        _, _, floor = walking_area(screen, work, 150, wide, 150, contact_height=110)
        self.assertLess(floor - 110 + 150, wide.top())

    def test_size_is_saved_and_bounded_without_changing_defaults(self):
        with TemporaryDirectory() as directory:
            file = str(Path(directory) / "settings.ini")
            settings = QSettings(file, QSettings.Format.IniFormat)
            self.assertEqual(PetOptions.load(settings).size_percent, 100)
            replace(PetOptions(), size_percent=167).save(settings)
            settings.sync()
            self.assertEqual(PetOptions.load(QSettings(file, QSettings.Format.IniFormat)).size_percent, 167)
            for bad, limit in ((25, 50), (500, 200)):
                settings.setValue("pet/size_percent", bad)
                self.assertEqual(PetOptions.load(settings).size_percent, limit)

    def test_throw_is_enabled_by_default_and_can_be_disabled_across_restarts(self):
        with TemporaryDirectory() as directory:
            file = str(Path(directory) / "settings.ini")
            settings = QSettings(file, QSettings.Format.IniFormat)
            self.assertTrue(PetOptions.load(settings).throw_on_release)
            self.assertTrue(PetOptions.load(settings).follow_window)
            replace(PetOptions(), throw_on_release=False, follow_window=False).save(settings)
            settings.sync()
            loaded = PetOptions.load(QSettings(file, QSettings.Format.IniFormat))
            self.assertFalse(loaded.throw_on_release)
            self.assertFalse(loaded.follow_window)

    def test_preview_crops_only_outer_transparency(self):
        image = QImage(7, 11, QImage.Format.Format_ARGB32)
        image.fill(0)
        self.assertEqual(crop_pet_thumbnail(image).size(), image.size())
        image.setPixelColor(2, 3, QColor(10, 20, 30, 1))
        image.setPixelColor(4, 8, QColor(10, 20, 30, 255))
        cropped = crop_pet_thumbnail(image)
        self.assertEqual((cropped.width(), cropped.height()), (3, 6))
        self.assertEqual(cropped.pixelColor(0, 0).alpha(), 1)
        self.assertEqual(cropped.pixelColor(1, 1).alpha(), 0)
        self.assertEqual(cropped.pixelColor(2, 5).alpha(), 255)
        self.assertEqual((image.width(), image.height()), (7, 11))

    def test_gravity_accelerates_stops_at_first_edge_and_resumes_without_support(self):
        visible = (Platform(20, 80, 160), Platform(20, 150, 240))
        y, speed = fall_step(100, 0, 50, 0.1, visible, 340)
        next_y, next_speed = fall_step(y, speed, 50, 0.1, visible, 340)
        self.assertGreater(next_speed, speed)
        self.assertGreater(next_y - y, y - 100)
        for _ in range(8):
            y, speed = fall_step(y, speed, 50, 0.1, visible, 340)
        self.assertEqual((y, speed), (160, 0))
        for _ in range(8):
            y, speed = fall_step(y, speed, 100, 0.1, visible, 340)
        self.assertEqual((y, speed), (240, 0))
        for _ in range(8):
            y, speed = fall_step(y, speed, 100, 0.1, (), 340)
        self.assertEqual((y, speed), (340, 0))
        self.assertEqual(fall_step(360, 500, 100, 0.1, visible, 340), (340, 0))

    def test_unlimited_throw_can_return_from_above_the_screen(self):
        drag = DragMotion()
        drag.record(0, 50, 400)
        drag.record(0.05, 50, 100)
        self.assertEqual(drag.release(0.05), (0, -700))
        self.assertEqual(drag.release(0.05, unlimited=True), (0, -6000))
        self.assertIsNone(drag.release(0.5, unlimited=True))
        for advance in (projectile_step, ShimejiMotion().advance):
            x, y, vx, vy = 50, 500, 0, -6000
            heights = []
            for _ in range(2000):
                x, y, vx, vy, landed = advance(x, y, vx, vy, 0.04, (Platform(0, 100, 250),),
                                               left=0, right=100, ceiling=float("-inf"), floor=600)
                heights.append(y)
                if landed:
                    break
            self.assertLess(min(heights), -500)
            self.assertTrue(landed)
            self.assertEqual(y, 250)

    def test_throw_uses_recent_drag_and_ignores_a_pause_before_releasing(self):
        drag = DragMotion()
        drag.record(0.0, 20, 40)
        drag.record(0.025, 30, 35)
        drag.record(0.05, 50, 20)
        vx, vy = drag.release(0.06)
        self.assertGreater(vx, 0)
        self.assertLess(vy, 0)
        self.assertIsNone(drag.release(0.18))
        drag.reset()
        drag.record(1, 0, 0)
        drag.record(1.02, -100, 100)
        self.assertEqual(drag.release(1.02), (-900, 700))

    def test_projectile_sweeps_the_ledge_only_during_descent_and_stops_at_bounds(self):
        bounds = dict(left=10, right=150, ceiling=40, floor=350)
        ledges = (Platform(50, 150, 120),)
        x, y, vx, vy, landed = projectile_step(30, 130, 180, -290, 0.1, ledges, **bounds)
        self.assertGreater(x, 30)
        self.assertLess(y, 120)
        self.assertFalse(landed)
        for _ in range(12):
            x, y, vx, vy, landed = projectile_step(x, y, vx, vy, 0.05, ledges, **bounds)
            if landed:
                break
        self.assertTrue(landed)
        self.assertEqual((y, vx, vy), (120, 0, 0))
        x, y, vx, _, landed = projectile_step(148, 43, 800, -450, 0.05, (), **bounds)
        self.assertEqual((x, vx), (150, 0))
        self.assertGreaterEqual(y, 40)
        self.assertFalse(landed)
        self.assertTrue(projectile_step(149, 345, 800, 450, 0.08, (), **bounds)[-1])

    def test_supported_pet_follows_window_identity_and_frame_offset(self):
        screen = (0, 0, 800, 600)
        old, = window_platforms([(0, 300, 400, 500, 42)], screen, 1, 50, 560)
        moved = window_platforms([(80, 160, 480, 360, 42)], screen, 1, 50, 560)
        self.assertEqual(follow_platform(old, 110, moved), (190, 160))
        replaced = window_platforms([(80, 160, 480, 360, 43)], screen, 1, 50, 560)
        self.assertIsNone(follow_platform(old, 110, replaced))
        covered = window_platforms([(170, 100, 260, 230, 43), (80, 160, 480, 360, 42)], screen, 1, 50, 560)
        self.assertIsNone(follow_platform(old, 110, covered))

    def test_normal_pet_inserts_above_shell_bar_below_other_topmost_windows(self):
        from unittest.mock import Mock
        from campuswidgets.window_order import WindowsWindowOrder

        order = WindowsWindowOrder.__new__(WindowsWindowOrder)
        order.get_rect = lambda *_: True
        order.get_top_window = lambda *_: 10
        order.get_window = lambda key, relation: (
            {10: 20, 20: 30}.get(key) if relation == order.GW_HWNDNEXT else {20: 10}.get(key))
        order.overlaps = lambda *_: True
        order.is_topmost = lambda key: key in (10, 20)
        order.taskbar_windows = lambda: iter((20,))
        order.raise_without_focus = Mock()
        order.keep_pet_above_taskbar(30, force=True)
        order.raise_without_focus.assert_called_once_with(30, after=10)

    def test_overlay_collision_keeps_pet_visible_at_real_edges(self):
        bounds = ((300, 200, 160, 250), 80, 100, 75, 0, 800, 75, 500)
        self.assertEqual(resolve_overlay(350, 150, 350, 190, *bounds), (350, 175, False, "top"))
        self.assertEqual(resolve_overlay(200, 420, 240, 420, *bounds), (220, 420, True, None))
        self.assertEqual(resolve_overlay(350, 480, 350, 380, *bounds), (460, 380, True, None))
        underside = ((300, 200, 160, 180), 80, 100, 75, 0, 800, 75, 500)
        self.assertEqual(resolve_overlay(350, 480, 350, 430, *underside), (350, 455, False, "bottom"))

    def test_shimeji_auto_run_is_grounded_and_can_end_in_sit(self):
        from unittest.mock import Mock

        rng = Mock(wraps=Random(42))
        rng.choices.return_value = ["run"]
        rng.random.return_value = .25
        pet = PetState(0, rng)
        available = {"relax", "move", "sit", "run"}
        options = PetOptions(auto_walk=True, auto_sit=True, shimeji_actions=True, run_enabled=True)
        pet.tick(17, False, options, available, grounded=False)
        self.assertEqual(pet.state, "relax")
        pet.tick(18, False, options, available)
        self.assertEqual(pet.state, "run")
        self.assertIn(pet.target_fraction, (.06, .94))
        self.assertTrue(pet.arrive(25, options, available))
        self.assertEqual((pet.state, pet.turn_stage[0], pet.facing), ("relax", "before", None))
        pet.tick(25.8, False, options, available)
        self.assertEqual((pet.state, pet.turn_stage[0], pet.facing), ("relax", "before", None))
        pet.tick(26, False, options, available)
        self.assertEqual((pet.state, pet.turn_stage[0]), ("relax", "after"))
        self.assertIn(pet.facing, (-1, 1))
        pet.tick(26.8, False, options, available)
        self.assertEqual(pet.state, "relax")
        pet.tick(27, False, options, available)
        self.assertEqual(pet.state, "sit")
        pet.begin("run", 28)
        pet.tick(29, False, replace(options, run_enabled=False), available)
        self.assertEqual(pet.state, "relax")

    def test_window_edges_use_display_origin_and_skip_covered_segments(self):
        screen = (-1920, 0, 1280, 720)
        rectangles = [(-1620, 200, -1170, 550), (-1770, 350, -870, 740), (0, 400, 1800, 900)]
        edges = window_platforms(rectangles, screen, 1.5, 100, 680)
        self.assertEqual(edges, (
            Platform(-1720, -1420, 200 / 1.5),
            Platform(-1820, -1720, 350 / 1.5), Platform(-1420, -1220, 350 / 1.5),
        ))
        self.assertFalse(window_platforms([(-1920, 0, 0, 1080)], screen, 1.5, 120, 680))
