"""白模字幕用系统字体。没有中文字形时保留白模标识。"""

import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

WATERMARK = "白模，不是实拍"


@lru_cache(maxsize=1)
def cjk_font_paths():
    if sys.platform == "darwin":
        folder = Path("/System/Library/Fonts")
        return [(folder / name, 0) for name in ("Hiragino Sans GB.ttc", "STHeiti Medium.ttc")]
    if sys.platform == "win32":
        folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        return [(folder / name, 0) for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "simsun.ttc")]
    if shutil.which("fc-match"):
        try:
            match = subprocess.run(
                ["fc-match", "-f", "%{file}\n%{index}\n%{lang}", "sans:lang=zh-cn"],
                capture_output=True, text=True, check=True, timeout=5,
            ).stdout.splitlines()
            if len(match) == 3 and "zh-cn" in match[2].split("|"):
                return [(Path(match[0]), int(match[1] or 0))]
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return []


@lru_cache(maxsize=None)
def font_for(size):
    for path, index in cjk_font_paths():
        try:
            return ImageFont.truetype(str(path), size, index=index), True
        except OSError:
            continue
    return ImageFont.load_default(size=size), False


@lru_cache(maxsize=None)
def label_mask(text, size):
    font, _ = font_for(size)
    left, top, right, bottom = font.getbbox(text)
    pad = 9
    im = Image.new("L", (right - left + 2 * pad, bottom - top + 2 * pad))
    ImageDraw.Draw(im).text((pad - left, pad - top), text, fill=255, font=font)
    return np.asarray(im, float)[..., None] / 255


def composite(frame, mask, x, y):
    h, w = mask.shape[:2]
    region = frame[y:y + h, x:x + w]
    mask = mask[:region.shape[0], :region.shape[1]]
    region[:] = (region * 0.35 * (1 - mask) + 255 * mask).astype(np.uint8)


@lru_cache(maxsize=1)
def watermark_mask():
    with Image.open(Path(__file__).with_name("白模水印.png")) as im:
        return np.asarray(im, float)[..., None] / 255


def watermark(frame, x, y):
    if font_for(26)[1]:
        composite(frame, label_mask(f"成片画面（{WATERMARK}）", 26), x, y)
    else:
        composite(frame, watermark_mask(), x, y)


def stamp(frame, text, x, y, size=26):
    if not font_for(size)[1]:
        if WATERMARK in text:
            watermark(frame, x, y)
            return
        if text == "旁观":
            text = "Overview"
        elif text and text[0] in "①②③④⑤⑥⑦":
            text = f"Shot {'①②③④⑤⑥⑦'.index(text[0]) + 1}"
        elif not text.isascii():
            return
    composite(frame, label_mask(text, size), x, y)
