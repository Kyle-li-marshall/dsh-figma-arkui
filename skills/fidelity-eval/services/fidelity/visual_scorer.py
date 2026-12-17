"""visual_scorer.py — 像素级视觉还原度评分模块。

对 Figma 设计稿截图与鸿蒙端实现截图做像素级对比，计算：
  - SSIM（结构相似度）
  - Edge SSIM（边缘相似度）
  - MAE（平均绝对误差）
  - Color Distance（平均色差）
  - Height Delta（高度差异比）

并生成热力图、并排对比图、分带指标和问题提示。
所有函数均为纯函数，不依赖外部服务。
"""

import math
import json
from pathlib import Path
from statistics import mean

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps


# ============================================================
# 常量
# ============================================================
# 视觉指标评分权重（总和 = 1.0）
V_WEIGHTS = {"ssim": 0.34, "edge": 0.22, "color": 0.16, "mae": 0.16, "height": 0.12}

# 顶部状态栏忽略像素（归一化后）
IGNORE_TOP_PX = 44

# 指标计算时的降采样最大宽度（加速计算）
METRIC_MAX_WIDTH = 320

# 分带定义（比例区间 → 带名）
BAND_DEFS = [
    ("顶部应用区", 0.00, 0.18),
    ("上部内容区", 0.18, 0.38),
    ("中部内容区", 0.38, 0.66),
    ("下部内容区", 0.66, 0.86),
    ("底部区域",   0.86, 1.00),
]


# ============================================================
# 基础工具函数
# ============================================================
def _clamp(value, low=0.0, high=100.0):
    """将值限制在 [low, high] 区间。"""
    return max(low, min(high, value))


def _load_rgb(path):
    """加载图片并转为 RGB 模式（处理 EXIF 旋转和透明通道）。"""
    image = Image.open(path)
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def _resize_to_width(image, width):
    """等比缩放图片到指定宽度。"""
    if image.width == width:
        return image.copy()
    height = max(1, round(image.height * width / image.width))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def _downsample_for_metric(a, b, max_width=METRIC_MAX_WIDTH):
    """降采样到指定宽度以加速指标计算。"""
    if a.width <= max_width:
        return a, b
    height = max(1, round(a.height * max_width / a.width))
    size = (max_width, height)
    return a.resize(size, Image.Resampling.BILINEAR), b.resize(size, Image.Resampling.BILINEAR)


def _get_font(size=16):
    """获取字体（Windows 优先 arial.ttf，回退默认）。"""
    for font_path in [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]:
        try:
            return ImageFont.truetype(font_path, size)
        except Exception:
            continue
    return ImageFont.load_default()


# ============================================================
# 视觉指标计算
# ============================================================
def global_ssim_gray(a, b):
    """计算灰度图的全局 SSIM（结构相似度）。返回 [-1, 1]。"""
    a, b = _downsample_for_metric(a.convert("L"), b.convert("L"))
    data_a = list(a.getdata())
    data_b = list(b.getdata())
    n = len(data_a)
    if n < 2:
        return 0.0
    mean_a = sum(data_a) / n
    mean_b = sum(data_b) / n
    var_a = sum((x - mean_a) ** 2 for x in data_a) / (n - 1)
    var_b = sum((x - mean_b) ** 2 for x in data_b) / (n - 1)
    cov = sum((data_a[i] - mean_a) * (data_b[i] - mean_b) for i in range(n)) / (n - 1)
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    denom = (mean_a * mean_a + mean_b * mean_b + c1) * (var_a + var_b + c2)
    if denom == 0:
        return 1.0 if data_a == data_b else 0.0
    return ((2 * mean_a * mean_b + c1) * (2 * cov + c2)) / denom


def mean_abs_error(a, b):
    """计算 RGB 通道的平均绝对误差（MAE）。返回 [0, 255]。"""
    a, b = _downsample_for_metric(a.convert("RGB"), b.convert("RGB"))
    diff = ImageChops.difference(a, b)
    pixels = list(diff.getdata())
    return sum(sum(pixel) for pixel in pixels) / (len(pixels) * 3)


