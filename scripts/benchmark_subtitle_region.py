"""Exercise the real detector on temporary FFmpeg fixtures and optional local videos."""
import argparse
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import ocr_processor
from services import subtitle_region as detector


def fixtures(folder):
    def text(label, y, when="1", x="(w-text_w)/2"):
        return (f"drawtext=fontfile=assets/fonts/Poppins-Regular.ttf:text='{label}':fontsize=32:fontcolor=white:"
                f"x={x}:y={y}:enable='{when}'")

    def dialogue(y):
        return [text(label, y, f"eq(mod(floor(t/2),3),{i})")
                for i, label in enumerate(("Good morning", "Look here", "Where are you going today"))]

    logo = text("CHANNEL 99", 32, x="20")
    cases = [
        ("portrait", "540x960", dialogue(810), (810, 842)),
        ("double", "960x540", dialogue(390) + dialogue(433), (390, 465)),
        ("watermark", "960x540", [logo] + dialogue(440), (440, 472)),
        ("logo_only", "960x540", [logo], None),
        ("blank", "960x540", [], None),
        ("ends", "960x540", dialogue(440) + [
            text("Extra line", 396, "lt(t,1)+gte(t,19)")], (396, 472)),
    ]
    for name, size, filters, expected in cases:
        path = folder / (name + ".mp4")
        subprocess.run([ocr_processor._ffmpeg_path(), "-v", "error", "-f", "lavfi",
                        "-i", f"color=c=0x263850:s={size}:d=20:r=10",
                        "-vf", ",".join(filters) or "null", "-c:v", "libx264",
                        "-preset", "ultrafast", "-g", "10", str(path)], check=True, cwd=ROOT)
        yield path, int(size.split("x")[1]), expected


def previous_batches(count, fps):
    return [tuple(int(count*((i+.5)/size)) for i in range(size)) for size in (8, 12)]


def measure(path, repeats):
    timings = []
    for _ in range(repeats):
        start = time.perf_counter()
        region = detector.detect_region(str(path))
        timings.append(time.perf_counter()-start)
    print(f"{path.name}: {median(timings):.3f}s {region}", flush=True)
    return region


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", type=Path, nargs="*")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    ocr_processor._load_ocr_engine(backend="rapidocr")
    failed = []
    with tempfile.TemporaryDirectory() as folder:
        for path, height, expected in fixtures(Path(folder)):
            if path.stem == "ends":
                with patch.object(detector, "sample_batches", previous_batches):
                    print("Before:", end=" ")
                    measure(path, 1)
            region = measure(path, 1)
            if expected is None:
                ok = region is None
            else:
                ok = (region and region[1]*height <= expected[0]
                      and (region[1]+region[3])*height >= expected[1])
            if not ok:
                failed.append(path.name)
    for path in args.videos:
        with patch.object(detector, "sample_batches", previous_batches):
            print("Before:", end=" ")
            measure(path, args.repeats)
        print("After:", end=" ")
        measure(path, args.repeats)
    if failed:
        raise SystemExit(f"Unexpected regions: {failed}")


if __name__ == "__main__":
    main()
