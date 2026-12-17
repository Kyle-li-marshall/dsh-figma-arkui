"""utils.py — 共享工具函数。

提供颜色解析、文本归一化、数学计算、bounds 解析等跨模块复用的工具函数。
"""

import re
import math
import difflib


# ============================================================
# 颜色工具
# ============================================================

def parse_color(h, alpha_first=False):
    """将 hex 颜色字符串解析为 (R, G, B, A) 元组。

    Args:
        h: hex 颜色字符串，如 "#ff0000" 或 "#ff000080"
        alpha_first: 为 True 时 8 位 hex 的前两位为 alpha 通道（鸿蒙端格式）

    Returns:
        (r, g, b, a) 元组，解析失败返回 None
    """
    if not h or not isinstance(h, str):
        return None
    h = h.strip()
    if not h.startswith("#"):
        return None
    p = h[1:]
    try:
        if len(p) == 6:
            r, g, b = int(p[0:2], 16), int(p[2:4], 16), int(p[4:6], 16)
            a = 255
        elif len(p) == 8:
            if alpha_first:
                # 鸿蒙端 8 位 hex：前两位为 alpha
                a, r, g, b = int(p[0:2], 16), int(p[2:4], 16), int(p[4:6], 16), int(p[6:8], 16)
            else:
                # Figma 端 8 位 hex：后两位为 alpha
                r, g, b, a = int(p[0:2], 16), int(p[2:4], 16), int(p[4:6], 16), int(p[6:8], 16)
        else:
            return None
    except ValueError:
        return None
    return (r, g, b, a)


def _srgb_to_linear(c):
    """sRGB → 线性 RGB 转换（用于 CIE 色差计算）。"""
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rgb_to_lab(r, g, b):
    """RGB → CIE Lab 颜色空间转换。"""
    rl, gl, bl = _srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b)
    x = (rl * 0.4124 + gl * 0.3576 + bl * 0.1805) / 0.95047
    y = (rl * 0.2126 + gl * 0.7152 + bl * 0.0722) / 1.00000
    z = (rl * 0.0193 + gl * 0.1192 + bl * 0.9505) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def color_delta_e(c1, c2):
    """计算两个颜色之间的 CIE76 色差 ΔE。

    Args:
        c1, c2: (r, g, b, a) 元组

    Returns:
        ΔE 值（越小越相似），任一颜色为 None/空时返回 None。
        任一颜色完全透明（alpha=0）时返回 0，因为透明色不可见，RGB 无意义。
    """
    if not c1 or not c2:
        return None
    # 完全透明的颜色在屏幕上不可见，RGB 值无意义，色差视为 0
    if c1[3] == 0 or c2[3] == 0:
        return 0.0
    l1 = rgb_to_lab(*c1[:3])
    l2 = rgb_to_lab(*c2[:3])
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(l1, l2)))


# ============================================================
# 文本工具
# ============================================================

def norm_text(s):
    """文本归一化：去空白、转小写（用于文本匹配比较）。"""
    if not s:
        return ""
    return re.sub(r"\s+", "", str(s)).lower()


def text_ratio(a, b):
    """计算两段文本的 difflib 相似度（0~1）。"""
    return difflib.SequenceMatcher(None, a, b).ratio()


# ============================================================
# 数学工具
# ============================================================

def cosine(a, b):
    """计算两个向量的余弦相似度。"""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ============================================================
# Bounds 解析
# ============================================================

_BOUNDS_RE = re.compile(r"\[(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\]\[(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\]")


def parse_bounds(s):
    """解析鸿蒙/React bounds 字符串 "[x1,y1][x2,y2]" 为 (x1, y1, x2, y2)。

    支持整数和小数坐标（React 布局树可能含小数，如 [172.5,238][220.5,255]）。

    Returns:
        (x1, y1, x2, y2) 元组（float），无效或零面积返回 None
    """
    if not s:
        return None
    m = _BOUNDS_RE.match(str(s))
    if not m:
        return None
    x1, y1, x2, y2 = float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4))
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2, y2)
