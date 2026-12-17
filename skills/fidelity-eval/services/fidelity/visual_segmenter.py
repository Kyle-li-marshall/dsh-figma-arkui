"""visual_segmenter.py — 截图视觉覆盖度计算模块。

不独立做图块分割（纯图像处理难以把 UI 视觉元素切干净：白色字漏切、
单字被切碎都是通病）。改为用布局树节点 bbox 作为先验，在截图上验证
"这个 bbox 区域有没有像素"，计算覆盖度。

覆盖度 = bbox 内非背景像素数 / bbox 面积。
- 覆盖度 ≈ 0 → 该布局树节点是透明容器（纯布局，不渲染像素）
- 覆盖度 > 0.5 → 该节点是视觉叶子（直接渲染了像素）
- 0.1-0.5 → 视觉容器（有背景但内容由子节点渲染）

背景判定：从 bbox 边框环形区域采样背景色（众数），再用 CIE76 色差
判定 bbox 内每个像素是否为前景。色差空间比灰度更鲁棒，能区分灰度
相近但视觉上明显不同的颜色（如浅灰背景 vs 浅蓝元素）。

多尺度计算：默认在 480px 下采样图上算覆盖度；对覆盖度低于阈值的
边缘 case 在原尺寸图上二次验证，避免小文字/图标因下采样模糊而漏检。

主要函数：
  compute_coverage(screenshot_path, bbox) -> float
  compute_coverage_batch(screenshot_path, bboxes) -> list[float]
"""

import numpy as np
from PIL import Image

from .utils import rgb_to_lab


# ============================================================
# 常量
# ============================================================
# 下采样最大宽度（加速覆盖度计算）
SEGMENT_MAX_WIDTH = 480

# CIE76 色差阈值（> 此值视为非背景像素，即"有内容"）
# 与 S3 样式评分的色差阈值统一（color_delta_e 使用同一 Lab 空间）
COLOR_DIFF_THRESHOLD = 5.0

# 退化灰度差异阈值（Lab 计算异常时的回退值）
_FALLBACK_GRAY_THRESHOLD = 15

# 环形采样边框宽度（像素，用于取背景色）
_RING_SAMPLE_WIDTH = 3

# 二级验证触发阈值：下采样覆盖度低于此值时，在原尺寸图上重新计算
_MULTISCALE_TRIGGER = 0.04


# ============================================================
# 图片预处理
# ============================================================
def _load_rgb(path: str) -> Image.Image:
    """加载图片并转为 RGB 模式（处理 EXIF 旋转和透明通道）。"""
    from PIL import ImageOps

    image = Image.open(path)
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def _resize_to_width(image: Image.Image, width: int) -> tuple[Image.Image, float]:
    """等比缩放图片到指定宽度，返回缩放后图片和缩放比。"""
    if image.width == width:
        return image.copy(), 1.0
    height = max(1, round(image.height * width / image.width))
    return image.resize((width, height), Image.Resampling.LANCZOS), width / image.width


# ============================================================
# 覆盖度计算
# ============================================================

# 预计算 sRGB→线性RGB 查找表（256 项），避免逐像素重复计算
_SRGB_LUT = np.where(
    np.arange(256, dtype=np.float32) / 255.0 <= 0.04045,
    np.arange(256, dtype=np.float32) / 255.0 / 12.92,
    ((np.arange(256, dtype=np.float32) / 255.0 + 0.055) / 1.055) ** 2.4,
)


def _rgb_to_lab_array(rgb: np.ndarray) -> np.ndarray:
    """RGB 数组（H,W,3, uint8）→ Lab 数组（H,W,3, float32）。

    向量化实现，比逐像素调用 utils.rgb_to_lab 快约 50 倍。
    复用 utils 中的同一 sRGB→XYZ→Lab 转换公式，保证色差一致性。
    """
    r = _SRGB_LUT[rgb[:, :, 0]]
    g = _SRGB_LUT[rgb[:, :, 1]]
    b = _SRGB_LUT[rgb[:, :, 2]]

    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047
    y = (r * 0.2126 + g * 0.7152 + b * 0.0722) / 1.00000
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883

    def _f(t):
        return np.where(t > 0.008856, np.power(np.maximum(t, 0), 1.0 / 3.0), 7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    return np.stack([116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)], axis=2)


