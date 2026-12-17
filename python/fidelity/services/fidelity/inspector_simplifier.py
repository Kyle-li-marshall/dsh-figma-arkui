"""inspector_simplifier.py — 鸿蒙 Inspector JSON 精简模块。

将 Inspector JSON 从 $type/$attrs/$children 格式精简为 attributes/children 格式，
只保留对 Figma 还原度评测有意义的字段，不丢失任何节点。

精简后的结构与 layout JSON 结构对齐（attributes + children），
便于后续合并与对比。
"""

import json
import re
import time
from pathlib import Path


# ============================================================
# 常量定义
# ============================================================

# 文本类组件类型（需补充字体相关属性）
TEXT_TYPES = frozenset({
    "Text", "Button", "TextClock", "SymbolGlyph",
    "TextInput", "TextArea", "TextPicker",
})

# 图片类组件类型
IMAGE_TYPES = frozenset({"Image"})

# 容器类组件类型（有 alignItems/justifyContent）
CONTAINER_TYPES = frozenset({"Row", "Column", "Flex", "RelativeContainer"})

# 公共字段（全部类型）：(输出key, inspector $attrs中的key, 默认值)
COMMON_FIELDS = [
    ("width", "width", ""),
    ("height", "height", ""),
    ("opacity", "opacity", 1),
    ("visible", "visibility", "Visibility.Visible"),
    ("zIndex", "zIndex", 0),
    ("backgroundColor", "backgroundColor", "#00000000"),
    ("blur", "blur", 0),
    ("borderColor", "borderColor", "#FF000000"),
    ("borderWidth", "borderWidth", "0.00vp"),
    ("borderRadius", "borderRadius",
     {"topLeft": "0.00vp", "topRight": "0.00vp",
      "bottomLeft": "0.00vp", "bottomRight": "0.00vp"}),
    ("borderStyle", "borderStyle", "BorderStyle.Solid"),
    ("margin", "margin", "0.00vp"),
    ("padding", "padding", "0.00vp"),
]

# Text 类型额外字段
TEXT_FIELDS = [
    ("text", "content", ""),
    ("placeholder", "placeholder", ""),
    ("fontColor", "fontColor", "#FF000000"),
    ("fontSize", "fontSize", ""),
    ("fontStyle", "fontStyle", "FontStyle.Normal"),
    ("fontWeight", "fontWeight", "FontWeight.Normal"),
    ("fontFamily", "fontFamily", "HarmonyOS Sans"),
    ("lineHeight", "lineHeight", ""),
    ("letterSpacing", "letterSpacing", "0.00px"),
    ("textAlign", "textAlign", "TextAlign.Start"),
    ("maxLines", "maxLines", ""),
    ("textOverflow", "textOverflow", "TextOverflow.Clip"),
]

# Image 类型额外字段
IMAGE_FIELDS = [
    ("objectFit", "objectFit", "ImageFit.Contain"),
    ("fillColor", "fillColor", "#FF000000"),
]

# Path 类型额外字段（SVG 路径命令）
PATH_TYPES = frozenset({"Path"})
PATH_FIELDS = [
    ("commands", "commands", ""),
    ("fill", "fill", "#FF000000"),
    ("fillOpacity", "fillOpacity", 1),
    ("stroke", "stroke", ""),
    ("strokeWidth", "strokeWidth", "0.00vp"),
    ("strokeOpacity", "strokeOpacity", 1),
    ("antiAlias", "antiAlias", True),
]

# 容器类型额外字段
CONTAINER_FIELDS = [
    ("alignItems", "alignItems", ""),
    ("justifyContent", "justifyContent", ""),
]


# ============================================================
# $rect -> bounds 转换
# ============================================================

_RECT_RE = re.compile(
    r"\[\s*(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)\s*\]"
    r",?\s*"
    r"\[\s*(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)\s*\]"
)


def _convert_rect_to_bounds(rect_str: str) -> str:
    """将 inspector $rect 格式 '[0.00, 0.00],[1320.00,2856.00]'
    转换为 layout bounds 格式 '[0,0][1320,2856]'。"""
    if not rect_str:
        return ""
    m = _RECT_RE.match(str(rect_str))
    if not m:
        return ""
    x1, y1, x2, y2 = (int(float(m.group(i))) for i in (1, 2, 3, 4))
    return f"[{x1},{y1}][{x2},{y2}]"


def _synthesize_bounds(width: str | float, height: str | float) -> str:
    """从 width/height 合成 bounds '[0,0][w,h]'（root 节点无 $rect）。"""
    try:
        w, h = int(float(width)), int(float(height))
        return f"[0,0][{w},{h}]"
    except (ValueError, TypeError):
        return ""


