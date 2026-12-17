"""harmony_parser.py — 鸿蒙 ArkUI 无障碍树解析与清洗模块。

负责解析鸿蒙端 Layout JSON（无障碍树），清洗后保留全部 attributes，
并收集所有节点 / 叶子节点供标注使用。

清洗规则：
  - 删除 WindowScene 节点（窗口装饰节点）
  - 删除完全在根节点区域外的节点（如滚动区域外的不可见组件）
  - 保留其他节点的完整 attributes
"""

from .utils import parse_bounds
from .constants import HARMONY_CONTAINER_TYPES


def _is_outside_root(bounds: tuple, root_bounds: tuple) -> bool:
    """检查节点 bounds 是否完全在根节点区域外。

    节点完全在根区域外 = 节点右边界 ≤ 根左边界，或节点底边界 ≤ 根顶边界，
    或节点左边界 ≥ 根右边界，或节点顶边界 ≥ 根底边界。
    """
    if not bounds or not root_bounds:
        return False
    nx1, ny1, nx2, ny2 = bounds
    rx1, ry1, rx2, ry2 = root_bounds
    return (nx2 <= rx1) or (ny2 <= ry1) or (nx1 >= rx2) or (ny1 >= ry2)


def clean_layout(node: dict, root_bounds: tuple | None = None) -> dict | None:
    """清洗鸿蒙 Layout 树：删除 WindowScene 和区域外节点，保留全部 attributes。

    清洗规则：
      1. WindowScene 节点 → 丢弃（窗口装饰节点）
      2. 完全在根节点区域外的节点 → 丢弃（如滚动区域外的不可见组件）
      3. 其他节点 → 保留完整 attributes

    首次调用时 root_bounds 为 None，自动从根节点 bounds 提取；
    递归调用时传入已提取的 root_bounds。

    Args:
        node: 原始 Layout 节点
        root_bounds: 根节点 bounds (x1,y1,x2,y2)，None 时自动从根节点提取

    Returns:
        清洗后的节点 {"attributes": {...}, "children": [...]}，或 None（丢弃）
    """
    attrs = node.get("attributes", {})
    ntype = attrs.get("type", "")
    if ntype == "WindowScene":
        return None

    # 首次调用时自动提取根节点 bounds
    if root_bounds is None:
        root_bounds = parse_bounds(attrs.get("bounds", ""))

    # 完全在根节点区域外的节点 → 丢弃
    if root_bounds:
        parsed = parse_bounds(attrs.get("bounds", ""))
        if parsed and _is_outside_root(parsed, root_bounds):
            return None

    cleaned = {"attributes": dict(attrs), "children": []}
    for child in node.get("children", []):
        cleaned_child = clean_layout(child, root_bounds)
        if cleaned_child is not None:
            cleaned["children"].append(cleaned_child)
    return cleaned


def collect_all_nodes(node: dict, nodes: list):
    """递归收集所有可见节点（含容器和叶子）。

    Args:
        node: Layout 节点
        nodes: 输出列表，每项为 (x1, y1, x2, y2, type)
    """
    attrs = node.get("attributes", {})
    bounds_str = attrs.get("bounds", "")
    ntype = attrs.get("type", "")
    # visible 兼容字符串 "true"/"false" 与布尔 True/False
    visible = attrs.get("visible", "true")
    visible = str(visible).lower() == "true"

    if visible and ntype and bounds_str:
        parsed = parse_bounds(bounds_str)
        if parsed:
            nodes.append((*parsed, ntype))

    for child in node.get("children", []):
        collect_all_nodes(child, nodes)


def collect_leaf_nodes(node: dict, nodes: list):
    """递归收集叶子节点（无子节点 + 非容器类型）。

    判断条件：
      1. visible == "true"
      2. 有 type 和 bounds
      3. 无 children
      4. type 不在 HARMONY_CONTAINER_TYPES 中

    Args:
        node: Layout 节点
        nodes: 输出列表，每项为 (x1, y1, x2, y2, type)
    """
    attrs = node.get("attributes", {})
    bounds_str = attrs.get("bounds", "")
    ntype = attrs.get("type", "")
    visible = attrs.get("visible", "true")
    visible = str(visible).lower() == "true"
    children = node.get("children", [])

    if visible and ntype and bounds_str and not children and ntype not in HARMONY_CONTAINER_TYPES:
        parsed = parse_bounds(bounds_str)
        if parsed:
            nodes.append((*parsed, ntype))

    for child in children:
        collect_leaf_nodes(child, nodes)
