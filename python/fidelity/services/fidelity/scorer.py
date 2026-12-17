"""scorer.py — 六维度评分模块。

对 Figma 与鸿蒙的匹配结果进行六维度评分：
  S1 位置与尺寸：Δx/Δy/Δw/Δh 在容差内为合格
  S2 文本内容：完全匹配数 / max(两端文本数)
  S3 样式：非文本样式（色差+透明度+圆角）× 0.2 + 文本样式（字号+字色+字重+截断风险）× 0.8
  S4 结构与层级：深度相似度 + 层级分布余弦 + 父子保持率
  S5 类型分布：五类节点占比向量的余弦相似度
  S6 节点数量：1 - |数量差| / max(数量)

权重因对比模式而异（见 constants.py）：
  全量/清洗对比：S1=35% S2=25% S3=25% S4=5% S5=5% S6=5%
  内容元素对比：S1=30% S2=30% S3=30% S4=0% S5=5% S6=5%
"""

import statistics

from .constants import (
    POS_TOL, SIZE_TOL, COLOR_DE, OPACITY_TOL,
    figma_category, harmony_category,
    figma_super_category, harmony_super_category,
    FONT_SIZE_TOL, FONT_WEIGHT_TOL,
    TRUNCATION_SAFE, TRUNCATION_LOW, TRUNCATION_MID,
    HARMONY_FONT_WEIGHT_MAP,
)
from .utils import parse_color, color_delta_e, cosine, norm_text, text_ratio


# ============================================================
# S1: 位置与尺寸
# ============================================================

def dim_position_size(pairs, eval_keys=("nx", "ny", "nw", "nh")):
    """S1 位置与尺寸评分。

    对每对匹配节点，检查归一化坐标偏差（Δx, Δy, Δw, Δh）是否在容差内。
    文本对跳过 Δw（两端文本边界框语义不同）。

    Args:
        eval_keys: 评测坐标字段元组 (kx, ky, kw, kh)
                   修正模式用 ("nx","ny","nw","nh")
                   诊断/基准模式用 ("ox","oy","ow","oh")

    Returns:
        {"score", "total", "pass", "mean_iou", "max_dev", "top": [...]}
    """
    if not pairs:
        return {"score": 0.0, "total": 0, "pass": 0, "mean_iou": 0.0, "max_dev": 0.0, "top": []}
    kx, ky, kw, kh = eval_keys
    total, passed = len(pairs), 0
    ious, details = [], []
    for fn, hn, method, v in pairs:
        is_text = method.startswith("text")
        # 交互组件的文本配对（TextArea/TextInput placeholder）总判合格：
        # placeholder 文本与渲染文本语义等价，位置差异由组件尺寸决定而非文本布局
        is_interactive_text = is_text and hn.get("type") in ("TextArea", "TextInput", "TextField")
        dx = abs(fn[kx] - hn[kx])
        dy = abs(fn[ky] - hn[ky])
        dw = abs(fn[kw] - hn[kw])
        dh = abs(fn[kh] - hn[kh])
        if is_interactive_text:
            ok = True
        elif is_text:
            ok = dx <= POS_TOL and dy <= POS_TOL and dh <= SIZE_TOL
        else:
            ok = dx <= POS_TOL and dy <= POS_TOL and dw <= SIZE_TOL and dh <= SIZE_TOL
        if ok:
            passed += 1
        ious.append(v)
        max_dev = max(dx, dy, dh) if is_text else max(dx, dy, dw, dh)
        details.append((max_dev, fn, hn, method, dx, dy, dw, dh, v, ok, is_text))
    # 按偏差降序排列
    details.sort(key=lambda x: -x[0])
    return {
        "score": passed / total * 100, "total": total, "pass": passed,
        "mean_iou": statistics.mean(ious), "max_dev": max(d[0] for d in details),
        "top": details,
    }


# ============================================================
# S2: 文本内容
# ============================================================

