import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QSettings, QTimer

from campuswidgets.antigravity_quota import (
    AntigravityQuotaReader,
    antigravity_executable,
    parse_antigravity_quota,
)
from campuswidgets.calendar_schedule import quota_entries
from campuswidgets.countdown import QUOTA_CARD_ID, is_quota_card
from campuswidgets.quota import QuotaWindow
from campuswidgets.widgets import QuotaPanel, WidgetOptions


class AntigravityQuotaTests(unittest.TestCase):
    def test_parse_groups_prefers_gemini_as_primary(self):
        now = datetime(2026, 12, 24, 12, 0)
        reset_5h = (now.astimezone(timezone.utc) + timedelta(hours=3)).isoformat().replace("+00:00", "Z")
        reset_weekly = (now.astimezone(timezone.utc) + timedelta(days=4)).isoformat().replace("+00:00", "Z")
        payload = {
            "status": "SUCCESS",
            "command": {
                "name": "/usage",
                "data": {
                    "groups": [
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {
                                    "id": "3p-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "window": "5h",
                                    "remaining_fraction": 1.0,
                                    "reset_time": "1970-01-01T00:00:00Z",
                                },
                                {
                                    "id": "3p-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "window": "weekly",
                                    "remaining_fraction": 0.45,
                                    "reset_time": reset_weekly,
                                },
                            ],
                        },
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "window": "5h",
                                    "remaining_fraction": 0.85,
                                    "reset_time": reset_5h,
                                },
                                {
                                    "id": "gemini-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "window": "weekly",
                                    "remaining_fraction": 0.625,
                                    "reset_time": reset_weekly,
                                },
                            ],
                        },
                    ]
                },
            },
        }
        windows = parse_antigravity_quota(payload, now)
        self.assertEqual([w.label for w in windows], ["5 小时", "每周", "Claude/GPT · 5 小时", "Claude/GPT · 每周"])
        self.assertEqual([w.remaining for w in windows], [85, 62.5, 100, 45])
        self.assertTrue(all(w.provider == "Antigravity" for w in windows))
        self.assertFalse(windows[0].not_started)
        self.assertIsNotNone(windows[0].reset)
        self.assertFalse(windows[2].not_started)
        self.assertIsNone(windows[2].reset)

    def test_parse_edge_cases(self):
        now = datetime(2026, 12, 24, 12, 0)
        full_reset = (now.astimezone(timezone.utc) + timedelta(hours=5)).isoformat().replace("+00:00", "Z")
        direct = {
            "groups": [
                {
                    "name": "Gemini Models",
                    "buckets": [
                        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 1.0, "reset_time": full_reset},
                        {"id": "gemini-weekly", "window": "weekly", "remaining_percent": 75.0},
                        {"id": "bad", "window": "5h", "remaining_fraction": 1.5},
                    ],
                }
            ]
        }
        windows = parse_antigravity_quota(direct, now)
        self.assertEqual(len(windows), 2)
        self.assertTrue(windows[0].not_started)
        self.assertIsNone(windows[0].reset)
        self.assertFalse(windows[1].not_started)
        self.assertEqual(windows[1].remaining, 75)
        self.assertEqual(parse_antigravity_quota({"status": "ERROR", "groups": direct["groups"]}, now), [])
        self.assertEqual(parse_antigravity_quota({}, now), [])

    def test_unstarted_window_requires_full_unrounded_balance_and_matching_reset(self):
        now = datetime(2026, 12, 24, 12)
        for name, duration in (("5h", 18000), ("weekly", 604800)):
            for offset in (1, 0, -1, -2, -3):
                reset = now + timedelta(seconds=duration + offset)
                def sample(**fields):
                    bucket = dict(window=name, reset_time=reset.astimezone().isoformat(), **fields)
                    return parse_antigravity_quota({"groups": [{"buckets": [bucket]}]}, now)[0]
                for full in (sample(remaining_fraction=1), sample(remaining_percent=100)):
                    self.assertEqual(full.not_started, -2 <= offset <= 0)
                for partial in (sample(remaining_fraction=0.9999, remaining_percent=100),
                                sample(remaining_percent=99.99), sample(remaining_fraction=1, remaining_percent=99.99)):
                    self.assertAlmostEqual(partial.remaining, 99.99)
                    self.assertFalse(partial.not_started)
                    self.assertEqual(partial.reset, reset)

    def test_executable_resolution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            explicit = root / "custom-agy.exe"
            explicit.write_bytes(b"")
            self.assertEqual(antigravity_executable(str(explicit)), str(explicit))
            self.assertEqual(antigravity_executable(str(root / "missing.exe")), "")
            local_bin = root / "agy" / "bin" / "agy.exe"
            local_bin.parent.mkdir(parents=True)
            local_bin.write_bytes(b"")
            with patch("campuswidgets.antigravity_quota.which", return_value=None), \
                 patch.dict("os.environ", {"LOCALAPPDATA": str(root)}, clear=False):
                self.assertEqual(antigravity_executable(""), str(local_bin))

    def test_reader_reads_cli_json_and_handles_failure(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        with TemporaryDirectory() as tmp:
            script = Path(tmp) / "fake_agy.py"
            reset_5h = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
            payload = {
                "status": "SUCCESS",
                "command": {
                    "data": {
                        "groups": [{
                            "name": "Gemini Models",
                            "buckets": [{
                                "id": "gemini-5h",
                                "window": "5h",
                                "remaining_fraction": 0.5,
                                "reset_time": reset_5h,
                            }],
                        }]
                    }
                },
            }
            script.write_text(
                f"import sys\nprint({json.dumps(json.dumps(payload))})\n",
                encoding="utf-8",
            )
            reader = AntigravityQuotaReader(app)
            loop = QEventLoop()
            reader.changed.connect(lambda: loop.quit() if not reader.pending else None)

            def start_fake(_exe, _args):
                reader.process.start(sys.executable, [str(script)])

            with patch("campuswidgets.antigravity_quota.antigravity_executable", return_value=sys.executable), \
                 patch.object(reader.process, "start", side_effect=start_fake) as mock_start:
                # Avoid infinite recursion inside the patched start
                real_start = reader.process.__class__.start
                mock_start.side_effect = lambda _exe, _args: real_start(reader.process, sys.executable, [str(script)])
                reader.refresh()
                QTimer.singleShot(5000, loop.quit)
                loop.exec()
            self.assertFalse(reader.pending)
            self.assertEqual(reader.status, "")
            self.assertEqual(len(reader.windows), 1)
            self.assertEqual(reader.windows[0].remaining, 50)
            self.assertEqual(reader.windows[0].label, "5 小时")
            self.assertEqual(reader.windows[0].provider, "Antigravity")

            # Missing executable reports clear error without hanging
            with patch("campuswidgets.antigravity_quota.antigravity_executable", return_value=""):
                reader.refresh(automatic=False)
            self.assertFalse(reader.pending)
            self.assertIn("Antigravity CLI", reader.status)

            reader.clear()
            self.assertEqual(reader.windows, [])
            self.assertIsNone(reader.updated)

    def test_options_pace_and_pet_notices(self):
        from campuswidgets.window import CampusWindow

        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "settings.ini")
            settings = QSettings(path, QSettings.Format.IniFormat)
            settings.setValue("widgets/quota_enabled", True)
            settings.setValue("widgets/quota_overlay", True)
            settings.setValue("widgets/quota_provider", "antigravity")
            settings.setValue("widgets/antigravity_path", r"C:\tools\agy.exe")
            settings.sync()
            options = WidgetOptions.load(QSettings(path, QSettings.Format.IniFormat))
            self.assertEqual(options.providers, ("antigravity",))
            self.assertEqual(options.overlay_providers, ("antigravity",))
            self.assertEqual(options.antigravity_path, r"C:\tools\agy.exe")

        self.assertTrue(is_quota_card(f"{QUOTA_CARD_ID}:antigravity"))
        now = datetime(2026, 12, 24, 10, 0)
        end = now + timedelta(days=6)
        weekly = QuotaWindow("每周", 50, end, provider="Antigravity")
        panel = SimpleNamespace(
            options=WidgetOptions(quota_provider="antigravity"),
            reader=SimpleNamespace(windows=[weekly], updated=now, status="", restricted=False),
            tone="default",
            sleep_copy=lambda: ("", "", ""),
        )
        self.assertIn("每周额度消耗偏快", QuotaPanel.quota_text(panel, now))

        owner = SimpleNamespace(
            widgets=SimpleNamespace(
                options=WidgetOptions(quota_enabled=True, quota_extra="antigravity"),
                quotas={
                    "codex": SimpleNamespace(reader=SimpleNamespace(windows=[QuotaWindow("5 小时", 10, now + timedelta(hours=2), provider="Codex")])),
                    "antigravity": SimpleNamespace(reader=SimpleNamespace(windows=[QuotaWindow("5 小时", 10, now + timedelta(hours=2), provider="Antigravity")])),
                },
            ),
            quota_pet_states={},
            settings=Mock(),
            desktop_pet=Mock(),
        )
        owner.settings.value.return_value = {}
        entries = list(quota_entries(CampusWindow.quota_windows(owner), now, end))
        self.assertEqual(len({e.id for e in entries}), 2)
        for provider in ("codex", "antigravity"):
            CampusWindow.check_quota_pet_notices(owner, now, fresh_provider=provider)
        self.assertEqual(
            {call.kwargs["window"] for call in owner.desktop_pet.speak.call_args_list},
            {"ChatGPT · 5 小时", "Antigravity · 5 小时"},
        )


if __name__ == "__main__":
    unittest.main()
