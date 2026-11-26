import tempfile
import unittest
from pathlib import Path

from campuswidgets.data_reset import DATA_FILES, remove_data_files


class DataResetTests(unittest.TestCase):
    def test_remove_owned_data_across_roots_preserving_exports(self):
        with tempfile.TemporaryDirectory() as temporary:
            roots = [Path(temporary) / scope / "CampusWidgets" for scope in ("Local", "Roaming")]
            for folder in roots:
                folder.mkdir(parents=True)
                for name in (*DATA_FILES, "instance.lock", "课程备份.json", "CampusWidgets.exe"):
                    (folder / name).touch()
            self.assertEqual(remove_data_files(roots), [])
            for folder in roots:
                self.assertEqual({path.name for path in folder.iterdir()},
                                 {"instance.lock", "课程备份.json", "CampusWidgets.exe"})

    def test_reset_reports_failed_artifacts_and_keeps_cleaning(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocked = root / "campuswidgets.sqlite3"
            blocked.mkdir()
            settings = root / "settings.ini"
            settings.touch()
            self.assertEqual(remove_data_files([root]), [str(blocked)])
            self.assertFalse(settings.exists())