def dim_text(fnodes, hnodes, pairs):
    """S2 文本内容评分。

    统计两端文本节点的精确匹配数、模糊匹配数、缺失文本、多余文本。
    得分 = 精确匹配数 / max(两端文本数) × 100

    Returns:
        {"score", "f_count", "h_count", "matched", "fuzzy_count",
         "missing", "extra", "fuzzy", "text_pairs", "missing_nodes", "extra_nodes"}
    """
    ftexts = [n for n in fnodes if n.get("text") and n.get("opacity") != 0]
    htexts = [n for n in hnodes if n.get("text") and n.get("opacity") != 0]
    exact_f = {fn["seq"] for fn, hn, m, _ in pairs if m == "text"}
    exact_h = {hn["seq"] for fn, hn, m, _ in pairs if m == "text"}
    fuzzy_f = {fn["seq"] for fn, hn, m, _ in pairs if m == "text-fuzzy"}
    fuzzy_h = {hn["seq"] for fn, hn, m, _ in pairs if m == "text-fuzzy"}
    matched = len(exact_f)
    missing_nodes = [n for n in ftexts if n["seq"] not in exact_f and n["seq"] not in fuzzy_f]
    extra_nodes = [n for n in htexts if n["seq"] not in exact_h and n["seq"] not in fuzzy_h]
    missing = [n["text"] for n in missing_nodes]
    extra = [n["text"] for n in extra_nodes]
    fuzzy_list = [(fn["text"], hn["text"], text_ratio(norm_text(fn["text"]), norm_text(hn["text"])))
                  for fn, hn, m, _ in pairs if m == "text-fuzzy"]
    # 构建文本配对详情列表
    text_pairs = []
    for fn, hn, m, v in pairs:
        if m == "text":
            text_pairs.append({"fn": fn, "hn": hn, "method": "精确匹配", "ratio": 1.0, "iou": v})
        elif m == "text-fuzzy":
            ratio = text_ratio(norm_text(fn["text"]), norm_text(hn["text"]))
            text_pairs.append({"fn": fn, "hn": hn, "method": "模糊匹配", "ratio": ratio, "iou": v})
    total = max(len(ftexts), len(htexts)) or 1
    return {
        "score": matched / total * 100, "f_count": len(ftexts), "h_count": len(htexts),
        "matched": matched, "fuzzy_count": len(fuzzy_list),
        "missing": sorted(set(missing)), "extra": sorted(set(extra)), "fuzzy": fuzzy_list,
        "text_pairs": text_pairs, "missing_nodes": missing_nodes, "extra_nodes": extra_nodes,
    }


# ============================================================
# S3: 样式（非文本样式 + 文本样式）
# ============================================================

