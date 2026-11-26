from pathlib import Path


DATA_FILES = (
    "campuswidgets.sqlite3", "campuswidgets.sqlite3-wal", "campuswidgets.sqlite3-shm",
    "campuswidgets.sqlite3-journal", "settings.ini", "settings.ini.lock",
    "campuswidgets.log", "campuswidgets.log.1", "campuswidgets.log.2",
)


def remove_data_files(folders):
    failures = []
    for folder in dict.fromkeys(Path(path) for path in folders):
        if folder.is_symlink() or folder.is_junction():
            failures.append(f"{folder}（目录已重定向）")
            continue
        for name in DATA_FILES:
            path = folder / name
            try:
                path.unlink(missing_ok=True)
            except OSError:
                failures.append(str(path))
    return failures
