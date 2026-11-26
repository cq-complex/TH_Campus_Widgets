import unittest
from unittest.mock import patch

from campuswidgets.display import DisplaySample, LoginDisplayGate


class DisplayTests(unittest.TestCase):
    def test_login_waits_for_scale_to_settle(self):
        with patch("campuswidgets.display.monotonic", return_value=0):
            gate = LoginDisplayGate()
        initial = DisplaySample(1, 100, 96, 1.0)
        settled = DisplaySample(1, 150, 144, 1.5)
        self.assertEqual(gate.check(initial, 0), "wait")
        self.assertEqual(gate.check(settled, 3), "wait")
        self.assertEqual(gate.check(settled, 4), "wait")
        self.assertEqual(gate.check(settled, 5), "show")

    def test_only_one_retry_for_a_persistent_mismatch(self):
        with patch("campuswidgets.display.monotonic", return_value=0):
            gate = LoginDisplayGate()
        mismatch = DisplaySample(1, 150, 144, 1.0)
        self.assertEqual(gate.check(mismatch, 0), "wait")
        self.assertEqual(gate.check(mismatch, 10), "retry")
        self.assertEqual(gate.check(mismatch, 10, already_retried=True), "show")

    def test_no_retry_without_monitor_scale(self):
        with patch("campuswidgets.display.monotonic", return_value=0):
            gate = LoginDisplayGate()
        unavailable = DisplaySample(0, 0, 96, 1.0)
        self.assertEqual(gate.check(unavailable, 10), "show")

    def test_delayed_widget_scale_mismatch_after_show(self):
        with patch("campuswidgets.display.monotonic", return_value=0):
            gate = LoginDisplayGate()
        late = DisplaySample(1, 150, 144, 1.5, 1.0)
        self.assertEqual(gate.check_visible(late, 13, True), "wait")
        self.assertEqual(gate.check_visible(late, 16, True), "retry")
        self.assertEqual(gate.check_visible(late, 16, False), "wait")
