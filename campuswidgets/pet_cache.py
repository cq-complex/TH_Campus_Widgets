"""Fixed-canvas, alpha-preserving WebP conversion shared by the tool and the app.

The conversion shell-outs to FFmpeg and streams raw alpha frames through
Python, so it runs on a worker thread and reports progress through
callbacks. Original resources are never modified; results go to render/.
"""

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
from statistics import median
from tempfile import mkdtemp

SIZE = 1000
REFERENCE_SIZE = 400
FPS = 24
COLOR_QUALITY = 97
COMPRESSION_LEVEL = 5
AFFECTS_BOUNDS = bytes(value if value > 8 else 0 for value in range(256))


class ConversionError(RuntimeError):
    """Raised when FFmpeg is missing, cancelled, or produces invalid output."""


def find_ffmpeg(configured=""):
    candidates = [configured] if configured else []
    candidates.append("ffmpeg")
    for candidate in candidates:
        if candidate and (path := shutil.which(candidate)):
            return Path(path)
    return None


@dataclass(frozen=True)
class BuildPlan:
    """Actions to convert plus the reference action used to align the floor."""
    actions: tuple[str, ...]
    reference: str


def plan_actions(folder, *, anchor_source=None):
    from .pet_assets import ACTIONS
    sources = {key: folder / f"{key}.webm" for key in ACTIONS if (folder / f"{key}.webm").is_file()}
    if not sources:
        return BuildPlan((), "")
    reference = "relax" if "relax" in sources else next(iter(sources))
    if "relax" not in sources and not anchor_source:
        raise ConversionError(f"Missing relax.webm and no anchor reference: {folder}")
    return BuildPlan(tuple(sources), reference)


