import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from campuswidgets.profile import check_copied_database, copy_profile, mark_profile_version, newer_profile_version


class ProfileTests(unittest.TestCase):
    def test_newer_version_is_numeric_and_cannot_be_overwritten(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            self.assertIsNone(newer_profile_version(folder, "0.9.3"))
            mark_profile_version(folder, "0.10.0")
            self.assertEqual(newer_profile_version(folder, "0.9.3"), "0.10.0")
            self.assertIsNone(newer_profile_version(folder, "0.10.0"))
            with self.assertRaises(ValueError):
                mark_profile_version(folder, "0.9.3")

    def test_snapshot_replays_wal_and_keeps_original_untouched(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            copy = folder / "copy"
            copy.mkdir()
            original = folder / "campuswidgets.sqlite3"
            with closing(sqlite3.connect(original)) as live:
                live.execute("PRAGMA journal_mode = WAL")
                live.execute("CREATE TABLE test (value TEXT)")
                live.execute("INSERT INTO test VALUES ('original')")
                live.commit()
                (folder / "settings.ini").write_text("[General]\nvalue=original\n", encoding="utf-8")
                before = {file.name: file.read_bytes() for file in folder.iterdir() if file.is_file()}
                copy_profile(folder, copy)
                copied_db = copy / original.name
                check_copied_database(copied_db)
                with closing(sqlite3.connect(copied_db)) as temporary:
                    self.assertEqual(temporary.execute("SELECT value FROM test").fetchone(), ("original",))
                    temporary.execute("UPDATE test SET value = 'temporary'")
                    temporary.commit()
                (copy / "settings.ini").write_text("[General]\nvalue=temporary\n", encoding="utf-8")
                self.assertEqual(before, {name: (folder / name).read_bytes() for name in before})

    def test_missing_and_corrupt_data_cannot_open(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            with self.assertRaises(FileNotFoundError):
                copy_profile(folder, folder)
            path = folder / "campuswidgets.sqlite3"
            path.write_bytes(b"invalid database")
            with self.assertRaises(sqlite3.DatabaseError):
                check_copied_database(path)
