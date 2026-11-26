import sys
import unittest
from unittest.mock import patch

from campuswidgets.startup import WindowsStartup


class StartupTests(unittest.TestCase):
    def test_frozen_startup_quotes_the_current_version_path(self):
        executable = r"C:\My Apps\CampusWidgets\0.1.1\CampusWidgets.exe"
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", executable):
            self.assertEqual(WindowsStartup("main.py").command(), f'"{executable}" --startup')

    def test_repair_rebinds_existing_registration_only(self):
        startup = WindowsStartup("main.py")
        with patch.object(startup, "_read", return_value="old version"), patch.object(startup, "set_enabled") as save:
            startup.repair_existing()
            save.assert_called_once_with(True)
            save.reset_mock()
            for current in (None, startup.command()):
                with patch.object(startup, "_read", return_value=current):
                    startup.repair_existing()
            save.assert_not_called()