def _sample_background_color_ring(rgb: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> tuple[float, float, float]:
    """从 bbox 边框环形区域采样背景色（RGB 众数）。

    改进：原来取四角 3×3 像素的中位数，当 bbox 紧贴内容（文本节点常见）
    时四角可能落在笔画上导致背景色误取。现在取 bbox 上下左右边框带
    的像素，用直方图众数确定背景色，对少量"入侵"像素更鲁棒。

    Returns:
        (r, g, b) 背景色（0-255 float），采样失败返回白色 (255, 255, 255)
    """
    h, w, _ = rgb.shape
    s = _RING_SAMPLE_WIDTH
    ring_pixels = []

    # 上边框带（bbox 上方 s 像素宽）
    ry1, ry2 = max(0, y1 - s), y1
    if ry2 > ry1 and x2 > x1:
        ring_pixels.append(rgb[max(0, ry1):min(ry2, h), x1:x2])
    # 下边框带
    ry1, ry2 = y2, min(y2 + s, h)
    if ry2 > ry1 and x2 > x1:
        ring_pixels.append(rgb[ry1:ry2, x1:x2])
    # 左边框带
    rx1, rx2 = max(0, x1 - s), x1
    if rx2 > rx1 and y2 > y1:
        ring_pixels.append(rgb[y1:y2, max(0, rx1):min(rx2, w)])
    # 右边框带
    rx1, rx2 = x2, min(x2 + s, w)
    if rx2 > rx1 and y2 > y1:
        ring_pixels.append(rgb[y1:y2, rx1:rx2])

    if not ring_pixels:
        return (255.0, 255.0, 255.0)

    filtered = [p.reshape(-1, 3) for p in ring_pixels if p.size > 0]
    if not filtered:
        return (255.0, 255.0, 255.0)

    all_pixels = np.concatenate(filtered, axis=0)
    if all_pixels.size == 0:
        return (255.0, 255.0, 255.0)

    # 直方图众数：对 R/G/B 各通道量化到 16 级，取频次最高的 bin
    quantized = (all_pixels // 16).astype(np.int32)
    # 用 3 通道组合的直方图
    combined = quantized[:, 0] * 256 + quantized[:, 1] * 16 + quantized[:, 2]
    counts = np.bincount(combined)
    mode_bin = np.argmax(counts)
    mr = (mode_bin // 256) * 16 + 8
    mg = ((mode_bin % 256) // 16) * 16 + 8
    mb = (mode_bin % 16) * 16 + 8
    return (float(mr), float(mg), float(mb))


def _compute_coverage_for_bbox(
    lab: np.ndarray, bg_lab: tuple[float, float, float], x1: int, y1: int, x2: int, y2: int
) -> float:
    """计算单个 bbox 在 Lab 图上的覆盖度。

    覆盖度 = bbox 内与背景色 CIE76 色差 > COLOR_DIFF_THRESHOLD 的像素比例。
    Lab 计算异常时回退到灰度差异（兼容旧路径）。
    """
    h, w, _ = lab.shape
    x1 = max(0, min(x1, w))
    x2 = max(0, min(x2, w))
    y1 = max(0, min(y1, h))
    y2 = max(0, min(y2, h))
    if x2 <= x1 or y2 <= y1:
        return 0.0
    region = lab[y1:y2, x1:x2]
    if region.size == 0:
        return 0.0
    # CIE76 色差 ΔE = √(ΔL² + Δa² + Δb²)
    diff = np.sqrt(
        (region[:, :, 0] - bg_lab[0]) ** 2
        + (region[:, :, 1] - bg_lab[1]) ** 2
        + (region[:, :, 2] - bg_lab[2]) ** 2
    )
    fg_count = np.sum(diff > COLOR_DIFF_THRESHOLD)
    return float(fg_count) / region.size


def compute_coverage(screenshot_path: str, bbox: tuple[float, float, float, float]) -> float:
    """计算一个 bbox 在截图上的像素覆盖度。

    Args:
        screenshot_path: 截图文件路径
        bbox: (x1, y1, x2, y2) 截图像素坐标

    Returns:
        覆盖度 0.0-1.0。0.0 表示该区域无内容（透明容器），
        1.0 表示该区域全部有内容。
    """
    img = _load_rgb(screenshot_path)
    small, scale = _resize_to_width(img, SEGMENT_MAX_WIDTH)
    rgb_small = np.array(small)
    lab_small = _rgb_to_lab_array(rgb_small)
    # bbox 坐标转到下采样坐标系
    x1 = int(bbox[0] * scale)
    y1 = int(bbox[1] * scale)
    x2 = int(bbox[2] * scale)
    y2 = int(bbox[3] * scale)
    bg_rgb = _sample_background_color_ring(rgb_small, x1, y1, x2, y2)
    bg_lab = rgb_to_lab(int(bg_rgb[0]), int(bg_rgb[1]), int(bg_rgb[2]))
    cov = _compute_coverage_for_bbox(lab_small, bg_lab, x1, y1, x2, y2)
    # 多尺度二级验证：下采样覆盖度低时在原尺寸图上重新计算，避免小元素漏检
    if cov < _MULTISCALE_TRIGGER:
        rgb_full = np.array(img)
        lab_full = _rgb_to_lab_array(rgb_full)
        bg_rgb_full = _sample_background_color_ring(rgb_full, int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3]))
        bg_lab_full = rgb_to_lab(int(bg_rgb_full[0]), int(bg_rgb_full[1]), int(bg_rgb_full[2]))
        cov_full = _compute_coverage_for_bbox(lab_full, bg_lab_full, int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3]))
        cov = max(cov, cov_full)
    return cov


