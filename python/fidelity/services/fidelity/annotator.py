"""annotator.py — 图片标注模块（Figma + 鸿蒙统一）。

在截图上绘制节点边界框和标签，支持三种标注模式：
  - 原始布局标注（所有节点）
  - 清洗后布局标注（所有节点）
  - 叶子节点标注（仅叶子节点）
"""

import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


# ============================================================
# Figma 侧节点收集器
# ============================================================

def _collect_nodes_from_tree(node, nodes):
    """从清洗后的 Figma 树收集所有节点（含容器和叶子）。"""
    pos = node.get("position") or {}
    size = node.get("size") or {}
    x, y = pos.get("x"), pos.get("y")
    w, h = size.get("width"), size.get("height")
    if x is not None and y is not None and w is not None and h is not None and w > 0 and h > 0:
        nodes.append((x, y, w, h, node.get("name", ""), node.get("type", "")))
    for child in node.get("children", []):
        _collect_nodes_from_tree(child, nodes)


def _collect_leaf_nodes_from_tree(node, nodes):
    """从清洗后的 Figma 树收集叶子节点（无 children 的节点）。"""
    children = node.get("children", [])
    if not children:
        pos = node.get("position") or {}
        size = node.get("size") or {}
        x, y = pos.get("x"), pos.get("y")
        w, h = size.get("width"), size.get("height")
        if x is not None and y is not None and w is not None and h is not None and w > 0 and h > 0:
            nodes.append((x, y, w, h, node.get("name", ""), node.get("type", "")))
    else:
        for child in children:
            _collect_leaf_nodes_from_tree(child, nodes)


def _collect_nodes_from_raw(node, nodes):
    """从原始 Figma 树收集所有节点（读 absoluteBoundingBox）。"""
    bbox = node.get("absoluteBoundingBox") or {}
    x, y = bbox.get("x"), bbox.get("y")
    w, h = bbox.get("width"), bbox.get("height")
    if x is not None and y is not None and w is not None and h is not None and w > 0 and h > 0:
        nodes.append((x, y, w, h, node.get("name", ""), node.get("type", "")))
    for child in node.get("children", []):
        _collect_nodes_from_raw(child, nodes)


# ============================================================
# Figma 侧辅助函数
# ============================================================

def _detect_scale(tree, img_width):
    """自动检测 Figma 布局树与截图的缩放比例。"""
    root_bbox = tree.get("absoluteBoundingBox") or {}
    root_w = root_bbox.get("width")
    if root_w and root_w > 0:
        return img_width / root_w
    size = tree.get("size") or {}
    root_w = size.get("width") or size.get("x")
    if root_w and root_w > 0:
        return img_width / root_w
    return 2.0


def _get_root_origin(tree):
    """获取 Figma 根节点的原点坐标 (ox, oy)。"""
    root_bbox = tree.get("absoluteBoundingBox") or {}
    ox = root_bbox.get("x")
    oy = root_bbox.get("y")
    if ox is None or oy is None:
        pos = tree.get("position") or {}
        ox = pos.get("x") or 0
        oy = pos.get("y") or 0
    return float(ox or 0), float(oy or 0)


# ============================================================
# Figma 侧标注
# ============================================================

def _annotate_image(img_path, tree_or_path, scale, output_path, collector=None):
    """在 Figma 截图上绘制节点边界框。

    Args:
        img_path: 截图路径
        tree_or_path: 布局树 dict 或 JSON 文件路径
        scale: 缩放倍数（None 时自动检测）
        output_path: 输出图片路径
        collector: 节点收集函数（默认 _collect_nodes_from_tree）
    """
    if isinstance(tree_or_path, str):
        with open(tree_or_path, "r", encoding="utf-8") as f:
            tree = json.load(f)
    else:
        tree = tree_or_path

    img = Image.open(img_path)

    if scale is None:
        scale = _detect_scale(tree, img.width)

    if collector is None:
        collector = _collect_nodes_from_tree
    nodes = []
    collector(tree, nodes)

    ox, oy = _get_root_origin(tree)

    draw = ImageDraw.Draw(img)

    try:
        font = ImageFont.truetype("arial.ttf", max(12, int(14 * scale / 2)))
    except OSError:
        font = ImageFont.load_default()

    for x, y, w, h, name, ntype in nodes:
        sx = (x - ox) * scale
        sy = (y - oy) * scale
        sw = w * scale
        sh = h * scale
        draw.rectangle([sx, sy, sx + sw, sy + sh], outline="red", width=2)

    img.save(output_path)
    print(f"标注图片已保存到: {output_path}")


