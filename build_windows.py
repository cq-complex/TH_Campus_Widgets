"""Build the Windows executable without DLLs from unrelated PATH entries."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from campuswidgets import __version__
from campuswidgets.pet_assets import pet_skins
from campuswidgets.theme_engine import ThemeEngine
from campuswidgets.theme_engine.validate import validate


def stage_runtime_themes(source, target):
    def ignore(folder, names):
        excluded = {"__pycache__"}
        if len(Path(folder).relative_to(source).parts) == 2:
            excluded.add("pet")
        return excluded.intersection(names)

    shutil.copytree(source, target, ignore=ignore)
    skins = pet_skins(ThemeEngine(source, strict=True)).values()
    files = dict.fromkeys(item for skin in skins for item in skin.runtime_files())
    for item in files:
        destination = target / item.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
    pet_skins(ThemeEngine(target, strict=True), strict=True, verify_sources=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distpath", default=f"dist/{__version__}", help="Output directory relative to the project")
    args = parser.parse_args()
    project = Path(__file__).resolve().parent
    issues, _ = validate(project / "themes")
    if issues:
        parser.error("\n".join(issues))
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
    with TemporaryDirectory(prefix="runtime-themes-", dir=version_file.parent) as workspace:
        runtime = Path(workspace) / "themes"
        stage_runtime_themes(project / "themes", runtime)
        return subprocess.call(
            [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
             "--windowed", "--name", "CampusWidgets", "--distpath", args.distpath,
             "--version-file", str(version_file), "--manifest", "windows.manifest",
             "--add-data", f"{runtime}:themes", "--add-data", f"{project / 'CHANGELOG.md'}:.", "main.py"],
            cwd=project, env=env,
        )


if __name__ == "__main__":
    raise SystemExit(main())