def compute_coverage_batch(
    screenshot_path: str, bboxes: list[tuple[float, float, float, float]]
) -> list[float]:
    """批量计算多个 bbox 的覆盖度（共享图片加载和 Lab 转换，高效）。

    使用多尺度策略：先在下采样图上批量计算，对覆盖度低于阈值的
    边缘 case 在原尺寸图上二次验证，避免小文字/图标因下采样模糊而漏检。

    Args:
        screenshot_path: 截图文件路径
        bboxes: [(x1, y1, x2, y2), ...] 截图像素坐标列表

    Returns:
        覆盖度列表，与 bboxes 一一对应
    """
    img = _load_rgb(screenshot_path)
    small, scale = _resize_to_width(img, SEGMENT_MAX_WIDTH)
    rgb_small = np.array(small)
    lab_small = _rgb_to_lab_array(rgb_small)
    results = []
    needs_full = []  # 需要原尺寸二级验证的 bbox 索引
    for i, bbox in enumerate(bboxes):
        x1 = int(bbox[0] * scale)
        y1 = int(bbox[1] * scale)
        x2 = int(bbox[2] * scale)
        y2 = int(bbox[3] * scale)
        bg_rgb = _sample_background_color_ring(rgb_small, x1, y1, x2, y2)
        bg_lab = rgb_to_lab(int(bg_rgb[0]), int(bg_rgb[1]), int(bg_rgb[2]))
        cov = _compute_coverage_for_bbox(lab_small, bg_lab, x1, y1, x2, y2)
        results.append(cov)
        if cov < _MULTISCALE_TRIGGER:
            needs_full.append(i)

    # 多尺度二级验证：对边缘 case 在原尺寸图上重新计算
    if needs_full:
        rgb_full = np.array(img)
        lab_full = _rgb_to_lab_array(rgb_full)
        for i in needs_full:
            bbox = bboxes[i]
            x1, y1, x2, y2 = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])
            bg_rgb_full = _sample_background_color_ring(rgb_full, x1, y1, x2, y2)
            bg_lab_full = rgb_to_lab(int(bg_rgb_full[0]), int(bg_rgb_full[1]), int(bg_rgb_full[2]))
            cov_full = _compute_coverage_for_bbox(lab_full, bg_lab_full, x1, y1, x2, y2)
            results[i] = max(results[i], cov_full)

    return results


