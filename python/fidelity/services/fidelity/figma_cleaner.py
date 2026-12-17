"""figma_cleaner.py — Figma 数据清洗模块。

将 Figma API 返回的原始布局树清洗为精简格式：
  - 删除 invisible 节点
  - 删除 name 为系统状态栏等非业务内容的节点（如 State Bar）
  - 扁平化 GROUP/SECTION（将其子节点提升到父级）
  - 删除空容器节点（FRAME/COMPONENT 等无子节点时丢弃）
  - 删除完全在根节点区域外的节点（如滚动区域外的不可见组件）
  - 提取颜色、文本、位置等关键字段
"""

import json
from pathlib import Path

from .constants import (
    EMPTY_IF_NO_CHILD_TYPES, FIGMA_FILTER_NAMES,
    _has_image_fill, _detect_semantic_role,
)


def _extract_color_hex(fills: list | None) -> str | None:
    """从 Figma fills 数组中提取第一个可见 SOLID 填充的 hex 颜色。

    Figma API 颜色为 0~1 浮点 RGBA，转换为 #rrggbb 或 #rrggbbaa 格式。
    """
    if not fills:
        return None
    for fill in fills:
        if fill.get("visible") is False:
            continue
        if fill.get("type") == "SOLID":
            c = fill.get("color", {})
            r = round(c.get("r", 0) * 255)
            g = round(c.get("g", 0) * 255)
            b = round(c.get("b", 0) * 255)
            # 有效透明度 = color.a × fill.opacity（Figma 两者独立）
            a = c.get("a", 1.0)
            op = fill.get("opacity", 1.0)
            eff_a = a * op
            if eff_a < 1.0:
                ai = round(eff_a * 255)
                return f"#{r:02x}{g:02x}{b:02x}{ai:02x}"
            return f"#{r:02x}{g:02x}{b:02x}"
    return None


def _build_clean_node(raw: dict) -> dict:
    """从原始 Figma 节点构建清洗后的精简节点。

    提取字段：id, name, type, position{x,y}, size{width,height},
    children, opacity, cornerRadius, visible, color, content,
    fontSize, fontWeight, fontFamily（仅 TEXT 节点）
    """
    bbox = raw.get("absoluteBoundingBox") or {}
    fills = raw.get("fills", [])
    background = raw.get("background", [])

    # 优先从 fills 提取颜色，其次从 background
    color = _extract_color_hex(fills) or _extract_color_hex(background)

    content = ""
    style = {}
    if raw.get("type") == "TEXT":
        content = raw.get("characters", "")
        style = raw.get("style", {}) or {}

    node = {
        "id": raw.get("id", ""),
        "name": raw.get("name", ""),
        "type": raw.get("type", ""),
        "position": {
            "x": bbox.get("x"),
            "y": bbox.get("y"),
        },
        "size": {
            "width": bbox.get("width"),
            "height": bbox.get("height"),
        },
        "children": [],
        "opacity": raw.get("opacity", None),
        "cornerRadius": raw.get("cornerRadius", None),
        "visible": raw.get("visible", None),
        "color": color,
        "content": content,
        "is_image_fill": _has_image_fill(raw.get("fills")),
        "semantic_role": _detect_semantic_role(raw.get("name", "")),
    }
    # TEXT 节点附加文本样式字段
    if raw.get("type") == "TEXT":
        node["fontSize"] = style.get("fontSize")
        node["fontWeight"] = style.get("fontWeight")
        node["fontFamily"] = style.get("fontFamily")
    return node


def _is_outside_root(bbox: dict, root_bbox: dict) -> bool:
    """检查节点的 absoluteBoundingBox 是否完全在根节点区域外。

    节点完全在根区域外 = 节点右边界 ≤ 根左边界，或节点底边界 ≤ 根顶边界，
    或节点左边界 ≥ 根右边界，或节点顶边界 ≥ 根底边界。
    """
    if not bbox or not root_bbox:
        return False
    nx, ny = bbox.get("x"), bbox.get("y")
    nw, nh = bbox.get("width"), bbox.get("height")
    rx, ry = root_bbox.get("x"), root_bbox.get("y")
    rw, rh = root_bbox.get("width"), root_bbox.get("height")
    if any(v is None for v in (nx, ny, nw, nh, rx, ry, rw, rh)):
        return False
    return (nx + nw <= rx) or (ny + nh <= ry) or (nx >= rx + rw) or (ny >= ry + rh)


