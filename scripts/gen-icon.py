#!/usr/bin/env python3
"""生成爱快应用市场插件图标（纯标准库，无第三方依赖）。

图标为 64x64 RGBA PNG：蓝色圆角底 + 白色 M 字样。
用法：python scripts/gen-icon.py [输出路径]
未传路径时写入 packaging/ikuai-ipkg/ikuai-mihomo/ui/ico/icon.png。
"""
import struct
import sys
import zlib
from pathlib import Path

WIDTH = HEIGHT = 64
BLUE = (31, 111, 235, 255)
WHITE = (255, 255, 255, 255)
TRANSPARENT = (0, 0, 0, 0)


def make_pixels():
    pixels = [[BLUE for _ in range(WIDTH)] for _ in range(HEIGHT)]
    # 四角圆角裁切
    for y in range(HEIGHT):
        for x in range(WIDTH):
            corners = (
                (x < 8 and y < 8 and (x - 8) ** 2 + (y - 8) ** 2 > 64),
                (x >= 56 and y < 8 and (x - 55) ** 2 + (y - 8) ** 2 > 64),
                (x < 8 and y >= 56 and (x - 8) ** 2 + (y - 55) ** 2 > 64),
                (x >= 56 and y >= 56 and (x - 55) ** 2 + (y - 55) ** 2 > 64),
            )
            if any(corners):
                pixels[y][x] = TRANSPARENT
    # 白色 M：左右竖线 + 中间 V
    for y in range(18, 47):
        for x in (18, 19, 20, 44, 45, 46):
            pixels[y][x] = WHITE
    for i in range(16):
        y = 18 + i
        for x in range(21 + i, 44 - i):
            pixels[y][x] = WHITE
        y2 = 32 + i
        for x in range(29 - i, 36 + i):
            if 0 <= y2 < HEIGHT:
                pixels[y2][x] = WHITE
    return pixels


def chunk(tag, data):
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def main():
    default = Path(__file__).resolve().parents[1] / "packaging/ikuai-ipkg/ikuai-mihomo/ui/ico/icon.png"
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    output.parent.mkdir(parents=True, exist_ok=True)
    pixels = make_pixels()
    raw = b"".join(
        b"\x00" + b"".join(bytes(pixels[y][x]) for x in range(WIDTH))
        for y in range(HEIGHT)
    )
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    output.write_bytes(png)
    print(f"图标已生成：{output}（{len(png)} 字节）")


if __name__ == "__main__":
    main()
