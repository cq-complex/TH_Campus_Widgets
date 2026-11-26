import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from shutil import copyfile


VERSION_FILE = "profile-version.json"
PROFILE_INPUTS = ("settings.ini", "campuswidgets.sqlite3", "campuswidgets.sqlite3-wal", "campuswidgets.sqlite3-journal")


def version_parts(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", value):
        raise ValueError("无法识别数据版本。")
    return tuple(map(int, value.split(".")))


def newer_profile_version(folder, app_version):
    try:
        data = json.loads((folder / VERSION_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ValueError("无法识别数据版本。")
    saved = data.get("version")
    return saved if version_parts(saved) > version_parts(app_version) else None


def mark_profile_version(folder, app_version):
    if newer_profile_version(folder, app_version):
        raise ValueError("不能覆盖由更新版本创建的数据标记。")
    path = folder / VERSION_FILE
    content = json.dumps({"version": app_version}) + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return
    temporary = path.with_suffix(".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def copy_profile(source, destination):
    # The caller holds the profile lock. Copy WAL/journal data too, and let
    # SQLite rebuild shared memory and recover transactions in the copy.
    for name in PROFILE_INPUTS:
        path = source / name
        try:
            copyfile(path, destination / name)
        except FileNotFoundError:
            if name == "campuswidgets.sqlite3":
                raise


def check_copied_database(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as database:
        if database.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise ValueError("数据库副本未通过完整性检查。")


def validate_copied_store(store):
    store.courses()
    store.events()
    store.timetable.export_data()
    store.active_countdowns(datetime.now())


class CompatibilityStartup:
    def enabled(self):
        return False