def _clean_tree(raw: dict, root_bbox: dict | None = None) -> dict | None:
    """递归清洗 Figma 节点树。

    清洗规则：
      1. invisible 节点 → 丢弃
      2. name 为系统状态栏等非业务内容的节点 → 丢弃（如 State Bar）
      3. 完全在根节点区域外的节点 → 丢弃（如滚动区域外的不可见组件）
      4. GROUP/SECTION → 扁平化（子节点提升到父级），返回 list 或 None
      5. 空容器（FRAME/COMPONENT 等无子节点）→ 丢弃
      6. 其他节点 → 递归清洗子节点后返回

    Args:
        raw: 原始 Figma 节点
        root_bbox: 根节点 absoluteBoundingBox，用于区域外过滤

    Returns:
        清洗后的节点 dict，或 None（丢弃），或 list（扁平化提升）
    """
    if raw.get("visible") is False:
        return None

    # name 为系统状态栏等非业务内容的节点 → 丢弃
    if raw.get("name", "") in FIGMA_FILTER_NAMES:
        return None

    # 完全在根节点区域外的节点 → 丢弃
    if root_bbox:
        node_bbox = raw.get("absoluteBoundingBox") or {}
        if _is_outside_root(node_bbox, root_bbox):
            return None

    node_type = raw.get("type", "")

    # GROUP/SECTION：扁平化处理，将子节点提升到父级
    if node_type in ("GROUP", "SECTION"):
        raw_children = raw.get("children", [])
        if not raw_children:
            return None
        lifted = []
        for child in raw_children:
            cleaned = _clean_tree(child, root_bbox)
            if cleaned is None:
                continue
            if isinstance(cleaned, list):
                lifted.extend(cleaned)
            else:
                lifted.append(cleaned)
        if not lifted:
            return None
        return lifted

    # 普通节点：构建清洗节点，递归处理子节点
    node = _build_clean_node(raw)
    raw_children = raw.get("children", [])
    for child in raw_children:
        cleaned = _clean_tree(child, root_bbox)
        if cleaned is None:
            continue
        if isinstance(cleaned, list):
            node["children"].extend(cleaned)
        else:
            node["children"].append(cleaned)

    # 空容器节点（FRAME/COMPONENT 等无子节点）→ 丢弃
    if node_type in EMPTY_IF_NO_CHILD_TYPES and not node["children"]:
        return None

    return node


def _extract_document(data: dict) -> dict:
    """从多种 Figma 布局树格式里取出 document 节点。

    支持：
      - REST /nodes 接口: {"nodes": {"<id>": {"document": {...}}}}
      - anchor-d2c figma_meta.json: {"fileKey": ..., "documents": [{"nodeId", "document": {...}}]}
      - 直接传 document: {"id": ..., "type": "FRAME", "children": [...]}
    """
    if not isinstance(data, dict):
        return data

    # 单节点（直接是 document，或 {"document": {...}}）
    if isinstance(data.get("document"), dict):
        return data["document"]
    if isinstance(data.get("children"), list) or data.get("type"):
        return data

    # anchor-d2c / figma_fetch 的 figma_meta.json：documents 数组
    documents = data.get("documents")
    if isinstance(documents, list):
        entries = [d for d in documents if isinstance(d, dict) and isinstance(d.get("document"), dict)]
        if entries:
            wanted = data.get("nodeId") or data.get("node_id")
            if wanted:
                for entry in entries:
                    if entry.get("nodeId") == wanted:
                        return entry["document"]
            return entries[0]["document"]

    # REST /nodes 接口
    nodes = data.get("nodes")
    if isinstance(nodes, dict) and nodes:
        first_key = next(iter(nodes))
        entry = nodes[first_key]
        if isinstance(entry, dict) and isinstance(entry.get("document"), dict):
            return entry["document"]
        if isinstance(entry, dict) and (entry.get("children") is not None or entry.get("type")):
            return entry

    return data


def clean_layout_tree(layout_tree_path: str, save_dir: str = ".") -> str:
    """清洗 Figma 布局树 JSON 文件并保存。

    Args:
        layout_tree_path: 原始布局树 JSON 文件路径
        save_dir: 清洗后 JSON 保存目录

    Returns:
        清洗后的 JSON 文件路径
    """
    with open(layout_tree_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # 兼容 REST /nodes、anchor-d2c figma_meta.json(documents[]) 等格式
    document = _extract_document(data)

    # 提取根节点 absoluteBoundingBox，用于过滤区域外节点
    root_bbox = document.get("absoluteBoundingBox") or {}

    cleaned = _clean_tree(document, root_bbox)
    if cleaned is None:
        raise RuntimeError("清洗后节点树为空")

    # 扁平化结果可能返回 list（多个根节点），包装为单个根节点
    if isinstance(cleaned, list):
        if len(cleaned) == 1:
            cleaned = cleaned[0]
        else:
            cleaned = {
                "id": "",
                "name": "root",
                "type": "FRAME",
                "position": {"x": None, "y": None},
                "size": {"width": None, "height": None},
                "children": cleaned,
                "opacity": None,
                "cornerRadius": None,
                "visible": None,
                "color": None,
                "content": "",
            }

    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    src = Path(layout_tree_path)
    out_name = src.stem + "_cleaned.json"
    out_path = save_dir / out_name
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, indent=2, ensure_ascii=False)
    print(f"清洗后的布局树已保存到: {out_path}")
    return str(out_path)
