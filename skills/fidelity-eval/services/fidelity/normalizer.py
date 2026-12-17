"""normalizer.py — 坐标归一化与文本锚点对齐模块。

将 Figma 和鸿蒙两端的绝对坐标归一化到 [0,1] 空间，
并通过文本锚点自动对齐修正两端系统性偏移。

对齐方式：相似变换回归（scale + tx + ty）。
  - 锚点选法：文本完全一致 + 归一化中心距离最小（不用 IoU）
  - RANSAC 剔除错配锚点
  - 最小二乘解 scale, tx, ty
  - 把变换应用到鸿蒙端所有节点
"""

import math
import statistics

from .utils import norm_text


def normalize(nodes, root):
    """将节点坐标归一化到 [0,1] 空间。

    以根节点为参考，将所有节点的 (x, y, w, h) 转换为相对于根节点的比例坐标。
    归一化后字段：nx, ny, nw, nh（n = normalized）

    Args:
        nodes: 节点列表
        root: 根节点（提供参考原点和尺寸）
    """
    ox = root.get("x") or 0
    oy = root.get("y") or 0
    rw = root.get("w") or 1
    rh = root.get("h") or 1
    # 防止 root 尺寸为 0 导致除零
    if rw == 0:
        rw = 1
    if rh == 0:
        rh = 1
    for n in nodes:
        # 任一坐标/尺寸缺失都跳过，避免后续 TypeError
        if n.get("x") is None or n.get("y") is None or n.get("w") is None or n.get("h") is None:
            n["nx"] = n["ny"] = n["nw"] = n["nh"] = None
            continue
        n["nx"] = (n["x"] - ox) / rw
        n["ny"] = (n["y"] - oy) / rh
        n["nw"] = n["w"] / rw
        n["nh"] = n["h"] / rh


def _iou_norm(a, b):
    """计算两个归一化矩形 (nx,ny,nw,nh) 的 IoU。"""
    ax2, ay2 = a[0] + a[2], a[1] + a[3]
    bx2, by2 = b[0] + b[2], b[1] + b[3]
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


# ============================================================
# 相似变换对齐（scale + tx + ty）
# ============================================================
# RANSAC 参数
_RANSAC_MIN_SAMPLES = 3       # 最少锚点数
_RANSAC_ITERATIONS = 100      # 迭代次数
_RANSAC_RESIDUAL_THRESHOLD = 0.03  # 残差阈值（归一化坐标，0.03 = 3% 屏幕）
# 有效锚点数下限
_MIN_ANCHORS = 3


def _node_center(n: dict) -> tuple[float, float]:
    """取归一化中心点 (cx, cy)。"""
    return n["nx"] + n["nw"] / 2, n["ny"] + n["nh"] / 2


def _collect_anchors(fnodes, hnodes):
    """收集文本锚点对。

    选法：文本归一化后完全一致，且归一化中心距离最小的那对。
    不用 IoU（坐标未对齐时 IoU 不可靠）。
    """
    f_by_text = {}
    for n in fnodes:
        if n.get("text") and n["nx"] is not None:
            key = norm_text(n["text"])
            if key:
                f_by_text.setdefault(key, []).append(n)
    h_by_text = {}
    for n in hnodes:
        if n.get("text") and n["nx"] is not None:
            key = norm_text(n["text"])
            if key:
                h_by_text.setdefault(key, []).append(n)

    # 预筛阈值：归一化中心距离 > 0.15 的锚点对不纳入候选
    # 它们大概率是同名不同元素（错配）或布局结构差异太大的元素
    _MAX_ANCHOR_DIST = 0.15

    anchors = []  # [(fcx, fcy, hcx, hcy), ...]
    for key, flist in f_by_text.items():
        hlist = h_by_text.get(key)
        if not hlist:
            continue
        # 同文本多候选：取归一化中心距离最小的那对
        best_dist, best_pair = float("inf"), None
        for fn in flist:
            fcx, fcy = _node_center(fn)
            for hn in hlist:
                hcx, hcy = _node_center(hn)
                dist = (fcx - hcx) ** 2 + (fcy - hcy) ** 2
                if dist < best_dist:
                    best_dist, best_pair = dist, (fcx, fcy, hcx, hcy)
        # 预筛：距离太大的锚点对不纳入（防错配拉偏回归）
        if best_pair and best_dist ** 0.5 < _MAX_ANCHOR_DIST:
            anchors.append(best_pair)
    return anchors