def average_rgb(image):
    """计算图片的平均 RGB 颜色。"""
    return image.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))


def rgb_distance(a, b):
    """计算两个 RGB 颜色之间的欧氏距离。"""
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


def edge_image(image):
    """对图片做边缘检测。"""
    return image.convert("L").filter(ImageFilter.FIND_EDGES)


def crop_compare_area(a, b, ignore_top_px):
    """裁剪对比区域（忽略顶部状态栏）。"""
    width = min(a.width, b.width)
    height = min(a.height, b.height)
    top = min(max(0, ignore_top_px), max(0, height - 1))
    return a.crop((0, top, width, height)), b.crop((0, top, width, height))


def band_slices(height):
    """按比例将图片高度切分为 5 个带状区域。"""
    result = []
    for name, start, end in BAND_DEFS:
        y0 = int(height * start)
        y1 = max(y0 + 1, int(height * end))
        result.append((name, y0, min(height, y1)))
    return result


# ============================================================
# 评分计算
# ============================================================
def score_from_metrics(ssim, edge_ssim, color_dist, mae, height_delta_ratio):
    """根据五项指标计算加权总分。"""
    ssim_score = _clamp((ssim + 1) * 50)
    edge_score = _clamp((edge_ssim + 1) * 50)
    color_score = _clamp(100 - color_dist * 1.1)
    mae_score = _clamp(100 - mae * 1.25)
    height_score = _clamp(100 - height_delta_ratio * 180)
    return round(
        ssim_score * V_WEIGHTS["ssim"]
        + edge_score * V_WEIGHTS["edge"]
        + color_score * V_WEIGHTS["color"]
        + mae_score * V_WEIGHTS["mae"]
        + height_score * V_WEIGHTS["height"],
        1,
    )


# ============================================================
# 可视化产物生成
# ============================================================
def make_heatmap(reference, candidate, ignore_top_px):
    """生成差异热力图（红色叠加在混合底图上）。"""
    width = min(reference.width, candidate.width)
    height = min(reference.height, candidate.height)
    ref = reference.crop((0, 0, width, height))
    cand = candidate.crop((0, 0, width, height))
    diff = ImageChops.difference(ref, cand).convert("L")
    if ignore_top_px > 0:
        draw = ImageDraw.Draw(diff)
        draw.rectangle((0, 0, width, min(ignore_top_px, height)), fill=0)
    diff = ImageEnhance.Contrast(diff).enhance(3.0)
    base = Image.blend(ref, cand, 0.5).convert("RGBA")
    overlay = Image.new("RGBA", (width, height), (255, 0, 0, 0))
    alpha = diff.point(lambda p: min(210, int(p * 1.2)))
    overlay.putalpha(alpha)
    return Image.alpha_composite(base, overlay).convert("RGB")