def annotate_raw_layout(screenshot_path, layout_tree_path, scale=None, save_dir="."):
    """标注 Figma 原始布局（所有节点）。"""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    src = Path(screenshot_path)
    out_path = save_dir / (src.stem + "_raw_annotated.png")

    with open(layout_tree_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    nodes_data = data.get("nodes", {})
    first_key = next(iter(nodes_data), None)
    if first_key:
        tree = nodes_data[first_key].get("document", {})
    else:
        tree = data

    _annotate_image(screenshot_path, tree, scale, str(out_path), collector=_collect_nodes_from_raw)
    return str(out_path)


def annotate_cleaned_layout(screenshot_path, cleaned_tree_path, scale=None, save_dir="."):
    """标注 Figma 清洗后布局（所有节点）。"""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    src = Path(screenshot_path)
    out_path = save_dir / (src.stem + "_cleaned_annotated.png")

    _annotate_image(screenshot_path, cleaned_tree_path, scale, str(out_path))
    return str(out_path)


def annotate_leaf_layout(screenshot_path, cleaned_tree_path, scale=None, save_dir="."):
    """标注 Figma 叶子节点布局。"""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    src = Path(screenshot_path)
    out_path = save_dir / (src.stem + "_leaf_annotated.png")

    _annotate_image(screenshot_path, cleaned_tree_path, scale, str(out_path),
                    collector=_collect_leaf_nodes_from_tree)
    return str(out_path)


# ============================================================
# 鸿蒙侧标注
# ============================================================

def _get_root_bounds(layout):
    """获取鸿蒙根节点 bounds。"""
    root_attrs = layout.get("attributes", {})
    root_bounds_str = root_attrs.get("bounds", "")
    if root_bounds_str:
        from .utils import parse_bounds
        return parse_bounds(root_bounds_str)
    return None


def _draw_annotations(img, nodes, root_bounds):
    """在鸿蒙截图上绘制节点边界框和类型标签。

    Args:
        img: PIL Image 对象
        nodes: [(x1, y1, x2, y2, type)] 列表
        root_bounds: 根节点 bounds (x1, y1, x2, y2) 或 None
    """
    draw = ImageDraw.Draw(img)
    img_w, img_h = img.size

    # 计算从布局坐标到图片坐标的缩放比例
    if root_bounds:
        layout_w = root_bounds[2] - root_bounds[0]
        layout_h = root_bounds[3] - root_bounds[1]
        scale_x = img_w / layout_w if layout_w > 0 else 1.0
        scale_y = img_h / layout_h if layout_h > 0 else 1.0
    else:
        scale_x = scale_y = 1.0

    try:
        font = ImageFont.truetype("arial.ttf", max(10, int(14 * min(scale_x, scale_y) / 2)))
    except OSError:
        try:
            font = ImageFont.truetype("msyh.ttf", max(10, int(14 * min(scale_x, scale_y) / 2)))
        except OSError:
            font = ImageFont.load_default()

    for x1, y1, x2, y2, ntype in nodes:
        sx1 = (x1 - (root_bounds[0] if root_bounds else 0)) * scale_x
        sy1 = (y1 - (root_bounds[1] if root_bounds else 0)) * scale_y
        sx2 = (x2 - (root_bounds[0] if root_bounds else 0)) * scale_x
        sy2 = (y2 - (root_bounds[1] if root_bounds else 0)) * scale_y

        draw.rectangle([sx1, sy1, sx2, sy2], outline="red", width=1)

        label = ntype
        bbox = font.getbbox(label)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]

        lx = sx1
        ly = sy1 - th - 4
        if ly < 0:
            ly = sy1 + 2

        draw.rectangle([lx, ly, lx + tw + 4, ly + th + 2], fill="black")
        draw.text((lx + 2, ly), label, fill="red", font=font)


def annotate_harmony_layout(image_path, layout, save_dir, suffix=""):
    """标注鸿蒙 Layout（原始 + 清洗 + 叶子），生成三张标注图。

    Args:
        image_path: 截图路径
        layout: 原始 Layout JSON dict
        save_dir: 输出目录
        suffix: 文件名后缀

    Returns:
        (original_path, cleaned_path, leaf_path) 三张标注图路径
    """
    from .harmony_parser import clean_layout, collect_all_nodes, collect_leaf_nodes

    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(image_path).stem

    # 清洗 layout
    cleaned = clean_layout(layout)
    if cleaned is None:
        print("清洗后布局树为空")
        return None, None, None

    # 1. 标注原始 layout 所有节点
    img1 = Image.open(image_path)
    nodes1 = []
    collect_all_nodes(layout, nodes1)
    _draw_annotations(img1, nodes1, _get_root_bounds(layout))
    out1 = save_dir / f"{stem}{suffix}_original_annotated.png"
    img1.save(str(out1))
    print(f"原始 Layout 标注图片已保存到: {out1}")

    # 2. 标注清洗后 layout 所有节点
    img2 = Image.open(image_path)
    nodes2 = []
    collect_all_nodes(cleaned, nodes2)
    _draw_annotations(img2, nodes2, _get_root_bounds(cleaned))
    out2 = save_dir / f"{stem}{suffix}_cleaned_annotated.png"
    img2.save(str(out2))
    print(f"清洗后 Layout 标注图片已保存到: {out2}")

    # 3. 标注清洗后 layout 叶子节点
    img3 = Image.open(image_path)
    nodes3 = []
    collect_leaf_nodes(cleaned, nodes3)
    _draw_annotations(img3, nodes3, _get_root_bounds(cleaned))
    out3 = save_dir / f"{stem}{suffix}_leaf_annotated.png"
    img3.save(str(out3))
    print(f"叶子节点标注图片已保存到: {out3}")

    return str(out1), str(out2), str(out3)
