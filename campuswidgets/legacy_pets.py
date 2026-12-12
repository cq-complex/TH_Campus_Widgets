"""Read only pinned media from a previous local build. Never launch the old EXE."""
from copy import copy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import zlib

from .pet_assets import pet_skins
from .theme_engine import ENGINE


def migrate_previous(executable, store):
    index = json.loads(Path(__file__).with_name("legacy_pet_index.json").read_text("utf8"))
    with TemporaryDirectory() as tmp, Path(executable).open("rb") as stream:
        root = Path(tmp)
        engine = copy(ENGINE)
        engine.themes = dict(ENGINE.themes)
        for name, (offset, length, size, compressed, digest) in index.items():
            game, character = name.split("/")[:2]
            stream.seek(offset)
            data = stream.read(length)
            if sha256(data).hexdigest() != digest:
                raise ValueError("未匹配 0.23.9 原版素材，请用旧版资源管理器迁移后再打开本程序。")
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = zlib.decompress(data) if compressed else data
            if len(data) != size:
                raise ValueError("素材不完整")
            target.write_bytes(data)
            engine.themes[character] = replace(ENGINE.themes[character], folder=root / game / character)
        skins = pet_skins(engine, strict=True, verify_sources=False)
        for skin in skins.values():
            store.migrate_builtin(skin, engine)
        loaded = store.load_skins(ENGINE)
        missing = set(skins) - set(loaded)
        if missing:
            raise ValueError("以下素材无法加载，已保留本地文件，请检查：" + "、".join(sorted(missing)))
        return len(skins)