def dim_non_text_style(leaf_pairs, container_pairs, ref_alpha_first=False):
    """S3-A 非文本样式评分。

    对非文本配对节点比较：
    Args:
        ref_alpha_first: reference 端颜色是否 alpha 在前（React 模式为 True）
      - 背景色：CIE76 色差 ΔE（含 alpha 惩罚）≤ COLOR_DE 为合格
      - 透明度：差值 ≤ OPACITY_TOL 为合格（Figma 缺省视为 1.0）
      - 圆角：差值 ≤ 2 为合格

    Returns:
        {"score", "color_items", "color_pass", "op_items", "op_pass",
         "cr_items", "cr_pass", "details"}
    """
    color_items = color_pass = op_items = op_pass = cr_items = cr_pass = 0
    details = []
    for fn, hn, method, v in leaf_pairs + container_pairs:
        if method.startswith("text"):
            continue
        d = {"fn": fn, "hn": hn, "iou": v,
             "color": None, "cornerRadius": None, "opacity": None}
        # 鸿蒙端 Image：背景色和圆角不参与合格判断（图片内容决定视觉，背景色/圆角无意义）
        h_is_image = hn.get("type") == "Image"
        # 背景色比较（含 alpha 惩罚，透明色也参与比较）
        # Figma 无填充时视为透明 (#00000000)
        fc = parse_color(fn["color"] or "#00000000", alpha_first=ref_alpha_first)
        hc = parse_color(hn["color"] or "#00000000", alpha_first=True)
        if fc and hc:
            de = color_delta_e(fc, hc)
            alpha_diff = abs(fc[3] - hc[3])
            de_total = de + alpha_diff / 255.0 * 10
            if h_is_image:
                # Image 跳过背景色合格判断，仅记录数值（ok=null 表示跳过）
                d["color"] = {
                    "f_val": fn["color"] or "(透明)", "h_val": hn["color"] or "(透明)",
                    "de": round(de_total, 2), "ok": None, "skipped": True,
                }
            else:
                color_items += 1
                ok = de_total <= COLOR_DE
                if ok:
                    color_pass += 1
                d["color"] = {
                    "f_val": fn["color"] or "(透明)", "h_val": hn["color"] or "(透明)",
                    "de": round(de_total, 2), "ok": ok,
                }
        # 透明度比较（Figma 缺省视为 1.0，Image 仍参与）
        fo = fn["opacity"] if fn["opacity"] is not None else 1.0
        ho = hn["opacity"] if hn["opacity"] is not None else 1.0
        op_items += 1
        diff = abs(fo - ho)
        ok = diff <= OPACITY_TOL
        if ok:
            op_pass += 1
        d["opacity"] = {
            "f_val": round(fo, 4), "h_val": round(ho, 4),
            "diff": round(diff, 4), "ok": ok,
        }
        # 圆角比较（Figma 缺省视为 0）
        fcr = fn["cornerRadius"] if fn["cornerRadius"] is not None else 0
        hcr = hn["cornerRadius"] if hn["cornerRadius"] is not None else 0
        diff = abs(fcr - hcr)
        if h_is_image:
            # Image 跳过圆角合格判断，仅记录数值
            d["cornerRadius"] = {
                "f_val": fcr, "h_val": hcr,
                "diff": round(diff, 2), "ok": None, "skipped": True,
            }
        else:
            cr_items += 1
            ok = diff <= 2
            if ok:
                cr_pass += 1
            d["cornerRadius"] = {
                "f_val": fcr, "h_val": hcr,
                "diff": round(diff, 2), "ok": ok,
            }
        # 该对得分（跳过的维度不计入分母）
        active_dims = [x for x in (d["color"], d["opacity"], d["cornerRadius"])
                       if x is not None and x.get("ok") is not None]
        if active_dims:
            d["score"] = sum(100 if x["ok"] else 0 for x in active_dims) / len(active_dims)
            d["ok"] = all(x["ok"] for x in active_dims)
        else:
            d["score"] = 0.0
            d["ok"] = False
        details.append(d)
    total = color_items + op_items + cr_items
    passed = color_pass + op_pass + cr_pass
    return {
        "score": passed / total * 100 if total else 0.0,
        "color_items": color_items, "color_pass": color_pass,
        "op_items": op_items, "op_pass": op_pass,
        "cr_items": cr_items, "cr_pass": cr_pass,
        "details": details,
    }


