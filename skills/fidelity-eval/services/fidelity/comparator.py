"""comparator.py — 对比流程编排模块。

将数据提取、归一化、匹配、评分等步骤串联为完整对比流程，
产出单页对比结果 dict，供报告模块使用。

主要函数：
  compare       — 单次对比（指定 Figma/鸿蒙 JSON 路径 + 提取函数）
  process_pair  — 执行三路对比（去噪 / 原始 / 叶子）
"""

import json
from pathlib import Path

from PIL import Image

from .constants import (
    WEIGHTS, LEAF_WEIGHTS, HARMONY_CONTAINER_TYPES,
)
from .extractor import extract_figma, extract_figma_raw, extract_harmony
from .normalizer import normalize, align_by_similarity_transform
from .matcher import iou, rect
from .graph_matcher import match_graph
from .visual_cleaner import annotate_visual_role, filter_by_role
from .scorer import (
    dim_position_size, dim_text, dim_style,
    dim_structure, dim_type_distribution, dim_node_count, grade,
)

# reference 端模式：figma（默认）或 react（d2c 场景用 React 截图替代 Figma）
# react 模式下 reference 布局树格式与鸿蒙一致，使用 extract_harmony 提取，无需清洗
REFERENCE_MODE_FIGMA = "figma"
REFERENCE_MODE_REACT = "react"


def _normalize_image(img_path, root, std_w, std_h, out_path):
    """复制原图到 visual 目录，保持原始分辨率。

    坐标归一化（nx/ny/nw/nh）已在节点数据中完成，
    画框函数用 nx * img.width 定位，无需缩放图片。
    """
    import shutil
    img_path = Path(img_path)
    if not img_path.exists():
        return None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(img_path, out_path)
    return str(out_path)


def _collect_visual_data(tree):
    """从已标注视觉角色的树中收集可视化数据。

    遍历布局树，收集有 visual_coverage 属性的节点的 bbox、覆盖度、类型、是否有子节点。

    Returns:
        (bboxes, coverages, node_types, has_children, root_size)
        root_size 为根节点在布局树坐标系下的 (width, height)，用于绘图时把
        布局树坐标缩放到截图像素坐标（Figma 截图常为 2x，布局树为 1x）。
    """
    bboxes, coverages, node_types, has_children = [], [], [], []
    import re
    bounds_re = re.compile(
        r"\[(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\]"
        r"\[(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\]"
    )
    # Figma 绝对坐标需减去根节点偏移，转成截图局部坐标
    # 支持两种根节点格式：position（清洗后）和 absoluteBoundingBox（原始 API）
    offset = None
    root_w = root_h = None
    root_pos = tree.get("position") if isinstance(tree, dict) else None
    if root_pos and "x" in root_pos and "y" in root_pos:
        offset = (root_pos["x"], root_pos["y"])
    if offset is None and isinstance(tree, dict) and "absoluteBoundingBox" in tree:
        root_abbox = tree.get("absoluteBoundingBox") or {}
        if root_abbox.get("x") is not None and root_abbox.get("y") is not None:
            offset = (root_abbox["x"], root_abbox["y"])
    # 根节点尺寸（布局树坐标系）：用于把 bbox 缩放到截图像素坐标
    # Figma: position+size / absoluteBoundingBox；鸿蒙: root bounds 字符串
    if isinstance(tree, dict):
        root_size_obj = tree.get("size") or {}
        root_w = root_size_obj.get("width")
        root_h = root_size_obj.get("height")
        if root_w is None and "absoluteBoundingBox" in tree:
            root_abbox = tree.get("absoluteBoundingBox") or {}
            root_w = root_abbox.get("width")
            root_h = root_abbox.get("height")
    if (root_w is None or root_h is None) and isinstance(tree, dict):
        attrs = tree.get("attributes") or tree
        bounds_str = attrs.get("bounds", "") if isinstance(attrs, dict) else ""
        if isinstance(bounds_str, str) and bounds_str:
            m = bounds_re.match(bounds_str)
            if m:
                root_w = float(m.group(3)) - float(m.group(1))
                root_h = float(m.group(4)) - float(m.group(2))
    root_size = (
        (float(root_w), float(root_h))
        if root_w and root_h and root_w > 0 and root_h > 0
        else None
    )

    def _walk(node):
        attrs = node.get("attributes", {}) or node
        bounds_str = attrs.get("bounds", "")
        node_type = attrs.get("type", "")
        children = node.get("children", []) or []
        bbox = None
        if bounds_str and isinstance(bounds_str, str):
            m = bounds_re.match(bounds_str)
            if m:
                x1, y1, x2, y2 = (
                    float(m.group(1)), float(m.group(2)),
                    float(m.group(3)), float(m.group(4)),
                )
                if x2 > x1 and y2 > y1:
                    bbox = (x1, y1, x2, y2)
        # Figma 格式：position{x,y} + size{width,height}（无 bounds 字段）
        if bbox is None:
            pos = attrs.get("position") or node.get("position") or {}
            size = attrs.get("size") or node.get("size") or {}
            x, y = pos.get("x"), pos.get("y")
            w, h = size.get("width"), size.get("height")
            if all(v is not None for v in (x, y, w, h)) and w > 0 and h > 0:
                # Figma 绝对坐标需减去根节点偏移，转成截图局部坐标
                if offset:
                    x -= offset[0]
                    y -= offset[1]
                bbox = (x, y, x + w, y + h)
        # Figma 原始 API 格式：absoluteBoundingBox{x,y,width,height}
        if bbox is None and "absoluteBoundingBox" in node:
            abbox = node.get("absoluteBoundingBox") or {}
            x, y = abbox.get("x"), abbox.get("y")
            w, h = abbox.get("width"), abbox.get("height")
            if all(v is not None for v in (x, y, w, h)) and w > 0 and h > 0:
                if offset:
                    x -= offset[0]
                    y -= offset[1]
                bbox = (x, y, x + w, y + h)
        if bbox and "visual_coverage" in node:
            bboxes.append(bbox)
            coverages.append(node["visual_coverage"])
            node_types.append(node_type)
            has_children.append(bool(children))
        for child in children:
            _walk(child)

    _walk(tree)
    return bboxes, coverages, node_types, has_children, root_size


