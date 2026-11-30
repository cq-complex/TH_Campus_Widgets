import unittest

from campuswidgets.theme_engine import (
    ACCENTS, PRESETS, RETRAVELLER_THEMES, THEME_GROUPS, TONES, course_attendance_text, event_reminder_text,
    interface_text, phrasing, theme_colors,
)
from campuswidgets.data import KINDS, clean_record
from campuswidgets.theme_engine import DIALECTS, ENGINE, day_caption, event_countdown_text, text



AVATAR_FILES = {key: theme.avatar.relative_to(theme.folder.parent.parent).as_posix()
                for key, theme in ENGINE.themes.items() if theme.avatar}
WIDGET_COPY = {key: tuple(next(ENGINE.candidates(key, f"widget.{i}")) for i in range(3)) for key in TONES}
QUOTA_VOICES = {key: tuple(text(key, f"quota.{i}") for i in range(5)) for key in TONES}
QUOTA_RESET_VOICES = {key: text(key, "quota_reset") for key in TONES}

DAY_COPY = {key: theme.normal["countdown_day"] for key, theme in ENGINE.themes.items()
            if "countdown_day" in theme.normal}
DIALECT_DAY_COPY = {key: theme.dialect["countdown_day"] for key, theme in ENGINE.themes.items()
                    if "countdown_day" in theme.dialect}
VOICES = {key: theme.normal for key, theme in ENGINE.themes.items() if "event_countdown.0" in theme.normal}
DIALECT_VOICES = {key: theme.dialect for key, theme in ENGINE.themes.items()
                  if "event_countdown.0" in theme.dialect}

