"""Build the Windows executable without DLLs from unrelated PATH entries."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from campuswidgets import __version__
from campuswidgets.appearance import AVATAR_DIRECTORY, AVATAR_FILES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distpath", default=f"dist/{__version__}", help="Output directory relative to the project")
    args = parser.parse_args()
    project = Path(__file__).resolve().parent
    windows = Path(os.environ["SystemRoot"])
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join(map(str, (windows / "System32", windows)))
    version_file = project / "build" / "windows-version.txt"
    version_file.parent.mkdir(exist_ok=True)
    version_tuple = tuple(map(int, __version__.split("."))) + (0,)
    version_file.write_text(f"""
VSVersionInfo(
    ffi=FixedFileInfo(filevers={version_tuple!r}, prodvers={version_tuple!r}, mask=0x3f,
                      flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', 'CampusWidgets'),
            StringStruct('FileVersion', '{__version__}'),
            StringStruct('ProductName', 'CampusWidgets'),
            StringStruct('ProductVersion', '{__version__}'),
        ])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])]),
    ],
)
""", encoding="utf-8")
    avatar_args = []
    for name in AVATAR_FILES.values():
        avatar = Path(AVATAR_DIRECTORY) / name
        avatar_args.extend(("--add-data", f"{avatar.as_posix()}:{avatar.parent.as_posix()}"))
    return subprocess.call(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
         "--windowed", "--name", "CampusWidgets", "--distpath", args.distpath,
         "--version-file", str(version_file), "--manifest", "windows.manifest", *avatar_args, "main.py"],
        cwd=project, env=env,
    )


if __name__ == "__main__":
    raise SystemExit(main())