def decode(ffmpeg, path):
    return [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-c:v", "libvpx-vp9", "-i", str(path), "-an"]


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


def scan(ffmpeg, path, *, cancel=None, on_frame=None):
    command = decode(ffmpeg, path) + [
        "-vf", f"scale={SIZE}:{SIZE},format=rgba,alphaextract", "-fps_mode", "passthrough",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    length = SIZE * SIZE
    boxes = []
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        try:
            while frame := process.stdout.read(length):
                if cancel is not None and cancel.is_set():
                    raise ConversionError("cancelled")
                if len(frame) != length:
                    raise ConversionError(f"Truncated alpha frames: {path}")
                boxes.append(bounds(frame.translate(AFFECTS_BOUNDS)))
                if on_frame is not None:
                    on_frame(len(boxes))
        except BaseException:
            process.stdout.close()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
            raise
        process.stdout.close()
        code = process.wait()
        if cancel is not None and cancel.is_set():
            raise ConversionError("cancelled")
        if code:
            raise ConversionError(f"FFmpeg failed while scanning {path.name} (exit {code})")
    boxes = [box for box in boxes if box]
    if not boxes or all(box == (0, 0, SIZE, SIZE) for box in boxes):
        raise ConversionError(f"No transparent character canvas: {path}")
    return boxes


def encode(ffmpeg, path, target, *, offset, width, height, top, quality, cancel=None):
    filters = (
        f"fps={FPS},scale={SIZE}:{SIZE}:flags=lanczos,format=rgba,"
        f"pad=iw:ih*3:0:{SIZE + offset}:color=black@0,"
        f"crop={width}:{height}:{crop_left(width)}:{SIZE + top}:exact=1,setsar=1"
    )
    process = subprocess.Popen(decode(ffmpeg, path) + [
        "-y", "-vf", filters, "-c:v", "libwebp_anim", "-lossless", "0", "-quality", str(quality),
        "-compression_level", str(COMPRESSION_LEVEL), "-pix_fmt", "bgra", "-loop", "1", str(target),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        while True:
            try:
                _, stderr = process.communicate(timeout=0.2 if cancel is not None else None)
                break
            except subprocess.TimeoutExpired:
                if cancel.is_set():
                    raise ConversionError("cancelled")
    except BaseException:
        process.terminate()
        process.wait(timeout=5)
        raise
    if cancel is not None and cancel.is_set():
        raise ConversionError("cancelled")
    if process.returncode:
        message = stderr.decode("utf-8", "replace").strip().splitlines()
        detail = message[-1] if message else f"exit {process.returncode}"
        raise ConversionError(f"FFmpeg failed while encoding {path.name}: {detail}")


def crop_left(width):
    """Horizontal origin of the centered crop taken from the square source canvas."""
    return (SIZE - width) // 2


def valid_cache(folder, actions, *, allow_cache_only=False):
    """Verify geometry, action coverage and hashes before using a render cache."""
    from .pet_assets import ACTIONS, asset_hash, read_animation_cache
    try:
        cache = read_animation_cache(folder, strict=True, verify_sources=False)
        if cache is None or not cache.clips or not set(actions) <= cache.clips.keys():
            return False
        metadata = json.loads(cache.manifest.read_text(encoding="utf-8"))
        if not metadata["clips"].keys() <= set(ACTIONS):
            return False
        for action in cache.clips:
            source = folder / f"{action}.webm"
            if source.is_file():
                if asset_hash(source) != metadata["clips"][action].get("source_sha256"):
                    return False
            elif not allow_cache_only:
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def build_skin(folder, ffmpeg, *, cancel=None, on_stage=None, on_progress=None,
               anchor_source=None, special_quality=COLOR_QUALITY, reuse_cache=True):
    """Convert every action of one skin folder in place; returns the manifest dict."""
    from .pet_assets import ACTIONS, CACHE_SCHEMA, asset_hash
    if protected_actions(folder):
        raise ConversionError("缺少匹配的原始动画，不能覆盖唯一可播放副本")
    plan = plan_actions(folder, anchor_source=anchor_source)
    if not plan.actions:
        raise ConversionError(f"Missing local animations: {folder}")
    if reuse_cache and valid_cache(folder, plan.actions):
        manifest = json.loads((folder / "render" / "manifest.json").read_text(encoding="utf-8"))
        if on_stage is not None:
            on_stage("reuse", len(plan.actions))
        return manifest
    sources = {action: folder / f"{action}.webm" for action in plan.actions}
    boxes = {}
    if on_stage is not None:
        on_stage("scan", len(plan.actions))
    for index, (action, path) in enumerate(sources.items()):
        boxes[action] = scan(ffmpeg, path, cancel=cancel,
                             on_frame=lambda count, action=action, index=index:
                             on_progress and on_progress(action, index, count))
    if cancel is not None and cancel.is_set():
        raise ConversionError("cancelled")
    reference = boxes.get("relax")
    if reference is None:
        reference = scan(ffmpeg, anchor_source, cancel=cancel)
    foot = round(median(box[3] for box in reference))
    offsets = {key: foot - round(median(box[3] for box in action_boxes)) if key in ("sit", "sleep") else 0
               for key, action_boxes in boxes.items()}
    padding = round(2 * SIZE / REFERENCE_SIZE)
    half = min(SIZE // 2, padding + max(max(SIZE // 2 - left, right - SIZE // 2)
                                  for group in boxes.values() for left, _, right, _ in group))
    top = min(y1 + offsets[key] for key, group in boxes.items() for _, y1, _, _ in group) - padding
    bottom = max(y2 + offsets[key] for key, group in boxes.items() for _, _, _, y2 in group) + padding
    width, height = half * 2, bottom - top
    from .pet_store import install_directory
    render = folder / "render"
    if render.is_dir() and any(clip.stem not in sources for clip in render.glob("*.webp")):
        raise ConversionError("部分动画没有原始文件，已保留原有缓存")
    staging = Path(mkdtemp(prefix=".staging-render-", dir=folder))
    index = {"schema_version": CACHE_SCHEMA, "size": [width, height], "anchor": [half, foot - top],
             "pixel_ratio": SIZE / REFERENCE_SIZE,
             "encoding": {"codec": "webp", "source_canvas": SIZE, "fps": FPS,
                          "input": "bgra", "color_quality": COLOR_QUALITY, "compression_level": COMPRESSION_LEVEL},
             "clips": {}}
    if on_stage is not None:
        on_stage("encode", len(plan.actions))
    try:
        for position, (key, path) in enumerate(sources.items()):
            target = staging / f"{key}.webp"
            quality = special_quality if key == "special" else COLOR_QUALITY
            if on_progress is not None:
                on_progress(key, position, len(plan.actions))
            encode(ffmpeg, path, target, offset=offsets[key], width=width, height=height, top=top,
                   quality=quality, cancel=cancel)
            index["clips"][key] = {"source_sha256": asset_hash(path), "cache_sha256": asset_hash(target)}
            if quality != COLOR_QUALITY:
                index["clips"][key]["color_quality"] = quality
        (staging / "manifest.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
        if cancel is not None and cancel.is_set():
            raise ConversionError("cancelled")
        install_directory(staging, render)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return index


def protected_actions(folder):
    """Render-only frames are installed assets, even in mixed source folders."""
    from .pet_assets import asset_hash
    render = folder / "render"
    clips = list(render.glob("*.webp"))
    if not clips:
        return []
    try:
        entries = json.loads((render / "manifest.json").read_text("utf-8"))["clips"]
        return [clip.stem for clip in clips
                if not (folder / f"{clip.stem}.webm").is_file()
                or asset_hash(folder / f"{clip.stem}.webm") != entries[clip.stem]["source_sha256"]]
    except (OSError, ValueError, KeyError, TypeError):
        return [clip.stem for clip in clips]


def clean_cache(folder):
    """Remove the regenerable render cache; returns the bytes freed."""
    render = folder / "render"
    if not render.is_dir():
        return 0
    if protected_actions(folder):
        raise ValueError("缺少匹配的原始动画，保留唯一可播放副本")
    total = sum(path.stat().st_size for path in render.rglob("*") if path.is_file())
    shutil.rmtree(render)
    return total
