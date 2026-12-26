import sys
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QSettings, QTimer

from campuswidgets.quota import QuotaReader, QuotaWindow, due_quota_resets, parse_quota, quota_level, quota_pet_notices
from campuswidgets.routine import bedtime_schedule_day, next_bedtime, pending_bedtime_reminder
from campuswidgets.theme_engine import DIALECTS, ENGINE, PRESETS, THEME_GROUPS, TONES, text



AVATAR_FILES = {key: theme.avatar.relative_to(theme.folder.parent.parent).as_posix()
                for key, theme in ENGINE.themes.items() if theme.avatar}
WIDGET_COPY = {key: tuple(next(ENGINE.candidates(key, f"widget.{i}")) for i in range(3)) for key in TONES}
QUOTA_VOICES = {key: tuple(text(key, f"quota.{i}") for i in range(5)) for key in TONES}
QUOTA_RESET_VOICES = {key: text(key, "quota_reset") for key in TONES}

class WidgetTests(unittest.TestCase):
    def test_quota_cycle_order_and_unknown_windows(self):
        from types import SimpleNamespace
        from campuswidgets.widgets import WidgetOptions, QuotaPanel
        now = datetime(2030, 1, 8, 9, 30)
        reset = now + timedelta(minutes=12)
        windows = parse_quota({"rateLimits": {
            "primary": dict(usedPercent=60, windowDurationMins=90, resetsAt=reset.timestamp()),
            "secondary": dict(usedPercent=30, resetsAt=reset.timestamp())}}, now)
        windows.extend((QuotaWindow("每日", 30, reset), QuotaWindow("5 小时", 33, None),
                        QuotaWindow("每周", 33, reset, provider="ZCode")))
        panel = SimpleNamespace(reader=SimpleNamespace(windows=windows), options=WidgetOptions())
        self.assertEqual(QuotaPanel.quota_periods(panel), (5400, 0, 86400, 604800))
        self.assertEqual([r[1] for r in QuotaPanel.quota_countdown_rows(panel, now)], [720] * 4)
        panel.options = WidgetOptions(quota_cycle_progress=False)
        self.assertFalse(QuotaPanel.quota_periods(panel))

    def test_antigravity_prefixed_cycles_and_unstarted(self):
        from types import SimpleNamespace
        from campuswidgets.widgets import WidgetOptions, QuotaPanel
        from campuswidgets.quota import QUOTA_NOT_STARTED
        now = datetime(2030, 1, 8, 9, 30)
        reset = now + timedelta(minutes=2)
        windows = [QuotaWindow("Claude · 每周", 100, None, True, "Antigravity"),
                   QuotaWindow("Claude · 5 小时", 30, reset, provider="Antigravity")]
        panel = SimpleNamespace(reader=SimpleNamespace(windows=windows), options=WidgetOptions(quota_color_short=150))
        self.assertEqual(QuotaPanel.quota_periods(panel), (604800, 18000))
        self.assertEqual(QuotaPanel.quota_countdown_rows(panel, now), [
            ("Claude · 每周", 604800, 0, QUOTA_NOT_STARTED), ("Claude · 5 小时", 120, 150, False)])

    def test_quota_cycle_setting_persists(self):
        from campuswidgets.widgets import WidgetOptions
        with TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder, "prefs.ini")), QSettings.Format.IniFormat)
            self.assertTrue(WidgetOptions.load(settings).quota_cycle_progress)
            settings.setValue("widgets/quota_cycle_progress", False)
            self.assertFalse(WidgetOptions.load(settings).quota_cycle_progress)

    def test_quota_pace(self):
        from types import SimpleNamespace
        from campuswidgets.widgets import WidgetOptions, QuotaPanel
        now = datetime(2026, 12, 14)
        short = QuotaWindow("5 小时", 60, now + timedelta(hours=4))
        weekly = QuotaWindow("每周", 50, now + timedelta(days=6))
        self.assertFalse(short.ahead_of_pace(now, 180, 75))
        self.assertTrue(short.ahead_of_pace(now, 180, 76))
        self.assertFalse(weekly.ahead_of_pace(now, 518400, 75))
        self.assertFalse(QuotaWindow("每周", 1, None, True).ahead_of_pace(now, 0, 75))
        reader = SimpleNamespace(windows=[short, weekly], updated=now, status="", restricted=False)
        panel = SimpleNamespace(options=WidgetOptions(), reader=reader, tone="munin", sleep_copy=lambda: ("", "", ""))
        self.assertIn("每周额度消耗偏快", QuotaPanel.quota_text(panel, now))
        for opts in (WidgetOptions(quota_provider="zcode"), WidgetOptions(quota_pace_enabled=False),
                     WidgetOptions(quota_pace_percent=50)):
            panel.options = opts
            self.assertNotIn("消耗偏快", QuotaPanel.quota_text(panel, now))

    def test_silver_palace(self):
        for key, color in (("munin", "purple"), ("silverpalace_alf", "pink")):
            self.assertEqual(AVATAR_FILES[key], f"silverpalace/{key}/avatar.png")
            self.assertEqual(ENGINE.themes[key].accent, color)
            self.assertIn("额度" if key == "silverpalace_alf" else "追问", text(key, "quota.pace"))
            self.assertIn("高峰" if key == "munin" else "正忙", text(key, "quota.peak"))
            self.assertIn("醒", text(key, "dream.care"))

    def test_quota_not_started_requires_valid_reset_and_known_zero_usage_window(self):
        from types import SimpleNamespace

        from campuswidgets.countdown import duration_text
        from campuswidgets.widgets import WidgetOptions, QuotaPanel

        now = datetime(2030, 1, 8, 9, 30)
        primary = {"usedPercent": 0, "windowDurationMins": 300}
        secondary = {"usedPercent": 0, "windowDurationMins": 10080, "resetsAt": None}
        self.assertFalse(parse_quota({"rateLimits": {"primary": primary}})[0].not_started)
        for invalid in (None, 0, "", False):
            self.assertFalse(parse_quota({"rateLimits": {"primary": dict(primary, resetsAt=invalid)}})[0].not_started)
        windows = parse_quota({"rateLimits": {
            "primary": dict(primary, resetsAt=now.timestamp() + 18000),
            "secondary": dict(secondary, resetsAt=now.timestamp() + 604800),
        }}, now)
        panel = SimpleNamespace(reader=SimpleNamespace(windows=windows), options=WidgetOptions())
        rows = QuotaPanel.quota_countdown_rows(panel, now)
        self.assertEqual([duration_text(row[1]) for row in rows], ["05:00:00", "7 天 00:00:00"])
        self.assertEqual(rows, QuotaPanel.quota_countdown_rows(panel, now + timedelta(minutes=5)))
        self.assertTrue(all("未开始使用" in window.text() for window in windows))
        active = dict(primary, resetsAt=now.timestamp() + 300)
        panel.reader.windows = parse_quota({"rateLimits": {"primary": active}})
        self.assertEqual(panel.reader.windows[0].remaining, 100)
        self.assertFalse(panel.reader.windows[0].not_started)
        self.assertEqual(QuotaPanel.quota_countdown_rows(panel, now), [("5 小时", 300, 180, False)])

    def test_quota_precision(self):
        from campuswidgets.quota import quota_percent
        for amount, label in ((0, "0%"), (0.001, "<0.01%"), (15.2, "15.2%"), (72.3456, "72.35%"),
                              (99.99, "99.99%"), (99.999, ">99.99%"), (100, "100%")):
            self.assertEqual(quota_percent(amount), label)
        window, = parse_quota({"rateLimits": {"primary": {"usedPercent": 0.01, "windowDurationMins": 300}}})
        self.assertEqual(quota_percent(window.remaining), "99.99%")
        self.assertIn("99.99%", QuotaWindow("Claude/GPT · 每周", 99.99, None).text())

    def test_full_windows_freeze_only_at_sample_time(self):
        from types import SimpleNamespace
        from campuswidgets.widgets import WidgetOptions, QuotaPanel
        now = datetime(2030, 1, 8, 9, 30, 0, 450000)
        for minutes in (300, 10080):
            duration = minutes * 60
            def sample(offset, used=0):
                raw = dict(usedPercent=used, windowDurationMins=minutes,
                           resetsAt=int(now.timestamp()) + duration + offset)
                return parse_quota({"rateLimits": {"primary": raw}}, now)[0]
            for offset in (0, -1, -2):
                self.assertTrue(sample(offset).not_started)
                for used in (0.001, 0.01, 12, 100):
                    window = sample(offset, used)
                    self.assertFalse(window.not_started)
                    self.assertIsNotNone(window.reset)
                    self.assertNotIn("未开始使用", window.text())
            frozen = sample(-2)
            self.assertTrue(frozen.not_started)
            self.assertIsNone(frozen.reset)
            self.assertIn("未开始使用", frozen.text())
            later = now + timedelta(days=8)
            panel = SimpleNamespace(reader=SimpleNamespace(windows=[frozen]), options=WidgetOptions())
            self.assertEqual(QuotaPanel.quota_countdown_rows(panel, later)[0][1], duration)
            self.assertFalse(due_quota_resets([frozen], later, {}))
            self.assertFalse(sample(1).not_started)
            active = sample(-3, used=0)
            self.assertFalse(active.not_started)
            panel.reader.windows = [active]
            self.assertEqual(QuotaPanel.quota_countdown_rows(panel, now + timedelta(seconds=6))[0][1],
                             duration - 9)

    def test_pet_notices_are_deduplicated_per_confirmed_quota_window(self):
        now = datetime(2026, 12, 1, 9)
        reset = now + timedelta(hours=2)
        weekly = reset + timedelta(days=2)
        near_red = QuotaWindow("5 小时", 15, reset)
        red = QuotaWindow("5 小时", 14, reset)
        exhausted = QuotaWindow("5 小时", 0, reset)
        weekly_red = QuotaWindow("每周", 5, weekly)
        state, cues = quota_pet_notices({}, now, [near_red, QuotaWindow("每周", 100, None, True)])
        self.assertEqual(cues, [])
        state, cues = quota_pet_notices(state, now, [red, weekly_red])
        self.assertEqual(cues, [("quota_red", {"window": "5 小时", "remaining": "14%"}),
                                ("quota_red", {"window": "每周", "remaining": "5%"})])
        with TemporaryDirectory() as folder:
            path = str(Path(folder) / "quota.ini")
            settings = QSettings(path, QSettings.Format.IniFormat)
            settings.setValue("quota/pet_notices", state)
            settings.sync()
            del settings
            state = QSettings(path, QSettings.Format.IniFormat).value("quota/pet_notices")
        state, cues = quota_pet_notices(state, now + timedelta(minutes=20), [exhausted, weekly_red])
        self.assertEqual(cues, [])
        next_reset = reset + timedelta(hours=5)
        state, cues = quota_pet_notices(state, reset, [QuotaWindow("5 小时", 3, next_reset)])
        self.assertEqual(cues, [("quota_reset", {"window": "5 小时"}),
                                ("quota_red", {"window": "5 小时", "remaining": "3%"})])
        state, cues = quota_pet_notices(state, reset, [exhausted, weekly_red])
        self.assertEqual(cues, [])
        state, cues = quota_pet_notices(state, weekly)
        self.assertEqual(cues, [("quota_reset", {"window": "5 小时"}), ("quota_reset", {"window": "每周"})])
        self.assertEqual(quota_pet_notices(state, weekly)[1], [])
        self.assertEqual(quota_pet_notices(state, now, [exhausted, weekly_red])[1], [])

    def test_pet_nearing_reset_uses_latest_status_once_at_each_existing_threshold(self):
        now = datetime(2026, 12, 1, 9)
        five = QuotaWindow("5 小时", 61, now + timedelta(minutes=3))
        week = QuotaWindow("每周", 34.5, now + timedelta(hours=3))
        state, cues = quota_pet_notices({}, now - timedelta(seconds=1), [five, week])
        self.assertEqual(cues, [])
        state, cues = quota_pet_notices(state, now, [five, week], fresh=False)
        self.assertEqual(cues, [
            ("quota_near_reset", {"window": "5 小时", "remaining": "61%", "status": "足够", "time": "09:03:00"}),
            ("quota_near_reset", {"window": "每周", "remaining": "34.5%", "status": "告急", "time": "12:00:00"}),
        ])
        self.assertEqual(quota_pet_notices(state, now + timedelta(seconds=1), [five, week])[1], [])
        self.assertEqual(quota_pet_notices({}, now, [five, week], fresh=False)[1], [])
        self.assertEqual(quota_pet_notices(state, five.reset, [five, week], fresh=False)[1],
                         [("quota_reset", {"window": "5 小时"})])

    def test_color_and_pet_reset_thresholds_are_independent(self):
        from types import SimpleNamespace
        from campuswidgets.widgets import WidgetOptions, QuotaPanel

        now = datetime(2030, 1, 2, 9)
        five = QuotaWindow("5 小时", 80, now + timedelta(seconds=240))
        week = QuotaWindow("每周", 80, now + timedelta(seconds=120))
        options = WidgetOptions(quota_color_short=240, quota_color_weekly=0, quota_pet_short=30, quota_pet_weekly=120)
        panel = SimpleNamespace(reader=SimpleNamespace(windows=(five, week)), options=options)
        rows = QuotaPanel.quota_countdown_rows(panel, now)
        self.assertEqual([row[2] for row in rows], [240, 0])
        state, cues = quota_pet_notices({}, now, (five, week), near_leads=options.quota_leads(pet=True))
        self.assertEqual([values["window"] for _, values in cues], ["每周"])
        _, cues = quota_pet_notices(state, now + timedelta(seconds=210), (five, week), fresh=False,
                                    near_leads=options.quota_leads(pet=True))
        self.assertEqual(cues[-1][1]["window"], "5 小时")

    def test_only_unqueried_quota_resets_are_due(self):
        reset = datetime(2030, 1, 8, 9, 30)
        weekly = reset + timedelta(hours=2)
        windows = [
            QuotaWindow("5 小时", 50, reset),
            QuotaWindow("每周", 30, weekly),
            QuotaWindow("每日", 20, reset),
        ]
        self.assertEqual(due_quota_resets(windows, reset - timedelta(seconds=1), {}), {})
        self.assertEqual(due_quota_resets(windows, reset, {}), {"5 小时": reset})
        self.assertEqual(due_quota_resets(windows, reset + timedelta(seconds=1), {"5 小时": reset}), {})
        self.assertEqual(due_quota_resets(windows, weekly, {"5 小时": reset}), {"每周": weekly})
        self.assertEqual(due_quota_resets(windows, weekly, {}), {"5 小时": reset, "每周": weekly})
        next_reset = reset + timedelta(hours=5)
        self.assertEqual(due_quota_resets([QuotaWindow("5 小时", 100, next_reset)], next_reset,
                                        {"5 小时": reset}), {"5 小时": next_reset})

    def test_bedtime_schedule_keeps_the_same_day_across_midnight(self):
        self.assertEqual(bedtime_schedule_day(datetime(2030, 1, 6, 23, 59, 59)),
                         (date(2030, 1, 7), "tomorrow"))
        self.assertEqual(bedtime_schedule_day(datetime(2030, 1, 7)),
                         (date(2030, 1, 7), "today"))
        self.assertEqual(bedtime_schedule_day(datetime(2030, 1, 7, 5, 59, 59)),
                         (date(2030, 1, 7), "today"))
        self.assertEqual(bedtime_schedule_day(datetime(2030, 1, 7, 6)),
                         (date(2030, 1, 8), "tomorrow"))

    def test_bedtime_schedule_copy_is_distinct_for_both_states(self):
        tones = [*TONES, *(f"{key}/dialect" for key in DIALECTS)]
        for outcome in ("has_classes", "no_classes"):
            messages = [text(tone, f"sleep.schedule_{outcome}") for tone in tones]
            self.assertTrue(all(messages))
            self.assertEqual(len(set(messages)), len(tones))

    def test_bedtime_and_advance_window_cross_midnight(self):
        bedtime = time(0, 0, 10)
        target = datetime(2030, 1, 8, 0, 0, 10)
        self.assertEqual(next_bedtime(target - timedelta(seconds=31), bedtime), target)
        self.assertIsNone(pending_bedtime_reminder(target - timedelta(seconds=31), bedtime, 30))
        self.assertEqual(pending_bedtime_reminder(target - timedelta(seconds=30), bedtime, 30), target)
        self.assertIsNone(pending_bedtime_reminder(target, bedtime, 30))
        self.assertEqual(pending_bedtime_reminder(target + timedelta(seconds=59), bedtime, 0), target)
        self.assertIsNone(pending_bedtime_reminder(target + timedelta(minutes=1), bedtime, 0))

    def test_quota_prefers_codex_bucket_and_returns_only_reported_windows(self):
        result = {"rateLimitsByLimitId": {"codex": {
            "primary": {"usedPercent": 25.25, "windowDurationMins": 300, "resetsAt": 1900000000},
            "secondary": None,
            "individualLimit": {"remainingPercent": 42},
        }}, "rateLimits": {"secondary": {"usedPercent": 100, "windowDurationMins": 10080}}}
        rows = parse_quota(result)
        self.assertEqual([(row.label, row.remaining) for row in rows], [("5 小时", 74.75), ("个人上限", 42)])
        self.assertEqual(rows[0].reset, datetime.fromtimestamp(1900000000))
        self.assertIsNone(rows[1].reset)

    def test_quota_legacy_response_and_invalid_windows(self):
        result = {"rateLimits": {"primary": {"usedPercent": True}, "secondary": {
            "usedPercent": 100, "windowDurationMins": 10080, "resetsAt": 99**99,
        }}}
        row, = parse_quota(result)
        self.assertEqual((row.label, row.remaining, row.reset), ("每周", 0, None))
        self.assertEqual(parse_quota({}), [])

    def test_quota_reader_performs_read_only_rpc_and_accepts_split_output(self):
        fixture = """
import json, sys
initial = json.loads(sys.stdin.readline())
assert initial["method"] == "initialize"
print(json.dumps({"id": initial["id"], "result": {}}), flush=True)
assert json.loads(sys.stdin.readline()) == {"method": "initialized"}
query = json.loads(sys.stdin.readline())
assert query["method"] == "account/rateLimits/read"
response = json.dumps({"id": query["id"], "result": {"rateLimits": {
    "primary": {"usedPercent": 28, "windowDurationMins": 300}
}}})
sys.stdout.write(response[:10])
sys.stdout.flush()
print(response[10:], flush=True)
"""
        app = QCoreApplication.instance() or QCoreApplication([])
        loop = QEventLoop()
        reader = QuotaReader(app)
        reader.changed.connect(lambda: loop.quit() if not reader.pending else None)
        timer = QTimer(singleShot=True, interval=5000)
        timer.timeout.connect(loop.quit)
        start = reader.process.start
        with patch("campuswidgets.quota.codex_executable", return_value=sys.executable), patch.object(
            reader.process, "start", side_effect=lambda executable, _: start(executable, ["-u", "-c", fixture])
        ):
            timer.start()
            QTimer.singleShot(0, reader.refresh)
            loop.exec()
        timer.stop()
        try:
            self.assertEqual([row.remaining for row in reader.windows], [72])
            self.assertIsNotNone(reader.updated)
        finally:
            reader.clear()
            reader.process.waitForFinished(3000)
            reader.deleteLater()

    def test_all_themes_have_distinct_quota_status_and_bedtime_copy(self):
        self.assertEqual(set(TONES), set(WIDGET_COPY))
        self.assertEqual(set(TONES), set(QUOTA_VOICES))
        self.assertEqual(set(TONES), set(QUOTA_RESET_VOICES))
        self.assertEqual(len(set(QUOTA_RESET_VOICES.values())), len(TONES))
        self.assertEqual(len({copy[2] for copy in WIDGET_COPY.values()}), len(TONES))
        self.assertTrue(all(len(notes) == 5 and len(set(notes)) == 5 for notes in QUOTA_VOICES.values()))
        for level in range(5):
            self.assertEqual(len({notes[level] for notes in QUOTA_VOICES.values()}), len(TONES))
        for copy in WIDGET_COPY.values():
            self.assertIn("23:45:10", copy[0].format(time="23:45:10"))
        self.assertEqual({key: PRESETS[key][1] for key in ("archetto", "ling", "necrass", "reed")},
                         {"archetto": "orange", "ling": "blue", "necrass": "purple", "reed": "yellow"})

    def test_quota_timeout_retries_once_with_a_fresh_process(self):
        fixture = """
import json, sys, time
initial = json.loads(sys.stdin.readline())
print(json.dumps({"id": initial["id"], "result": {}}), flush=True)
json.loads(sys.stdin.readline())
query = json.loads(sys.stdin.readline())
if sys.argv[1] == "stall":
    time.sleep(10)
else:
    print(json.dumps({"id": query["id"], "result": {"rateLimits": {
        "primary": {"usedPercent": 12, "windowDurationMins": 300}
    }}}), flush=True)
"""
        app = QCoreApplication.instance() or QCoreApplication([])
        loop = QEventLoop()
        reader = QuotaReader(app)
        reader.windows = [QuotaWindow("5 小时", 20, None)]
        reader.updated = datetime(2030, 1, 1)
        attempts, cached = [], []
        reader.changed.connect(lambda: cached.append(reader.windows[0].remaining) if reader.phase == "retry" else None)
        reader.changed.connect(lambda: loop.quit() if not reader.pending else None)
        timer = QTimer(singleShot=True, interval=5000)
        timer.timeout.connect(loop.quit)
        start = reader.process.start

        def launch(executable, _):
            attempts.append(executable)
            start(executable, ["-u", "-c", fixture, "stall" if len(attempts) == 1 else "recover"])

        try:
            with (patch("campuswidgets.quota.codex_executable", return_value=sys.executable),
                  patch("campuswidgets.quota.REQUEST_TIMEOUT_MS", 700),
                  patch.object(reader.process, "start", side_effect=launch)):
                timer.start()
                QTimer.singleShot(0, reader.refresh)
                loop.exec()
            self.assertEqual(len(attempts), 2)
            self.assertEqual(cached, [20])
            self.assertEqual([row.remaining for row in reader.windows], [88])
            self.assertFalse(reader.pending)
        finally:
            timer.stop()
            reader.clear()
            reader.process.waitForFinished(3000)
            reader.deleteLater()

    def test_automatic_quota_retries_five_times_before_showing_error_and_uses_cached_voice(self):
        from types import SimpleNamespace

        from campuswidgets.widgets import WidgetOptions, QuotaPanel

        fixture = """
import json, sys
initial = json.loads(sys.stdin.readline())
print(json.dumps({"id": initial["id"], "result": {}}), flush=True)
sys.stdin.readline()
query = json.loads(sys.stdin.readline())
print(json.dumps({"id": query["id"], "error": {"message": "offline"}}), flush=True)
"""
        app = QCoreApplication.instance() or QCoreApplication([])
        loop = QEventLoop()
        reader = QuotaReader(app)
        now = datetime(2030, 1, 1)
        reader.windows = [QuotaWindow("5 小时", 82, None)]
        reader.updated = now
        statuses = []
        def changed():
            statuses.append((reader.pending, reader.status))
            if not reader.pending:
                loop.quit()
        reader.changed.connect(changed)
        timer = QTimer(singleShot=True, interval=10000)
        timer.timeout.connect(loop.quit)
        start = reader.process.start
        try:
            with (patch("campuswidgets.quota.codex_executable", return_value=sys.executable),
                  patch.object(reader.process, "start", side_effect=lambda path, _: start(path, ["-u", "-c", fixture])) as launched):
                timer.start()
                QTimer.singleShot(0, lambda: reader.refresh(automatic=True))
                loop.exec()
            self.assertEqual(launched.call_count, 6)
            self.assertEqual(sum("正在重试" in status for _, status in statuses), 5)
            self.assertTrue(all(pending for pending, _ in statuses[:-1]))
            self.assertIn("无法读取额度", statuses[-1][1])
            panel = SimpleNamespace(reader=reader, options=WidgetOptions(), tone="exusiai",
                                    sleep_copy=lambda: ("", "", "无缓存提示"))
            display = QuotaPanel.quota_text(panel, now)
            self.assertIn(QUOTA_VOICES["exusiai"][0], display)
            self.assertNotIn(QUOTA_VOICES["exusiai"][4], display)
            self.assertIn("无法读取额度", display)
        finally:
            timer.stop()
            reader.clear()
            reader.process.waitForFinished(3000)
            reader.deleteLater()

    def test_quota_tiers_and_seconds(self):
        for value, level in ((100, 0), (75, 0), (74.9, 1), (40, 1), (39, 2), (15, 2), (14, 3), (0.1, 3), (0, 4)):
            self.assertEqual(quota_level(value), level)
        self.assertIn("16:30:07", QuotaWindow("每周", 75, datetime(2030, 1, 1, 16, 30, 7)).text())
        self.assertIn("16:30:00", QuotaWindow("每周", 75, datetime(2030, 1, 1, 16, 30)).text())

    def test_new_theme_groups_keep_identically_named_avatars_separate(self):
        self.assertEqual(list(THEME_GROUPS), [
            "默认", "明日方舟", "明日方舟：终末地", "崩坏：星穹铁道", "绝区零", "原神", "崩坏3",
            "白银之城", "鸣潮", "战双帕弥什", "异环", "蔚蓝档案", "星塔旅人", "现实人物",
        ])
        self.assertEqual([group for group, keys in THEME_GROUPS.items() if not keys],
                         ["崩坏3", "战双帕弥什", "蔚蓝档案"])
        self.assertEqual(THEME_GROUPS["绝区零"], ("zzz_vivian", "zzz_norma"))
        self.assertEqual(PRESETS["zzz_vivian"], ("薇薇安", "lavender", "zzz_vivian"))
        self.assertEqual(PRESETS["zzz_norma"], ("诺姆", "blue", "zzz_norma"))
        self.assertEqual(AVATAR_FILES["zzz_vivian"], "zzz/zzz_vivian/avatar.png")
        self.assertEqual(AVATAR_FILES["zzz_norma"], "zzz/zzz_norma/avatar.png")
        self.assertEqual(AVATAR_FILES["stellasora_firefly"], "stellasora/stellasora_firefly/avatar.png")
        self.assertEqual(AVATAR_FILES["starrail_firefly"], "starrail/starrail_firefly/avatar.png")
        self.assertEqual(PRESETS["stellasora_firefly"][1], "orange")
        self.assertEqual(PRESETS["starrail_firefly"][1], "teal")
        self.assertEqual(PRESETS["eyjafjalla"], ("艾雅法拉/纯烬艾雅法拉", "pink", "eyjafjalla"))
        self.assertEqual(PRESETS["chen"], ("陈/假日威龙陈/赤刃明霄陈", "deep_blue", "chen"))
        self.assertEqual(PRESETS["talulah"], ("塔露拉", "gray", "talulah"))

    def test_quota_reset_green_thresholds(self):
        reset = datetime(2030, 1, 1, 16, 30)
        for label, seconds in (("5 小时", 180), ("每周", 10800)):
            quota = QuotaWindow(label, 80, reset)
            self.assertFalse(quota.nearing_reset(reset - timedelta(seconds=seconds + 1)))
            self.assertTrue(quota.nearing_reset(reset - timedelta(seconds=seconds)))
            self.assertTrue(quota.nearing_reset(reset - timedelta(seconds=1)))
            self.assertFalse(quota.nearing_reset(reset))
        self.assertFalse(QuotaWindow("每日", 80, reset).nearing_reset(reset - timedelta(seconds=1)))
