"""visual_cleaner.py — 视觉锚定压平模块（Step 2）。

在布局树清洗后、节点提取前，用截图给每个节点算覆盖度并判定视觉角色。
不改变树结构，只打标：
  - visual_coverage: float (0.0-1.0)，该节点 bbox 在截图上的像素覆盖度
  - node_role: str，视觉角色（visual_leaf/visual_container/transparent/noise）

三路对比共用同一棵压平树，各取所需：
  - raw 路：全树（含 noise 和 transparent）
  - denoised 路：node_role in {visual_leaf, visual_container}
  - leaf 路：node_role == visual_leaf

主要函数：
  annotate_visual_role(tree, screenshot_path) -> dict  # 原地修改，返回同一棵树
"""

import re

from .visual_segmenter import compute_coverage_batch, classify_node_role, _parse_style_props
from .utils import parse_bounds

# bounds 字符串正则："[x1,y1][x2,y2]"
_BOUNDS_RE = re.compile(
    r"\[(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\]\[(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\]"
)


def _collect_bboxes(node, bboxes, meta, offset=None):
    """递归收集所有节点的 bbox（截图坐标），用于批量算覆盖度。

    同时记录节点引用，后续回写覆盖度和角色。

    Args:
        node: 当前树节点（dict，外层结构 {"attributes":..., "children":...} 或 Figma 扁平结构）
        bboxes: 输出列表，每项 (x1, y1, x2, y2)
        meta: 输出列表，每项 (node_ref, node_type, has_children)，与 bboxes 一一对应
              node_ref 始终指向 node（外层），确保回写的字段能被 extractor 从外层读到
        offset: Figma 模式下根节点 position (offset_x, offset_y)，用于把绝对坐标转成截图局部坐标
    """
    attrs = node.get("attributes", {}) or node
    bounds_str = attrs.get("bounds", "")
    node_type = attrs.get("type", "")
    children = node.get("children", []) or []

    # 三种 bounds 格式：
    # 1. 鸿蒙/React：attributes.bounds = "[x1,y1][x2,y2]"
    # 2. Figma 清洗后：position{x,y} + size{width,height}
    # 3. Figma 原始 API：absoluteBoundingBox{x,y,width,height}
    bbox = None
    if bounds_str and isinstance(bounds_str, str):
        m = _BOUNDS_RE.match(bounds_str)
        if m:
            x1, y1, x2, y2 = (
                float(m.group(1)),
                float(m.group(2)),
                float(m.group(3)),
                float(m.group(4)),
            )
            if x2 > x1 and y2 > y1:
                bbox = (x1, y1, x2, y2)
    elif "position" in attrs or "position" in node:
        pos = attrs.get("position") or node.get("position") or {}
        size = attrs.get("size") or node.get("size") or {}
        x = pos.get("x")
        y = pos.get("y")
        w = size.get("width")
        h = size.get("height")
        if all(v is not None for v in (x, y, w, h)) and w > 0 and h > 0:
            # Figma 绝对坐标需减去根节点偏移，转成截图局部坐标
            if offset:
                x -= offset[0]
                y -= offset[1]
            bbox = (x, y, x + w, y + h)
    elif "absoluteBoundingBox" in node:
        # Figma 原始 API 格式：absoluteBoundingBox{x,y,width,height}
        abbox = node.get("absoluteBoundingBox") or {}
        x = abbox.get("x")
        y = abbox.get("y")
        w = abbox.get("width")
        h = abbox.get("height")
        if all(v is not None for v in (x, y, w, h)) and w > 0 and h > 0:
            # Figma 绝对坐标需减去根节点偏移，转成截图局部坐标
            if offset:
                x -= offset[0]
                y -= offset[1]
            bbox = (x, y, x + w, y + h)

    if bbox is not None:
        bboxes.append(bbox)
        # 关键：meta 记录的是外层 node 引用（而非 attrs 子字典），
        # 这样回写 visual_coverage/node_role 到 node 外层，extractor 才能从 node.get 读到
        meta.append((node, node_type, bool(children)))

    for child in children:
        _collect_bboxes(child, bboxes, meta, offset)