def dim_text_style(leaf_pairs, scale_x, density, ref_alpha_first=False,
                   eval_keys=("nx", "ny", "nw", "nh")):
    """S3-B 文本样式评分。

    对文本配对节点比较四个维度：
      - fontSize：|harmony_fp - figma_px × scale_x / density| ≤ FONT_SIZE_TOL
        （scale_x 为 px→px 比，除以 density 转为 px→fp 比）
    Args:
        ref_alpha_first: reference 端颜色是否 alpha 在前（React 模式为 True）
        eval_keys: 评测坐标字段元组（用于截断风险计算的 w 字段）
      - fontColor：CIE76 色差 ΔE ≤ COLOR_DE
      - fontWeight：数值差 ≤ FONT_WEIGHT_TOL（鸿蒙枚举映射为数值）
      - 截断风险：压缩比 = (harmony_w × figma_fontSize) / (figma_w × harmony_fontSize × density)
        （harmony_w 为 px，除以 density 转为 vp，与 harmony_fontSize(fp) 单位一致）

    每个配对得分 = 各可用维度得分的平均值；总得分 = 所有配对得分的平均值。

    Returns:
        {"score", "details", "fs_items", "fs_pass", "fc_items", "fc_pass",
         "fw_items", "fw_pass", "tr_items", "tr_pass"}
    """
    details = []
    fs_items = fs_pass = fc_items = fc_pass = 0
    fw_items = fw_pass = tr_items = tr_pass = 0

    for fn, hn, method, v in leaf_pairs:
        if not method.startswith("text"):
            continue

        pair_scores = []
        d = {
            "fn": fn, "hn": hn, "method": method, "iou": v,
            "fontSize": None, "fontColor": None,
            "fontWeight": None, "truncation": None,
        }

        # ---- fontSize 比较 ----
        f_fs = fn.get("fontSize")
        h_fs = hn.get("fontSize")
        if f_fs is not None and h_fs is not None:
            figma_fp = f_fs * scale_x / density
            diff = abs(h_fs - figma_fp)
            ok = diff <= FONT_SIZE_TOL
            fs_items += 1
            if ok:
                fs_pass += 1
            pair_scores.append(100 if ok else 0)
            d["fontSize"] = {
                "f_val": f_fs, "h_val": h_fs, "figma_fp": round(figma_fp, 2),
                "diff": round(diff, 2), "ok": ok,
            }

        # ---- fontColor 比较 ----
        f_fc = fn.get("fontColor")
        h_fc = hn.get("fontColor")
        if f_fc and h_fc:
            fc1 = parse_color(f_fc, alpha_first=ref_alpha_first)
            hc1 = parse_color(h_fc, alpha_first=True)
            if fc1 and hc1:
                de = color_delta_e(fc1, hc1)
                # 加入 alpha 差异惩罚：相同 RGB 但不同透明度也视为有色差
                alpha_diff = abs(fc1[3] - hc1[3])
                de_total = de + alpha_diff / 255.0 * 10
                ok = de_total <= COLOR_DE
                fc_items += 1
                if ok:
                    fc_pass += 1
                pair_scores.append(100 if ok else 0)
                d["fontColor"] = {
                    "f_val": f_fc, "h_val": h_fc, "de": round(de_total, 2), "ok": ok,
                }

        # ---- fontWeight 比较 ----
        f_fw = fn.get("fontWeight")
        h_fw = hn.get("fontWeight")
        if f_fw is not None and h_fw is not None:
            # 字符串数字（如 "500"）转为数值
            def _to_fw_num(v):
                if isinstance(v, (int, float)):
                    return v
                if isinstance(v, str):
                    # 先尝试直接转数字（React 端 "500" → 500）
                    try:
                        return int(v)
                    except ValueError:
                        pass
                    # 再查鸿蒙枚举映射
                    return HARMONY_FONT_WEIGHT_MAP.get(v, v)
                return v
            h_fw_num = _to_fw_num(h_fw)
            f_fw_num = _to_fw_num(f_fw)
            if isinstance(f_fw_num, (int, float)) and isinstance(h_fw_num, (int, float)):
                diff = abs(f_fw_num - h_fw_num)
                ok = diff <= FONT_WEIGHT_TOL
                fw_items += 1
                if ok:
                    fw_pass += 1
                pair_scores.append(100 if ok else 0)
                d["fontWeight"] = {
                    "f_val": f_fw, "h_val": h_fw, "f_num": f_fw_num, "h_num": h_fw_num,
                    "diff": int(diff), "ok": ok,
                }

        # ---- 截断风险（压缩比）----
        # 注意：eval_keys 给出的 w 是归一化比例（nw/ow，0~1），不能用于压缩比：
        # 比例相除后再除 density 会恒得 1/density（密度 2 的设备恒判高风险，
        # 所有文本都被扣分）。这里必须用节点在各自坐标系中的绝对宽度 px：
        # Figma 为设计 px，Harmony 为设备 px（除以 density 转 vp 后与 fp 比较）。
        f_fs = fn.get("fontSize")
        h_fs = hn.get("fontSize")
        f_w = fn.get("w")
        h_w = hn.get("w")
        if f_fs and h_fs and f_w and h_w and f_w > 0 and h_fs > 0:
            width_ratio = (h_w * f_fs) / (f_w * h_fs * density)
            if width_ratio >= TRUNCATION_SAFE:
                tr_score = 100
                risk = "无风险"
            elif width_ratio >= TRUNCATION_LOW:
                tr_score = 70
                risk = "低风险"
            elif width_ratio >= TRUNCATION_MID:
                tr_score = 40
                risk = "中风险"
            else:
                tr_score = 0
                risk = "高风险"
            tr_items += 1
            if tr_score >= 70:
                tr_pass += 1
            pair_scores.append(tr_score)
            d["truncation"] = {
                "width_ratio": round(width_ratio, 4), "risk": risk, "score": tr_score,
                "f_w": round(f_w, 2), "h_w": round(h_w, 2),
                "f_fs": f_fs, "h_fs": h_fs,
            }

        d["score"] = round(sum(pair_scores) / len(pair_scores), 2) if pair_scores else 0.0
        d["ok"] = d["score"] >= 60
        details.append(d)

    score = sum(d["score"] for d in details) / len(details) if details else 0.0
    return {
        "score": score, "details": details,
        "fs_items": fs_items, "fs_pass": fs_pass,
        "fc_items": fc_items, "fc_pass": fc_pass,
        "fw_items": fw_items, "fw_pass": fw_pass,
        "tr_items": tr_items, "tr_pass": tr_pass,
    }