def _fit_similarity(anchors):
    """最小二乘拟合 x/y 独立的仿射变换。

    x 方向：hcx = scale_x * fcx + tx  （通常 scale_x≈1，只有平移）
    y 方向：hcy = scale_y * fcy + ty  （scale_y 修正状态栏压缩）

    比"x/y scale 取平均"的相似变换更准确，因为两端归一化后
    x 方向几乎无 scale 差异，但 y 方向因鸿蒙根含状态栏有系统性压缩。

    Returns:
        (scale_x, tx, scale_y, ty) 或 None（锚点不足）
    """
    if len(anchors) < 2:
        return None
    fcxs = [a[0] for a in anchors]
    hcx = [a[2] for a in anchors]
    fcys = [a[1] for a in anchors]
    hcy_s = [a[3] for a in anchors]

    mean_fcx = sum(fcxs) / len(fcxs)
    mean_hcx = sum(hcx) / len(hcx)
    mean_fcy = sum(fcys) / len(fcys)
    mean_hcy = sum(hcy_s) / len(hcy_s)

    # x 方向
    cov_x = sum((f - mean_fcx) * (h - mean_hcx) for f, h in zip(fcxs, hcx))
    var_x = sum((f - mean_fcx) ** 2 for f in fcxs)
    scale_x = cov_x / var_x if var_x > 0 else 1.0
    tx = mean_hcx - scale_x * mean_fcx

    # y 方向
    cov_y = sum((f - mean_fcy) * (h - mean_hcy) for f, h in zip(fcys, hcy_s))
    var_y = sum((f - mean_fcy) ** 2 for f in fcys)
    scale_y = cov_y / var_y if var_y > 0 else 1.0
    ty = mean_hcy - scale_y * mean_fcy

    return scale_x, tx, scale_y, ty


def _ransac_fit(anchors):
    """RANSAC 剔除错配锚点后拟合 x/y 独立仿射变换。

    Returns:
        (scale_x, tx, scale_y, ty, inliers, residual_median) 或 None
    """
    import random

    def _residual(a, fit):
        sx, tx, sy, ty = fit
        return math.hypot(a[2] - (sx * a[0] + tx), a[3] - (sy * a[1] + ty))

    if len(anchors) < _RANSAC_MIN_SAMPLES:
        result = _fit_similarity(anchors)
        if result is None:
            return None
        residuals = [_residual(a, result) for a in anchors]
        med = statistics.median(residuals) if residuals else 0.0
        return result[0], result[1], result[2], result[3], list(range(len(anchors))), med

    best_inliers = []
    best_fit = None
    rng = random.Random(42)

    for _ in range(_RANSAC_ITERATIONS):
        sample = rng.sample(anchors, _RANSAC_MIN_SAMPLES)
        fit = _fit_similarity(sample)
        if fit is None:
            continue
        inliers = [i for i, a in enumerate(anchors) if _residual(a, fit) < _RANSAC_RESIDUAL_THRESHOLD]
        if len(inliers) > len(best_inliers):
            best_inliers = inliers
            best_fit = fit

    if not best_inliers or len(best_inliers) < _RANSAC_MIN_SAMPLES:
        result = _fit_similarity(anchors)
        if result is None:
            return None
        residuals = [_residual(a, result) for a in anchors]
        med = statistics.median(residuals) if residuals else 0.0
        return result[0], result[1], result[2], result[3], list(range(len(anchors))), med

    inlier_anchors = [anchors[i] for i in best_inliers]
    refit = _fit_similarity(inlier_anchors)
    if refit is None:
        return None
    residuals = [_residual(a, refit) for a in inlier_anchors]
    med = statistics.median(residuals) if residuals else 0.0
    return refit[0], refit[1], refit[2], refit[3], best_inliers, med