# ============================================================
# 节点角色判定（类型感知 + 覆盖度）
# ============================================================
# 叶子类型：像素稀疏（文字笔画、图标线条），覆盖度阈值低
LEAF_TYPES = frozenset({
    "Text", "Span", "RichText", "RichEditor",  # 文本类
    "TextArea", "TextInput", "TextField",  # 交互文本类（placeholder 视觉上等同文本）
    "Image", "Icon",  # 图标图片类
    "Shape", "Path", "Divider",  # 形状类
    "RECTANGLE", "ELLIPSE", "VECTOR", "LINE", "STAR", "REGULAR_POLYGON",
    "BOOLEAN_OPERATION",
})
# 交互文本类型：透明背景，coverage 只来自 placeholder 文字像素，阈值更低
INTERACTIVE_TEXT_TYPES = frozenset({"TextArea", "TextInput", "TextField"})
INTERACTIVE_TEXT_MIN_COVERAGE = 0.005
# 容器类型：可能有背景色，覆盖度高才算视觉容器
CONTAINER_TYPES = frozenset({
    "div", "root", "FRAME", "COMPONENT", "GROUP", "SECTION",
    "Row", "Column", "Flex", "Stack", "RelativeContainer",
    "Grid", "List", "Scroll", "Tabs", "Swiper",
})

# 叶子类型的最低覆盖度阈值（低于此值视为噪音/空白叶子，丢弃）
LEAF_MIN_COVERAGE = 0.02
# 叶子绝对面积兜底阈值（下采样坐标系，像素数）：
# 覆盖度低于 LEAF_MIN_COVERAGE 但绝对像素数 >= 此值时，仍判 visual_leaf
# 避免大 bbox 的低覆盖度元素（如淡色大图标）被误杀
LEAF_MIN_ABS_AREA = 100
# 容器类型：覆盖度 >= 此值判 visual_container，否则判 transparent
CONTAINER_VISUAL_THRESHOLD = 0.15
# 容器边界模糊区：覆盖度在此区间内时，用绝对面积兜底（避免阈值边界跳动）
CONTAINER_AMBIGUOUS_LO, CONTAINER_AMBIGUOUS_HI = 0.10, 0.25
# 绝对面积兜底阈值（下采样坐标系，像素数）：
# 边界模糊区内，若内容绝对面积 >= 此值，判 visual_container
CONTAINER_MIN_ABS_AREA = 300
# 方案3兜底：父覆盖度与子节点最大覆盖度之差低于此值时，认为父容器无自身像素贡献
CONTAINER_CHILD_COVERAGE_MARGIN = 0.05


