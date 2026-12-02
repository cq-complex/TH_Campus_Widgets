"""Build fixed-canvas, alpha-preserving WebP caches from the supplied WebM files."""

from argparse import ArgumentParser
import json
from pathlib import Path
from statistics import median
import subprocess

from campuswidgets.pet_assets import ACTIONS, CACHE_SCHEMA, asset_hash

SIZE = 1000
REFERENCE_SIZE = 400
FPS = 24
COLOR_QUALITY = 97
COMPRESSION_LEVEL = 5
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
    length = SIZE * SIZE
    boxes = []
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        while frame := process.stdout.read(length):
            if len(frame) != length:
                raise ValueError(f"Truncated alpha frames: {path}")
            box = bounds(frame.translate(AFFECTS_BOUNDS))
            if box:
                boxes.append(box)
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)
    if not boxes or all(box == (0, 0, SIZE, SIZE) for box in boxes):
        raise ValueError(f"No transparent character canvas: {path}")
    return boxes


def build(skin, ffmpeg, *, anchor_source=None, special_quality=COLOR_QUALITY):
    sources = {key: skin / f"{key}.webm" for key in ACTIONS if (skin / f"{key}.webm").is_file()}
    if not sources or ("relax" not in sources and anchor_source is None):
        raise ValueError(f"Missing local animations or relax anchor reference: {skin}")
    boxes = {key: scan(ffmpeg, path) for key, path in sources.items()}
    reference = boxes.get("relax")
    if reference is None:
        reference = scan(ffmpeg, anchor_source)
    foot = round(median(box[3] for box in reference))
    offsets = {key: foot - round(median(box[3] for box in action_boxes)) if key in ("sit", "sleep") else 0
               for key, action_boxes in boxes.items()}
    padding = round(2 * SIZE / REFERENCE_SIZE)
    half = min(SIZE // 2, padding + max(max(SIZE // 2 - left, right - SIZE // 2)
                                  for group in boxes.values() for left, _, right, _ in group))
    top = min(y1 + offsets[key] for key, group in boxes.items() for _, y1, _, _ in group) - padding
    bottom = max(y2 + offsets[key] for key, group in boxes.items() for _, _, _, y2 in group) + padding
    width, height = half * 2, bottom - top
    render = skin / "render"
    render.mkdir(exist_ok=True)
    index = {"schema_version": CACHE_SCHEMA, "size": [width, height], "anchor": [half, foot - top],
             "pixel_ratio": SIZE / REFERENCE_SIZE,
             "encoding": {"codec": "webp", "source_canvas": SIZE, "fps": FPS,
                          "input": "bgra", "color_quality": COLOR_QUALITY, "compression_level": COMPRESSION_LEVEL},
             "clips": {}}
    for key, path in sources.items():
        target = render / f"{key}.webp"
        quality = special_quality if key == "special" else COLOR_QUALITY
        filters = (
            f"fps={FPS},scale={SIZE}:{SIZE}:flags=lanczos,format=rgba,"
            f"pad=iw:ih*3:0:{SIZE + offsets[key]}:color=black@0,"
            f"crop={width}:{height}:{SIZE // 2 - half}:{SIZE + top}:exact=1,setsar=1"
        )
        subprocess.run(decode(ffmpeg, path) + [
            "-y", "-vf", filters, "-c:v", "libwebp_anim", "-lossless", "0", "-quality", str(quality),
            "-compression_level", str(COMPRESSION_LEVEL), "-pix_fmt", "bgra", "-loop", "1", str(target),
        ], check=True)
        index["clips"][key] = {"source_sha256": asset_hash(path), "cache_sha256": asset_hash(target)}
        if quality != COLOR_QUALITY:
            index["clips"][key]["color_quality"] = quality
    (render / "manifest.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    print(f"{skin.name}: {width}x{height}, floor {foot - top}, {len(sources)} animations")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("skins", nargs="+", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--anchor-source", type=Path, help="Fallback relax.webm for folders with only some actions")
    parser.add_argument("--special-quality", type=int, default=COLOR_QUALITY, metavar="0–100")
    args = parser.parse_args()
    if not 0 <= args.special_quality <= 100:
        parser.error("--special-quality must be between 0 and 100")
    for skin in args.skins:
        build(skin, args.ffmpeg, anchor_source=args.anchor_source, special_quality=args.special_quality)


if __name__ == "__main__":
    main()
