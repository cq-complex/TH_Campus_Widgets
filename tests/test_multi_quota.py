import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QSettings

from campuswidgets.countdown import QUOTA_CARD_ID, is_quota_card
from campuswidgets.online_quota import BEIJING, BalanceReader
from campuswidgets.quota import QuotaWindow
from campuswidgets.widgets import QuotaPanel, WidgetOptions, WidgetsPanel


class MultiQuotaTests(unittest.TestCase):
    def test_weekly_only_accounts_have_no_placeholder_short_window(self):
        from campuswidgets.antigravity_quota import parse_antigravity_quota
        from campuswidgets.online_quota import parse_plan
        from campuswidgets.quota import parse_quota

        now = datetime(2026, 12, 25)
        samples = (
            (parse_quota({"rateLimits": {"primary": None, "secondary": {
                "windowDurationMins": 10080, "usedPercent": 100}}}, now), 0),
            (parse_antigravity_quota({"groups": [{"name": "Gemini", "buckets": [
                {"window": "weekly", "remaining_fraction": 1.0}]}]}, now), 100),
            (parse_plan({"data": {"limits": [
                {"type": "TOKENS_LIMIT", "unit": 6, "percentage": 27}]}}), 73),
        )
        for windows, expected in samples:
            with self.subTest(windows=windows):
                panel = SimpleNamespace(reader=SimpleNamespace(windows=windows))
                self.assertEqual(QuotaPanel.quota_remaining(panel), {"每周": expected})

    def test_upgrade_and_reopen(self):
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "settings.ini")
            settings = QSettings(path, QSettings.Format.IniFormat)
            settings.setValue("widgets/quota_enabled", True)
            settings.setValue("widgets/quota_overlay", True)
            settings.setValue("widgets/quota_provider", "zcode")
            self.assertEqual(WidgetOptions.load(settings).overlay_providers, ("zcode",))
            settings.setValue("widgets/quota_extra", "codex,deepseek,unknown,deepseek,zcode")
            settings.setValue("widgets/quota_hidden", "deepseek")
            settings.sync()
            options = WidgetOptions.load(QSettings(path, QSettings.Format.IniFormat))
            self.assertEqual(options.providers, ("zcode", "codex", "deepseek"))
            self.assertEqual(options.overlay_providers, ("zcode", "codex"))
            self.assertEqual(replace(options, quota_enabled=False).overlay_providers, ())
            self.assertEqual(replace(options, quota_overlay=False).overlay_providers, ())

    def test_paused_provider_ignores_reset_even_after_restart(self):
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "paused.ini")
            settings = QSettings(path, QSettings.Format.IniFormat)
            settings.setValue("widgets/quota_enabled", True)
            settings.setValue("widgets/quota_paused", "codex")
            settings.sync()
            options = WidgetOptions.load(QSettings(path, QSettings.Format.IniFormat))
            now = datetime(2026, 12, 24)
            panel = SimpleNamespace(options=options, attempted_quota_resets={}, refresh_quota_once=Mock(),
                                    reader=SimpleNamespace(pending=False, windows=[QuotaWindow("5 小时", 10, now)]))
            panel.auto_query = QuotaPanel.auto_query.fget(panel)
            QuotaPanel.tick(panel, now)
            panel.refresh_quota_once.assert_not_called()
            panel.options = replace(options, quota_provider="zcode")
            panel.auto_query = QuotaPanel.auto_query.fget(panel)
            QuotaPanel.tick(panel, now)
            panel.refresh_quota_once.assert_called_once_with(at_reset={"5 小时": now}, automatic=True)

    def test_balance_threshold_and_tariff_order(self):
        now = datetime(2026, 12, 14, 8, 55, 0, 350000, tzinfo=BEIJING)
        reader = Mock(spec=BalanceReader)
        panel = SimpleNamespace(reader=reader, options=WidgetOptions(deepseek_progress=False))
        at_nine = "2026-12-14T09:00:00+08:00"
        for funds in ({}, {"USD": "0.01"}, {"CNY": "10.00"}, {"CNY": "12"}):
            reader.amounts = funds
            self.assertEqual(QuotaPanel.sort_due(panel, now), at_nine)
        for balance in ("9.99", "0", "-1"):
            reader.amounts = {"CNY": balance}
            self.assertEqual(QuotaPanel.sort_due(panel, now), datetime.min.isoformat())
        panel.options = replace(panel.options, deepseek_low_fen=0)
        self.assertEqual(QuotaPanel.sort_due(panel, now), at_nine)
        self.assertEqual(QuotaPanel.sort_due(panel, now + timedelta(minutes=5)), "2026-12-14T12:00:00+08:00")

    def test_reset_sort_and_provider_routing(self):
        now = datetime(2026, 12, 14, 9)
        windows = [QuotaWindow("每周", 1, now + timedelta(days=3)),
                   QuotaWindow("5 小时", 10, now + timedelta(seconds=2))]
        panel = SimpleNamespace(reader=SimpleNamespace(windows=windows))
        self.assertEqual(QuotaPanel.sort_due(panel, now), "2026-12-14T09:00:02")
        self.assertEqual(QuotaPanel.sort_due(panel, now + timedelta(minutes=1)), "2026-12-17T09:00:00")
        self.assertTrue(is_quota_card(QUOTA_CARD_ID))
        self.assertTrue(is_quota_card(QUOTA_CARD_ID + ":deepseek"))
        self.assertFalse(is_quota_card(QUOTA_CARD_ID + "-unrelated"))
        widgets = SimpleNamespace(quotas={"deepseek": Mock(), "codex": Mock()}, quota_changed=Mock())
        WidgetsPanel.refresh_provider(widgets, "deepseek")
        widgets.quotas["deepseek"].refresh_quota_once.assert_called_once()
        widgets.quotas["codex"].refresh_quota_once.assert_not_called()
        WidgetsPanel.refresh_quota_once(widgets)
        self.assertEqual(widgets.quotas["deepseek"].refresh_quota_once.call_count, 2)
        widgets.quotas["codex"].refresh_quota_once.assert_called_once()
        self.assertFalse(widgets.refreshing_all)
        widgets.quota_changed.emit.assert_called_once()

    def test_same_label_reminders_and_timeline_do_not_collide(self):
        from campuswidgets.window import CampusWindow
        from campuswidgets.calendar_schedule import quota_entries

        now = datetime(2026, 12, 14, 9)
        end = now + timedelta(hours=2)
        providers = {}
        for key, label in (("codex", "Codex"), ("zcode", "ZCode")):
            windows = [QuotaWindow("5 小时", 10, end, provider=label)]
            providers[key] = SimpleNamespace(reader=SimpleNamespace(windows=windows))
        owner = SimpleNamespace(widgets=SimpleNamespace(options=WidgetOptions(quota_enabled=True, quota_extra="zcode"),
                                                         quotas=providers),
                                quota_pet_states={}, settings=Mock(), desktop_pet=Mock())
        owner.settings.value.return_value = {}
        entries = list(quota_entries(CampusWindow.quota_windows(owner), now, end + timedelta(hours=1)))
        self.assertEqual(len({entry.id for entry in entries}), 2)
        for provider in ("codex", "zcode", "codex"):
            CampusWindow.check_quota_pet_notices(owner, now, fresh_provider=provider)
        self.assertEqual(owner.desktop_pet.speak.call_count, 2)
        self.assertEqual({call.kwargs["window"] for call in owner.desktop_pet.speak.call_args_list},
                         {"ChatGPT · 5 小时", "ZCode · 5 小时"})