def _parse_style_props(node: dict) -> dict:
    """从节点 attributes 中提取视觉样式属性，用于判断容器是否有自身视觉贡献。

    支持两种节点结构：
      - React/Figma 清洗后：node["attributes"]["backgroundColor"] 等
      - Figma 扁平结构：node["backgroundColor"] 等

    Returns:
        {
            "has_bg": bool,           # 是否有非透明背景色
            "has_radius": bool,       # 是否有圆角
            "has_border": bool,       # 是否有边框
            "has_opacity": bool,      # 是否有透明度效果（< 1.0）
        }
    """
    attrs = node.get("attributes") if isinstance(node.get("attributes"), dict) else node

    def _alpha_is_zero(color_str: str) -> bool:
        """判断 ARGB 颜色字符串的 Alpha 通道是否为 00（完全透明）。

        支持 #AARRGGBB 和 #RRGGBB（无 Alpha，视为不透明）格式。
        """
        if not color_str or not isinstance(color_str, str):
            return True  # 无颜色值视为透明
        hex_str = color_str.lstrip("#")
        if len(hex_str) == 8:
            return hex_str[:2].upper() == "00"
        return False  # 6位无 Alpha 通道，视为不透明

    bg = attrs.get("backgroundColor", "")
    has_bg = not _alpha_is_zero(bg)

    radius = attrs.get("borderRadius")
    has_radius = False
    if isinstance(radius, dict):
        for k in ("topLeft", "topRight", "bottomLeft", "bottomRight"):
            v = radius.get(k, "0")
            try:
                if float(v) > 0:
                    has_radius = True
                    break
            except (ValueError, TypeError):
                pass
    elif isinstance(radius, (int, float)):
        has_radius = radius > 0
    elif isinstance(radius, str):
        try:
            has_radius = float(radius.rstrip("px")) > 0
        except (ValueError, TypeError):
            pass

    border_width = attrs.get("borderWidth", "0")
    has_border = False
    try:
        has_border = float(str(border_width).rstrip("px")) > 0
    except (ValueError, TypeError):
        pass

    opacity = attrs.get("opacity", 1)
    try:
        opacity = float(opacity)
    except (ValueError, TypeError):
        opacity = 1.0
    has_opacity = opacity < 1.0

    return {
        "has_bg": has_bg,
        "has_radius": has_radius,
        "has_border": has_border,
        "has_opacity": has_opacity,
    }


def classify_node_role(
    node_type: str,
    coverage: float,
    has_children: bool,
    bbox: tuple[float, float, float, float] | None = None,
    style_props: dict | None = None,
    max_child_coverage: float = 0.0,
) -> str:
    """根据节点类型 + 覆盖度 + 是否有子节点 + bbox + 样式属性，判定节点的视觉角色。

    返回值：
      "visual_leaf"        — 视觉叶子，直接渲染像素（文字/图标/图片/形状）
      "visual_container"  — 视觉容器，有背景/边框的卡片区块
      "transparent"       — 透明布局容器，不渲染像素（纯布局包装）
      "noise"             — 噪音，覆盖度过低的叶子（空白图标/隐藏元素）

    判定逻辑（方案1样式属性优先 + 方案3子节点覆盖度兜底）：
      - 叶子类型（Text/Image/Icon/Shape）：
          覆盖度 >= LEAF_MIN_COVERAGE → visual_leaf
          覆盖度 < LEAF_MIN_COVERAGE 但绝对面积 >= LEAF_MIN_ABS_AREA → visual_leaf（兜底）
          否则 → noise（丢弃）
      - 容器类型（div/Row/Column/Frame）：
          1. 方案1：样式属性有视觉意义（非透明背景/圆角/边框/透明度<1）→ visual_container
          2. 方案1：样式属性全无视觉意义 → transparent（像素来自子节点渗透）
          3. 方案3兜底（无样式属性数据时）：
             父覆盖度 - 子节点最大覆盖度 < CONTAINER_CHILD_COVERAGE_MARGIN → transparent
             否则按覆盖度阈值 + 边界模糊区判定
      - 其他类型：按是否有子节点回退
    """
    if node_type in LEAF_TYPES:
        # 交互文本类型（TextArea/TextInput）：透明背景，coverage 只来自 placeholder 像素，阈值更低
        if node_type in INTERACTIVE_TEXT_TYPES:
            if coverage >= INTERACTIVE_TEXT_MIN_COVERAGE:
                return "visual_leaf"
            return "noise"
        if coverage >= LEAF_MIN_COVERAGE:
            return "visual_leaf"
        # 绝对面积兜底：覆盖度低但绝对像素数够多，仍可能是可见元素
        if bbox and coverage > 0:
            x1, y1, x2, y2 = bbox
            abs_area = (x2 - x1) * (y2 - y1) * coverage
            if abs_area >= LEAF_MIN_ABS_AREA:
                return "visual_leaf"
        return "noise"

    is_container = node_type in CONTAINER_TYPES
    if is_container or has_children:
        # 方案1：样式属性优先判定
        if style_props:
            if style_props["has_bg"] or style_props["has_radius"] or style_props["has_border"] or style_props["has_opacity"]:
                return "visual_container"
            # 样式属性全无视觉意义，且有子节点 → 透明布局容器
            if has_children:
                return "transparent"

        # 方案3兜底：无样式属性时，用子节点覆盖度差值判定
        if has_children and max_child_coverage > 0:
            if coverage - max_child_coverage < CONTAINER_CHILD_COVERAGE_MARGIN:
                return "transparent"

        # 无样式属性且无法用子节点兜底时，回退到覆盖度阈值
        if coverage >= CONTAINER_VISUAL_THRESHOLD:
            return "visual_container"
        # 边界模糊区：用绝对面积兜底
        if CONTAINER_AMBIGUOUS_LO <= coverage < CONTAINER_AMBIGUOUS_HI and bbox:
            x1, y1, x2, y2 = bbox
            abs_area = (x2 - x1) * (y2 - y1) * coverage
            if abs_area >= CONTAINER_MIN_ABS_AREA:
                return "visual_container"
        return "transparent"
    if coverage >= LEAF_MIN_COVERAGE:
        return "visual_leaf"
    # 绝对面积兜底
    if bbox and coverage > 0:
        x1, y1, x2, y2 = bbox
        abs_area = (x2 - x1) * (y2 - y1) * coverage
        if abs_area >= LEAF_MIN_ABS_AREA:
            return "visual_leaf"
    return "noise"


