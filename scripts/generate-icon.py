#!/usr/bin/env python3
"""Generate the VSCode extension icon (128x128 PNG)"""

import struct
import zlib
from pathlib import Path

SIZE = 128
BG = (0x26, 0x26, 0x26, 0xFF)  # dark gray
FG = (0x3D, 0xDC, 0x84, 0xFF)  # Android green

# 5x7 pixel-art "S"
GLYPH = [
    ".###.",
    "#...#",
    "#....",
    ".###.",
    "....#",
    "#...#",
    ".###.",
]
SCALE = 12


def chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def main() -> None:
    pixels = [[BG] * SIZE for _ in range(SIZE)]
    glyph_w, glyph_h = 5 * SCALE, 7 * SCALE
    ox, oy = (SIZE - glyph_w) // 2, (SIZE - glyph_h) // 2
    for gy, row in enumerate(GLYPH):
        for gx, cell in enumerate(row):
            if cell != "#":
                continue
            for dy in range(SCALE):
                for dx in range(SCALE):
                    pixels[oy + gy * SCALE + dy][ox + gx * SCALE + dx] = FG

    raw = b"".join(
        b"\x00" + b"".join(bytes(px) for px in row) for row in pixels
    )
    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)  # 8-bit RGBA
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    out = Path(__file__).parent.parent / "extensions" / "vscode" / "images" / "icon.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png)
    print(f"wrote {out} ({len(png)} bytes)")


if __name__ == "__main__":
    main()
