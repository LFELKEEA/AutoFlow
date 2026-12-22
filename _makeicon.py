# -*- coding: utf-8 -*-
"""生成 AutoFlow 应用图标 assets/autoflow.ico（纯标准库，无第三方依赖）。

设计：蓝色渐变圆角方块 + 白色播放三角，含义"一键跑流程"。
输出多尺寸（16/24/32/48/64/128/256）32 位 BMP 格式 ICO，
另存一张 256px PNG 预览便于检查。
"""

import math
import os
import struct
import zlib

BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE, "assets")
ICO_PATH = os.path.join(OUT_DIR, "autoflow.ico")
PREVIEW_PATH = os.path.join(OUT_DIR, "autoflow_preview.png")

SS = 4  # 超采样倍数


def _rounded_rect_contains(x, y, w, h, r):
    """点是否在圆角矩形内（x/y 为像素中心）。"""
    if x < 0 or y < 0 or x > w or y > h:
        return False
    cx = min(max(x, r), w - r)
    cy = min(max(y, r), h - r)
    dx = x - cx
    dy = y - cy
    return dx * dx + dy * dy <= r * r


def _point_in_triangle(px, py, a, b, c):
    def sign(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    d1 = sign((px, py), a, b)
    d2 = sign((px, py), b, c)
    d3 = sign((px, py), c, a)
    neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (neg and pos)


def _render_rgba(size):
    """渲染一张 size×size 的 RGBA 图（list of tuples）。"""
    s = size * SS
    radius = size * 0.22 * SS
    margin = max(1, size * 0.03) * SS
    w = s - margin * 2

    # 播放三角（相对图标尺寸的比例）
    tri = (
        (0.365 * s, 0.285 * s),
        (0.365 * s, 0.715 * s),
        (0.720 * s, 0.500 * s),
    )

    # 顶部/底部渐变
    top = (56, 132, 255)
    bottom = (24, 72, 208)

    out = []
    for ty in range(size):
        for tx in range(size):
            r_sum = g_sum = b_sum = a_sum = 0.0
            tri_cov = 0.0
            bg_cov = 0.0
            for sy in range(SS):
                for sx in range(SS):
                    px = tx * SS + sx + 0.5
                    py = ty * SS + sy + 0.5
                    if not _rounded_rect_contains(px - margin, py - margin, w, w, radius):
                        continue
                    bg_cov += 1.0
                    if _point_in_triangle(px, py, *tri):
                        tri_cov += 1.0
            total = SS * SS
            if bg_cov == 0:
                out.append((0, 0, 0, 0))
                continue
            # 渐变按 y 比例
            k = (ty + 0.5) / size
            r = int(top[0] + (bottom[0] - top[0]) * k)
            g = int(top[1] + (bottom[1] - top[1]) * k)
            b = int(top[2] + (bottom[2] - top[2]) * k)
            alpha = bg_cov / total
            if tri_cov > 0:
                t = tri_cov / bg_cov
                r = int(r * (1 - t) + 255 * t)
                g = int(g * (1 - t) + 255 * t)
                b = int(b * (1 - t) + 255 * t)
            out.append((r, g, b, int(round(alpha * 255))))
    return out


def _bmp_dib(size, pixels):
    """生成 ICO 内的 32 位 DIB（含 AND 掩码）。"""
    header = struct.pack(
        "<IiiHHIIiiII",
        40,          # biSize
        size,        # biWidth
        size * 2,    # biHeight（颜色 + 掩码）
        1,           # biPlanes
        32,          # biBitCount
        0,           # biCompression
        size * size * 4,  # biSizeImage
        0, 0, 0, 0,
    )
    body = bytearray()
    for y in range(size - 1, -1, -1):
        row = pixels[y * size:(y + 1) * size]
        for r, g, b, a in row:
            body += bytes((b, g, r, a))
    mask_row = ((size + 31) // 32) * 4
    mask = b"\x00" * (mask_row * size)
    return header + bytes(body) + mask


def _png(size, pixels):
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            r, g, b, a = pixels[y * size + x]
            raw += bytes((r, g, b, a))

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def build():
    os.makedirs(OUT_DIR, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = []
    for size in sizes:
        px = _render_rgba(size)
        images.append((size, px))

    entries = []
    blobs = []
    offset = 6 + 16 * len(images)
    for size, px in images:
        dib = _bmp_dib(size, px)
        entries.append((size, len(dib), offset))
        blobs.append(dib)
        offset += len(dib)

    with open(ICO_PATH, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, len(images)))
        for size, length, off in entries:
            b = 0 if size >= 256 else size
            f.write(struct.pack("<BBBBHHII", b, b, 0, 0, 1, 32, length, off))
        for blob in blobs:
            f.write(blob)

    preview_size, preview_px = images[-1]
    with open(PREVIEW_PATH, "wb") as f:
        f.write(_png(preview_size, preview_px))

    print("icon:", ICO_PATH, os.path.getsize(ICO_PATH), "bytes")
    print("preview:", PREVIEW_PATH)


if __name__ == "__main__":
    build()
