"""extractor.py — 节点提取模块。

从 Figma / 鸿蒙的 JSON 布局树中提取统一格式的扁平节点列表，
供后续归一化、匹配、评分使用。

统一节点格式：
  {
    "seq": int,           # 序号（DFS 遍历顺序）
    "id": str,            # 节点 ID
    "name": str,          # 节点名称
    "type": str,          # 节点类型
    "x"/"y"/"w"/"h": float|None,  # 原始坐标和尺寸
    "color": str|None,    # hex 颜色
    "text": str,          # 文本内容（仅 TEXT 类型）
    "opacity": float|None,
    "cornerRadius": float|None,
    "depth": int,         # 树深度（根=0）
    "parent_seq": int|None,  # 父节点序号
    "has_children": bool,
    # 文本样式字段（仅 TEXT 节点）
    "fontSize": float|None,       # 字号（Figma:px, Harmony:fp）
    "fontWeight": float|str|None, # 字重（Figma:数值, Harmony:枚举字符串）
    "fontColor": str|None,        # 文字颜色（Harmony 独有）
    "maxLines": str|None,         # 最大行数（Harmony 独有）
    "textOverflow": str|None,     # 溢出处理（Harmony 独有）
  }
"""

import re

from .utils import parse_bounds
from .figma_cleaner import _extract_color_hex
from .constants import _has_image_fill, _detect_semantic_role


def _parse_numeric(val):
    """解析鸿蒙 fp/vp 字符串（如 "13.00fp"）为 float。"""
    if not val:
        return None
    m = re.match(r"([\d.]+)", str(val))
    return float(m.group(1)) if m else None


def _parse_border_radius(val):
    """解析鸿蒙 borderRadius 字段为 float。

    支持两种格式：
      - 字符串：如 "24.00vp" → 24.0
      - 对象：如 {"topLeft":"4.00vp",...} → 取四角最大值
    """
    if not val:
        return None
    if isinstance(val, str):
        return _parse_numeric(val)
    if isinstance(val, dict):
        vals = [_parse_numeric(val.get(k)) for k in ("topLeft", "topRight", "bottomLeft", "bottomRight")]
        vals = [v for v in vals if v is not None]
        return max(vals) if vals else None
    return None


def extract_figma(root):
    """从清洗后的 Figma JSON 树提取节点列表。

    读取字段：position{x,y}, size{width,height}, color, content, opacity, cornerRadius,
    fontSize, fontWeight, fontFamily（TEXT 节点）
    """
    nodes = []

    def walk(node, depth, parent_seq):
        seq = len(nodes)
        pos = node.get("position") or {}
        size = node.get("size") or {}
        children = node.get("children", []) or []
        is_text = node.get("type") == "TEXT"
        n = {
            "seq": seq, "id": node.get("id", ""), "name": node.get("name", ""),
            "type": node.get("type", ""),
            "x": pos.get("x"), "y": pos.get("y"), "w": size.get("width"), "h": size.get("height"),
            "color": node.get("color"),
            "text": node.get("content", "") if is_text else "",
            "opacity": node.get("opacity"), "cornerRadius": node.get("cornerRadius"),
            "depth": depth, "parent_seq": parent_seq, "has_children": bool(children),
            "fontSize": node.get("fontSize") if is_text else None,
            "fontWeight": node.get("fontWeight") if is_text else None,
            "fontColor": node.get("color") if is_text else None,
            "maxLines": None, "textOverflow": None,
            "is_image_fill": node.get("is_image_fill", False),
            "semantic_role": node.get("semantic_role"),
            "node_role": node.get("node_role", ""),
            "visual_coverage": node.get("visual_coverage", 0.0),
        }
        nodes.append(n)
        for c in children:
            walk(c, depth + 1, seq)

    walk(root, 0, None)
    return nodes