def dim_style(leaf_pairs, container_pairs, scale_x, density, ref_alpha_first=False,
              eval_keys=("nx", "ny", "nw", "nh")):
    """S3 样式评分。

    分组加权：
    Args:
        ref_alpha_first: reference 端颜色是否 alpha 在前（React 模式为 True）
        eval_keys: 评测坐标字段元组，传递给 dim_text_style
      - 非文本样式（颜色 + 透明度 + 圆角）× 0.2
      - 文本样式（fontSize + fontColor + fontWeight + 截断风险）× 0.8

    边界处理：无文本配对 → 100% 非文本；无非文本项 → 100% 文本。

    Returns:
        {"score", "non_text_score", "text_score",
         "color_items", "color_pass", "op_items", "op_pass",
         "cr_items", "cr_pass", "non_text_details",
         "text_details", "fs_items", "fs_pass", "fc_items", "fc_pass",
         "fw_items", "fw_pass", "tr_items", "tr_pass"}
    """
    non_text = dim_non_text_style(leaf_pairs, container_pairs, ref_alpha_first=ref_alpha_first)
    text = dim_text_style(leaf_pairs, scale_x, density, ref_alpha_first=ref_alpha_first,
                          eval_keys=eval_keys)

    has_non_text = (non_text["color_items"] + non_text["op_items"] + non_text["cr_items"]) > 0
    has_text = len(text["details"]) > 0

    if has_non_text and has_text:
        score = non_text["score"] * 0.2 + text["score"] * 0.8
    elif has_text:
        score = text["score"]
    else:
        score = non_text["score"]

    return {
        "score": score,
        "non_text_score": round(non_text["score"], 2),
        "text_score": round(text["score"], 2),
        "color_items": non_text["color_items"], "color_pass": non_text["color_pass"],
        "op_items": non_text["op_items"], "op_pass": non_text["op_pass"],
        "cr_items": non_text["cr_items"], "cr_pass": non_text["cr_pass"],
        "non_text_details": non_text["details"],
        "text_details": text["details"],
        "fs_items": text["fs_items"], "fs_pass": text["fs_pass"],
        "fc_items": text["fc_items"], "fc_pass": text["fc_pass"],
        "fw_items": text["fw_items"], "fw_pass": text["fw_pass"],
        "tr_items": text["tr_items"], "tr_pass": text["tr_pass"],
    }


# ============================================================
# S4: 结构与层级
# ============================================================

def _avg_branching(nodes):
    """计算平均分支因子（每个父节点的平均子节点数）。"""
    parents = {}
    for n in nodes:
        if n["parent_seq"] is not None:
            parents[n["parent_seq"]] = parents.get(n["parent_seq"], 0) + 1
    return statistics.mean(parents.values()) if parents else 0.0


