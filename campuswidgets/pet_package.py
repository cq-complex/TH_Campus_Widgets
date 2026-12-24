"""Install the verified offline Pets foundation without replacing local skins."""
import hashlib
import json
from pathlib import Path
import shutil
from zipfile import ZipFile

from . import __version__
from .pet_assets import asset_hash
from .pet_store import PetStore, resource_staging

# Only byte-identical, reviewed offline releases may enter the staging directory.
RELEASES = {
    "7ea0c6fc2a7380ed0fff0f57de235e36fb2482e2544f5be9956f2ed0f1dac13b": "0.1.0",
    "6c2d3d7da9a71f1101fd8cc7ad788835bd6ac72b37f900a3e7c1887137bb0483": "0.1.1",
}


def version(value):
    return tuple(map(int, value.split(".")))


def stage_package(path, root):
    with Path(path).open("rb") as source:
        release = RELEASES.get(hashlib.file_digest(source, "sha256").hexdigest())
        if not release:
            raise ValueError("未知版本或文件校验失败，请使用对应版本的完整资源包。")
        source.seek(0)
        with ZipFile(source) as archive:
            catalog = json.loads(archive.read("package.json"))
            if (catalog["schema_version"] != 1 or catalog["package_version"] != release
                    or version(catalog["min_app_version"]) > version(__version__)):
                raise ValueError("资源包版本与程序不兼容。")
            for name in archive.namelist():
                if name != "package.json":
                    archive.extract(name, root)
    staged = PetStore(root)
    if set(staged.scan()) != set(catalog["units"]):
        raise ValueError("资源清单不完整。")
    for key in catalog["units"]:
        if not staged.locate_skin(key):
            raise ValueError(f"无法读取资源 {key}")
    return staged


def plan(store, staged):
    additions = []
    store.scan()
    for key, record in staged.scan().items():
        target = store.skin_folder(*key.split("/"))
        store._check_target(target)
        if target in store.denied:
            target = store.recovery_folder(target)
        if not target.exists():
            additions.append((record.folder, target))
            continue
        # Existing source files and personal display metadata belong to the user.
        if store.locate_skin(key) is None:
            raise ValueError(f"本地同名资源不可用，请先检查或备份：{key}")
        for path in record.folder.rglob("*"):
            if path.is_file() and path.name != "skin.json":
                current = target / path.relative_to(record.folder)
                if not current.is_file() or asset_hash(current) != asset_hash(path):
                    raise ValueError(f"本地版本有差异，已停止安装并保留原文件：{key}/{path.name}")
    return additions


def install_package(store, path, engine, confirm):
    store.ensure_folder()
    tmp = resource_staging(store.folder, ".install-")
    try:
        staged = stage_package(path, tmp)
        store.invalidate()
        additions = plan(store, staged)
        names = [dest.relative_to(store.folder).as_posix() for _, dest in additions]
        if not additions or not confirm(names):
            return 0
        moved = []
        try:
            for src, dest in additions:
                store._check_target(dest)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    raise ValueError("安装期间资源库发生变化。")
                src.rename(dest)
                moved.append((src, dest))
            store.invalidate()
            loaded = store.load_skins(engine)
            for key in staged.scan():
                if not store.locate_skin(key) or (not key.endswith("/base_medic") and key not in loaded):
                    raise ValueError(f"安装后加载校验失败：{key}")
        except Exception:
            for src, dest in reversed(moved):
                dest.rename(src)
            store.invalidate()
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return len(moved)
