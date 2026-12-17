"""matcher.py — IoU 和矩形辅助函数模块。

原 match_nodes（三阶段串行匈牙利匹配）已被 graph_matcher.match_graph 替代，
本文件仅保留 iou() 和 rect() 供 comparator._convert_pair 使用。
"""


def iou(a, b):
    """计算两个矩形框的交并比（Intersection over Union）。

    Args:
        a, b: (x, y, w, h) 元组，x/y 为左上角坐标，w/h 为宽高

    Returns:
        IoU 值（0~1），无重叠或零面积时返回 0.0
    """
    ax2, ay2 = a[0] + a[2], a[1] + a[3]
    bx2, by2 = b[0] + b[2], b[1] + b[3]
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def rect(n):
    """从节点提取归一化矩形 (nx, ny, nw, nh)。"""
    return (n["nx"], n["ny"], n["nw"], n["nh"])