def _load_cjk_font(size):
    """加载支持中文的字体，按优先级尝试常见系统字体。

    Windows: simhei.ttf / msyh.ttc / simsun.ttc
    macOS: PingFang.ttc / STHeiti Medium.ttc
    Linux: NotoSansCJK*.ttc / wqy-microhei.ttc
    找不到则回退到 PIL 默认字体（中文会乱码但程序不崩）。
    """
    from PIL import ImageFont
    import sys
    candidates = []
    if sys.platform.startswith("win"):
        candidates = ["simhei.ttf", "msyh.ttc", "simsun.ttc"]
        win_fonts = Path("C:/Windows/Fonts")
        candidates = [str(win_fonts / c) for c in candidates] + candidates
    elif sys.platform == "darwin":
        candidates = [
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
        ]
    else:
        candidates = [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ]
    for p in candidates:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _annotate_nodes(normalized_img_path, nodes, out_path):
    """在归一化图上画节点框（蓝色），用于 Step 3 节点提取标注。"""
    from PIL import Image, ImageDraw
    img = Image.open(normalized_img_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    w, h = img.size
    lw = max(4, w // 120)  # 动态线宽，图越大线越粗
    for n in nodes:
        nx = n.get("nx")
        ny = n.get("ny")
        nw = n.get("nw")
        nh = n.get("nh")
        if nx is None or ny is None or nw is None or nw <= 0 or nh is None or nh <= 0:
            continue
        x1, y1 = nx * w, ny * h
        x2, y2 = (nx + nw) * w, (ny + nh) * h
        draw.rectangle([x1, y1, x2, y2], outline=(0, 0, 255), width=lw)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def _annotate_anchors(figma_norm_path, harmony_norm_path, anchors, out_path):
    """在并排归一化图上标注锚点位置并连线（绿色），用于 Step 4 坐标对齐。"""
    from PIL import Image, ImageDraw
    if not figma_norm_path or not harmony_norm_path:
        return
    img_f = Image.open(figma_norm_path).convert("RGB")
    img_h = Image.open(harmony_norm_path).convert("RGB")
    wf, hf = img_f.size
    wh, hh = img_h.size
    # 两端图尺寸可能不同（aspect_err>0 时），并排画布按各自宽高
    combined_w = wf + wh + 10
    combined_h = max(hf, hh)
    combined = Image.new("RGB", (combined_w, combined_h), "white")
    combined.paste(img_f, (0, 0))
    combined.paste(img_h, (wf + 10, 0))
    draw = ImageDraw.Draw(combined)
    lw = max(3, combined_w // 200)  # 连线线宽
    r = max(6, combined_w // 150)  # 锚点圆半径
    for fcx, fcy, hcx, hcy in anchors:
        # 锚点坐标是归一化的，figma 端乘 wf/hf，鸿蒙端乘 wh/hh
        fx, fy = fcx * wf, fcy * hf
        hx, hy = (wf + 10) + hcx * wh, hcy * hh
        draw.ellipse([fx - r, fy - r, fx + r, fy + r], fill=(0, 200, 0))
        draw.ellipse([hx - r, hy - r, hx + r, hy + r], fill=(0, 200, 0))
        draw.line([fx, fy, hx, hy], fill=(0, 150, 0), width=lw)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    combined.save(out_path)


def _annotate_match_result(normalized_img_path, pairs, unf, unh, out_path, side="figma", use_aligned=True, eval_keys=None):
    """在归一化图上画匹配结果：配对且合格=绿框，配对但不合格=橙框，未配对=红框。用于 Step 6 图匹配。

    Args:
        use_aligned: True 用 nx/ny（对齐后，画框位置），False 用 ox/oy（对齐前，画框位置）。
                     鸿蒙端截图是对齐前的，画框时用 ox/oy 才能与图片上组件位置吻合。
        eval_keys: 评测坐标字段元组 (kx, ky, kw, kh)，用于判定合格状态。
                   None 时默认与 use_aligned 一致。
                   修正模式画框用 nx/ny、判定也用 nx/ny；
                   诊断模式画框用 ox/oy、判定也用 ox/oy。
    """
    from PIL import Image, ImageDraw
    from .constants import POS_TOL, SIZE_TOL
    img = Image.open(normalized_img_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    w, h = img.size
    lw = max(4, w // 120)  # 动态线宽，图越大线越粗
    # 画框坐标（与图片吻合）
    x_key = "nx" if use_aligned else "ox"
    y_key = "ny" if use_aligned else "oy"
    w_key = "nw" if use_aligned else "ow"
    h_key = "nh" if use_aligned else "oh"
    # 评测坐标（判定合格用）
    if eval_keys is None:
        eval_keys = (x_key, y_key, w_key, h_key)
    ek_x, ek_y, ek_w, ek_h = eval_keys
    # 配对节点：绿框（合格）/ 橙框（不合格）
    # 去重：同一端节点可能同时出现在文本配对和容器配对中（如 TextArea），
    # 只画第一次出现的框（文本配对优先，通常在 leaf_pairs 中先出现）
    drawn_nodes = set()
    for p in pairs:
        # p = (fn, hn, method, iou)
        n = p[0] if side == "figma" else p[1]
        node_seq = n.get("seq")
        if node_seq is not None and node_seq in drawn_nodes:
            continue
        if node_seq is not None:
            drawn_nodes.add(node_seq)
        nx = n.get(x_key)
        ny = n.get(y_key)
        nw = n.get(w_key)
        nh = n.get(h_key)
        if nx is None or ny is None or nw is None or nw <= 0 or nh is None or nh <= 0:
            continue
        x1, y1 = nx * w, ny * h
        x2, y2 = (nx + nw) * w, (ny + nh) * h
        # 判定合格状态（用评测坐标）
        fn, hn, method, iou = p
        n_eval = n  # 当前端节点
        # 另一端节点：side=="figma" 时当前端是 fn，另一端应是 hn；side=="harmony" 时反之
        n_other = hn if side == "figma" else fn
        is_text = method.startswith("text")
        # 任一端评测坐标缺失即判不合格，避免 .get(...,0) 兜底导致误判合格
        n_eval_x = n_eval.get(ek_x); n_other_x = n_other.get(ek_x)
        n_eval_y = n_eval.get(ek_y); n_other_y = n_other.get(ek_y)
        n_eval_w = n_eval.get(ek_w); n_other_w = n_other.get(ek_w)
        n_eval_h = n_eval.get(ek_h); n_other_h = n_other.get(ek_h)
        if (n_eval_x is None or n_other_x is None or n_eval_y is None or n_other_y is None
                or n_eval_h is None or n_other_h is None
                or (not is_text and (n_eval_w is None or n_other_w is None))):
            ok = False
        else:
            dxe = abs(n_eval_x - n_other_x)
            dye = abs(n_eval_y - n_other_y)
            dwe = abs(n_eval_w - n_other_w)
            dhe = abs(n_eval_h - n_other_h)
            if is_text:
                ok = dxe <= POS_TOL and dye <= POS_TOL and dhe <= SIZE_TOL
            else:
                ok = dxe <= POS_TOL and dye <= POS_TOL and dwe <= SIZE_TOL and dhe <= SIZE_TOL
        color = (0, 200, 0) if ok else (230, 126, 34)  # 绿=合格，橙=不合格
        draw.rectangle([x1, y1, x2, y2], outline=color, width=lw)
    # 未配对节点画红框
    unmatched = unf if side == "figma" else unh
    for n in unmatched:
        nx = n.get(x_key)
        ny = n.get(y_key)
        nw = n.get(w_key)
        nh = n.get(h_key)
        if nx is None or ny is None or nw is None or nw <= 0 or nh is None or nh <= 0:
            continue
        x1, y1 = nx * w, ny * h
        x2, y2 = (nx + nw) * w, (ny + nh) * h
        draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=lw)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def _annotate_alignment_comparison(figma_norm_path, harmony_norm_path,
                                   fnodes, hnodes, pairs, unf, unh,
                                   dx, dy, out_path, anchors=None, rounds_detail=None):
    """生成对齐前/后对比图（逐轮迭代展示）。

    若提供 rounds_detail（多轮对齐明细），则按轮次迭代生成图片序列：
      - {stem}_figma.png      Figma 参考端基准（用 nx/ny 画框）
      - {stem}_pre_r1.png     鸿蒙对齐前：原图 + 第1轮锚点 + 第1轮偏移向量
      - {stem}_post_r1.png    第1轮对齐后：pre_r1 平移(tx1,ty1)后的图
      - {stem}_pre_r2.png     第2轮对齐前：post_r1 图 + 第2轮锚点 + 第2轮偏移向量
      - {stem}_post_r2.png    第2轮对齐后：pre_r2 平移(tx2,ty2)后的图
      - ...（以此类推）

    若未提供 rounds_detail，退化为单轮模式（仅生成 _pre.png/_post.png，向后兼容）。
    单轮模式下会清理残留的旧多轮产物（pre_r*/post_r*/anchors_r*）。

    注：图片平移用 shift_x = dx*w（原代码语义，保持不变）。
      dx = hcx - fcx（鸿蒙 - Figma）。
      第i轮锚点 hcx/hcy 是「该轮对齐前图所对应坐标系」的坐标，直接 hcx*w 即像素位置。
    """
    from pathlib import Path
    from PIL import Image, ImageDraw
    import math
    out_path = Path(out_path)
    out_dir = out_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_path.stem  # 去掉 .png 后缀
    # 清理旧的多轮产物（避免残留文件干扰单轮展示）
    if not rounds_detail or len(rounds_detail) <= 1:
        for old_pat in [f"{stem}_pre_r*.png", f"{stem}_post_r*.png",
                        "alignment_anchors_r*.png", "alignment_comparison_pre_r*.png",
                        "alignment_comparison_post_r*.png"]:
            for old_file in out_dir.glob(old_pat):
                try:
                    old_file.unlink()
                except Exception:
                    pass

    def draw_boxes(img, pairs, unmatched, use_aligned, side_idx):
        """在 img 上画配对框：绿=配对且S1合格，橙=配对但S1不合格，红=未配对。

        S1 合格判定与 report_html._build_pairs 一致：
          文本对：Δx,Δy ≤ POS_TOL 且 Δh ≤ SIZE_TOL
          非文本：Δx,Δy ≤ POS_TOL 且 Δw,Δh ≤ SIZE_TOL
        """
        from .constants import POS_TOL, SIZE_TOL
        draw = ImageDraw.Draw(img)
        w, h = img.size
        lw = max(4, w // 120)  # 动态线宽
        x_key = "nx" if use_aligned else "ox"
        y_key = "ny" if use_aligned else "oy"
        w_key = "nw" if use_aligned else "ow"
        h_key = "nh" if use_aligned else "oh"
        drawn_nodes = set()
        for p in pairs:
            # p = (fn, hn, method, iou)
            fn, hn = p[0], p[1]
            n = p[side_idx]
            # 去重：同一端节点只画第一次出现的框（文本配对优先）
            node_seq = n.get("seq")
            if node_seq is not None and node_seq in drawn_nodes:
                continue
            if node_seq is not None:
                drawn_nodes.add(node_seq)
            cx = n.get(x_key)
            cy = n.get(y_key)
            cw = n.get(w_key)
            ch = n.get(h_key)
            if cx is None or cw is None or cw <= 0 or ch is None or ch <= 0:
                continue
            x1, y1 = cx * w, cy * h
            x2, y2 = (cx + cw) * w, (cy + ch) * h
            # S1 合格判定（用对齐后 nx/ny，与 report_html 一致）
            # 任一端坐标缺失则判不合格（橙色），不再默认绿框掩盖数据缺失
            if (fn.get("nx") is not None and fn.get("ny") is not None
                    and hn.get("nx") is not None and hn.get("ny") is not None):
                ddx = abs(fn["nx"] - hn["nx"])
                ddy = abs(fn["ny"] - hn["ny"])
                ddw = abs(fn["nw"] - hn["nw"])
                ddh = abs(fn["nh"] - hn["nh"])
                is_text = bool(fn.get("text") and hn.get("text"))
                # 交互组件的文本配对（TextArea/TextInput placeholder）总判合格
                is_interactive_text = is_text and hn.get("type") in ("TextArea", "TextInput", "TextField")
                if is_interactive_text:
                    s1_ok = True
                elif is_text:
                    s1_ok = ddx <= POS_TOL and ddy <= POS_TOL and ddh <= SIZE_TOL
                else:
                    s1_ok = ddx <= POS_TOL and ddy <= POS_TOL and ddw <= SIZE_TOL and ddh <= SIZE_TOL
            else:
                s1_ok = False  # 坐标缺失判不合格
            color = (0, 200, 0) if s1_ok else (255, 165, 0)  # 绿=合格，橙=不合格
            draw.rectangle([x1, y1, x2, y2], outline=color, width=lw)
        for n in unmatched:
            cx = n.get(x_key)
            cy = n.get(y_key)
            cw = n.get(w_key)
            ch = n.get(h_key)
            if cx is None or cw is None or cw <= 0 or ch is None or ch <= 0:
                continue
            x1, y1 = cx * w, cy * h
            x2, y2 = (cx + cw) * w, (cy + ch) * h
            draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=lw)

    def _draw_anchor_vector(draw, anchors, round_tx, round_ty, w, h):
        """在当前 draw 上画本轮锚点（红点）+ 本轮偏移向量（绿箭头）。

        anchors: 本轮锚点列表 [(fcx, fcy, hcx, hcy), ...]
                 hcx/hcy 是「该轮对齐前图所对应坐标系」坐标，直接 hcx*w 即像素位置。
        round_tx/round_ty: 本轮的偏移量（决定绿色箭头方向，箭头指向 -tx 方向）。
        """
        r = max(6, w // 100)  # 锚点圆半径，随图宽动态（1320px→r=13）
        lw = max(4, w // 120)  # 线宽，随图宽动态（1320px→lw=11）
        for fcx, fcy, hcx, hcy in (anchors or []):
            # 锚点像素 = hcx*w（锚点坐标与当前图坐标系已匹配，无需变换）
            px = hcx * w
            py = hcy * h
            draw.ellipse([px - r, py - r, px + r, py + r], fill=(255, 0, 0))
        # 画本轮对齐方向向量：箭头指向「图片视觉移动方向」
        # 坐标对齐 nx-=dx，dy<0(鸿蒙偏上)→ny增大(向下)→图片向下移
        # PIL transform (1,0,+dx*w,0,1,+dy*h)：dy<0→f为负→内容下移=图片向下 ✓
        # 但画布坐标系 y 向下增大，箭头要向下(end_y>cy_img)需用 -dy*h（dy<0 时 -dy>0）
        if abs(round_tx) > 1e-6 or abs(round_ty) > 1e-6:
            cx_img = w / 2
            cy_img = h / 2
            # 箭头方向 = 图片视觉移动方向 = 与 PIL transform 视觉效果一致
            # PIL +dy*h(dy<0)→图片向下；画布要向下需 end_y>cy → 用 -dy*h
            end_x = cx_img - round_tx * w
            end_y = cy_img - round_ty * h
            draw.line([cx_img, cy_img, end_x, end_y], fill=(0, 180, 0), width=lw)
            # 起点圆点（蓝色）
            dot_r = max(8, w // 100)
            draw.ellipse([cx_img - dot_r, cy_img - dot_r, cx_img + dot_r, cy_img + dot_r], outline=(0, 0, 200), width=lw)
            # 终点箭头
            angle = math.atan2(end_y - cy_img, end_x - cx_img)
            arrow_size = max(16, w // 60)
            for sign in (-1, 1):
                a = angle + sign * math.pi * 0.85
                ax = end_x + arrow_size * math.cos(a)
                ay = end_y + arrow_size * math.sin(a)
                draw.line([end_x, end_y, ax, ay], fill=(0, 180, 0), width=lw)

    # 1. Figma 参考端（基准）：用 nx/ny 画框
    figma_out = out_dir / f"{stem}_figma.png"
    if figma_norm_path:
        img_f = Image.open(figma_norm_path).convert("RGB")
        draw_boxes(img_f, pairs, unf, use_aligned=True, side_idx=0)
        img_f.save(figma_out)

    # 2. 鸿蒙端逐轮对齐图序列
    if not harmony_norm_path:
        return

    # 多轮模式：按 rounds_detail 迭代生成 pre_r{i}/post_r{i}
    # 单轮（len==1）走单轮兼容模式，生成 pre.png/post.png
    if rounds_detail and len(rounds_detail) > 1:
        # img_cur = 当前累计对齐后的纯图（无标记），初始为原图
        img_cur = Image.open(harmony_norm_path).convert("RGB")
        w, h = img_cur.size
        n_rounds = len(rounds_detail)
        for i, rd in enumerate(rounds_detail):
            r_tx = rd.get("tx", 0.0)
            r_ty = rd.get("ty", 0.0)
            r_anchors = rd.get("anchors", []) or []
            is_last = (i == n_rounds - 1)
            # pre_r{i}: 在当前图（已累计前i-1轮对齐）上画本轮锚点 + 本轮偏移向量
            # 锚点坐标已与当前图坐标系匹配（第i轮锚点是在前i-1轮对齐后图上找的），直接 hcx*w
            pre_i = img_cur.copy()
            draw_i = ImageDraw.Draw(pre_i)
            _draw_anchor_vector(draw_i, r_anchors, r_tx, r_ty, w, h)
            pre_i.save(out_dir / f"{stem}_pre_r{i+1}.png")
            # post_r{i}: 把 pre_r{i} 往对齐方向平移
            # PIL AFFINE (1,0,c,0,1,f): 输出(x,y)取自输入(x+c,y+f)
            # 坐标对齐 nx-=dx，dy<0(偏上)→ny增大(向下)；图片同向用 +dy*h
            # 箭头也用 +dy，三者（坐标/图片/箭头）方向一致
            if is_last:
                # 末轮 post = 最终对齐结果，纯平移，不再画锚点/向量
                img_next = img_cur.transform(
                    (w, h), Image.Transform.AFFINE,
                    (1, 0, r_tx * w, 0, 1, r_ty * h),
                    fillcolor="white",
                )
            else:
                # 非末轮 post = 下一轮要在其上继续对齐，画下一轮锚点+向量
                next_rd = rounds_detail[i + 1]
                next_tx = next_rd.get("tx", 0.0)
                next_ty = next_rd.get("ty", 0.0)
                next_anchors = next_rd.get("anchors", []) or []
                # 先平移得到本轮后纯图
                img_shifted = img_cur.transform(
                    (w, h), Image.Transform.AFFINE,
                    (1, 0, r_tx * w, 0, 1, r_ty * h),
                    fillcolor="white",
                )
                # 下一轮锚点坐标已是「本轮后图」对应坐标系，直接画
                draw_next = ImageDraw.Draw(img_shifted)
                _draw_anchor_vector(draw_next, next_anchors, next_tx, next_ty, w, h)
                img_next = img_shifted
            img_next.save(out_dir / f"{stem}_post_r{i+1}.png")
            # 末轮的 post 同时存一份为 _post.png，供修正模式画框（match_result_cand_aligned）复用
            if is_last:
                img_next.save(out_dir / f"{stem}_post.png")
            # 更新当前纯图（累计平移），作为下一轮 pre 的底图
            img_cur = img_cur.transform(
                (w, h), Image.Transform.AFFINE,
                (1, 0, r_tx * w, 0, 1, r_ty * h),
                fillcolor="white",
            )
        return

    # 单轮兼容模式：用累计 dx/dy 和 anchors 生成 _pre.png/_post.png
    img_pre = Image.open(harmony_norm_path).convert("RGB")
    draw = ImageDraw.Draw(img_pre)
    w, h = img_pre.size
    _draw_anchor_vector(draw, anchors, dx, dy, w, h)
    img_pre.save(out_dir / f"{stem}_pre.png")
    # post：图片整体平移 +dx*w, +dy*h（与坐标对齐 nx-=dx 同向，与箭头 +dy 同向）
    img_post = Image.open(harmony_norm_path).convert("RGB")
    img_post = img_post.transform(
        (w, h), Image.Transform.AFFINE,
        (1, 0, dx * w, 0, 1, dy * h),
        fillcolor="white",
    )
    img_post.save(out_dir / f"{stem}_post.png")


def _do_multi_round_align(fnodes, hnodes, figma_norm_path, harmony_norm_path,
                           vis_dir, figma_img, harmony_img, leaf_only):
    """执行多轮对齐并生成对齐过程视觉产物。

    第1轮: 文本锚点对齐（IQR中位数纯平移）
    第2轮: 用第1轮高置信文本配对当新锚点，二次对齐（收敛则跳过）

    修正 nx/ny，ox/oy 不变。

    Returns:
        dict: 多轮对齐结果 {tx_total, ty_total, rounds, converged, ...}
    """
    from .normalizer import align_multi_round, _collect_anchors, _node_center
    from .constants import MULTI_ALIGN_MAX_ROUNDS, MULTI_ALIGN_TEXT_RATIO_FOR_EXTRA_ANCHOR
    from .utils import norm_text, text_ratio

    # 第2轮额外锚点回调：用第1轮高置信文本配对
    def _extra_anchors_fn(f_nodes, h_nodes):
        # 第2轮额外锚点：用文本相似度 ≥ 0.9 的配对
        # hcx/hcy 用 nx/ny（第1轮对齐后坐标），与当前 hnodes 状态一致
        # 这样 dx2 = hcx_nx - fcx = 剩余偏差，第2轮平移 dx2 可进一步修正
        extra = []
        f_by_text = {}
        for n in f_nodes:
            if n.get("text") and n.get("nx") is not None:
                key = norm_text(n["text"])
                if key:
                    f_by_text.setdefault(key, []).append(n)
        h_by_text = {}
        for n in h_nodes:
            if n.get("text") and n.get("nx") is not None:
                key = norm_text(n["text"])
                if key:
                    h_by_text.setdefault(key, []).append(n)
        for key, flist in f_by_text.items():
            hlist = h_by_text.get(key)
            if not hlist:
                continue
            for fn in flist:
                fcx, fcy = _node_center(fn)
                for hn in hlist:
                    hcx, hcy = _node_center(hn)  # 用 nx/ny（第1轮对齐后）
                    dist = (fcx - hcx) ** 2 + (fcy - hcy) ** 2
                    if dist ** 0.5 < 0.15:
                        extra.append((fcx, fcy, hcx, hcy))
        return extra

    # 执行多轮对齐
    align_result = align_multi_round(fnodes, hnodes,
                                     max_rounds=MULTI_ALIGN_MAX_ROUNDS,
                                     extra_anchors_fn=_extra_anchors_fn)

    # 生成对齐过程视觉产物（仅在 denoised 路）
    if figma_img and harmony_img and not leaf_only:
        from .visual_segmenter import debug_visualize_coverage
        # Step 4 锚点图
        if figma_norm_path and harmony_norm_path and align_result.get("anchors"):
            _annotate_anchors(
                figma_norm_path, harmony_norm_path,
                align_result["anchors"],
                str(vis_dir / "alignment_anchors.png"),
            )

        # Step 4 对齐前/后对比图（逐轮迭代展示）
        dx = align_result["tx_total"]
        dy = align_result["ty_total"]
        _annotate_alignment_comparison(
            figma_norm_path, harmony_norm_path,
            fnodes, hnodes,
            [], [], [],  # pairs, unf, unh（此处不需要画配对框）
            dx, dy,
            str(vis_dir / "alignment_comparison.png"),
            anchors=align_result.get("anchors"),
            rounds_detail=align_result.get("rounds_detail"),
        )

    return align_result


def _generate_mode_visual_products(figma_norm_path, harmony_norm_path,
                                   fnodes, hnodes,
                                   leaf_pairs_ab, container_pairs_ab, unf_ab, unh_ab,
                                   leaf_pairs_c, container_pairs_c, unf_c, unh_c,
                                   align_result, vis_dir):
    """生成三流程的匹配结果视觉产物。

    修正模式: 对齐后图 + nx/ny 画框，nx/ny 判定合格
    诊断模式: 原始图 + ox/oy 画框，ox/oy 判定合格
    基准模式: 原始图 + ox/oy 画框（配对独立），ox/oy 判定合格
    """
    # 修正模式：Figma + 鸿蒙对齐后图，nx/ny 画框 + nx/ny 判定
    if figma_norm_path:
        _annotate_match_result(
            figma_norm_path, leaf_pairs_ab + container_pairs_ab, unf_ab, unh_ab,
            str(vis_dir / "match_result_ref_aligned.png"), "figma", use_aligned=True,
            eval_keys=("nx", "ny", "nw", "nh"),
        )
    if harmony_norm_path and align_result:
        # 鸿蒙对齐后图：用 alignment_comparison_post.png
        harmony_post_path = vis_dir / "alignment_comparison_post.png"
        if harmony_post_path.exists():
            _annotate_match_result(
                str(harmony_post_path), leaf_pairs_ab + container_pairs_ab, unf_ab, unh_ab,
                str(vis_dir / "match_result_cand_aligned.png"), "harmony", use_aligned=True,
                eval_keys=("nx", "ny", "nw", "nh"),
            )

    # 诊断模式：Figma + 鸿蒙原始图，ox/oy 画框 + ox/oy 判定
    if figma_norm_path:
        _annotate_match_result(
            figma_norm_path, leaf_pairs_ab + container_pairs_ab, unf_ab, unh_ab,
            str(vis_dir / "match_result_ref_original.png"), "figma", use_aligned=False,
            eval_keys=("ox", "oy", "ow", "oh"),
        )
    if harmony_norm_path:
        _annotate_match_result(
            harmony_norm_path, leaf_pairs_ab + container_pairs_ab, unf_ab, unh_ab,
            str(vis_dir / "match_result_cand_original.png"), "harmony", use_aligned=False,
            eval_keys=("ox", "oy", "ow", "oh"),
        )

    # 基准模式：Figma + 鸿蒙原始图，ox/oy 画框（配对独立）+ ox/oy 判定
    if figma_norm_path:
        _annotate_match_result(
            figma_norm_path, leaf_pairs_c + container_pairs_c, unf_c, unh_c,
            str(vis_dir / "match_result_ref_baseline.png"), "figma", use_aligned=False,
            eval_keys=("ox", "oy", "ow", "oh"),
        )
    if harmony_norm_path:
        _annotate_match_result(
            harmony_norm_path, leaf_pairs_c + container_pairs_c, unf_c, unh_c,
            str(vis_dir / "match_result_cand_baseline.png"), "harmony", use_aligned=False,
            eval_keys=("ox", "oy", "ow", "oh"),
        )


def compare(fpath, hpath, extract_fn, pair_id="1", leaf_only=False,
            figma_img=None, harmony_img=None, out_dir=None,
            reference_mode=None, filter_mode=None):
    """执行一次 Figma × 鸿蒙对比，返回结果 dict。

    Args:
        fpath: Figma JSON 文件路径
        hpath: 鸿蒙 JSON 文件路径
        extract_fn: 节点提取函数（extract_figma / extract_figma_raw）
        pair_id: 页面编号/标识（用于命名输出文件）
        leaf_only: 是否仅对比叶子节点
        figma_img: Figma 截图文件路径（显式指定）
        harmony_img: 鸿蒙截图文件路径（显式指定）
        out_dir: 输出目录
        reference_mode: reference 端模式（"figma"/"react"），用于决定视觉压平的路型

    Returns:
        包含所有对比数据的 dict（dims, total, grade, pairs 等）
    """
    out_dir = Path(out_dir) if out_dir else Path(".")
    # ---- 1. 读取 JSON ----
    with open(fpath, encoding="utf-8") as f:
        froot = json.load(f)
    with open(hpath, encoding="utf-8") as f:
        hroot = json.load(f)

    # ---- 1.5 视觉锚定压平 ----
    # 对两端布局树做视觉覆盖度标注 + 按路型过滤
    # leaf_only → leaf 路（只取 visual_leaf）
    # 其他 → denoised 路（取 visual_leaf + visual_container）
    froot_raw = None  # raw 路树备份（用于交互组件容器上溯）
    _all_hnodes = None  # filter_by_role 之前的全量鸿蒙节点（用于 density 计算）
    vis_dir = out_dir / "visual"
    if figma_img and harmony_img:
        from .harmony_parser import clean_layout
        # React 模式下 reference 端是鸿蒙布局树格式，需要 clean_layout
        # Figma 模式下 froot 已是清洗后格式（有 position/size），不能再调 clean_layout
        if reference_mode == "react":
            froot = clean_layout(froot)
        annotate_visual_role(froot, figma_img)
        # Step 1+2 可视化产物：覆盖度角色图（仅在 denoised 路生成）
        if not leaf_only:
            from .visual_segmenter import debug_visualize_coverage
            fvis = _collect_visual_data(froot)
            if fvis[0]:
                debug_visualize_coverage(
                    figma_img, fvis[0], fvis[1],
                    str(vis_dir / "ref_coverage.png"),
                    node_types=fvis[2], has_children=fvis[3],
                    root_size=fvis[4],
                )
        # 保留 raw 路树（用于交互组件容器上溯时查找被过滤掉的透明容器父级）
        import copy as _copy
        froot_raw = _copy.deepcopy(froot)
        _fm = filter_mode or ("leaf" if leaf_only else "denoised")
        froot = filter_by_role(froot, _fm)

        hroot = clean_layout(hroot)
        annotate_visual_role(hroot, harmony_img)
        # Step 1+2 可视化产物：覆盖度角色图（仅在 denoised 路生成）
        if not leaf_only:
            hvis = _collect_visual_data(hroot)
            if hvis[0]:
                debug_visualize_coverage(
                    harmony_img, hvis[0], hvis[1],
                    str(vis_dir / "cand_coverage.png"),
                    node_types=hvis[2], has_children=hvis[3],
                    root_size=hvis[4],
                )
        # 在 filter_by_role 之前从全量树计算 density，
        # 避免 leaf 模式过滤掉容器节点（width_vp 唯一来源）后 density 回退为 1.0
        _all_hnodes = extract_harmony(hroot)
        hroot = filter_by_role(hroot, _fm)

    # ---- 2. 提取节点 ----
    fnodes = extract_fn(froot)
    hnodes = extract_harmony(hroot)
    # raw 路节点（用于交互组件容器上溯查找被过滤的透明容器）
    # 有截图时 froot_raw 是过滤前的原始树备份；
    # 无截图时（基准模式 raw 路）froot 未被 filter_by_role 过滤，
    # fnodes 本身就是原始树节点，直接复用即可。
    raw_fnodes = extract_fn(froot_raw) if froot_raw else fnodes

    # ---- 2. 计算尺度比与宽高比误差 ----
    froot_node = fnodes[0]
    hroot_node = hnodes[0]
    rw_f = froot_node["w"] or 1
    rh_f = froot_node["h"] or 1
    rw_h = hroot_node["w"] or 1
    rh_h = hroot_node["h"] or 1
    sx = rw_h / rw_f   # 宽度尺度比（px→px）
    sy = rh_h / rh_f   # 高度尺度比
    aspect_err = abs(sx - sy) / max(sx, sy)

    # ---- 2.5 计算屏幕密度（px/vp）----
    # 鸿蒙 bounds 为 px，fontSize 为 fp(=vp)，需用密度换算
    # 优先从 filter_by_role 之前提取的全量节点计算，避免 leaf 模式丢失容器节点
    density_src = _all_hnodes if _all_hnodes else hnodes
    density = 1.0
    for n in density_src:
        wvp = n.get("width_vp")
        if wvp and wvp > 0 and n.get("w") and n["w"] > 0:
            density = n["w"] / wvp
            break

    # ---- 3. 坐标归一化 ----
    normalize(fnodes, froot_node)
    normalize(hnodes, hroot_node)
    # raw 路也归一化（仅用于容器上溯时取坐标，不做对齐）
    # 当 raw_fnodes 是独立备份（有截图的 denoised/leaf 路）时才单独归一化；
    # 无截图的 raw 路 raw_fnodes 就是 fnodes，已在上面归一化，无需重复。
    if raw_fnodes and raw_fnodes is not fnodes:
        normalize(raw_fnodes, raw_fnodes[0])
        for n in raw_fnodes:
            n["ox"] = n["nx"]
            n["oy"] = n["ny"]
            n["ow"] = n["nw"]
            n["oh"] = n["nh"]
    # 保存对齐前的归一化坐标（ox/oy/ow/oh = original）
    for n in fnodes + hnodes:
        n["ox"] = n["nx"]
        n["oy"] = n["ny"]
        n["ow"] = n["nw"]
        n["oh"] = n["nh"]

    # ---- 3.5 图片归一化 ----
    figma_norm_path = None
    harmony_norm_path = None
    if figma_img:
        figma_norm_path = _normalize_image(
            figma_img, froot_node, rw_f, rh_f,
            vis_dir / "figma_normalized.png",
        )
    if harmony_img:
        # 鸿蒙图用鸿蒙根尺寸缩放，保持归一化坐标 nx 与图片像素对应
        # （之前误用 rw_f/rh_f 导致 aspect_err>0 时画框错位）
        harmony_norm_path = _normalize_image(
            harmony_img, hroot_node, rw_h, rh_h,
            vis_dir / "harmony_normalized.png",
        )
    # Step 3 可视化产物：节点提取标注图（仅在 denoised 路生成）
    if figma_img and harmony_img and not leaf_only:
        if figma_norm_path:
            _annotate_nodes(figma_norm_path, fnodes, str(vis_dir / "ref_nodes.png"))
        if harmony_norm_path:
            _annotate_nodes(harmony_norm_path, hnodes, str(vis_dir / "cand_nodes.png"))

    # 获取鸿蒙页面名称
    hname = hnodes[1]["page_path"] if len(hnodes) > 1 and hnodes[1].get("page_path") else f"鸿蒙_{pair_id}"

    # ---- 4. 多轮对齐（修正模式 & 诊断模式共享）----
    # 多轮对齐：第1轮文本锚点，第2轮用第1轮高置信配对当新锚点
    align_result = _do_multi_round_align(fnodes, hnodes, figma_norm_path, harmony_norm_path,
                                         vis_dir, figma_img, harmony_img, leaf_only)

    # ---- 5. 叶子模式过滤（视觉压平已做，这里只做深度过滤）----
    if leaf_only:
        fnodes_f = [n for n in fnodes if n["depth"] >= 1]
        hnodes_f = [n for n in hnodes if n["depth"] >= 1]
    else:
        fnodes_f = fnodes
        hnodes_f = hnodes

    # ---- 6. 图匹配（三流程）----
    # 修正模式 & 诊断模式共享配对：用对齐后 nx/ny 匹配
    raw_leaf_ab, raw_cont_ab, unf_ab, unh_ab = match_graph(fnodes_f, hnodes_f, raw_fnodes=raw_fnodes)

    # 基准模式独立配对：临时还原 nx/ny = ox/oy，用对齐前坐标匹配
    saved_nx = [(n, n.get("nx"), n.get("ny"), n.get("nw"), n.get("nh")) for n in fnodes_f + hnodes_f]
    for n in fnodes_f + hnodes_f:
        n["nx"] = n["ox"]
        n["ny"] = n["oy"]
        n["nw"] = n["ow"]
        n["nh"] = n["oh"]
    raw_leaf_c, raw_cont_c, unf_c, unh_c = match_graph(fnodes_f, hnodes_f, raw_fnodes=raw_fnodes)
    # 恢复对齐后坐标（给后续流程用）
    for n, nx, ny, nw, nh in saved_nx:
        if nx is not None:
            n["nx"] = nx
            n["ny"] = ny
            n["nw"] = nw
            n["nh"] = nh

    # 转换配对格式给 scorer
    def _convert_pair(fn, hn, method, conf):
        is_text = bool(fn.get("text") and hn.get("text"))
        m = "text" if is_text else "spatial"
        v = iou(rect(fn), rect(hn))
        return (fn, hn, m, v)

    leaf_pairs_ab = [_convert_pair(*p) for p in raw_leaf_ab]
    container_pairs_ab = [_convert_pair(*p) for p in raw_cont_ab]
    leaf_pairs_c = [_convert_pair(*p) for p in raw_leaf_c]
    container_pairs_c = [_convert_pair(*p) for p in raw_cont_c]

    # ---- 7. 生成三流程视觉产物 ----
    if figma_img and harmony_img and not leaf_only:
        _generate_mode_visual_products(
            figma_norm_path, harmony_norm_path,
            fnodes_f, hnodes_f,
            leaf_pairs_ab, container_pairs_ab, unf_ab, unh_ab,
            leaf_pairs_c, container_pairs_c, unf_c, unh_c,
            align_result, vis_dir,
        )

    # ---- 8. 三流程评测 ----
    ref_alpha_first = extract_fn is extract_harmony
    from .constants import EVAL_MODES
    from .scorer import dim_position_size, dim_text, dim_style, dim_structure
    from .scorer import dim_type_distribution, dim_node_count, grade

    modes_data = {}
    for mode_key, mode_cfg in EVAL_MODES.items():
        eval_keys = mode_cfg["eval_keys"]
        if mode_cfg["align"]:
            # 修正 & 诊断：用 ab 配对
            lp, cp, uf, unh = leaf_pairs_ab, container_pairs_ab, unf_ab, unh_ab
        else:
            # 基准：用 c 配对
            lp, cp, uf, unh = leaf_pairs_c, container_pairs_c, unf_c, unh_c

        s1 = dim_position_size(lp + cp, eval_keys=eval_keys)
        s2 = dim_text(fnodes_f, hnodes_f, lp)
        s3 = dim_style(lp, cp, sx, density, ref_alpha_first=ref_alpha_first, eval_keys=eval_keys)
        s4 = dim_structure(fnodes_f, hnodes_f, lp, cp)
        s5 = dim_type_distribution(fnodes_f, hnodes_f)
        s6 = dim_node_count(fnodes_f, hnodes_f)
        dims = {"S1": s1, "S2": s2, "S3": s3, "S4": s4, "S5": s5, "S6": s6}
        w = LEAF_WEIGHTS if leaf_only else WEIGHTS
        total = sum(dims[k]["score"] * w[k] for k in w)

        modes_data[mode_key] = {
            "leaf_pairs": lp[:], "container_pairs": cp[:],
            "unf": uf, "unh": unh,
            "n_pairs": len(lp) + len(cp),
            "dims": dims, "total": total, "grade": grade(total),
            "eval_keys": eval_keys,
        }

    # 默认模式数据作为顶层字段（兼容现有 report_html 逻辑）
    from .constants import DEFAULT_EVAL_MODE
    default_data = modes_data[DEFAULT_EVAL_MODE]

    return {
        "N": pair_id, "fname": froot_node["name"], "hname": hname,
        "scale_x": sx, "scale_y": sy, "aspect_err": aspect_err,
        "rw_f": rw_f, "rh_f": rh_f, "rw_h": rw_h, "rh_h": rh_h,
        "align_dx": align_result["tx_total"], "align_dy": align_result["ty_total"],
        "n_anchor": align_result["n_anchors"],
        "align_residual": align_result.get("residual_median", 0.0),
        "align_failed": align_result.get("align_failed", False),
        "align_rounds": align_result.get("rounds", 0),
        "align_converged": align_result.get("converged", False),
        "align_rounds_detail": align_result.get("rounds_detail", []),
        # 三流程数据
        "modes": modes_data,
        "default_mode": DEFAULT_EVAL_MODE,
        # 默认模式字段（兼容）
        "leaf_pairs": default_data["leaf_pairs"],
        "container_pairs": default_data["container_pairs"],
        "unf": default_data["unf"], "unh": default_data["unh"],
        "n_pairs": default_data["n_pairs"],
        "fnodes": fnodes_f, "hnodes": hnodes_f,
        "dims": default_data["dims"], "total": default_data["total"],
        "grade": default_data["grade"], "weights": LEAF_WEIGHTS if leaf_only else WEIGHTS,
        "figma_norm_img": figma_norm_path,
        "harmony_norm_img": harmony_norm_path,
        "ref_alpha_first": ref_alpha_first,
        "density": density,
    }


def process_pair(figma_cleaned_json, figma_raw_json, harmony_cleaned_json, harmony_raw_json,
                figma_img=None, harmony_img=None, out_dir=None, pair_id="1",
                reference_mode=REFERENCE_MODE_FIGMA):
    """执行三路对比（去噪 / 原始 / 叶子）。

    Args:
        figma_cleaned_json: reference 清洗后布局树 JSON 路径（Figma 模式）
        figma_raw_json: reference 原始布局树 JSON 路径
        harmony_cleaned_json: 鸿蒙清洗后布局树 JSON 路径
        harmony_raw_json: 鸿蒙原始/精简布局树 JSON 路径
        figma_img: reference 截图文件路径
        harmony_img: 鸿蒙截图文件路径
        out_dir: 输出目录
        pair_id: 页面标识（用于命名输出文件）
        reference_mode: reference 端模式，"figma"（默认）或 "react"
            react 模式下布局树格式与鸿蒙一致，使用 extract_harmony 提取，
            无需清洗，denoised 和 raw 复用同一份原始 JSON。

    Returns:
        (denoised, raw, leaf) 三元组，每个元素为 compare() 的结果 dict
    """
    common_kwargs = dict(
        pair_id=pair_id,
        figma_img=figma_img,
        harmony_img=harmony_img,
        out_dir=out_dir,
    )
    if reference_mode == REFERENCE_MODE_REACT:
        # React 模式：布局树格式与鸿蒙一致，使用 extract_harmony 提取
        ref_extract = extract_harmony
        ref_cleaned = figma_raw_json  # React 模式下 cleaned = raw（同一份 JSON）

        # 三路对比：
        # - denoised: 视觉压平（denoised 路）+ 图匹配
        # - raw: 视觉压平（raw 路，保留全树）+ 图匹配
        # - leaf: 视觉压平（leaf 路）+ 图匹配
        denoised = compare(ref_cleaned, harmony_cleaned_json, ref_extract,
                           reference_mode=REFERENCE_MODE_REACT, **common_kwargs)
        raw = compare(ref_cleaned, harmony_cleaned_json, ref_extract,
                      reference_mode=REFERENCE_MODE_REACT, filter_mode="raw", **common_kwargs)
        leaf = compare(ref_cleaned, harmony_cleaned_json, ref_extract,
                       leaf_only=True, reference_mode=REFERENCE_MODE_REACT, **common_kwargs)
    else:
        # Figma 模式：去噪对比使用清洗后的 JSON
        denoised = compare(
            figma_cleaned_json, harmony_cleaned_json,
            extract_figma, **common_kwargs,
        )
        # 原始对比：使用原始 Figma API JSON（含 absoluteBoundingBox），视觉压平用 raw 模式（保留全树）
        raw = compare(
            figma_raw_json, harmony_raw_json,
            extract_figma_raw, filter_mode="raw", **common_kwargs,
        )
        # 叶子对比：基于去噪数据，仅对比叶子节点
        leaf = compare(
            figma_cleaned_json, harmony_cleaned_json,
            extract_figma, leaf_only=True, **common_kwargs,
        )
    return denoised, raw, leaf
