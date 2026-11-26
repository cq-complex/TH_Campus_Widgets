import logging
import subprocess
import sys
from pathlib import Path


class WindowsStartup:
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    name = "CampusWidgets"

    def __init__(self, script):
        self.script = Path(script).resolve()

    def command(self):
        executable = Path(sys.executable)
        arguments = ["--startup"]
        if not getattr(sys, "frozen", False):
            pythonw = executable.with_name("pythonw.exe")
            if pythonw.is_file():
                executable = pythonw
            arguments.insert(0, str(self.script))
        return f'"{executable}" {subprocess.list2cmdline(arguments)}'

    def _read(self):
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as registry:
                return winreg.QueryValueEx(registry, self.name)[0]
        except FileNotFoundError:
            return None

    def enabled(self):
        try:
            return self._read() == self.command()
        except OSError:
            logging.exception("Could not read startup entry")
            return False

    def repair_existing(self):
        current = self._read()
        if current and current != self.command():
            # Keep the same Run entry identity so Windows retains the user's startup-app preference.
            self.set_enabled(True)
            logging.info("Updated the existing CampusWidgets startup target")

    def set_enabled(self, enabled):
        import winreg

        value = self.command() if enabled else None
        if value and len(value) > 260:
            raise OSError("The Windows startup command is longer than 260 characters.")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.key, 0, winreg.KEY_SET_VALUE) as registry:
            if value:
                winreg.SetValueEx(registry, self.name, 0, winreg.REG_SZ, value)
            else:
                try:
                    winreg.DeleteValue(registry, self.name)
                except FileNotFoundError:
                    pass
        if self._read() != value:
            raise OSError("Could not verify the Windows startup entry.")

    def clear(self):
        import winreg

        self.set_enabled(False)
        approved = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
        for entry in ("Run", "Run32"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{approved}\\{entry}",
                                    0, winreg.KEY_SET_VALUE) as registry:
                    winreg.DeleteValue(registry, self.name)
            except FileNotFoundError:
                pass