def annotate_visual_role(tree: dict, screenshot_path: str) -> dict:
    """给布局树的每个节点打视觉角色标签（原地修改）。

    遍历树，收集所有节点 bbox，批量算覆盖度，然后回写
    visual_coverage 和 node_role 到每个节点。

    Args:
        tree: 布局树（dict，将被原地修改）
        screenshot_path: 截图文件路径

    Returns:
        同一棵树（原地修改后返回，方便链式调用）
    """
    bboxes = []
    meta = []  # [(node_ref, node_type, has_children), ...]
    # Figma 绝对坐标需减去根节点偏移，转成截图局部坐标
    # 支持两种根节点格式：position（清洗后）和 absoluteBoundingBox（原始 API）
    offset = None
    root_pos = tree.get("position") if isinstance(tree, dict) else None
    if root_pos and "x" in root_pos and "y" in root_pos:
        offset = (root_pos["x"], root_pos["y"])
    if offset is None and isinstance(tree, dict) and "absoluteBoundingBox" in tree:
        root_abbox = tree.get("absoluteBoundingBox") or {}
        if root_abbox.get("x") is not None and root_abbox.get("y") is not None:
            offset = (root_abbox["x"], root_abbox["y"])
    _collect_bboxes(tree, bboxes, meta, offset)

    if not bboxes:
        return tree

    # 批量算覆盖度（共享一次图片加载）
    coverages = compute_coverage_batch(screenshot_path, bboxes)

    # 建立 node → 覆盖度 映射，用于计算子节点最大覆盖度
    node_cov_map = {id(node): cov for (node, _, _), cov in zip(meta, coverages)}

    # 回写到每个节点
    for (node, node_type, has_children), cov, bbox in zip(meta, coverages, bboxes):
        # 提取样式属性（方案1）
        style_props = _parse_style_props(node)

        # 计算直接子节点的最大覆盖度（方案3兜底）
        max_child_cov = 0.0
        if has_children:
            children = node.get("children", []) or []
            for child in children:
                child_cov = node_cov_map.get(id(child), 0.0)
                if child_cov > max_child_cov:
                    max_child_cov = child_cov

        role = classify_node_role(
            node_type, cov, has_children, bbox,
            style_props=style_props,
            max_child_coverage=max_child_cov,
        )
        node["visual_coverage"] = round(cov, 4)
        node["node_role"] = role

    return tree


def filter_by_role(tree: dict, mode: str) -> dict:
    """按对比路型过滤树节点（返回新树，不修改原树）。

    Args:
        tree: 已打标的布局树（含 node_role 字段）
        mode: "raw" | "denoised" | "leaf"
          - raw: 不过滤，返回原树
          - denoised: 只保留 visual_leaf + visual_container（跳过 transparent 和 noise）
          - leaf: 只保留 visual_leaf

    Returns:
        过滤后的新树（深拷贝）
    """
    import copy

    if mode == "raw":
        return copy.deepcopy(tree)

    allowed_roles = {
        "denoised": {"visual_leaf", "visual_container"},
        "leaf": {"visual_leaf"},
    }.get(mode, {"visual_leaf", "visual_container"})

    def _filter(node):
        role = node.get("node_role", "")
        children = node.get("children", []) or []
        # 递归过滤子节点（子可能返回 dict 或 list，list 表示孙节点提升上来）
        filtered_children = []
        for child in children:
            fc = _filter(child)
            if fc is None:
                continue
            if isinstance(fc, list):
                filtered_children.extend(fc)  # 孙节点提升到当前层
            else:
                filtered_children.append(fc)
        # 决定当前节点是否保留
        if role in allowed_roles:
            new_node = copy.copy(node)
            new_node["children"] = filtered_children
            return new_node
        # 不保留的节点（transparent/noise）：返回子节点列表，让父节点提升
        return filtered_children if filtered_children else None

    result = _filter(tree)
    if isinstance(result, list):
        # 根节点也被过滤了：保留原根的 attributes（含 bounds），只替换 children
        new_root = copy.copy(tree)
        new_root["children"] = result
        new_root["node_role"] = "transparent_lifted"
        return new_root
    return result if result is not None else tree
