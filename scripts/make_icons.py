#!/usr/bin/env python3
"""K-Grant Radar 아이콘 생성기 (192·512·maskable 512 PNG).

    python3 scripts/make_icons.py

icon.svg와 같은 인상을 주도록 PIL로 직접 그린다. maskable은 안전영역(80%)을
지키기 위해 내용을 축소해 배치한다.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "icons"

BG_IN = "#0d2230"
BG_OUT = "#050b11"
GREEN = (62, 224, 166)
AMBER = (255, 189, 92)
RED = (255, 92, 99)


def lerp(a: int, b: int, t: float) -> int:
    return round(a + (b - a) * t)


def radial_bg(size: int) -> Image.Image:
    """중심에서 바깥으로 어두워지는 배경."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = img.load()
    c = (size - 1) / 2
    maxd = math.hypot(c, c)
    inner = tuple(int(BG_IN[i:i + 2], 16) for i in (1, 3, 5))
    outer = tuple(int(BG_OUT[i:i + 2], 16) for i in (1, 3, 5))
    for y in range(size):
        for x in range(size):
            t = min(1.0, math.hypot(x - c, y - c) / maxd)
            px[x, y] = (
                lerp(inner[0], outer[0], t),
                lerp(inner[1], outer[1], t),
                lerp(inner[2], outer[2], t),
                255,
            )
    return img


def rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle((0, 0, size, size), radius=radius, fill=255)
    return mask


def draw_icon(size: int, padding_ratio: float = 0.0) -> Image.Image:
    icon = radial_bg(size)
    d = ImageDraw.Draw(icon, "RGBA")

    # 내용 영역 (maskable일수록 안쪽으로)
    pad = int(size * padding_ratio)
    box_size = size - pad * 2
    cx = cy = size / 2

    def s(v: float) -> float:
        """512 기준 좌표를 현재 크기로."""
        return v / 512 * box_size

    rim = s(376)
    for frac, alpha in ((1.0, 120), (0.64, 80), (0.38, 60)):
        r = rim * frac / 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(GREEN[0], GREEN[1], GREEN[2], alpha), width=max(1, int(s(3))))

    # 스윕(오른쪽 위 60도 부채꼴)
    sweep = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sweep)
    r = rim / 2
    sd.pieslice(
        (cx - r, cy - r, cx + r, cy + r),
        start=-90, end=-30,
        fill=(GREEN[0], GREEN[1], GREEN[2], 46),
    )
    icon = Image.alpha_composite(icon, sweep)
    d = ImageDraw.Draw(icon, "RGBA")
    d.line((cx, cy, cx, cy - r), fill=(GREEN[0], GREEN[1], GREEN[2], 210), width=max(1, int(s(4))))

    # 중심
    cr = max(2, s(6))
    d.ellipse((cx - cr, cy - cr, cx + cr, cy + cr), fill=GREEN)

    def blip(x: float, y: float, rad: float, color, alpha: int = 255, ring: bool = False):
        px, py = cx + s(x), cy + s(y)
        rr = max(2, s(rad))
        if ring:
            d.ellipse((px - rr * 2, py - rr * 2, px + rr * 2, py + rr * 2),
                      outline=(color[0], color[1], color[2], 120), width=max(1, int(s(2))))
        d.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(color[0], color[1], color[2], alpha))

    blip(-60, -60, 12, GREEN, ring=True)
    blip(74, 44, 10, AMBER)
    blip(44, -76, 8, GREEN, 190)
    blip(-76, 74, 8, RED, 230)

    # 둥근 모서리 (maskable은 OS가 마스킹하므로 사각으로 둔다)
    if padding_ratio == 0:
        mask = rounded_mask(size, int(size * 512 / 512 * 0.219))
        out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        out.paste(icon, (0, 0), mask)
        return out
    return icon


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    draw_icon(192).save(OUT / "icon-192.png")
    draw_icon(512).save(OUT / "icon-512.png")
    draw_icon(512, padding_ratio=0.10).save(OUT / "icon-maskable-512.png")
    print("생성:", ", ".join(sorted(p.name for p in OUT.glob("*.png"))))


if __name__ == "__main__":
    main()