class AppearanceTests(unittest.TestCase):
    def test_retraveller_pairs_have_distinct_presets_in_both_galleries(self):
        self.assertEqual(RETRAVELLER_THEMES, {
            "ceobe": "endfield_kay", "surtr": "endfield_laevatain", "typhon": "endfield_typhoeus",
            "eyjafjalla": "endfield_ardelia", "angelina": "endfield_gilberta",
        })
        for original, counterpart in RETRAVELLER_THEMES.items():
            with self.subTest(tone=original):
                self.assertIn(original, THEME_GROUPS["明日方舟"])
                self.assertIn(counterpart, THEME_GROUPS["明日方舟：终末地"])
                self.assertNotEqual(AVATAR_FILES[original], AVATAR_FILES[counterpart])
                self.assertNotEqual(phrasing(original, "empty_courses"), phrasing(counterpart, "empty_courses"))

    def test_ukusik_and_territoriya_have_separate_avatars_and_voices(self):
        self.assertEqual(PRESETS["ukusik"], ("乌啾", "purple", "ukusik"))
        self.assertEqual(PRESETS["arknights_territoriya"], ("国度", "dark_gray", "arknights_territoriya"))
        self.assertEqual(AVATAR_FILES["ukusik"], "arknights/ukusik/avatar.png")
        self.assertEqual(AVATAR_FILES["arknights_territoriya"], "arknights/arknights_territoriya/avatar.png")
        self.assertNotEqual(phrasing("ukusik", "test_message"), phrasing("arknights_territoriya", "test_message"))

    def test_endfield_theme_presets_and_rhodes_island_ceobe(self):
        endfield = (
            ("laevatain", "莱万汀", "red"), ("typhoeus", "提弗洛斯", "lavender"),
            ("ardelia", "艾尔黛拉", "pink"), ("gilberta", "洁尔佩塔", "orange"),
            ("xaihi", "赛希", "teal"), ("mifu", "弭弗", "pink"),
            ("tangtang", "汤汤", "gray"), ("rossi", "洛茜", "red"),
            ("kay", "小刻", "orange"), ("si", "祀", "light_green"),
            ("zhuangfangyi", "庄方宜", "grass_green"), ("chenqianyu", "陈千语", "teal"),
            ("perlica", "佩丽卡", "light_yellow"),
        )
        self.assertEqual(THEME_GROUPS["明日方舟：终末地"], tuple(f"endfield_{key}" for key, *_ in endfield))
        self.assertIn("ceobe", THEME_GROUPS["明日方舟"])
        self.assertEqual(PRESETS["ceobe"], ("刻俄柏", "orange", "ceobe"))
        self.assertEqual(AVATAR_FILES["ceobe"], "arknights/ceobe/avatar.png")
        self.assertEqual(ACCENTS["light_yellow"].label, "浅黄色")
        for avatar, name, color in endfield:
            tone = f"endfield_{avatar}"
            with self.subTest(tone=tone):
                self.assertEqual(PRESETS[tone], (name, color, tone))
                self.assertEqual(AVATAR_FILES[tone], f"endfield/{tone}/avatar.png")
                self.assertTrue(QUOTA_RESET_VOICES[tone])
                self.assertEqual(len(set(QUOTA_VOICES[tone])), 5)
        self.assertIn("管理员", phrasing("endfield_kay", "test_message"))
        self.assertIn("博士", phrasing("ceobe", "test_message"))

    def test_empty_course_copy_is_distinct_for_every_tone_and_dialect(self):
        texts = {phrasing(tone, "empty_courses") for tone in TONES}
        texts.update(phrasing(f"{tone}/dialect", "empty_courses") for tone in DIALECTS)
        self.assertEqual(len(texts), len(TONES) + len(DIALECTS))
        self.assertTrue(all(text.strip() for text in texts))
        self.assertEqual(phrasing("default", "empty_courses"), "这一天没有课程")

    def test_date_countdown_has_custom_copy_for_every_theme_and_dialect(self):
        self.assertEqual(set(DAY_COPY), set(TONES))
        self.assertEqual(set(DIALECT_DAY_COPY), set(DIALECTS))
        lines = [day_caption(key) for key in TONES]
        lines.extend(day_caption(f"{key}/dialect") for key in DIALECTS)
        self.assertEqual(len(set(lines)), len(lines))
        self.assertTrue(all(line.strip() for line in lines))

    def test_new_arknights_presets_include_complete_reminder_copy(self):
        for key, name, color in (
            ("kjera", "耶拉", "blue"), ("croissant", "可颂", "orange"), ("horn", "号角", "orange"),
            ("mayer", "梅尔", "orange"), ("fiammetta", "菲亚梅塔", "red"),
            ("surtr", "史尔特尔", "red"),
            ("ukusik", "乌啾", "purple"), ("toska", "冻河", "green"),
            ("pepe", "佩佩", "brown"), ("titi", "缇缇", "brown"), ("narantuya", "娜仁图亚", "red"),
            ("arknights_territoriya", "国度", "dark_gray"), ("eunectes", "森蚺", "yellow"),
            ("bison", "拜松", "orange"), ("blaze", "煌/烛煌", "deep_blue"),
            ("mon3tr", "Mon3tr", "grass_green"), ("ray", "莱伊", "magenta"),
            ("rosmontis", "迷迭香", "sky_blue"), ("goldenglow", "澄闪", "pink"),
            ("vulpisfoglia", "忍冬", "purple"), ("leizi", "惊蛰/司霆惊蛰", "yellow"),
            ("zima", "凛冬/怒潮凛冬", "deep_red"), ("leto", "烈夏", "deep_red"),
            ("istina", "真理", "light_cyan"), ("harmonie", "和弦", "light_green"),
            ("warfarin", "华法琳", "red"), ("lin", "林", "lavender"),
            ("lapluma", "羽毛笔", "gray"), ("mostima", "莫斯提马", "bright_blue"),
            ("ptilopsis", "白面鸮", "orange"), ("silence", "赫默/淬羽赫默", "lime"),
            ("skadi", "斯卡蒂/浊心斯卡蒂", "teal"), ("specter", "幽灵鲨/归溟幽灵鲨", "sea_blue"),
            ("virtuosa", "塑心", "dark_gray"), ("swire", "诗怀雅/琳琅诗怀雅", "orange"),
        ):
            with self.subTest(tone=key):
                self.assertIn(key, THEME_GROUPS["明日方舟"])
                self.assertEqual(PRESETS[key], (name, color, key))
                self.assertEqual(AVATAR_FILES[key], f"arknights/{key}/avatar.png")
                self.assertTrue(phrasing(key, "test_message"))
                self.assertNotEqual(phrasing(key, "course_end_urgent"), phrasing("default", "course_end_urgent"))
                self.assertIn("22:30", WIDGET_COPY[key][0].format(time="22:30"))
                self.assertEqual(len(set(QUOTA_VOICES[key])), 5)
                self.assertTrue(QUOTA_RESET_VOICES[key])
                for kind, label in KINDS.items():
                    event = dict(kind=kind, name="测试", due="2030-01-01T10:00:00", location="东区礼堂")
                    copy = event_reminder_text(key, event, label)
                    self.assertIn("测试", copy)
                    self.assertEqual(copy.count("东区礼堂"), 1)
                    self.assertNotEqual(copy, event_reminder_text("default", event, label))

    def test_lin_and_swire_cantonese_has_independent_words_and_delivery(self):
        for key in ("lin", "swire"):
            with self.subTest(tone=key):
                self.assertEqual(DIALECTS[key].name, "粤语")
                self.assertEqual(len({text(f"{key}/dialect", f"reset_note.{index}") for index in range(3)}), 3)
                note = event_countdown_text(f"{key}/dialect", "assignment", ending=True, urgent=True)
                self.assertIn("交咗再睇回執", note)
                self.assertNotEqual(note, event_countdown_text(key, "assignment", ending=True, urgent=True))

    def test_event_countdown_copy_covers_every_kind_phase_and_voice(self):
        self.assertEqual(set(VOICES), set(TONES))
        self.assertEqual(set(DIALECT_VOICES), set(DIALECTS))
        all_texts = set()
        for tone in (*TONES, *(f"{base}/dialect" for base in DIALECTS)):
            with self.subTest(tone=tone):
                texts = {event_countdown_text(tone, kind, ending=ending, urgent=urgent)
                         for kind in KINDS for ending in (False, True) for urgent in (False, True)}
                self.assertEqual(len(texts), 4 * len(KINDS))
                self.assertTrue(all(text and len(text.splitlines()) == 1 for text in texts))
                self.assertFalse(all_texts & texts)
                all_texts.update(texts)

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

    def test_chixia_themes_are_distinguished_by_game(self):
        for game, key, name, color, avatar in (
            ("星塔旅人", "stellasora_chixia", "赤霞", "magenta", "stellasora/stellasora_chixia/avatar.png"),
            ("鸣潮", "wuwa_chixia", "炽霞", "red", "wuwa/wuwa_chixia/avatar.png"),
        ):
            with self.subTest(game=game):
                self.assertIn(key, THEME_GROUPS[game])
                self.assertEqual(TONES[key], name)
                self.assertEqual(PRESETS[key], (name, color, key))
                self.assertEqual(AVATAR_FILES[key], avatar)
                self.assertIn(name, phrasing(key, "test_title"))
        first, second = "stellasora_chixia", "wuwa_chixia"
        self.assertNotEqual(phrasing(first, "test_message"), phrasing(second, "test_message"))
        self.assertNotEqual(QUOTA_RESET_VOICES[first], QUOTA_RESET_VOICES[second])
        for copy in (WIDGET_COPY, QUOTA_VOICES):
            for first_text, second_text in zip(copy[first], copy[second], strict=True):
                self.assertTrue(first_text and second_text)
                self.assertNotEqual(first_text, second_text)

    def test_durin_themes_have_game_qualified_labels_and_independent_assets(self):
        for game, key, color, avatar, preview_keyword in (
            ("明日方舟", "arknights_durin", "yellow", "arknights/arknights_durin/avatar.png", "博士"),
            ("原神", "genshin_durin", "red_purple", "genshin/genshin_durin/avatar.png", "旅行者"),
        ):
            with self.subTest(game=game):
                label = f"杜林（{game}）"
                self.assertIn(key, THEME_GROUPS[game])
                self.assertEqual(TONES[key], label)
                self.assertEqual(PRESETS[key], (label, color, key))
                self.assertEqual(AVATAR_FILES[key], avatar)
                self.assertIn(preview_keyword, phrasing(key, "test_message"))
        self.assertEqual(ACCENTS["red_purple"].label, "红紫色")
        for dark in (False, True):
            colors = {theme_colors(key, dark)["accent"] for key in ("red", "magenta", "purple", "red_purple")}
            self.assertEqual(len(colors), 4)

    def test_real_people_themes_have_separate_presets_and_original_copy(self):
        people = (
            ("reality_leijun", "雷军", "orange", "reality/reality_leijun/avatar.png"),
            ("reality_wangteng", "王腾", "yellow", "reality/reality_wangteng/avatar.png"),
            ("reality_chiangkaishek", "常凯申", "blue", "reality/reality_chiangkaishek/avatar.png"),
        )
        self.assertEqual(THEME_GROUPS["现实人物"], tuple(key for key, *_ in people))
        for key, name, color, avatar in people:
            with self.subTest(name=name):
                self.assertEqual(PRESETS[key], (name, color, key))
                self.assertEqual(AVATAR_FILES[key], avatar)
                self.assertIn(name + "主题", phrasing(key, "test_title"))
                self.assertEqual(len(set(QUOTA_VOICES[key])), 5)
        self.assertEqual(len({phrasing(key, "test_message") for key, *_ in people}), 3)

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

    def test_sui_presets_and_regional_text_variants(self):
        self.assertEqual({key: PRESETS[key][1] for key in ("nian", "chongyue", "yu", "wang")},
                         {"nian": "red", "chongyue": "brown", "yu": "magenta", "wang": "dark_gray"})
        self.assertEqual({key: dialect.name for key, dialect in DIALECTS.items()}, {
            "nian": "四川话", "dusk": "苏州话", "ling": "西安话", "chongyue": "武汉话", "shu": "泉州话",
            "yu": "济南话", "wang": "长沙话", "chen": "粤语", "hoshiguma": "粤语",
            "lin": "粤语", "swire": "粤语",
        })
        for tone, dialect in DIALECTS.items():
            with self.subTest(tone=tone):
                variant = tone + "/dialect"
                self.assertIn(tone, THEME_GROUPS["明日方舟"])
                self.assertEqual(phrasing(variant, "test_message"), dialect.preview)
                self.assertNotEqual(phrasing(tone, "test_message"), dialect.preview)
                self.assertEqual(len({text(variant, f"quota.{index}") for index in range(5)}), 5)
                self.assertIn("23:30:45", text(variant, "widget.0", time="23:30:45"))
                for phase in ("start", "end"):
                    texts = {course_attendance_text(variant, phase, kind)
                             for kind in ("required", "recommended", "optional")}
                    self.assertEqual(len(texts), 3)
                messages = set()
                for kind, label in KINDS.items():
                    event = dict(name="复习资料", kind=kind, due="2030-01-01T12:00:00", location="东区礼堂")
                    message = event_reminder_text(variant, event, label)
                    self.assertIn("复习资料", message)
                    self.assertIn("2030-01-01 12:00:00", message)
                    self.assertEqual(message.count("东区礼堂"), 1)
                    self.assertNotEqual(event_reminder_text(tone, event, label), message)
                    messages.add(message)
                self.assertEqual(len(messages), len(KINDS))