def align_by_similarity_transform(fnodes, hnodes, extra_anchors=None):
    """通过文本锚点纯平移对齐两端坐标系。

    实测：归一化后两端 x/y 方向的 scale 差异 < 13%，
    仿射变换会过拟合离散的 dx（非系统性偏移），反而放大误差。
    纯平移（IQR 中位数）是这个场景的最优解。

    锚点选法（改进点）：
      - 文本归一化后完全一致（不用 IoU）
      - 同文本多候选取归一化中心距离最小
      - 预筛：距离 > 0.15 的锚点不纳入（防错配）
      - IQR 剔除离群点后取中位数

    Args:
        extra_anchors: 额外锚点列表 [(fcx, fcy, hcx, hcy), ...]
                       第2轮多轮对齐时传入。hcx/hcy 应与当前 hnodes 的坐标系一致
                       （第1轮对齐后坐标），这样算出的 tx/ty 才是剩余偏差。
                       传入时跳过 _collect_anchors，避免在已对齐坐标上重复收集。

    Returns:
        dict: {tx, ty, n_anchors, residual_median, align_failed, anchors}
    """
    if extra_anchors:
        # 第2轮：只用外部传入的锚点（与当前 hnodes 坐标系一致），不再重复收集
        anchors = list(extra_anchors)
    else:
        anchors = _collect_anchors(fnodes, hnodes)

    if len(anchors) < _MIN_ANCHORS:
        return {
            "tx": 0.0, "ty": 0.0,
            "n_anchors": len(anchors), "residual_median": 1.0, "align_failed": True,
            "anchors": anchors,
        }

    dxs = [a[2] - a[0] for a in anchors]  # hcx - fcx
    dys = [a[3] - a[1] for a in anchors]  # hcy - fcy

    # IQR 剔除离群点后取中位数
    dx = _median_iqr(dxs)
    dy = _median_iqr(dys)

    # 算残差中位数
    residuals = [((a[2] - dx - a[0])**2 + (a[3] - dy - a[1])**2)**0.5 for a in anchors]
    residual_med = statistics.median(residuals)
    align_failed = residual_med > 0.05

    # 应用平移到鸿蒙端所有节点
    for n in hnodes:
        if n["nx"] is not None:
            n["nx"] -= dx
            n["ny"] -= dy

    return {
        "tx": dx, "ty": dy,
        "n_anchors": len(anchors), "residual_median": residual_med, "align_failed": align_failed,
        "anchors": anchors,  # [(fcx, fcy, hcx, hcy), ...]
    }


