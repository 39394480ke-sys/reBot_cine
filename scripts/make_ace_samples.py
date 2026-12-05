"""Generate four indexed Annex B clips for offline Ace monitor verification."""

import argparse
import json
import subprocess
from pathlib import Path

FPS = 15
SECONDS = 16
ROOT = Path(__file__).resolve().parents[1]


def make_clip(folder: Path, codec: str, fov: str, font: Path, hue: int) -> None:
    raw = folder / (fov + ".bin")
    encoder = {
        "h264": ["-c:v", "libx264", "-x264-params", "aud=0:repeat-headers=1:slices=2:scenecut=0"],
        "hevc": ["-c:v", "libx265", "-x265-params",
                 "aud=0:repeat-headers=1:slices=2:scenecut=0:open-gop=0:pools=2:frame-threads=2:log-level=error"],
    }[codec]
    text = (
        f"drawtext=fontfile='{font}':text='{codec.upper()}  {fov}  FRAME %{{n}}':"
        "x=18:y=18:fontsize=30:fontcolor=white:box=1:boxcolor=black@0.85:boxborderw=8"
    )
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate={FPS}",
        "-vf", f"hue=h={hue},{text}", "-t", str(SECONDS), "-an", "-pix_fmt", "yuv420p",
        "-threads", "2", "-preset", "fast", "-g", str(FPS), "-bf", "0",
        *encoder, "-f", codec, str(raw),
    ], check=True, timeout=60)
    result = subprocess.run([
        "ffprobe", "-v", "error", "-f", codec, "-show_packets", "-show_entries", "packet=pos,size",
        "-of", "json", str(raw),
    ], capture_output=True, check=True, timeout=20)
    units = [(int(p["pos"]), int(p["size"])) for p in json.loads(result.stdout)["packets"]]
    index = 0
    with raw.open("rb") as stream, raw.with_suffix(".jsonl").open("w", encoding="utf-8") as output:
        frame = 0
        while frame < len(units):
            offset, length = units[frame]
            merge = frame % FPS == 5 and frame + 1 < len(units)
            if merge:
                length += units[frame + 1][1]
            # Some starts straddle packet boundaries. Others share a packet.
            spans = [(offset, 2), (offset + 2, length - 2)] if frame % FPS == 0 else [(offset, length)]
            for start, count in spans:
                index += 1
                stream.seek(start)
                row = {
                    "packet": index, "offset": start, "length": count, "t_s": frame / FPS,
                    "camera_timestamp": round(frame / FPS * 1000), "head_hex": stream.read(min(count, 12)).hex(),
                }
                output.write(json.dumps(row, separators=(",", ":")) + "\n")
            frame += 2 if merge else 1
    print(f"{raw.relative_to(ROOT) if raw.is_relative_to(ROOT) else raw} · {len(units)} 帧，{index} 包")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ace_link_samples")
    parser.add_argument("--font", type=Path, default=Path("/System/Library/Fonts/Supplemental/Arial.ttf"))
    args = parser.parse_args()
    if not args.font.is_file():
        parser.error("请用 --font 指定一个本机字体文件")
    for codec in ("h264", "hevc"):
        folder = args.out / codec
        folder.mkdir(parents=True, exist_ok=True)
        for fov, hue in (("FOV_LINEAR", 0), ("FOV_ULTRAWIDE", 120)):
            make_clip(folder, codec, fov, args.font, hue)


if __name__ == "__main__":
    main()