def extract_figma_raw(root):
    """从原始 Figma JSON 树提取节点列表（不做清洗剪枝）。

    读取字段：absoluteBoundingBox{x,y,width,height}, fills, characters, opacity, cornerRadius,
    style.fontSize, style.fontWeight（TEXT 节点）
    """
    nodes = []

    def walk(node, depth, parent_seq):
        seq = len(nodes)
        bbox = node.get("absoluteBoundingBox") or {}
        children = node.get("children", []) or []
        is_text = node.get("type") == "TEXT"
        color = _extract_color_hex(node.get("fills")) or _extract_color_hex(node.get("background"))
        style = node.get("style", {}) or {} if is_text else {}
        n = {
            "seq": seq, "id": node.get("id", ""), "name": node.get("name", ""),
            "type": node.get("type", ""),
            "x": bbox.get("x"), "y": bbox.get("y"), "w": bbox.get("width"), "h": bbox.get("height"),
            "color": color,
            "text": node.get("characters", "") if is_text else "",
            "opacity": node.get("opacity"), "cornerRadius": node.get("cornerRadius"),
            "depth": depth, "parent_seq": parent_seq, "has_children": bool(children),
            "fontSize": style.get("fontSize") if is_text else None,
            "fontWeight": style.get("fontWeight") if is_text else None,
            "fontColor": color if is_text else None,
            "maxLines": None, "textOverflow": None,
            "is_image_fill": _has_image_fill(node.get("fills")),
            "semantic_role": _detect_semantic_role(node.get("name", "")),
            "node_role": node.get("node_role", ""),
            "visual_coverage": node.get("visual_coverage", 0.0),
        }
        nodes.append(n)
        for c in children:
            walk(c, depth + 1, seq)

    walk(root, 0, None)
    return nodes


def extract_harmony(root):
    """从鸿蒙 Layout JSON 树提取节点列表。

    读取字段：attributes.bounds, attributes.text, attributes.type,
    attributes.backgroundColor, attributes.opacity, attributes.pagePath,
    attributes.fontColor, attributes.fontSize, attributes.fontWeight,
    attributes.maxLines, attributes.textOverflow（TEXT 节点）
    """
    nodes = []
    page_path = [""]

    def walk(node, depth, parent_seq):
        seq = len(nodes)
        attrs = node.get("attributes", {}) or {}
        if not page_path[0] and attrs.get("pagePath"):
            page_path[0] = attrs["pagePath"]
        b = parse_bounds(attrs.get("bounds", ""))
        x = y = w = h = None
        if b:
            x, y, w, h = b[0], b[1], b[2] - b[0], b[3] - b[1]
        op = attrs.get("opacity")
        try:
            op = float(op) if op not in (None, "") else None
        except (ValueError, TypeError):
            op = None
        children = node.get("children", []) or []
        node_type = attrs.get("type", "")
        is_text = node_type == "Text"
        # 交互组件（TextArea/TextInput/TextField）无 text 字段时取 placeholder 作为文本
        text_val = attrs.get("text", "")
        if not text_val and node_type in ("TextArea", "TextInput", "TextField"):
            text_val = attrs.get("placeholder", "")
        # 提取 width 属性中的 vp 值（用于计算屏幕密度）
        width_attr = attrs.get("width", "")
        width_vp = None
        if isinstance(width_attr, str) and width_attr.endswith("vp"):
            width_vp = _parse_numeric(width_attr)
        is_path = node_type == "Path"
        n = {
            "seq": seq, "id": attrs.get("accessibilityId", "") or attrs.get("id", ""),
            "name": text_val or node_type or "node",
            "type": node_type,
            "x": x, "y": y, "w": w, "h": h,
            "color": attrs.get("backgroundColor"), "text": text_val,
            "opacity": op, "cornerRadius": _parse_border_radius(attrs.get("borderRadius")),
            "depth": depth, "parent_seq": parent_seq, "has_children": bool(children),
            "fontSize": _parse_numeric(attrs.get("fontSize")) if is_text else None,
            "fontWeight": attrs.get("fontWeight") if is_text else None,
            "fontColor": attrs.get("fontColor") if is_text else None,
            "maxLines": attrs.get("maxLines") if is_text else None,
            "textOverflow": attrs.get("textOverflow") if is_text else None,
            "width_vp": width_vp,
            "commands": attrs.get("commands", "") if is_path else None,
            "fill": attrs.get("fill", "") if is_path else None,
            "stroke": attrs.get("stroke", "") if is_path else None,
            "strokeWidth": attrs.get("strokeWidth", "") if is_path else None,
            "debugLine": attrs.get("debugLine", ""),
            "node_role": node.get("node_role", ""),
            "visual_coverage": node.get("visual_coverage", 0.0),
        }
        nodes.append(n)
        for c in children:
            walk(c, depth + 1, seq)

    walk(root, 0, None)
    for n in nodes:
        n["page_path"] = page_path[0]
    return nodes