def make_side_by_side(reference, candidate, heatmap, title):
    """生成三图并排对比（设计稿 / 实现截图 / 热力图）。"""
    thumb_w = 260
    max_h = 560
    images = []
    for source in (reference, candidate, heatmap):
        im = source.copy()
        im.thumbnail((thumb_w, max_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (thumb_w, max_h), "white")
        canvas.paste(im, ((thumb_w - im.width) // 2, 0))
        images.append(canvas)
    gutter = 18
    header = 54
    out = Image.new("RGB", (thumb_w * 3 + gutter * 4, max_h + header), (245, 245, 245))
    draw = ImageDraw.Draw(out)
    font = _get_font(16)
    draw.text((gutter, 10), title, fill=(20, 20, 20), font=font)
    labels = ["设计稿", "实现截图", "热力图"]
    for i, im in enumerate(images):
        x = gutter + i * (thumb_w + gutter)
        draw.text((x, 32), labels[i], fill=(20, 20, 20), font=font)
        out.paste(im, (x, header))
    return out


# ============================================================
# 问题提示
# ============================================================
def issue_hints(metrics):
    """根据指标阈值生成问题提示列表。"""
    hints = []
    bands = metrics["band_metrics"]
    bottom = bands.get("底部区域", {})
    top = bands.get("顶部应用区", {})

    if metrics["normalized_height_delta_ratio"] > 0.08:
        hints.append({
            "type": "viewport_or_content_height_delta",
            "area": "整体内容高度",
            "hint": "归一化后截图高度差异明显，检查视口高度、安全区域处理或滚动/裁剪状态。",
            "severity": "medium",
        })
    if bottom and bottom.get("ssim_score", 100) < 55:
        hints.append({
            "type": "bottom_region_mismatch",
            "area": "底部固定区域或底部弹窗",
            "hint": "底部带状区域视觉差异较大，检查底部锚定、底部导航、弹窗位置或安全区间距。",
            "severity": "high",
        })
    if top and top.get("ssim_score", 100) < 55:
        hints.append({
            "type": "top_region_mismatch",
            "area": "应用头部或顶部内容",
            "hint": "顶部应用区域差异较大（忽略状态栏后），检查头部、顶部覆盖层、搜索/标签或主图位置。",
            "severity": "medium",
        })
    if metrics["average_color_distance"] > 35:
        hints.append({
            "type": "visual_style_delta",
            "area": "整体视觉风格",
            "hint": "平均颜色/亮度差异较大，检查背景色、遮罩透明度、渐变、模糊或图片亮度。",
            "severity": "medium",
        })
    return hints[:4]


# ============================================================
# 主对比函数
# ============================================================
def compare_images(ref_path, cand_path, out_dir, pair_id, ignore_top_px=IGNORE_TOP_PX):
    """对一对图片执行像素级视觉对比，返回指标字典并保存可视化产物。

    参数:
        ref_path: 设计稿截图路径
        cand_path: 实现端截图路径
        out_dir: 输出目录
        pair_id: 页面编号（用于命名）
        ignore_top_px: 顶部状态栏忽略像素数

    返回:
        包含所有指标和产物路径的字典
    """
    ref_original = _load_rgb(ref_path)
    cand_original = _load_rgb(cand_path)
    width = ref_original.width
    ref_norm = _resize_to_width(ref_original, width)
    cand_norm = _resize_to_width(cand_original, width)

    compare_ref, compare_cand = crop_compare_area(ref_norm, cand_norm, ignore_top_px)
    common_height = compare_ref.height

    # 全局指标
    ssim = global_ssim_gray(compare_ref, compare_cand)
    edge_ssim = global_ssim_gray(edge_image(compare_ref), edge_image(compare_cand))
    mae = mean_abs_error(compare_ref, compare_cand)
    ref_rgb = average_rgb(compare_ref)
    cand_rgb = average_rgb(compare_cand)
    color_dist = rgb_distance(ref_rgb, cand_rgb)
    height_delta_ratio = abs(ref_norm.height - cand_norm.height) / max(ref_norm.height, 1)

    # 分带指标
    band_metrics = {}
    for name, y0, y1 in band_slices(common_height):
        rb = compare_ref.crop((0, y0, compare_ref.width, y1))
        cb = compare_cand.crop((0, y0, compare_cand.width, y1))
        bs = global_ssim_gray(rb, cb)
        be = global_ssim_gray(edge_image(rb), edge_image(cb))
        band_metrics[name] = {
            "y_range": [y0, y1],
            "ssim": round(bs, 4),
            "ssim_score": round(_clamp((bs + 1) * 50), 1),
            "edge_ssim": round(be, 4),
            "edge_score": round(_clamp((be + 1) * 50), 1),
            "mae": round(mean_abs_error(rb, cb), 2),
        }

    # 评分
    score = score_from_metrics(ssim, edge_ssim, color_dist, mae, height_delta_ratio)
    # 保存可视化产物（调用方传入 visual/ 目录，不再嵌套）
    pair_out = Path(out_dir)
    pair_out.mkdir(parents=True, exist_ok=True)

    ref_path_save = pair_out / "reference_normalized.png"
    cand_path_save = pair_out / "candidate_normalized.png"
    ref_layout_path = pair_out / "reference_layout.png"
    cand_layout_path = pair_out / "candidate_layout.png"
    heatmap_path = pair_out / "diff_heatmap.png"
    side_path = pair_out / "side_by_side.jpg"
    # 元素级归一化：同宽不同高（保留各自宽高比），用于像素级评分和元素分析弹框
    ref_norm.save(ref_path_save)
    cand_norm.save(cand_path_save)
    # 布局级归一化：两端画布统一到相同尺寸（[0,1] 空间，同宽同高），用于布局分析弹框
    layout_size = ref_norm.size
    ref_norm.save(ref_layout_path)
    cand_norm.resize(layout_size, Image.Resampling.LANCZOS).save(cand_layout_path)
    heatmap = make_heatmap(ref_norm, cand_norm, ignore_top_px)
    heatmap.save(heatmap_path)
    make_side_by_side(ref_norm, cand_norm, heatmap, f"{pair_id}: 设计稿 vs 实现截图").save(side_path, quality=92)

    # 各指标子评分
    ssim_score = round(_clamp((ssim + 1) * 50), 1)
    edge_score = round(_clamp((edge_ssim + 1) * 50), 1)
    color_score = round(_clamp(100 - color_dist * 1.1), 1)
    mae_score = round(_clamp(100 - mae * 1.25), 1)
    height_score = round(_clamp(100 - height_delta_ratio * 180), 1)

    metrics = {
        "id": pair_id,
        "reference": str(ref_path),
        "candidate": str(cand_path),
        "reference_size": [ref_original.width, ref_original.height],
        "candidate_size": [cand_original.width, cand_original.height],
        "normalized_width": width,
        "reference_normalized_size": [ref_norm.width, ref_norm.height],
        "candidate_normalized_size": [cand_norm.width, cand_norm.height],
        "ignored_top_status_px": ignore_top_px,
        "common_compared_height": common_height,
        # 原始指标值
        "ssim": round(ssim, 4),
        "edge_ssim": round(edge_ssim, 4),
        "mean_abs_error": round(mae, 2),
        "average_rgb_reference": list(ref_rgb),
        "average_rgb_candidate": list(cand_rgb),
        "average_color_distance": round(color_dist, 2),
        "normalized_height_delta_ratio": round(height_delta_ratio, 4),
        # 子评分
        "ssim_score": ssim_score,
        "edge_score": edge_score,
        "color_score": color_score,
        "mae_score": mae_score,
        "height_score": height_score,
        # 总分
        "final_baseline_score": score,
        "weights": V_WEIGHTS,
        # 分带指标
        "band_metrics": band_metrics,
        # 问题提示
        "issue_hints": [],
        # 产物路径
        "artifacts": {
            "reference_normalized": str(ref_path_save),
            "candidate_normalized": str(cand_path_save),
            "reference_layout": str(ref_layout_path),
            "candidate_layout": str(cand_layout_path),
            "diff_heatmap": str(heatmap_path),
            "side_by_side": str(side_path),
        },
    }
    metrics["issue_hints"] = issue_hints(metrics)

    return metrics


def aggregate_visual(results):
    """汇总多页的视觉指标，返回聚合结果。"""
    if not results:
        return {}
    return {
        "pair_count": len(results),
        "final_baseline_score": round(mean(r["final_baseline_score"] for r in results), 1),
        "ssim": round(mean(r["ssim"] for r in results), 4),
        "edge_ssim": round(mean(r["edge_ssim"] for r in results), 4),
        "average_color_distance": round(mean(r["average_color_distance"] for r in results), 2),
        "ssim_score": round(mean(r["ssim_score"] for r in results), 1),
        "edge_score": round(mean(r["edge_score"] for r in results), 1),
        "color_score": round(mean(r["color_score"] for r in results), 1),
        "mae_score": round(mean(r["mae_score"] for r in results), 1),
        "height_score": round(mean(r["height_score"] for r in results), 1),
        "pairs": results,
    }