def dim_structure(fnodes, hnodes, leaf_pairs, container_pairs):
    """S4 结构与层级评分。

    三子项加权：
      - 深度相似度（40%）：1 - |最大深度差| / 最大深度
      - 层级分布余弦相似度（30%）：各层级节点数向量的余弦
      - 父子保持率（30%）：已匹配子节点的父节点是否也匹配

    Returns:
        {"score", "maxf", "maxh", "depth_sim", "level_cos",
         "fb", "hb", "parent_pres", "checked", "preserved",
         "flv", "hlv", "parent_details"}
    """
    fd = [n["depth"] for n in fnodes]
    hd = [n["depth"] for n in hnodes]
    maxf = max(fd) if fd else 0
    maxh = max(hd) if hd else 0
    maxdepth = max(maxf, maxh) or 1
    depth_sim = 1 - abs(maxf - maxh) / maxdepth

    # 各层级节点数分布
    flv = [0] * (maxdepth + 1)
    hlv = [0] * (maxdepth + 1)
    for d in fd:
        flv[d] += 1
    for d in hd:
        hlv[d] += 1
    level_cos = cosine(flv, hlv)

    fb = _avg_branching(fnodes)
    hb = _avg_branching(hnodes)

    # 父子保持率：检查每对已匹配子节点的父节点是否也匹配
    all_pairs = leaf_pairs + container_pairs
    pair_set = {(fn["seq"], hn["seq"]) for fn, hn, _, _ in all_pairs}
    f_by_seq = {n["seq"]: n for n in fnodes}
    h_by_seq = {n["seq"]: n for n in hnodes}
    preserved = checked = 0
    parent_details = []
    for fn, hn, method, v in all_pairs:
        if fn["parent_seq"] is not None and hn["parent_seq"] is not None:
            checked += 1
            kept = (fn["parent_seq"], hn["parent_seq"]) in pair_set
            if kept:
                preserved += 1
            parent_details.append({
                "fn": fn, "hn": hn, "method": method, "iou": v,
                "fp": f_by_seq.get(fn["parent_seq"]),
                "hp": h_by_seq.get(hn["parent_seq"]),
                "preserved": kept,
            })
    parent_pres = preserved / checked if checked else 0.0

    score = (0.4 * depth_sim + 0.3 * level_cos + 0.3 * parent_pres) * 100
    return {
        "score": score, "maxf": maxf, "maxh": maxh, "depth_sim": depth_sim,
        "level_cos": level_cos, "fb": fb, "hb": hb,
        "parent_pres": parent_pres, "checked": checked, "preserved": preserved,
        "flv": flv, "hlv": hlv, "parent_details": parent_details,
    }


# ============================================================
# S5: 类型分布
# ============================================================

def dim_type_distribution(fnodes, hnodes):
    """S5 类型分布评分。

    将两端节点按五大类（Container/Text/Visual/Interactive/Other）统计占比，
    计算占比向量的余弦相似度。Visual 子类（Shape/Image/Icon/Blank/Divider）
    归并为 Visual 统计。

    Returns:
        {"score", "fc", "hc", "ftot", "htot"}
    """
    cats = ["Container", "Text", "Visual", "Interactive", "Other"]
    fc = {c: 0 for c in cats}
    hc = {c: 0 for c in cats}
    for n in fnodes:
        fc[figma_super_category(n)] += 1
    for n in hnodes:
        hc[harmony_super_category(n)] += 1
    ftot = sum(fc.values()) or 1
    htot = sum(hc.values()) or 1
    fvec = [fc[c] / ftot for c in cats]
    hvec = [hc[c] / htot for c in cats]
    return {"score": cosine(fvec, hvec) * 100, "fc": fc, "hc": hc, "ftot": ftot, "htot": htot}


# ============================================================
# S6: 节点数量
# ============================================================

def dim_node_count(fnodes, hnodes):
    """S6 节点数量评分。

    得分 = (1 - |鸿蒙数 - Figma数| / max(两者)) × 100

    Returns:
        {"score", "nf", "nh"}
    """
    nf = len(fnodes)
    nh = len(hnodes)
    base = max(nh, nf) or 1
    return {"score": (1 - abs(nh - nf) / base) * 100, "nf": nf, "nh": nh}


# ============================================================
# 评级
# ============================================================

def grade(s):
    """根据总分返回评级文字。"""
    if s >= 90:
        return "优秀"
    if s >= 80:
        return "良好"
    if s >= 70:
        return "一般"
    return "待改进"