# ============================================================
# JSON 读取（处理 UTF-16/UTF-8 编码）
# ============================================================

def _read_json(path: Path) -> dict:
    """读取 JSON 文件，自动处理 UTF-16 和 UTF-8 编码。"""
    for enc in ("utf-8-sig", "utf-8", "utf-16", "utf-16-le", "utf-16-be"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raise ValueError(f"无法解析 JSON 文件: {path}")


# ============================================================
# 节点精简
# ============================================================

def _simplify_node(node: dict) -> dict:
    """将 inspector 节点精简为 {attributes, children} 格式。

    保留树结构完整，只精简每个节点的属性。
    """
    ntype = node.get("$type", "")
    attrs = node.get("$attrs", {})

    # root 节点的 width/height 在顶层，不在 $attrs 中
    if ntype == "root" and not attrs:
        attrs = {
            "width": node.get("width", ""),
            "height": node.get("height", ""),
        }

    result_attrs = {}

    # 基础字段（从节点顶层取）
    result_attrs["type"] = ntype
    result_attrs["id"] = str(node.get("$ID", ""))

    # debugLine: 直接取 $debugLine，为空则 ""
    result_attrs["debugLine"] = node.get("$debugLine", "") or ""

    # bounds: 从 $rect 转换为 layout 兼容格式；root 节点从 width/height 合成
    rect_str = node.get("$rect", "")
    if rect_str:
        result_attrs["bounds"] = _convert_rect_to_bounds(rect_str)
    elif ntype == "root":
        result_attrs["bounds"] = _synthesize_bounds(
            node.get("width", ""), node.get("height", ""))
    else:
        result_attrs["bounds"] = ""

    # 公共字段（从 $attrs 取，缺失则用默认值）
    for out_key, in_key, default in COMMON_FIELDS:
        result_attrs[out_key] = attrs.get(in_key, default)

    # 将 visibility 枚举值转换为 "true"/"false"（与 layout JSON 对齐）
    vis = result_attrs.get("visible", "Visibility.Visible")
    result_attrs["visible"] = "true" if vis in (
        "Visibility.Visible", "true", True) else "false"

    # 文本类额外字段
    if ntype in TEXT_TYPES:
        for out_key, in_key, default in TEXT_FIELDS:
            result_attrs[out_key] = attrs.get(in_key, default)

    # 图片类额外字段
    if ntype in IMAGE_TYPES:
        for out_key, in_key, default in IMAGE_FIELDS:
            result_attrs[out_key] = attrs.get(in_key, default)

    # Path 类型额外字段（SVG 路径命令）
    if ntype in PATH_TYPES:
        for out_key, in_key, default in PATH_FIELDS:
            result_attrs[out_key] = attrs.get(in_key, default)

    # 容器类额外字段
    if ntype in CONTAINER_TYPES:
        for out_key, in_key, default in CONTAINER_FIELDS:
            result_attrs[out_key] = attrs.get(in_key, default)

    # 递归处理子节点（不丢失任何节点）
    children = []
    for child in node.get("$children", []) or []:
        children.append(_simplify_node(child))

    return {"attributes": result_attrs, "children": children}


# ============================================================
# 主入口
# ============================================================

def simplify_inspector(inspector_path: str,
                       output_path: str | None = None) -> str:
    """精简 Inspector JSON，返回输出文件路径。

    将 Inspector JSON 从 $type/$attrs/$children 格式精简为
    attributes/children 格式，只保留评测相关字段，不丢失任何节点。

    Args:
        inspector_path: Inspector JSON 文件路径
        output_path: 输出文件路径，默认保存到
                     d:\\tmp\\figma\\output\\inspector_simplified_{timestamp}.json

    Returns:
        精简后的 JSON 文件路径
    """
    inspector_path = Path(inspector_path)
    inspector = _read_json(inspector_path)

    # 递归精简
    simplified = _simplify_node(inspector)

    # 确定输出路径
    if output_path is None:
        output_dir = Path(inspector_path).parent / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        output_path = output_dir / f"inspector_simplified_{timestamp}.json"
    else:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(simplified, f, indent=2, ensure_ascii=False)

    # 统计信息
    total = _count_nodes(simplified)
    print(f"精简完成: {total} 个节点")
    print(f"输出文件: {output_path}")
    return str(output_path)


def _count_nodes(node: dict) -> int:
    """递归统计节点总数。"""
    count = 1
    for child in node.get("children", []):
        count += _count_nodes(child)
    return count
