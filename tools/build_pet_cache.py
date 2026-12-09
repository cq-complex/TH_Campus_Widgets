"""Build fixed-canvas, alpha-preserving WebP caches from the supplied WebM files."""

from argparse import ArgumentParser
from pathlib import Path

from campuswidgets.pet_cache import COLOR_QUALITY, ConversionError, build_skin, find_ffmpeg


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("skins", nargs="+", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--anchor-source", type=Path, help="Fallback relax.webm for folders with only some actions")
    parser.add_argument("--special-quality", type=int, default=COLOR_QUALITY, metavar="0–100")
    args = parser.parse_args()
    if not 0 <= args.special_quality <= 100:
        parser.error("--special-quality must be between 0 and 100")
    ffmpeg = find_ffmpeg(args.ffmpeg)
    if ffmpeg is None:
        parser.error("FFmpeg with libvpx and libwebp is required (set --ffmpeg or PATH)")
    status = 0
    for skin in args.skins:
        try:
            manifest = build_skin(skin, ffmpeg, anchor_source=args.anchor_source,
                                  special_quality=args.special_quality, reuse_cache=False)
        except (ConversionError, OSError, ValueError) as error:
            print(error)
            status = 1
        else:
            print(f"{skin.name}: {manifest['size'][0]}x{manifest['size'][1]}, floor {manifest['anchor'][1]}, "
                  f"{len(manifest['clips'])} animations")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
