"""Build fixed-canvas, alpha-preserving WebP caches from the supplied WebM files."""

from argparse import ArgumentParser
import json
from pathlib import Path
from statistics import median
import subprocess

from campuswidgets.pet_assets import ACTIONS, CACHE_SCHEMA, asset_hash

SIZE = 400
FPS = 24
AFFECTS_BOUNDS = bytes(value if value > 8 else 0 for value in range(256))


def decode(ffmpeg, path):
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-c:v", "libvpx-vp9", "-i", str(path), "-an"]


def bounds(frame):
    top, bottom = SIZE, -1
    left, right = SIZE, -1
    for y in range(SIZE):
        row = frame[y * SIZE:(y + 1) * SIZE]
        visible = row.strip(b"\0")
        if visible:
            x = len(row) - len(row.lstrip(b"\0"))
            left, right = min(left, x), max(right, x + len(visible) - 1)
            top, bottom = min(top, y), y
    return (left, top, right + 1, bottom + 1) if bottom >= 0 else None


def scan(ffmpeg, path):
    command = decode(ffmpeg, path) + [
        "-vf", f"scale={SIZE}:{SIZE},format=rgba,alphaextract", "-fps_mode", "passthrough",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    data = subprocess.check_output(command)
    length = SIZE * SIZE
    if len(data) % length:
        raise ValueError(f"Truncated alpha frames: {path}")
    boxes = [box for offset in range(0, len(data), length)
             if (box := bounds(data[offset:offset + length].translate(AFFECTS_BOUNDS)))]
    if not boxes or all(box == (0, 0, SIZE, SIZE) for box in boxes):
        raise ValueError(f"No transparent character canvas: {path}")
    return boxes


def build(skin, ffmpeg):
    sources = {key: skin / f"{key}.webm" for key in ACTIONS if (skin / f"{key}.webm").is_file()}
    if "relax" not in sources:
        raise ValueError(f"Missing relax animation: {skin}")
    boxes = {key: scan(ffmpeg, path) for key, path in sources.items()}
    foot = round(median(box[3] for box in boxes["relax"]))
    offsets = {key: foot - round(median(box[3] for box in action_boxes)) if key in ("sit", "sleep") else 0
               for key, action_boxes in boxes.items()}
    half = min(SIZE // 2, 2 + max(max(SIZE // 2 - left, right - SIZE // 2)
                                  for group in boxes.values() for left, _, right, _ in group))
    top = min(y1 + offsets[key] for key, group in boxes.items() for _, y1, _, _ in group) - 2
    bottom = max(y2 + offsets[key] for key, group in boxes.items() for _, _, _, y2 in group) + 2
    width, height = half * 2, bottom - top
    render = skin / "render"
    render.mkdir(exist_ok=True)
    index = {"schema_version": CACHE_SCHEMA, "size": [width, height], "anchor": [half, foot - top], "clips": {}}
    for key, path in sources.items():
        target = render / f"{key}.webp"
        filters = (
            f"fps={FPS},scale={SIZE}:{SIZE},format=rgba,"
            f"pad=iw:ih*3:0:{SIZE + offsets[key]}:color=black@0,"
            f"crop={width}:{height}:{SIZE // 2 - half}:{SIZE + top}:exact=1,setsar=1"
        )
        subprocess.run(decode(ffmpeg, path) + [
            "-y", "-vf", filters, "-c:v", "libwebp_anim", "-quality", "87",
            "-compression_level", "4", "-pix_fmt", "yuva420p", "-loop", "1", str(target),
        ], check=True)
        index["clips"][key] = {"source_sha256": asset_hash(path), "cache_sha256": asset_hash(target)}
    (render / "manifest.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    print(f"{skin.name}: {width}x{height}, floor {foot - top}, {len(sources)} animations")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("skins", nargs="+", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    for skin in args.skins:
        build(skin, args.ffmpeg)


if __name__ == "__main__":
    main()