def align_multi_round(fnodes, hnodes, max_rounds=1, extra_anchors_fn=None):
    """对齐：文本锚点纯平移对齐（单轮即可，纯平移一轮已最优）。

    Args:
        max_rounds: 最大对齐轮数（默认 1，纯平移无需多轮）
        extra_anchors_fn: 回调函数（max_rounds>=2 时才调用）

    Returns:
        dict: {tx_total, ty_total, rounds, converged, align_failed,
               residual_median, anchors, n_anchors, rounds_detail}
    """
    from .constants import MULTI_ALIGN_CONVERGE_THRESHOLD

    rounds_detail = []
    tx_total = 0.0
    ty_total = 0.0

    # 第1轮：文本锚点对齐
    result_r1 = align_by_similarity_transform(fnodes, hnodes)
    tx_total += result_r1["tx"]
    ty_total += result_r1["ty"]
    rounds_detail.append({
        "tx": result_r1["tx"], "ty": result_r1["ty"],
        "n_anchors": result_r1["n_anchors"],
        "residual_median": result_r1["residual_median"],
        "anchors": result_r1.get("anchors", []),
    })

    # 纯平移单轮即最优，默认不执行多轮
    if result_r1["align_failed"] or max_rounds < 2:
        return {
            "tx_total": tx_total, "ty_total": ty_total,
            "rounds": 1, "converged": True,
            "align_failed": result_r1["align_failed"],
            "residual_median": result_r1["residual_median"],
            "anchors": result_r1["anchors"],
            "n_anchors": result_r1["n_anchors"],
            "rounds_detail": rounds_detail,
        }

    # 第2轮：用高置信配对当新锚点
    extra_anchors = None
    if extra_anchors_fn is not None:
        extra_anchors = extra_anchors_fn(fnodes, hnodes)

    if not extra_anchors:
        return {
            "tx_total": tx_total, "ty_total": ty_total,
            "rounds": 1, "converged": False,
            "align_failed": False,
            "residual_median": result_r1["residual_median"],
            "anchors": result_r1["anchors"],
            "n_anchors": result_r1["n_anchors"],
            "rounds_detail": rounds_detail,
        }

    # 在第1轮对齐后的坐标基础上，用额外锚点做第2轮对齐
    result_r2 = align_by_similarity_transform(fnodes, hnodes, extra_anchors=extra_anchors)
    dx2 = result_r2["tx"]
    dy2 = result_r2["ty"]
    residual_r2 = result_r2["residual_median"]

    # 收敛判定：第2轮偏移量很小 OR 第2轮残差没改善（避免噪声锚点把好的对齐搞坏）
    # 第1轮 residual=0.0417，第2轮若 residual≥第1轮，说明第2轮锚点质量差，不应应用
    converged = (abs(dx2) + abs(dy2) < MULTI_ALIGN_CONVERGE_THRESHOLD
                 or residual_r2 >= result_r1["residual_median"])
    if converged:
        # 收敛或残差未改善：回滚第2轮平移（align_by_similarity_transform 已就地修改 hnodes）
        for n in hnodes:
            if n["nx"] is not None:
                n["nx"] += dx2
                n["ny"] += dy2
        dx2 = 0.0
        dy2 = 0.0
        residual_r2 = result_r1["residual_median"]  # 用回第1轮的残差

    tx_total += dx2
    ty_total += dy2
    # 第2轮锚点 extra_anchors 的 hcx/hcy 是第1轮对齐后坐标（nx 系，= ox - tx1）
    # 保留 nx 系坐标：锚点是在「第1轮对齐后图」上找的，绘制时直接 hcx*w 即可落在该图对应组件位置
    rounds_detail.append({
        "tx": dx2, "ty": dy2,
        "n_anchors": result_r2["n_anchors"],
        "residual_median": residual_r2,
        "anchors": extra_anchors,
    })

    return {
        "tx_total": tx_total, "ty_total": ty_total,
        "rounds": 2, "converged": converged,
        "align_failed": False,
        "residual_median": residual_r2,
        "anchors": result_r1["anchors"],  # 锚点图用第1轮的（文本锚点）
        "extra_anchors": extra_anchors,
        "n_anchors": result_r1["n_anchors"],
        "rounds_detail": rounds_detail,
    }


def _median_iqr(values):
    """用 IQR 法剔除离群点后返回中位数。

    计算 Q1、Q3，剔除 < Q1-1.5*IQR 或 > Q3+1.5*IQR 的值，
    对剩余值取中位数；若剔除后为空，返回原中位数。
    """
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    med = statistics.median(s)
    if n < 4:
        return med
    q1 = statistics.median(s[: n // 2])
    q3 = statistics.median(s[(n + 1) // 2:])
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    kept = [v for v in s if lo <= v <= hi]
    return statistics.median(kept) if kept else med
