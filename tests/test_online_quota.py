import unittest
from datetime import datetime, timezone
from campuswidgets.online_quota import BEIJING, parse_balance, parse_plan, tariff


class OnlineQuotaTests(unittest.TestCase):
    def test_beijing(self):
        for hour in range(24):
            now = datetime(2026, 12, 14, hour, tzinfo=BEIJING)
            self.assertEqual(tariff(now.astimezone(timezone.utc))[0], 9 <= hour < 12 or 14 <= hour < 18)
        for day in ((2026, 12, 13), (2027, 2, 8)):
            self.assertFalse(tariff(datetime(*day, 10, tzinfo=BEIJING))[0])

    def test_clock_and_currency_threshold(self):
        from campuswidgets.online_quota import balance_progress, tariff_clock
        for source, target in (("08:50", "梁文峰"), ("11:50", "梁文谷"),
                               ("13:50", "梁文峰"), ("17:50", "梁文谷")):
            now = datetime.fromisoformat("2026-12-14T" + source + ":00+08:00")
            state = tariff_clock(now, 600, True)
            self.assertEqual((state["following"], state["remaining"], state["total"]), (target, 600, 600))
            self.assertFalse(tariff_clock(now, 599)["advance"])
        weekend = tariff_clock(datetime(2026, 12, 18, 18, tzinfo=BEIJING), 600)
        self.assertEqual(weekend["remaining"], 63 * 3600)
        self.assertFalse(weekend["peak"])
        self.assertEqual(balance_progress("4.99", 1000), 4990)
        self.assertEqual(balance_progress("-1", 1000), 0)
        self.assertIsNone(balance_progress("10", 1000))
        self.assertIsNone(balance_progress(None, 1000))
        self.assertIsNone(balance_progress("0", 0))

    def test_balance(self):
        row = dict(currency='CNY', total_balance='12.30', granted_balance='1', topped_up_balance='11.30')
        self.assertIn('12.30 CNY', parse_balance(dict(is_available=True, balance_infos=[row])))
        with self.assertRaises(ValueError):
            parse_balance(dict(is_available=False, balance_infos=[]))

    def test_plan(self):
        row = dict(type='TOKENS_LIMIT', unit=3, number=5, percentage=27, nextResetTime=1800000000000)
        result = parse_plan(dict(data=dict(limits=[row, dict(row, unit=6, percentage=100), dict(row, type='TIME_LIMIT')])))
        self.assertEqual([w.remaining for w in result], [73, 0])
        self.assertEqual(result[0].reset.timestamp(), 1800000000)
        with self.assertRaises(ValueError):
            parse_plan(dict(data=dict(limits=[])))