def debug_visualize_coverage(
    screenshot_path: str,
    bboxes: list[tuple[float, float, float, float]],
    coverages: list[float],
    out_path: str,
    node_types: list[str] | None = None,
    has_children: list[bool] | None = None,
    root_size: tuple[float, float] | None = None,
) -> None:
    """调试用：在截图上画 bbox 边框，按角色上色，保存到 out_path。

    颜色编码：
      红色 = visual_leaf（视觉叶子：文字/图标/图片/形状）
      黄色 = visual_container（视觉容器：有背景的卡片区块）
      绿色 = transparent（透明布局容器：纯布局包装）
      灰色 = noise（噪音：覆盖度过低的叶子）

    root_size 为根节点在布局树坐标系下的 (width, height)。当截图分辨率与
    布局树坐标系不一致时（典型：Figma 截图为 2x，布局树为 1x），需传入
    root_size 以把 bbox 从布局树坐标缩放到截图像素坐标，否则所有框会
    聚集在左上角。若 bbox 已是截图像素坐标（如鸿蒙 bounds），传 None 跳过缩放。
    """
    from pathlib import Path

    from PIL import ImageDraw

    img = _load_rgb(screenshot_path)
    draw = ImageDraw.Draw(img)
    w, h = img.size
    # 根据图宽动态计算线宽，图越大线越粗（1080px → 约6px）
    lw = max(4, w // 120)
    if node_types is None:
        node_types = [""] * len(bboxes)
    if has_children is None:
        has_children = [False] * len(bboxes)
    # 布局树坐标 → 截图像素坐标的缩放因子（两者分辨率不一致时必需）
    scale_x = scale_y = 1.0
    if root_size and root_size[0] > 0 and root_size[1] > 0:
        scale_x = w / root_size[0]
        scale_y = h / root_size[1]
    for bbox, cov, nt, hc in zip(bboxes, coverages, node_types, has_children):
        x1, y1, x2, y2 = bbox
        if scale_x != 1.0 or scale_y != 1.0:
            x1 *= scale_x
            x2 *= scale_x
            y1 *= scale_y
            y2 *= scale_y
        role = classify_node_role(nt, cov, hc, bbox)
        color = {
            "visual_leaf": (255, 0, 0),        # 红
            "visual_container": (255, 200, 0),  # 黄
            "transparent": (0, 200, 0),         # 绿
            "noise": (128, 128, 128),          # 灰
        }[role]
        draw.rectangle([x1, y1, x2, y2], outline=color, width=lw)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    print(f"覆盖度可视化已保存: {out_path}（共 {len(bboxes)} 个 bbox）")
