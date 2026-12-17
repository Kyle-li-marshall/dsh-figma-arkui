"""report_html.py — HTML 报告生成模块。

将对比结果输出为交互式 HTML 报告，包含：
  - 六维度雷达图 + 得分卡片
  - 组件对比可视化（合格/不合格/缺失）
  - 各维度配对明细表格（可折叠、分页、点击弹窗）
  - Tab 切换壳（iframe 隔离去噪/原始/叶子三份报告）

主要函数：
  write_html_report      — 生成单页 HTML 报告
  build_tab_shell        — 生成单页 Tab 切换壳
"""

import os
import math
import statistics
import html as html_mod
import json
from pathlib import Path
from datetime import datetime

from .constants import (
    POS_TOL, SIZE_TOL, COLOR_DE,
    OPACITY_TOL, FONT_SIZE_TOL, FONT_WEIGHT_TOL,
    DIM_NAMES, WEIGHTS, DECO_TYPES,
    figma_category, harmony_category,
    figma_super_category, harmony_super_category,
)
from .scorer import grade
from .matcher import iou as calc_iou


# ============================================================
# HTML 辅助函数
# ============================================================

def _esc(s):
    """HTML 转义。"""
    return html_mod.escape(str(s)) if s is not None else ""


def _css_color(h, alpha_first=False):
    """将 hex 颜色字符串转换为 CSS 兼容格式。

    鸿蒙端 #AARRGGBB 格式会被 CSS 误解为 #RRGGBBAA，
    统一转换为 rgba() 格式以正确显示。
    """
    if not h or not isinstance(h, str):
        return ""
    h = h.strip()
    if not h.startswith("#"):
        return ""
    p = h[1:]
    try:
        if len(p) == 6:
            return h  # #RRGGBB, CSS 原生支持
        elif len(p) == 8:
            if alpha_first:
                a, r, g, b = int(p[0:2], 16), int(p[2:4], 16), int(p[4:6], 16), int(p[6:8], 16)
            else:
                r, g, b, a = int(p[0:2], 16), int(p[2:4], 16), int(p[4:6], 16), int(p[6:8], 16)
            return f"rgba({r},{g},{b},{a/255:.3f})"
    except ValueError:
        pass
    return h


def _node_label(n):
    """获取节点显示标签（优先文本，其次名称）。"""
    name = n.get("name", "") or ""
    text = n.get("text", "") or ""
    if text:
        return text
    return (name or "-").strip()


def _node_display_label(n):
    """获取节点显示标签（文本节点显示文本内容，非文本节点显示组件类型）。

    用于配对明细表中 Figma 节点列的展示。
    """
    text = n.get("text", "") or ""
    if text:
        return text
    return n.get("type", "-") or "-"


def _table_label(n):
    """获取表格中使用的标签（类型名不显示）。"""
    label = _node_label(n)
    if label and label == n.get("type", ""):
        return "-"
    return label


def _box_pct(n):
    """提取节点的对齐前归一化坐标百分比字符串（用于弹框图片上绘制框）。

    图片是对齐前的截图裁剪，框必须用 ox/oy（对齐前坐标）才能与图片位置匹配。
    nx/ny 是对齐后坐标，用于偏差/IoU 计算，不用于图片绘制。
    """
    ox, oy, ow, oh = n.get("ox"), n.get("oy"), n.get("ow"), n.get("oh")
    if ox is None or ow is None or ow <= 0 or oh is None or oh <= 0:
        return "", "", "", ""
    return f"{ox*100:.6f}", f"{oy*100:.6f}", f"{ow*100:.6f}", f"{oh*100:.6f}"


def _thumb_html(bx, by, bw, bh, img_url):
    """根据百分比坐标字符串生成缩略图预览 td HTML。

    bx/by/bw/bh 是 _box_pct 返回的百分比字符串（如 "25.000000" 表示 25%），
    转换为 0-1 的小数后按 CSS background 百分比定位公式计算：
      background-size: {1/bw*100}% {1/bh*100}%
      background-position: -{bx/(1-bw)*100}% -{by/(1-bh)*100}%
    缺失坐标时返回空缩略图占位。
    """
    try:
        bxf = float(bx) / 100.0
        byf = float(by) / 100.0
        bwf = float(bw) / 100.0
        bhf = float(bh) / 100.0
    except (TypeError, ValueError):
        bxf = byf = bwf = bhf = 0.0
    if bwf <= 0 or bhf <= 0:
        return f"<td class='thumb-cell'><div class='thumb-preview'></div></td>"
    size_x = (1.0 / bwf) * 100.0
    size_y = (1.0 / bhf) * 100.0
    pos_x = (-bxf / (1.0 - bwf) * 100.0) if bwf < 1.0 else 0.0
    pos_y = (-byf / (1.0 - bhf) * 100.0) if bhf < 1.0 else 0.0
    return (f"<td class='thumb-cell'>"
            f"<div class='thumb-preview' "
            f"style=\"background-image:url('{img_url}');"
            f"background-size:{size_x:.2f}% {size_y:.2f}%;"
            f"background-position:{pos_x:.2f}% {pos_y:.2f}%\">"
            f"</div></td>")


def _pair_data_attrs(fn, hn, idx, ok, iou, eval_keys=("nx", "ny", "nw", "nh")):
    """生成配对行的 data-* 属性字符串（用于弹窗定位框）。

    data-fx/fy/fw/fh 和 data-hx/hy/hw/hh 使用**评测坐标**（eval_keys 指定的那套），
      与图片位置匹配。
    data-fnx/fny/fnw/fnh 和 data-hnx/hny/hnw/hnh 始终使用 nx/ny（对齐后坐标），用于对照显示。
    IoU 用 eval_keys 指定的坐标计算，与评分逻辑一致。
    当 eval_keys=("nx","ny","nw","nh") 时，data-fx 与 data-fnx 值相同（都用 nx）。
    当 eval_keys=("ox","oy","ow","oh") 时，data-fx 用 ox，data-fnx 用 nx（用于对照）。
    """
    kx, ky, kw, kh = eval_keys
    # 评测坐标（fx/fy/fw/fh 和 hx/hy/hw/hh 用 eval_keys 指定字段）
    fx = f"{fn[kx]*100:.6f}" if fn.get(kx) is not None else ""
    fy = f"{fn[ky]*100:.6f}" if fn.get(ky) is not None else ""
    fw = f"{fn[kw]*100:.6f}" if fn.get(kw) is not None else ""
    fh = f"{fn[kh]*100:.6f}" if fn.get(kh) is not None else ""
    hx = f"{hn[kx]*100:.6f}" if hn.get(kx) is not None else ""
    hy = f"{hn[ky]*100:.6f}" if hn.get(ky) is not None else ""
    hw = f"{hn[kw]*100:.6f}" if hn.get(kw) is not None else ""
    hh = f"{hn[kh]*100:.6f}" if hn.get(kh) is not None else ""
    # 对齐后坐标（fnx/fny/... 始终用 nx/ny，用于对照）
    fnx = f"{fn['nx']*100:.6f}" if fn.get("nx") is not None else ""
    fny = f"{fn['ny']*100:.6f}" if fn.get("ny") is not None else ""
    fnw = f"{fn['nw']*100:.6f}" if fn.get("nw") is not None else ""
    fnh = f"{fn['nh']*100:.6f}" if fn.get("nh") is not None else ""
    hnx = f"{hn['nx']*100:.6f}" if hn.get("nx") is not None else ""
    hny = f"{hn['ny']*100:.6f}" if hn.get("ny") is not None else ""
    hnw = f"{hn['nw']*100:.6f}" if hn.get("nw") is not None else ""
    hnh = f"{hn['nh']*100:.6f}" if hn.get("nh") is not None else ""
    # 用 eval_keys 指定的坐标重算 IoU，与评分逻辑一致
    if fn.get(kx) is not None and hn.get(kx) is not None:
        disp_iou = calc_iou((fn[kx], fn[ky], fn[kw], fn[kh]),
                            (hn[kx], hn[ky], hn[kw], hn[kh]))
    else:
        disp_iou = iou
    return (f"data-idx='{idx}' data-ok='{1 if ok else 0}' "
            f"data-fx='{fx}' data-fy='{fy}' data-fw='{fw}' data-fh='{fh}' "
            f"data-hx='{hx}' data-hy='{hy}' data-hw='{hw}' data-hh='{hh}' "
            f"data-fnx='{fnx}' data-fny='{fny}' data-fnw='{fnw}' data-fnh='{fnh}' "
            f"data-hnx='{hnx}' data-hny='{hny}' data-hnw='{hnw}' data-hnh='{hnh}' "
            f"data-iou='{disp_iou:.3f}'")


def _single_data_attrs(node, idx, ok, side):
    """生成单节点行的 data-* 属性字符串（缺失/多余节点）。"""
    bx, by, bw, bh = _box_pct(node)
    if side == 'f':
        return (f"data-idx='{idx}' data-ok='{1 if ok else 0}' "
                f"data-fx='{bx}' data-fy='{by}' data-fw='{bw}' data-fh='{bh}' "
                f"data-hx='' data-hy='' data-hw='' data-hh='' data-iou='0'")
    return (f"data-idx='{idx}' data-ok='{1 if ok else 0}' "
            f"data-fx='' data-fy='' data-fw='' data-fh='' "
            f"data-hx='{bx}' data-hy='{by}' data-hw='{bw}' data-hh='{bh}' data-iou='0'")


def _rel_img(target, source_dir):
    """计算图片相对于输出目录的相对路径。"""
    return os.path.relpath(str(target), str(source_dir)).replace("\\", "/")


def _resolve_asset(assets_dir, n: int, default_ext: str = ".png"):
    """Return the actual asset path for index N under `assets_dir`.

    The fidelity pipeline writes screenshots to ``assets/<N><ext>`` where
    ``ext`` follows the source screenshot's actual extension (e.g. Harmony
    screenshots from hdc are ``.png``, so the file is ``1.png``, not
    ``1.jpeg``). Callers previously hard-coded ``.jpeg`` for Harmony and
    ``.png`` for Figma, which broke whenever the source screenshot used a
    different extension — the HTML referenced a non-existent file.

    This helper tries the caller-supplied ``default_ext`` first, then falls
    back to any other common image extension actually present on disk. If
    nothing matches it returns the default-ext path (preserving legacy
    behaviour for missing assets so the <img> still renders its alt text).
    """
    if assets_dir is None:
        return Path(f"{n}{default_ext}")
    base = Path(assets_dir)
    candidates = [base / f"{n}{default_ext}"]
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        cand = base / f"{n}{ext}"
        if cand not in candidates:
            candidates.append(cand)
    for cand in candidates:
        if cand.exists():
            return cand
    return candidates[0]


def _build_pair_list(leaf_pairs, container_pairs, rw_f=1, rh_f=1, eval_keys=("nx", "ny", "nw", "nh")):
    """构建配对列表，计算每对的偏差和合格状态。

    使用 eval_keys 指定的坐标字段计算偏差（修正模式用 nx/ny，诊断/基准用 ox/oy），与评分逻辑一致。
    偏差同时换算为设计稿像素近似值（× rw_f / rh_f）便于直观理解。
    """
    kx, ky, kw, kh = eval_keys
    pairs = []
    for i, (fn, hn, method, v) in enumerate(leaf_pairs + container_pairs):
        is_text = method.startswith("text")
        dx = abs(fn[kx] - hn[kx]) if fn.get(kx) is not None and hn.get(kx) is not None else None
        dy = abs(fn[ky] - hn[ky]) if fn.get(ky) is not None and hn.get(ky) is not None else None
        dw = abs(fn[kw] - hn[kw]) if fn.get(kw) is not None and hn.get(kw) is not None else None
        dh = abs(fn[kh] - hn[kh]) if fn.get(kh) is not None and hn.get(kh) is not None else None
        # 用 eval_keys 指定的坐标重算 IoU，与弹框中绘制的框一致
        if fn.get(kx) is not None and hn.get(kx) is not None:
            disp_iou = calc_iou((fn[kx], fn[ky], fn[kw], fn[kh]),
                                (hn[kx], hn[ky], hn[kw], hn[kh]))
        else:
            disp_iou = v
        # 任一坐标缺失即判不合格，避免 None 比较抛 TypeError
        # 交互组件的文本配对（TextArea/TextInput placeholder）总判合格
        is_interactive_text = is_text and hn.get("type") in ("TextArea", "TextInput", "TextField")
        if is_interactive_text:
            ok = True
        elif dx is None or dy is None or dh is None or (not is_text and dw is None):
            ok = False
        elif is_text:
            ok = dx <= POS_TOL and dy <= POS_TOL and dh <= SIZE_TOL
        else:
            ok = dx <= POS_TOL and dy <= POS_TOL and dw <= SIZE_TOL and dh <= SIZE_TOL
        # 每项偏差关联对应的参考画布尺寸（水平→rw_f，垂直→rh_f）用于像素换算
        checks = [("Δx", dx, POS_TOL, rw_f), ("Δy", dy, POS_TOL, rh_f)]
        if not is_text:
            checks.append(("Δw", dw, SIZE_TOL, rw_f))
        checks.append(("Δh", dh, SIZE_TOL, rh_f))
        parts = []
        for name, val, tol, ref in checks:
            if val is None:
                continue
            passed = val <= tol
            parts.append(f"{name}={val:.4f}(≈{val*ref:.1f}px){'≤' if passed else '>'}{tol}{'✓' if passed else '✗'}")
        detail = "；".join(parts)
        if ok:
            reason = f"合格：位置与尺寸均在容差内。{detail}"
        else:
            reason = f"不合格：以下指标超出容差。{detail}"
        _method_cn = {"text": "文本精确匹配", "text-fuzzy": "文本模糊匹配",
                      "spatial-leaf": "空间IoU匹配", "spatial-container": "空间IoU匹配"}.get(method, method)
        pairs.append({
            "idx": i + 1, "method": _method_cn, "is_text": is_text,
            "fn": fn, "hn": hn, "iou": disp_iou, "ratio": v if is_text else None,
            "dx": dx, "dy": dy, "dw": dw, "dh": dh, "ok": ok,
            "dx_px": dx * rw_f if dx is not None else None,
            "dy_px": dy * rh_f if dy is not None else None,
            "dw_px": dw * rw_f if dw is not None else None,
            "dh_px": dh * rh_f if dh is not None else None,
            "reason": reason,
        })
    return pairs


def _build_all_nodes(fnodes, hnodes, leaf_pairs, container_pairs):
    """构建 Figma/鸿蒙全量节点列表，关联匹配信息、IoU、合格状态。

    合格判断：已匹配到对端组件即为合格，未匹配为不合格。
    组件编号：使用匹配对端在 all_f/all_h 列表中的行索引（与 # 列一致）。

    Returns:
        (all_f, all_h) — all_f 为 Figma 全量节点列表，all_h 为鸿蒙全量节点列表。
        每个元素为 dict，包含 node/matched/对端行索引/iou/qualified 字段。
    """
    # 建立 seq → 匹配信息 的映射
    f_match = {}
    h_match = {}
    for fn, hn, method, iou in leaf_pairs + container_pairs:
        f_match[fn["seq"]] = {"hn": hn, "iou": iou}
        h_match[hn["seq"]] = {"fn": fn, "iou": iou}

    all_f = []
    # 临时记录 seq → all_f 行索引 的映射，供鸿蒙侧查找
    f_seq_to_idx = {}
    for n in fnodes:
        if n.get("nx") is None or n["depth"] < 1 or n["type"] in DECO_TYPES:
            continue
        m = f_match.get(n["seq"])
        cat = figma_super_category(n)
        matched = m is not None
        qualified = matched
        row_idx = len(all_f)
        all_f.append({
            "node": n, "matched": matched,
            "h_seq": m["hn"]["seq"] if m else None,
            "iou": m["iou"] if m else 0.0,
            "qualified": qualified,
            "cat": cat,
        })
        f_seq_to_idx[n["seq"]] = row_idx

    all_h = []
    # 临时记录 seq → all_h 行索引 的映射，供查找
    h_seq_to_idx = {}
    for n in hnodes:
        if n.get("nx") is None or n["depth"] < 1:
            continue
        m = h_match.get(n["seq"])
        cat = harmony_super_category(n)
        matched = m is not None
        qualified = matched
        row_idx = len(all_h)
        all_h.append({
            "node": n, "matched": matched,
            "f_seq": m["fn"]["seq"] if m else None,
            "iou": m["iou"] if m else 0.0,
            "qualified": qualified,
            "cat": cat,
        })
        h_seq_to_idx[n["seq"]] = row_idx

    # 将 h_seq / f_seq（seq 序号）替换为对端行索引
    for item in all_f:
        h_seq = item["h_seq"]
        item["h_idx"] = h_seq_to_idx.get(h_seq) if h_seq is not None else None
    for item in all_h:
        f_seq = item["f_seq"]
        item["f_idx"] = f_seq_to_idx.get(f_seq) if f_seq is not None else None

    return all_f, all_h


# ============================================================
# CSS 样式常量
# ============================================================

_HTML_CSS = """
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:#f0f2f5;color:#1a1a2e;line-height:1.6}
header{position:relative;background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;padding:18px 28px;margin:16px 20px 0;border-radius:14px;box-shadow:0 2px 12px rgba(0,0,0,.05)}
header h1{font-size:18px;margin-bottom:6px}
.meta{font-size:13px;opacity:.75;margin-left:auto}
.score-row{display:flex;gap:16px;align-items:center;margin-top:20px}
.total-score{font-size:32px;font-weight:800;line-height:1}
.stars{font-size:22px;letter-spacing:3px;line-height:1}
.stars .star-empty{opacity:.25}
section{background:#fff;margin:16px 20px;padding:16px 20px;border-radius:14px;box-shadow:0 2px 12px rgba(0,0,0,.05)}
h2{cursor:pointer;background:#f8f9fb;margin:0 0 10px;padding:10px 16px;border-radius:8px;border-bottom:none;color:#333;font-size:15px;font-weight:600;user-select:none;display:flex;justify-content:space-between;align-items:center}
h2:hover{background:#eef0f4}
h2::after{content:'';display:inline-block;width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;border-top:6px solid #555;transition:transform .2s}
section.collapsed h2::after{transform:rotate(-90deg)}
section.collapsed>*:not(h2){display:none}
.dim-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.dim-card{padding:14px 16px;border-radius:10px;background:#f8f9fb;border-left:4px solid #667eea}
.dim-card .label{font-size:12px;color:#636e72;margin-bottom:4px}
.dim-card .value{font-size:26px;font-weight:700;color:#2d3436}
.dim-card .bar{height:6px;border-radius:3px;background:#e0e0e0;margin-top:8px;overflow:hidden}
.dim-card .bar-fill{height:100%;border-radius:3px}
.dim-layout{display:flex;gap:24px;align-items:center;flex-wrap:wrap}
.dim-layout .dim-left{flex:1 1 56%;min-width:300px}
.dim-layout .dim-left .dim-grid{grid-template-columns:repeat(2,1fr)}
.dim-layout .dim-right{flex:1 1 40%;min-width:280px;display:flex;flex-direction:column;align-items:center;justify-content:center}
.radar-svg{width:100%;max-width:340px;height:auto}
.radar-cap{text-align:center;font-size:13px;color:#636e72;margin-top:4px}
.mode-switcher{display:flex;gap:8px;flex-wrap:wrap}
.mode-switcher .mode-tab{padding:8px 18px;border:1px solid #ddd;border-radius:8px;background:#fff;cursor:pointer;font-size:13px;font-weight:500;transition:all .15s;color:#2d3436}
.mode-switcher .mode-tab:hover{border-color:#667eea;color:#667eea}
.mode-switcher .mode-tab.active{background:#667eea;color:#fff;border-color:#667eea;box-shadow:0 2px 8px rgba(102,126,234,.3)}
.align-info-card{background:#f0f4ff;border-radius:10px;padding:12px 16px;font-size:13px;color:#2d3436;line-height:1.7;border:1px solid #d6e0ff}
.align-info-card .align-info-row{margin-bottom:2px}
.align-info-card b{color:#1e3a8a}
.align-info-card.hidden-mode{display:none}
/* 固定右下角浮动模式面板（避开功能树按钮 bottom:24px right:24px 高度约44px） */
.mode-float-panel{position:fixed;right:20px;bottom:80px;z-index:9001;width:320px;max-height:85vh;overflow-y:auto;background:#fff;border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.15);border:1px solid #e0e0e0;padding:10px 12px;font-size:12px}
.mode-float-panel:not(.detail-collapsed){min-height:420px}
.mode-float-panel .float-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #eee}
.mode-float-panel .float-title{font-weight:600;color:#2d3436;font-size:13px}
.mode-float-panel .float-collapse{cursor:pointer;color:#667eea;font-size:14px;line-height:1;border:1px solid #667eea;border-radius:4px;width:20px;height:20px;display:flex;align-items:center;justify-content:center}
.mode-float-panel .float-collapse:hover{background:#667eea;color:#fff}
.mode-float-panel .mode-switcher{display:flex;gap:5px;flex-wrap:wrap;margin-bottom:8px;padding-top:6px;border-top:1px dashed #eee}
.mode-float-panel .mode-switcher .mode-tab{padding:4px 10px;font-size:11px;border-radius:6px}
.mode-float-panel .range-switcher{display:flex;gap:5px;flex-wrap:wrap;margin-bottom:8px}
.mode-float-panel .range-switcher .range-btn{padding:4px 10px;font-size:11px;border-radius:6px;border:1px solid #ddd;background:#fff;cursor:pointer;font-weight:500;color:#2d3436;transition:all .15s}
.mode-float-panel .range-switcher .range-btn:hover{color:#667eea;border-color:#667eea}
.mode-float-panel .range-switcher .range-btn.active{color:#fff;background:linear-gradient(135deg,#667eea,#764ba2);border-color:transparent;box-shadow:0 1px 4px rgba(102,126,234,.3)}
.mode-float-panel .float-mode-score{font-size:14px;font-weight:700;color:#667eea;margin-left:auto}
.mode-float-panel .float-detail-header{display:flex;justify-content:space-between;align-items:center;margin-top:6px;padding-top:6px;border-top:1px dashed #eee;cursor:pointer;color:#667eea;font-size:11px;font-weight:600}
.mode-float-panel .float-detail-header:hover{color:#5a67d8}
.mode-float-panel .float-detail-arrow{font-size:10px;transition:transform .2s}
.mode-float-panel.detail-collapsed .float-detail-body{display:none}
.mode-float-panel .float-detail-body{margin-top:6px}
.mode-float-panel .align-info-card{padding:8px 10px;font-size:11px;line-height:1.5;background:#f8f9fb;border-radius:6px;border:1px solid #eee}
.mode-float-panel .align-info-row{margin-bottom:3px}
.mode-float-panel .align-info-row:last-child{margin-bottom:0}
.mode-float-panel .mode-desc{margin-top:8px;padding-top:6px;border-top:1px dashed #eee;color:#636e72;font-size:11px;line-height:1.5}
.mode-float-panel .mode-desc b{color:#2d3436}
.basis-box{background:#f8f9fb;border-radius:10px;padding:16px 20px;font-size:14px;color:#444}
.basis-box ul{margin-left:20px;margin-top:6px}
.basis-box li{margin-bottom:4px}
.basis-box code{background:#eef;padding:1px 5px;border-radius:3px;font-size:12px}
.controls{display:flex;gap:8px;margin-bottom:14px;flex-wrap:wrap}
.controls button{padding:6px 14px;border:1px solid #ddd;border-radius:8px;background:#fff;cursor:pointer;font-size:13px;transition:all .15s}
.controls button:hover{border-color:#667eea}
.controls button.active{background:#667eea;color:#fff;border-color:#667eea}
.th-filter{cursor:pointer;user-select:none;position:relative}
.th-filter:hover{background:#eef0f4}
.th-filter.active{background:#667eea;color:#fff}
.th-filter .th-filter-arrow{display:inline-block;margin-left:4px;font-size:10px;opacity:.6}
.th-filter .th-filter-menu{position:absolute;top:100%;left:0;background:#fff;border:1px solid #ddd;border-radius:6px;box-shadow:0 4px 12px rgba(0,0,0,.12);z-index:200;display:none;min-width:120px}
.th-filter .th-filter-menu.show{display:block}
.th-filter-menu div{padding:6px 12px;cursor:pointer;font-size:13px;font-weight:400;white-space:nowrap}
.th-filter-menu div:hover{background:#f0f0f0}
.th-filter-menu div.checked{background:#667eea;color:#fff}
.image-compare{display:flex;gap:12px;align-items:flex-start;justify-content:center;position:relative;max-width:700px;margin:0 auto}
.pair-svg{position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:10}
.pair-svg path{pointer-events:stroke}
.pair-line{stroke-width:1.8;opacity:0.35;transition:opacity .2s,stroke-width .2s;fill:none}
.pair-line.pass{stroke:#00b894}
.pair-line.fail{stroke:#e74c3c}
.pair-line.highlight{opacity:0.9;stroke-width:3}
.box.highlight{box-shadow:0 0 0 3px rgba(255,235,59,.6);z-index:20}
.image-panel{flex:1;min-width:0}
.image-panel h3{text-align:center;font-size:14px;margin-bottom:8px;color:#555}
.image-wrap{position:relative;display:inline-block;width:100%;border:1px solid #ddd;border-radius:6px;overflow:hidden}
.image-wrap img{display:block;width:100%;height:auto}
.box{position:absolute;border:2px dashed;border-radius:2px;cursor:pointer;transition:opacity .15s;background:transparent}
.box.pass{border-color:#00b894}
.box.fail{border-color:#e74c3c}
.box.text-match{border-style:solid}
.box.spatial-match{border-style:dashed}
.box.missing-f{border-color:#e67e22;border-style:dotted}
.box.missing-h{border-color:#9b59b6;border-style:dotted}
.box-num{position:absolute;top:-1px;left:-1px;background:rgba(0,0,0,.72);color:#fff;font-size:10px;padding:1px 5px;border-radius:0 0 4px 0;font-weight:600}
.box.hidden{display:none}
tr.filter-hidden{display:none !important}
.legend{display:flex;gap:18px;margin-top:14px;font-size:13px;flex-wrap:wrap}
.legend-item{display:flex;align-items:center;gap:6px}
.legend-color{width:18px;height:14px;border:2px solid;border-radius:2px}
table{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}
th,td{padding:7px 10px;text-align:left;border-bottom:1px solid #eef0f4;white-space:nowrap}
th{background:#f8f9fb;font-weight:600;position:sticky;top:0;z-index:5;overflow:visible}
.table-wrap{overflow-x:visible;overflow-y:visible;-webkit-overflow-scrolling:touch;margin-top:8px}
td.text-cell{white-space:nowrap;max-width:200px;overflow:hidden;text-overflow:ellipsis}
tr:hover{background:#f8f9fb}
tr.row-fail{background:rgba(231,76,60,.04)}
.badge{display:inline-block;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:600}
.badge-pass{background:#d4f5e9;color:#00875a}
.badge-fail{background:#ffe0e0;color:#c0392b}
.badge-method{background:#eef0f4;color:#555}
.detail-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.detail-card{background:#f8f9fb;border-radius:10px;padding:14px 18px}
.detail-card h4{font-size:14px;margin-bottom:8px;color:#333}
.detail-card ul{margin-left:18px;font-size:13px}
.detail-card li{margin-bottom:3px;color:#555}
.bar-chart{display:flex;align-items:flex-end;gap:6px;height:120px;margin-top:12px;padding-bottom:24px;border-bottom:2px solid #ddd;position:relative}
.bar-col{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%}
.bar-col .bar{width:80%;border-radius:4px 4px 0 0;min-height:2px}
.bar-col .label{font-size:11px;margin-top:4px;color:#666}
.bar-col .val{font-size:11px;font-weight:600;margin-bottom:2px}
a{color:#667eea;text-decoration:none}
a:hover{text-decoration:underline}
.collapsible-header{cursor:pointer;background:#f8f9fb;padding:10px 16px;border-radius:8px;display:flex;justify-content:space-between;align-items:center;font-weight:600;font-size:15px;user-select:none}
.collapsible-header:hover{background:#eef0f4}
.collapsible-header .arrow{transition:transform .2s;display:inline-block;width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;border-top:6px solid #555}
.collapsible-header.collapsed .arrow{transform:rotate(-90deg)}
.collapsible-content{margin-top:10px}
.collapsible-content.collapsed{display:none}
.bad-val{color:#e74c3c;font-weight:700}
th[title]{cursor:help;text-decoration:underline dotted #999}
.pagination{display:flex;gap:6px;align-items:center;justify-content:center;margin-top:10px;font-size:13px}
.pagination button{padding:4px 12px;border:1px solid #ddd;border-radius:6px;background:#fff;cursor:pointer;transition:all .15s}
.pagination button:hover{background:#667eea;color:#fff;border-color:#667eea}
.pagination button:disabled{opacity:.4;cursor:not-allowed}
.pagination .page-info{padding:0 8px;color:#666}
.th-help{display:inline-flex;align-items:center;justify-content:center;width:14px;height:14px;margin-left:4px;border-radius:50%;background:#bbb;color:#fff;font-size:10px;font-weight:700;cursor:help;vertical-align:middle;position:relative}
.th-help:hover{background:#667eea}
.th-help .tip{display:none}
.th-tip-floating{position:fixed;z-index:99999;background:#333;color:#fff;padding:6px 10px;border-radius:6px;font-size:12px;font-weight:400;white-space:normal;width:190px;pointer-events:none;line-height:1.4;text-align:center;box-shadow:0 4px 12px rgba(0,0,0,.2)}
.th-tip-floating::after{content:'';position:absolute;top:100%;left:50%;transform:translateX(-50%);border:5px solid transparent;border-top-color:#333}
.pair-popup{position:fixed;z-index:1000;display:none;top:50%;left:50%;transform:translate(-50%,-50%);background:rgba(255,255,255,.96);border:1px solid #ccc;border-radius:10px;box-shadow:0 8px 30px rgba(0,0,0,.3);padding:14px;max-width:680px;backdrop-filter:blur(4px)}
#unmatched-popup{max-width:320px}
.pair-popup.show{display:block}
.pair-popup .popup-title{font-size:13px;font-weight:600;margin-bottom:8px;color:#333}
.pair-popup .popup-imgs{display:flex;gap:12px}
.pair-popup .popup-panel{flex:1;min-width:0}
.pair-popup .popup-panel h4{font-size:12px;margin-bottom:4px;color:#666;text-align:center}
.popup-img-wrap{position:relative;display:inline-block;width:100%;border:1px solid #ddd;border-radius:4px;overflow:hidden}
.popup-img-wrap img{display:block;width:100%;height:auto}
.popup-box{position:absolute;border:3px dashed #2980b9;border-radius:2px;pointer-events:none;display:none}
.popup-box.pass{border-color:#00b894}
.popup-box.fail{border-color:#e74c3c}
tr.row-active{background:#eef0ff!important;outline:2px solid #667eea;outline-offset:-2px;cursor:pointer}
.popup-close{position:absolute;top:8px;right:10px;width:24px;height:24px;border:none;border-radius:50%;background:#eee;color:#666;font-size:16px;cursor:pointer;line-height:1;display:flex;align-items:center;justify-content:center}
.popup-close:hover{background:#ddd;color:#333}
#unf-popup,#unh-popup{max-width:350px}
.anno-line{position:absolute;pointer-events:none;z-index:5}
.anno-line.h-dash{border-top:1.5px dashed #2980b9;height:0}
.anno-line.v-dash{border-left:1.5px dashed #2980b9;width:0}
.anno-line.green.h-dash{border-top-color:#27ae60}
.anno-line.green.v-dash{border-left-color:#27ae60}
.anno-panel{position:absolute;top:4px;left:4px;z-index:7;background:rgba(0,0,0,.72);border-radius:5px;padding:5px 7px;pointer-events:none;font-size:10px;line-height:1.6}
.anno-item{display:flex;gap:5px;align-items:center}
.anno-key{font-weight:700;min-width:20px}
.anno-val{color:#fff;font-family:monospace}
.popup-box-other{position:absolute;border:2px dashed #8e44ad;border-radius:2px;pointer-events:none;display:none;z-index:4}
.popup-box-parent{position:absolute;border:2px dashed #e67e22;border-radius:2px;pointer-events:none;display:none;z-index:4}
.depth-label{position:absolute;pointer-events:none;z-index:9;font-size:10px;font-weight:700;color:#fff;padding:1px 5px;border-radius:3px;white-space:nowrap;line-height:1.4}
.depth-label.parent-lbl{background:rgba(230,126,18,.9)}
.depth-label.child-lbl{background:rgba(0,0,0,.78)}
.color-swatch{display:inline-block;width:16px;height:16px;border-radius:3px;border:1px solid #ccc;vertical-align:middle;margin-right:4px}
.color-val{font-family:'Consolas','Monaco',monospace;font-size:11px;color:#555;vertical-align:middle;margin-right:6px}
.badge-list{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.badge-list .badge{max-width:240px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sub-section-title{font-size:14px;margin:16px 0 8px;font-weight:600;color:#333}
.dual-bar{display:flex;flex-direction:column;gap:3px;min-width:120px}
.dual-bar-f{height:10px;border-radius:3px;background:#00b894;min-width:2px}
.dual-bar-h{height:10px;border-radius:3px;background:#3498db;min-width:2px}
.metric-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;margin:8px 0}
.metric-item{background:#f8f9fb;border-radius:8px;padding:10px 14px}
.metric-item span{display:block;font-size:12px;color:#888;margin-bottom:4px}
.metric-item b{font-size:14px;color:#333}
.dist-legend{display:flex;gap:16px;font-size:12px;color:#666;margin-bottom:6px}
.dist-legend .dot{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:middle}
.detail-layout{display:flex;gap:12px;align-items:flex-start}
.detail-table-area{flex:1;min-width:0}
.detail-panel{position:sticky;top:10px;width:520px;flex-shrink:0;border:1px solid #ddd;border-radius:8px;background:#fff;overflow:hidden;align-self:flex-start}
.detail-panel-header{padding:10px 14px;background:#f5f6fa;border-bottom:1px solid #e0e0e0;font-weight:600}
.detail-panel-body{padding:14px;max-height:calc(100vh - 80px);overflow-y:auto}
.detail-pair{display:flex;gap:8px}
.detail-side{flex:1;border:1px solid #eee;border-radius:6px;padding:8px;font-size:12px}
.detail-side h5{margin:0 0 6px;font-size:11px;color:#888;text-transform:uppercase}
.detail-block{margin-bottom:12px}
.detail-block-title{font-size:11px;font-weight:700;color:#666;text-transform:uppercase;letter-spacing:.5px;margin:0 0 6px;padding-bottom:4px;border-bottom:1px solid #eee}
.detail-pair-basic{display:flex;gap:8px}
.detail-pair-basic .detail-side{flex:1}
.detail-reasons{display:flex;flex-wrap:wrap;gap:6px}
.detail-reasons .reason-badge{display:inline-flex;align-items:center;padding:3px 10px;border-radius:12px;font-size:11px;font-weight:600}
.detail-reasons .reason-pass{background:#dcfce7;color:#16a34a}
.detail-reasons .reason-fail{background:#fee2e2;color:#dc2626}
.detail-reasons .reason-info{background:#dbeafe;color:#2563eb}
.detail-row{display:flex;align-items:center;gap:6px;padding:2px 0;border-bottom:1px solid #f5f5f5;white-space:nowrap}
.detail-row .detail-label{min-width:56px;font-weight:600;color:#555;flex-shrink:0}
.detail-row .detail-value{flex:1;text-align:left;overflow:hidden;text-overflow:ellipsis}
.detail-diff .detail-row .detail-value:last-child{color:#555}
.detail-diff .detail-row .detail-value.detail-ok{color:#16a34a}
.detail-diff .detail-row .detail-value.detail-fail{color:#dc2626}
.detail-diff .detail-row .detail-value.detail-skip{color:#ea580c}
.detail-diff .detail-row:has(>.detail-value:nth-child(4)) .detail-value:nth-child(2),
.detail-diff .detail-row:has(>.detail-value:nth-child(4)) .detail-value:nth-child(3){flex:0 0 140px;text-align:left}
.detail-diff .detail-row:has(>.detail-value:nth-child(4)) .detail-value:nth-child(4){flex:1 1 auto;text-align:right;font-weight:600}
.detail-row:last-child{border-bottom:none}
.detail-label{color:#888;flex-shrink:0;white-space:nowrap}
.detail-value{font-weight:500;text-align:right;flex:1;word-break:break-all}
.detail-diff{margin-top:10px;padding:8px;background:#f8f9fa;border-radius:6px;font-size:12px}
.detail-diff-row{display:flex;justify-content:space-between;padding:2px 0}
.unmatched-section{display:flex;gap:12px;margin-top:16px}
.unmatched-side{flex:1}
.unmatched-side h4{margin:0 0 6px;font-size:13px}
.unmatched-side table{font-size:12px}
.thumb-cell{width:80px;height:60px;padding:2px}
.thumb-preview{width:76px;height:56px;border:1px solid #ddd;border-radius:3px;overflow:hidden;background-repeat:no-repeat;background-color:#f5f5f5}
.vis-product-scroll{display:flex;gap:16px;overflow-x:auto;padding-bottom:8px;margin-top:12px}
.vis-product-item{flex-shrink:0;width:300px}
.vis-product-item h4{font-size:13px;margin:0 0 6px}
.vis-product-item img{display:block;width:100%;height:auto}
.vis-product-item p{margin:4px 0 0}
.vis-product-desc{font-size:13px;color:#666;margin-top:8px}
.align-compare-info{background:#f0f4f8;border-left:4px solid #2980b9;padding:10px 14px;margin:12px 0;font-size:13px;border-radius:0 4px 4px 0}
.align-compare-info.fail{border-color:#c0392b;background:#fdf2f2}
.align-compare-grid{display:flex;justify-content:center;gap:10px;margin-top:10px;flex-wrap:wrap}
.align-compare-grid.align-grid-3{display:flex;justify-content:center;gap:10px;flex-wrap:wrap}
.align-cell{background:#fafafa;border:1px solid #e0e0e0;border-radius:4px;padding:6px;display:flex;flex-direction:column;align-items:center;width:fit-content;max-width:100%}
.align-cell h4{font-size:12px;margin:0 0 4px;color:#333;text-align:center;width:100%}
.align-cell img{display:block;max-width:240px;height:auto;border:1px solid #ddd;border-radius:3px;cursor:zoom-in}
.align-cell p{font-size:10px;color:#888;margin:4px 0 0;text-align:center;width:100%}
.align-cell .badge{display:inline-block;font-size:11px;padding:2px 6px;border-radius:3px;margin-left:6px;vertical-align:middle}
.align-cell .badge.red{background:#fdecea;color:#c0392b}
.align-cell .badge.green{background:#eafaf1;color:#27ae60}
@media(max-width:768px){.align-compare-grid,.align-compare-grid.align-grid-3{flex-direction:column;align-items:center}}
"""

# Tab 切换壳 CSS
_TAB_CSS = """
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:#f0f2f5;color:#1a1a2e}
.tab-bar{display:flex;gap:0;background:#fff;padding:0 20px;border-bottom:2px solid #eef0f4;position:sticky;top:0;z-index:10}
.tab{padding:12px 28px;border:none;background:none;cursor:pointer;font-size:15px;font-weight:600;color:#636e72;border-bottom:3px solid transparent;transition:all .15s}
.tab:hover{color:#667eea}
.tab.active{color:#667eea;border-bottom-color:#667eea}
.tab-content{display:none;width:100%;height:calc(100vh - 49px);overflow:hidden}
.tab-content.active{display:block}
.tab-content iframe{width:100%;height:100%;border:none}
"""

# Tab 切换 JS
_TAB_JS = """
function switchTab(name,btn){
document.querySelectorAll('.tab').forEach(function(t){t.classList.remove('active');});
document.querySelectorAll('.tab-content').forEach(function(c){c.classList.remove('active');});
btn.classList.add('active');
document.getElementById('tab-'+name).classList.add('active');
}
"""

# ============================================================
# 两级 Tab 切换（布局分析 / 元素分析）CSS + JS
# ============================================================
_MAIN_TAB_CSS = """
*{margin:0;padding:0;box-sizing:border-box}
.app-layout{display:flex;height:100vh;overflow:hidden}
/* 侧边栏（一级导航） */
.sidebar{width:200px;background:#fff;display:flex;flex-direction:column;flex-shrink:0;box-shadow:2px 0 8px rgba(0,0,0,0.06);border-right:1px solid #eef0f3;padding-top:0}
.main-tab{padding:16px 22px;font-size:15px;font-weight:600;color:#6b7280;border:none;background:transparent;cursor:pointer;text-align:left;transition:all .25s cubic-bezier(.4,0,.2,1);border-left:3px solid transparent;letter-spacing:.5px}
.main-tab:hover{color:#2563eb;background:#f0f7ff}
.main-tab.active{color:#2563eb;background:#e8f0fe;border-left-color:#2563eb}
/* 右侧区域 */
.main-area{flex:1;display:flex;flex-direction:column;overflow:hidden}
/* 页面分段器 */
.page-bar{display:flex;gap:4px;padding:8px 12px;background:#fff;border-bottom:2px solid #c7d2fe;flex-shrink:0;overflow-x:auto;scrollbar-width:thin;position:relative;align-items:center;min-height:56px}
.page-bar::-webkit-scrollbar{height:4px}
.page-bar::-webkit-scrollbar-thumb{background:#c0c4cc;border-radius:2px}
.page-tab{padding:7px 18px;font-size:13px;font-weight:600;color:#6b7280;border:none;border-radius:6px;background:transparent;cursor:pointer;transition:all .25s;white-space:nowrap;flex-shrink:0;position:relative;z-index:1}
.page-tab:hover{color:#667eea;background:#f0f3ff}
.page-tab.active{color:#fff;font-weight:700;background:linear-gradient(135deg,#667eea,#764ba2);box-shadow:0 2px 6px rgba(102,126,234,.3)}
/* 二级分段器 */
.sub-tab-bar{display:flex;padding:6px 16px;background:#fff;border-bottom:1px solid #e8eaf0;flex-shrink:0;align-items:center}
.seg-control{display:flex;gap:2px;padding:3px;border-radius:8px;background:#f5f5f5;position:relative}
.sub-tab{padding:5px 14px;font-size:13px;font-weight:600;color:#6b7280;border:none;border-radius:6px;background:transparent;cursor:pointer;transition:all .25s;display:flex;align-items:center;gap:5px;letter-spacing:.3px;position:relative;z-index:1}
.sub-tab:hover{color:#667eea}
.sub-tab.active{color:#fff;font-weight:700;background:linear-gradient(135deg,#667eea,#764ba2);box-shadow:0 1px 4px rgba(102,126,234,.3)}
.sub-tab-score{font-size:14px;font-weight:700;background:linear-gradient(135deg,#667eea,#764ba2);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
.sub-tab.active .sub-tab-score{-webkit-text-fill-color:#fff}
/* 滑动指示器 */
.seg-indicator{position:absolute;background:#fff;border-radius:6px;box-shadow:0 1px 4px rgba(0,0,0,0.12);transition:left .3s cubic-bezier(.4,0,.2,1),width .3s cubic-bezier(.4,0,.2,1);z-index:0;pointer-events:none}
.page-bar .seg-indicator{display:none}
.seg-control .seg-indicator{display:none}
/* 内容区 */
.main-tab-content{display:none;flex:1;overflow:hidden}
.main-tab-content.active{display:flex;flex-direction:column}
.sub-tab-content{display:none;flex:1;overflow:hidden}
.sub-tab-content.active{display:block}
.sub-tab-content iframe{width:100%;height:100%;border:none}
.main-tab-content>iframe{width:100%;height:100%;border:none}
/* 视图树悬浮按钮 */
.vt-fab{position:fixed;bottom:24px;right:24px;z-index:9000;display:flex;align-items:center;gap:6px;padding:10px 18px;border:none;border-radius:28px;background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;font-size:14px;font-weight:600;cursor:pointer;box-shadow:0 4px 16px rgba(102,126,234,.4);transition:all .25s}
.vt-fab:hover{transform:translateY(-2px);box-shadow:0 6px 20px rgba(102,126,234,.5)}
.vt-fab svg{width:18px;height:18px;flex-shrink:0}
/* 视图树弹窗 */
.vt-overlay{position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.5);display:none;align-items:center;justify-content:center}
.vt-overlay.active{display:flex}
.vt-modal{width:90vw;height:85vh;background:#fff;border-radius:12px;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 8px 32px rgba(0,0,0,.2)}
.vt-header{display:flex;align-items:center;justify-content:space-between;padding:12px 20px;background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;flex-shrink:0}
.vt-title{font-size:15px;font-weight:600}
.vt-close{width:28px;height:28px;border:none;border-radius:50%;background:rgba(255,255,255,.2);color:#fff;font-size:16px;cursor:pointer;display:flex;align-items:center;justify-content:center;transition:background .2s}
.vt-close:hover{background:rgba(255,255,255,.35)}
.vt-body{flex:1;display:flex;flex-direction:row;overflow:hidden}
.vt-img-col{flex:1;display:flex;flex-direction:column;overflow:hidden;border-right:1px solid #e8eaf0}
.vt-img-wrap{flex:1;overflow:auto;position:relative;background:#f9f9f9;display:flex;align-items:flex-start;justify-content:center}
.vt-img-wrap img{max-width:100%;max-height:100%;object-fit:contain;cursor:crosshair;user-select:none;-webkit-user-drag:none}
.vt-box-overlay{position:absolute;border:2px solid #2563eb;background:rgba(37,99,235,.12);pointer-events:none;z-index:5}
.vt-box-overlay.harmony{border-color:#00b894;background:rgba(0,184,148,.12)}
.vt-tree-col{flex:1;display:flex;flex-direction:column;overflow:hidden;border-right:1px solid #e8eaf0}
.vt-tree-col:last-child{border-right:none}
.vt-search{flex-shrink:0;padding:6px 8px;border-bottom:1px solid #e8eaf0;display:flex;gap:6px;align-items:center}
.vt-search input{flex:1;padding:5px 10px;border:1px solid #d0d5dd;border-radius:6px;font-size:12px;outline:none}
.vt-search input:focus{border-color:#667eea}
.vt-search button{padding:4px 10px;border:1px solid #d0d5dd;border-radius:6px;background:#fff;font-size:12px;cursor:pointer;color:#555}
.vt-search button:hover{background:#f0f3ff}
.vt-tree{flex:1;min-height:0;overflow:auto;font-size:12px;line-height:1.7;padding:4px 8px;font-family:inherit}
.vt-node{cursor:pointer;border-radius:4px;padding:1px 4px;transition:background .15s;white-space:nowrap}
.vt-node:hover{background:#eef1ff}
.vt-node.selected{background:#d0d8ff;border:1px solid #667eea}
.vt-node.match{background:#fff3cd}
.vt-node.dim{opacity:.35}
.vt-attrs{flex:1;min-height:0;overflow:auto;border-top:1px solid #e8eaf0;background:#fafbfc;padding:6px 10px;font-size:11px;line-height:1.5}
.vt-attrs-title{font-weight:700;color:#5a67d8;margin-bottom:6px;padding-bottom:4px;border-bottom:1px solid #e8eaf0;font-size:10px;text-transform:uppercase;letter-spacing:.5px}
.vt-attrs-row{display:flex;gap:6px;align-items:flex-start;padding:2px 0;border-bottom:1px solid #f0f0f4}
.vt-attrs-row:last-child{border-bottom:none}
.vt-attrs-key{color:#718096;flex-shrink:0;width:110px;text-align:right;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.vt-attrs-val{color:#2d3748;flex:1;min-width:0;word-break:break-all;font-family:'Consolas','Monaco',monospace;font-size:10px;line-height:1.5}
.vt-toggle{display:inline-block;width:14px;text-align:center;color:#999;user-select:none;flex-shrink:0}
.vt-node-label{color:#333}
.vt-node-type{color:#888;font-size:11px}
.vt-node-text{color:#667eea;font-size:11px;margin-left:4px}
.vt-node-coords{color:#aaa;font-size:10px;margin-left:4px}
.vt-node-norm{color:#bbb;font-size:9px;opacity:.7}
.vt-children{margin-left:16px}
.vt-children.collapsed{display:none}
.vt-empty{padding:20px;text-align:center;color:#999;font-size:13px}
"""

_MAIN_TAB_JS = """
let _navigating=false;
function moveIndicator(container){
  if(!container) return;
  const indicator=container.querySelector('.seg-indicator');
  if(!indicator) return;
  const active=container.querySelector('.page-tab.active, .sub-tab.active');
  if(!active) return;
  indicator.style.left=active.offsetLeft+'px';
  indicator.style.width=active.offsetWidth+'px';
}
function switchMainTab(id,btn){
  document.querySelectorAll('.main-tab').forEach(b=>b.classList.remove('active'));
  document.querySelectorAll('.main-tab-content').forEach(c=>c.classList.remove('active'));
  btn.classList.add('active');
  document.getElementById('main-'+id).classList.add('active');
  updateHash();
}
function switchSubTab(id,btn){
  const parent=btn.closest('.main-tab-content');
  parent.querySelectorAll('.sub-tab,.range-btn').forEach(b=>b.classList.remove('active'));
  parent.querySelectorAll('.sub-tab-content').forEach(c=>c.classList.remove('active'));
  btn.classList.add('active');
  // 同步浮动面板按钮高亮
  const rangeBtn=parent.querySelector('.range-btn[data-range="'+id+'"]');
  if(rangeBtn) rangeBtn.classList.add('active');
  parent.querySelector('#sub-'+id).classList.add('active');
  moveIndicator(btn.closest('.seg-control'));
  // 通过 postMessage 通知子报告同步对比范围按钮高亮（兼容 file:// 协议）
  const iframe=parent.querySelector('#sub-'+id+' iframe');
  if(iframe&&iframe.contentWindow){
    try{iframe.contentWindow.postMessage({type:'syncRange',range:id},'*');}catch(e){}
    // 延迟重发一次，确保 iframe JS 已就绪
    setTimeout(function(){
      try{if(iframe.contentWindow){iframe.contentWindow.postMessage({type:'syncRange',range:id},'*');}}catch(e){}
    },150);
  }
}
function switchRange(id,btn){
  // 查找或构造一个按钮元素传给 switchSubTab
  var layout=document.getElementById('main-layout');
  if(!layout) return;
  var rangeBtn=layout.querySelector('.range-btn[data-range="'+id+'"]');
  if(!rangeBtn){
    rangeBtn=document.createElement('button');
    rangeBtn.className='range-btn';
    rangeBtn.dataset.range=id;
    layout.appendChild(rangeBtn);
  }
  switchSubTab(id,rangeBtn);
}
window.addEventListener('message',function(e){
  if(e.data&&e.data.type==='switchRange'&&e.data.range){
    switchRange(e.data.range,null);
  }
});
function switchPage(pageId,btn){
  document.querySelectorAll('.page-tab').forEach(b=>b.classList.remove('active'));
  if(!btn){
    btn=document.querySelector('.page-tab[data-page="'+pageId+'"]');
  }
  if(btn) btn.classList.add('active');
  const data=PAGE_DATA[pageId];
  const setSrc=(id,src)=>{const el=document.getElementById(id);if(el&&src){el.src=src;}};
  setSrc('iframe-original',data.iframes&&data.iframes.original);
  setSrc('iframe-denoised',data.iframes&&data.iframes.denoised);
  setSrc('iframe-leaf',data.iframes&&data.iframes.leaf);
  setSrc('iframe-visual',data.iframes&&data.iframes.visual);
  moveIndicator(document.querySelector('.page-bar'));
  const fab=document.querySelector('.vt-fab');
  if(fab) fab.style.display=(pageId==='overview')?'none':'';
  updateHash();
}
function updateHash(){
  if(_navigating) return;
  const pageTab=document.querySelector('.page-tab.active');
  const mainTab=document.querySelector('.main-tab.active');
  if(!pageTab||!mainTab) return;
  let hash=pageTab.dataset.page;
  if(mainTab.dataset.tab==='visual'){
    hash+='-visual';
  }
  if(location.hash!='#'+hash){
    history.replaceState(null,'','#'+hash);
  }
}
function navigateFromHash(){
  const hash=location.hash.slice(1);
  if(!hash) return;
  _navigating=true;
  let pageId=hash;
  let isVisual=false;
  if(hash.endsWith('-visual')){
    pageId=hash.slice(0,-7);
    isVisual=true;
  }
  const pageTab=document.querySelector('.page-tab[data-page="'+pageId+'"]');
  if(pageTab) switchPage(pageId,pageTab);
  const mainTabBtn=isVisual
    ? document.querySelector('.main-tab[data-tab="visual"]')
    : document.querySelector('.main-tab[data-tab="layout"]');
  if(mainTabBtn) switchMainTab(isVisual?'visual':'layout',mainTabBtn);
  _navigating=false;
}
window.addEventListener('load',function(){
  moveIndicator(document.querySelector('.page-bar'));
  document.querySelectorAll('.seg-control').forEach(moveIndicator);
  navigateFromHash();
  const fab=document.querySelector('.vt-fab');
  if(fab){
    const activePage=document.querySelector('.page-tab.active');
    if(activePage&&activePage.dataset.page==='overview') fab.style.display='none';
  }
});
window.addEventListener('hashchange',navigateFromHash);
window.addEventListener('resize',function(){
  moveIndicator(document.querySelector('.page-bar'));
  document.querySelectorAll('.seg-control').forEach(moveIndicator);
});
/* ============ 视图树 ============ */
let _vtData=null;
let _vtNodeMap={figma:[],harmony:[]};

function openTreeModal(){
  const pageTab=document.querySelector('.page-tab.active');
  if(!pageTab){return;}
  const pageId=pageTab.dataset.page;
  if(pageId==='overview'){return;}
  const activeSub=document.querySelector('#main-layout .sub-tab-content.active');
  let modeKey='original';
  if(activeSub){
    if(activeSub.id==='sub-denoised')modeKey='denoised';
    else if(activeSub.id==='sub-leaf')modeKey='leaf';
  }
  const data=PAGE_DATA[pageId];
  if(!data){alert('页面数据不存在');return;}
  const N=pageId.replace('page-','');
  const td=TREE_DATA&&TREE_DATA[pageId];
  if(!td||!td[modeKey]){alert('该模式下无视图树数据');return;}
  _vtData=td[modeKey];
  const figmaImg='visual/figma_normalized.png';
  const harmonyImg='visual/harmony_normalized.png';
  const modeLabels={original:'原始树',denoised:'过滤树',leaf:'纯叶子'};
  const titleEl=document.getElementById('vt-title');
  if(titleEl){titleEl.textContent='视图树 - '+data.label+' ['+modeLabels[modeKey]+']';}
  const fImg=document.getElementById('vt-figma-img');
  if(fImg){fImg.src=figmaImg;}
  const hImg=document.getElementById('vt-harmony-img');
  if(hImg){hImg.src=harmonyImg;}
  _vtNodeMap={figma:[],harmony:[]};
  renderVtTree('figma',_vtData.figmaTree);
  renderVtTree('harmony',_vtData.harmonyTree);
  clearVtBox('figma');clearVtBox('harmony');
  const overlay=document.getElementById('vt-overlay');
  if(overlay){overlay.classList.add('active');}
}
function closeTreeModal(){
  document.getElementById('vt-overlay').classList.remove('active');
}
function renderVtTree(side,tree){
  const container=document.getElementById('vt-tree-'+side);
  container.innerHTML='';
  if(!tree){container.innerHTML='<div class="vt-empty">无数据</div>';return;}
  _vtNodeMap[side]=[];
  container.appendChild(buildVtNode(tree,side,0));
}
function buildVtNode(node,side,depth){
  const idx=_vtNodeMap[side].length;
  _vtNodeMap[side].push(node);
  const hasChildren=node.children&&node.children.length>0;
  const div=document.createElement('div');
  div.className='vt-node';
  div.dataset.idx=idx;
  div.dataset.side=side;
  let toggle='';
  if(hasChildren){
    toggle='<span class="vt-toggle" onclick="toggleVtNode(this,event)">'+(depth<2?'▼':'▶')+'</span>';
  }else{
    toggle='<span class="vt-toggle">&nbsp;</span>';
  }
  let html=toggle;
  if(node.type&&node.type!==node.name)html+='<span class="vt-node-type">['+escVt(node.type)+']</span>';
  html+='<span class="vt-node-label">'+escVt(node.name||node.type||'')+'</span>';
  if(node.text)html+='<span class="vt-node-text">"'+escVt(truncateVt(node.text,20))+'"</span>';
  html+='<span class="vt-node-coords">'+(node.px!=null?node.px:'?')+','+(node.py!=null?node.py:'?')+' '+(node.pw!=null?node.pw:'?')+'×'+(node.ph!=null?node.ph:'?')+' <span class="vt-node-norm">'+(node.nw?(node.nw*100).toFixed(0)+'%':'?')+'×'+(node.nh?(node.nh*100).toFixed(0)+'%':'?')+'</span></span>';
  div.innerHTML=html;
  div.onclick=function(e){if(e.target.classList.contains('vt-toggle'))return;e.stopPropagation();onVtNodeClick(idx,side);};
  if(hasChildren){
    const childWrap=document.createElement('div');
    childWrap.className='vt-children'+(depth>=2?' collapsed':'');
    for(const c of node.children){
      childWrap.appendChild(buildVtNode(c,side,depth+1));
    }
    div.appendChild(childWrap);
  }
  return div;
}
function toggleVtNode(toggle,e){
  e.stopPropagation();
  const childWrap=toggle.parentElement.querySelector('.vt-children');
  if(!childWrap)return;
  const collapsed=childWrap.classList.toggle('collapsed');
  toggle.textContent=collapsed?'▶':'▼';
}
function onVtNodeClick(idx,side){
  document.querySelectorAll('#vt-tree-'+side+' .vt-node.selected').forEach(n=>n.classList.remove('selected'));
  const node=_vtNodeMap[side][idx];
  if(!node)return;
  const el=document.querySelector('#vt-tree-'+side+' .vt-node[data-idx="'+idx+'"]');
  if(el)el.classList.add('selected');
  drawVtBox(side,node.nx,node.ny,node.nw,node.nh);
  showVtAttrs(side,node);
}
function showVtAttrs(side,node){
  const c=document.getElementById('vt-attrs-'+side);
  if(!c||!node)return;
  let html='<div class="vt-attrs-title">节点属性</div>';
  if(node.props){
    for(const[k,v]of Object.entries(node.props)){
      let val=v;
      if(v!==null&&typeof v==='object')val=JSON.stringify(v);
      html+='<div class="vt-attrs-row"><span class="vt-attrs-key">'+escVt(k)+'</span><span class="vt-attrs-val">'+escVt(val)+'</span></div>';
    }
  }
  c.innerHTML=html;
}
function escVt(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function drawVtBox(side,nx,ny,nw,nh){
  const wrap=document.getElementById('vt-img-wrap-'+side);
  const img=document.getElementById('vt-'+side+'-img');
  let box=wrap.querySelector('.vt-box-overlay');
  if(!box){box=document.createElement('div');box.className='vt-box-overlay'+(side==='harmony'?' harmony':'');wrap.appendChild(box);}
  if(!nw||!nh){box.style.display='none';return;}
  if(!img.complete||!img.naturalWidth){box.style.display='none';return;}
  const iw=img.clientWidth,ih=img.clientHeight;
  if(!iw||!ih){box.style.display='none';return;}
  box.style.display='block';
  box.style.left=(img.offsetLeft+nx*iw)+'px';
  box.style.top=(img.offsetTop+ny*ih)+'px';
  box.style.width=(nw*iw)+'px';
  box.style.height=(nh*ih)+'px';
}
function clearVtBox(side){
  const box=document.getElementById('vt-img-wrap-'+side).querySelector('.vt-box-overlay');
  if(box)box.style.display='none';
}
function onVtImageClick(e,side){
  const img=e.currentTarget;
  const rect=img.getBoundingClientRect();
  const cx=(e.clientX-rect.left)/rect.width;
  const cy=(e.clientY-rect.top)/rect.height;
  const tree=side==='figma'?_vtData.figmaTree:_vtData.harmonyTree;
  const result=findDeepestVtNode(tree,cx,cy);
  if(!result)return;
  const idx=_vtNodeMap[side].indexOf(result.node);
  if(idx<0)return;
  expandVtToNode(side,idx);
  document.querySelectorAll('#vt-tree-'+side+' .vt-node.selected').forEach(n=>n.classList.remove('selected'));
  const el=document.querySelector('#vt-tree-'+side+' .vt-node[data-idx="'+idx+'"]');
  if(el){el.classList.add('selected');el.scrollIntoView({behavior:'smooth',block:'center'});}
  drawVtBox(side,result.node.nx,result.node.ny,result.node.nw,result.node.nh);
  showVtAttrs(side,result.node);
}
function findDeepestVtNode(tree,cx,cy){
  let best=null;
  function dfs(node){
    if(node.nx==null||node.nw==null||!node.nw)return;
    if(cx>=node.nx&&cx<=node.nx+node.nw&&cy>=node.ny&&cy<=node.ny+node.nh){
      if(!best||node.nw*node.nh<best.nw*best.nh)best=node;
    }
    if(node.children)for(const c of node.children)dfs(c);
  }
  dfs(tree);
  return best?{node:best}:null;
}
function expandVtToNode(side,targetIdx){
  const container=document.getElementById('vt-tree-'+side);
  const target=container.querySelector('.vt-node[data-idx="'+targetIdx+'"]');
  if(!target)return;
  let el=target.parentElement;
  while(el&&el!==container){
    if(el.classList.contains('vt-children')&&el.classList.contains('collapsed')){
      el.classList.remove('collapsed');
      const toggle=el.parentElement.querySelector('.vt-toggle');
      if(toggle)toggle.textContent='▼';
    }
    el=el.parentElement;
  }
}
function searchVtTree(side){
  const input=document.getElementById('vt-search-'+side);
  const kw=input.value.trim().toLowerCase();
  const container=document.getElementById('vt-tree-'+side);
  if(!kw)return;
  let firstMatch=null;
  container.querySelectorAll('.vt-node').forEach(el=>{
    if(firstMatch)return;
    const idx=parseInt(el.dataset.idx);
    const node=_vtNodeMap[side]&&_vtNodeMap[side][idx];
    if(!node)return;
    const name=(node.name||'').toLowerCase();
    const type=(node.type||'').toLowerCase();
    const text=(node.text||'').toLowerCase();
    if(name.includes(kw)||type.includes(kw)||text.includes(kw)){
      firstMatch=el;
    }
  });
  if(firstMatch){
    expandVtToNode(side,parseInt(firstMatch.dataset.idx));
    firstMatch.scrollIntoView({behavior:'smooth',block:'center'});
    onVtNodeClick(parseInt(firstMatch.dataset.idx),side);
  }
}
function escVt(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function truncateVt(s,n){s=String(s);return s.length>n?s.slice(0,n)+'…':s;}
"""


def _dim_color(score):
    """根据得分返回颜色（绿/橙/红）。"""
    if score >= 80:
        return "#00b894"
    if score >= 70:
        return "#f39c12"
    return "#e74c3c"


def _score_color(score):
    """根据得分返回评级颜色（对应 scorer.grade 边界）。"""
    if score >= 90:
        return "#16a34a"  # 优秀 绿
    if score >= 80:
        return "#2563eb"  # 良好 蓝
    if score >= 70:
        return "#ea580c"  # 一般 橙
    return "#dc2626"      # 待改进 红


def _grade_stars(score):
    """根据得分返回星级 HTML（★★★★☆ 格式）。"""
    if score >= 90:
        filled = 5
    elif score >= 80:
        filled = 4
    elif score >= 70:
        filled = 3
    else:
        filled = 2
    return "&#9733;" * filled + "<span class='star-empty'>" + "&#9733;" * (5 - filled) + "</span>"


def _formula_box(title, formula, substitution, score, extra=None, box_id=None):
    """生成评分公式计算框（紧凑行内样式）。

    Args:
        box_id: 若提供，则在外层 div 加 id 与 data-formula 属性，便于切换模式时 JS 动态更新内容。
    """
    col = _score_color(score)
    id_attr = f" id='{_esc(box_id)}' data-formula='{_esc(formula)}'" if box_id else ""
    parts = [
        f"<div{id_attr} style='flex:1;min-width:200px;background:#f8f9fa;border:1px solid #e0e0e0;border-radius:6px;padding:8px 12px'>",
        f"<div style='font-size:12px;font-weight:600;color:#333;margin-bottom:4px'>{_esc(title)}</div>",
        f"<div style='font-size:11px;color:#555;line-height:1.6'>",
        f"<span style='color:#888'>公式：</span><code style='font-size:11px'>{_esc(formula)}</code><br>",
        f"<span style='color:#888'>代入：</span><code style='font-size:11px'>{_esc(substitution)}</code><br>",
        f"<span style='color:#888'>结果：</span><b style='color:{col};font-size:13px'>{score:.1f}</b>",
    ]
    if extra:
        parts.append(f"<br><span style='color:#888'>说明：</span><span style='font-size:10px'>{_esc(extra)}</span>")
    parts.append("</div></div>")
    return "".join(parts)


def _radar_svg(d):
    """生成六维度雷达图 SVG。"""
    keys = ["S1", "S2", "S3", "S4", "S5", "S6"]
    cx, cy, R = 175, 168, 112
    n = len(keys)
    angles = [-math.pi / 2 + i * (2 * math.pi / n) for i in range(n)]
    levels = [20, 40, 60, 80, 100]

    def pt(a, radius):
        return (cx + radius * math.cos(a), cy + radius * math.sin(a))

    P = ["<svg viewBox='-60 0 470 336' class='radar-svg' xmlns='http://www.w3.org/2000/svg'>"]
    for lv in levels:
        pts = []
        for a in angles:
            x, y = pt(a, R * lv / 100)
            pts.append(f"{x:.1f},{y:.1f}")
        P.append(f"<polygon points='{' '.join(pts)}' fill='none' stroke='#e6e8ec' stroke-width='1'/>")
    for lv in levels:
        x, y = pt(angles[0], R * lv / 100)
        P.append(f"<text x='{x + 4:.1f}' y='{y - 3:.1f}' font-size='9' fill='#b2bec3'>{lv}</text>")
    for a in angles:
        x, y = pt(a, R)
        P.append(f"<line x1='{cx}' y1='{cy}' x2='{x:.1f}' y2='{y:.1f}' stroke='#dcdce6' stroke-width='1'/>")
    data_pts = []
    for i, k in enumerate(keys):
        v = d[k]["score"]
        x, y = pt(angles[i], R * v / 100)
        data_pts.append(f"{x:.1f},{y:.1f}")
    P.append(f"<polygon points='{' '.join(data_pts)}' fill='rgba(102,126,234,.22)' stroke='#667eea' stroke-width='2' stroke-linejoin='round'/>")
    for i, k in enumerate(keys):
        v = d[k]["score"]
        x, y = pt(angles[i], R * v / 100)
        P.append(f"<circle cx='{x:.1f}' cy='{y:.1f}' r='4' fill='{_dim_color(v)}' stroke='#fff' stroke-width='1.5'/>")
    for i, k in enumerate(keys):
        v = d[k]["score"]
        lx, ly = pt(angles[i], R + 30)
        if abs(lx - cx) < 6:
            anchor = "middle"
        elif lx > cx:
            anchor = "start"
        else:
            anchor = "end"
        P.append(f"<text x='{lx:.1f}' y='{ly:.1f}' text-anchor='{anchor}' font-size='12' fill='#2d3436' font-weight='700'>{k} {DIM_NAMES[k]}</text>")
        P.append(f"<text x='{lx:.1f}' y='{ly + 15:.1f}' text-anchor='{anchor}' font-size='12' fill='{_dim_color(v)}' font-weight='700'>{v:.1f}</text>")
    P.append("</svg>")
    return "".join(P)


# ============================================================
# 单页 HTML 对比报告
# ============================================================

def write_html_report(r, out_dir, suffix="", figma_dir=None, harmony_dir=None):
    N = r["N"]
    path = out_dir / f"report{suffix}.html"
    d = r["dims"]
    ref_alpha = r.get("ref_alpha_first", False)
    # 三流程数据：默认模式作为顶层，其他模式数据序列化进前端 JS
    modes_data = r.get("modes", {})
    default_mode = r.get("default_mode", "original_aligned")
    default_eval_keys = modes_data.get(default_mode, {}).get("eval_keys", ("ox", "oy", "ow", "oh"))
    pairs = _build_pair_list(r["leaf_pairs"], r["container_pairs"], r.get("rw_f", 1), r.get("rh_f", 1), eval_keys=default_eval_keys)
    all_f, all_h = _build_all_nodes(r.get("fnodes", []), r.get("hnodes", []), r["leaf_pairs"], r["container_pairs"])
    figma_img = _rel_img(_resolve_asset(figma_dir, N, ".png"), out_dir)
    harmony_img = _rel_img(_resolve_asset(harmony_dir, N, ".jpeg"), out_dir)
    # 坐标归一化图片（与坐标归一化使用相同根节点区域，用于布局分析弹框展示）
    ref_norm_path = out_dir / "visual" / "figma_normalized.png"
    cand_norm_path = out_dir / "visual" / "harmony_normalized.png"
    ref_norm_img = _rel_img(ref_norm_path, out_dir) if ref_norm_path.exists() else figma_img
    cand_norm_img = _rel_img(cand_norm_path, out_dir) if cand_norm_path.exists() else harmony_img

    # ---- 三流程：构建前端 JSON 数据 ----
    # 每个模式的 dims/total/grade/eval_keys/n_pairs，以及 align 信息
    # dims 详情字段（公式框需要展示的标量字段，排除大数组）
    _DIM_DETAIL_KEYS = {
        "S1": ["score", "total", "pass", "mean_iou", "max_dev"],
        "S2": ["score", "f_count", "h_count", "matched", "fuzzy_count",
               "missing", "extra"],
        "S3": ["score", "non_text_score", "text_score",
               "color_items", "color_pass", "op_items", "op_pass",
               "cr_items", "cr_pass",
               "fs_items", "fs_pass", "fc_items", "fc_pass",
               "fw_items", "fw_pass", "tr_items", "tr_pass"],
        "S4": ["score", "maxf", "maxh", "depth_sim", "level_cos", "parent_pres",
               "checked", "preserved"],
        "S5": ["score", "ftot", "htot", "fc", "hc"],
        "S6": ["score", "nf", "nh"],
    }
    modes_json_obj = {}
    for mk, mv in modes_data.items():
        md = mv.get("dims", {})
        dims_detail = {}
        for k, keys in _DIM_DETAIL_KEYS.items():
            src = md.get(k, {})
            dims_detail[k] = {kk: src.get(kk) for kk in keys}
        modes_json_obj[mk] = {
            "dims": {k: md.get(k, {}).get("score", 0) for k in ["S1", "S2", "S3", "S4", "S5", "S6"]},
            "dims_detail": dims_detail,
            "total": mv.get("total", 0),
            "grade": mv.get("grade", ""),
            "eval_keys": list(mv.get("eval_keys", ("ox", "oy", "ow", "oh"))),
            "n_pairs": mv.get("n_pairs", 0),
        }
    modes_json = json.dumps(modes_json_obj, ensure_ascii=False)

    # ---- 构建样式映射（通过 seq 关联 pairs 与 S3 的 text_details / non_text_details）----
    # 先于 mode_pairs_data 构建，以便计算 fail_reasons
    s3 = d["S3"]
    td = s3.get("text_details", [])
    nd = s3.get("non_text_details", [])
    text_style_map = {}
    for t in td:
        fn, hn = t.get("fn"), t.get("hn")
        if fn and hn:
            key = (fn.get("seq"), hn.get("seq"))
            tstyle = {}
            if t.get("fontSize"):
                tstyle["fontSize"] = t["fontSize"]
            if t.get("fontColor"):
                tstyle["fontColor"] = t["fontColor"]
            if t.get("fontWeight"):
                tstyle["fontWeight"] = t["fontWeight"]
            if t.get("truncation"):
                tstyle["truncation"] = t["truncation"]
            text_style_map[key] = tstyle
    non_text_style_map = {}
    for nt in nd:
        fn, hn = nt.get("fn"), nt.get("hn")
        if fn and hn:
            key = (fn.get("seq"), hn.get("seq"))
            ntstyle = {}
            if nt.get("color"):
                ntstyle["color"] = nt["color"]
            if nt.get("cornerRadius"):
                ntstyle["cornerRadius"] = nt["cornerRadius"]
            if nt.get("opacity"):
                ntstyle["opacity"] = nt["opacity"]
            non_text_style_map[key] = ntstyle

    # ---- 每个模式的配对明细数据（切换模式时联动更新表格/弹窗/详情面板）----
    # 修正模式(aligned)和诊断模式(original_aligned)共享同一份配对（来自 aligned 配对），
    # 仅 eval_keys 不同；基准模式(original_raw)用独立配对。
    # 这里按 modes_data 中各模式的 leaf_pairs/container_pairs 构建，并用各自 eval_keys 算偏差/坐标。
    mode_pairs_data = {}
    for mode_key, mode_cfg in modes_data.items():
        eval_keys = mode_cfg.get("eval_keys", ("ox", "oy", "ow", "oh"))
        # 从 modes_data 取该模式的配对（不是顶层 r["leaf_pairs"]）
        mlp = mode_cfg.get("leaf_pairs", [])
        mcp = mode_cfg.get("container_pairs", [])
        mpairs = _build_pair_list(mlp, mcp, r.get("rw_f", 1), r.get("rh_f", 1), eval_keys=eval_keys)
        kx, ky, kw, kh = eval_keys
        mode_pairs_data[mode_key] = []
        for p in mpairs:
            fn, hn = p["fn"], p["hn"]
            f_wpx = fn.get("w") or 0
            f_hpx = fn.get("h") or 0
            h_wpx = hn.get("w") or 0
            h_hpx = hn.get("h") or 0
            # 计算不合格原因
            fail_reasons = []
            info_reasons = []
            # 交互组件文本配对（TextArea/TextInput/TextField 的 placeholder）：
            # 位置/尺寸不参与判定，显示蓝色 info badge 说明原因
            is_interactive_text = p["is_text"] and hn.get("type") in ("TextArea", "TextInput", "TextField")
            if is_interactive_text:
                info_reasons.append("交互组件文本配对，位置/尺寸不参与判定")
            elif not p["ok"]:
                # 位置不合格
                if (p["dx"] is not None and p["dx"] > POS_TOL) or (p["dy"] is not None and p["dy"] > POS_TOL):
                    fail_reasons.append("位置不合格")
                # 尺寸不合格
                if not p["is_text"]:
                    if (p["dw"] is not None and p["dw"] > SIZE_TOL) or (p["dh"] is not None and p["dh"] > SIZE_TOL):
                        fail_reasons.append("尺寸不合格")
                elif p["dh"] is not None and p["dh"] > SIZE_TOL:
                    fail_reasons.append("尺寸不合格")
            # 样式不合格（从 style map 检查）
            f_seq = fn.get("seq")
            h_seq = hn.get("seq")
            style_key = (f_seq, h_seq)
            ts = text_style_map.get(style_key, {})
            nts = non_text_style_map.get(style_key, {})
            style_fail = False
            # 文本样式
            for dim_name in ("fontSize", "fontColor", "fontWeight"):
                sd = ts.get(dim_name)
                if sd and sd.get("ok") is False:
                    style_fail = True
            # 非文本样式（ok=None 表示跳过，如鸿蒙端 Image 的背景色/圆角，不计入不合格）
            for dim_name in ("color", "cornerRadius", "opacity"):
                sd = nts.get(dim_name)
                if sd and sd.get("ok") is False:
                    style_fail = True
            if style_fail:
                fail_reasons.append("样式不合格")
            # 交互组件文本配对（TextArea/TextInput/TextField 的 placeholder）：
            # 位置/尺寸不参与判定，但样式仍参与；其余配对综合位置/尺寸/样式判定合格
            mode_pairs_data[mode_key].append({
                "idx": p["idx"],
                "ok": p["ok"] and not style_fail,
                "iou": round(p["iou"], 3),
                "dx": round(p["dx"], 6) if p["dx"] is not None else None,
                "dy": round(p["dy"], 6) if p["dy"] is not None else None,
                "dw": round(p["dw"], 6) if p["dw"] is not None else None,
                "dh": round(p["dh"], 6) if p["dh"] is not None else None,
                "dx_px": round(p["dx_px"], 1) if p.get("dx_px") is not None else None,
                "dy_px": round(p["dy_px"], 1) if p.get("dy_px") is not None else None,
                "dw_px": round(p["dw_px"], 1) if p.get("dw_px") is not None else None,
                "dh_px": round(p["dh_px"], 1) if p.get("dh_px") is not None else None,
                "is_text": p["is_text"],
                "f_label": _node_display_label(fn),
                "h_label": _node_display_label(hn),
                "f_type": fn.get("type", "-"),
                "h_type": hn.get("type", "-"),
                "f_size_str": f"{f_wpx:.0f}×{f_hpx:.0f}",
                "h_size_str": f"{h_wpx:.0f}×{h_hpx:.0f}",
                "text_ratio": p.get("ratio"),
                "fail_reasons": fail_reasons,
                "info_reasons": info_reasons,
                # 评测坐标（用于画框，随模式切换）— 乘 100 转百分比，与 _pair_data_attrs 一致
                "fx": fn.get(kx) * 100 if fn.get(kx) is not None else None,
                "fy": fn.get(ky) * 100 if fn.get(ky) is not None else None,
                "fw": fn.get(kw) * 100 if fn.get(kw) is not None else None,
                "fh": fn.get(kh) * 100 if fn.get(kh) is not None else None,
                "hx": hn.get(kx) * 100 if hn.get(kx) is not None else None,
                "hy": hn.get(ky) * 100 if hn.get(ky) is not None else None,
                "hw": hn.get(kw) * 100 if hn.get(kw) is not None else None,
                "hh": hn.get(kh) * 100 if hn.get(kh) is not None else None,
                # showDetail 需要的额外字段
                "f_text": fn.get("text") or "",
                "h_text": hn.get("text") or "",
                "f_wpx": f_wpx,
                "f_hpx": f_hpx,
                "h_wpx": h_wpx,
                "h_hpx": h_hpx,
                "f_xpx": fn.get("x") or 0,
                "f_ypx": fn.get("y") or 0,
                "h_xpx": hn.get("x") or 0,
                "h_ypx": hn.get("y") or 0,
                "f_nx": fn.get("nx"),
                "f_ny": fn.get("ny"),
                "h_nx": hn.get("nx"),
                "h_ny": hn.get("ny"),
            })
    mode_pairs_json = json.dumps(mode_pairs_data, ensure_ascii=False)

    # ---- 每个模式的未配对节点数据（切换模式时联动重绘 missing-f/missing-h 框）----
    mode_unf_data = {}
    mode_unh_data = {}
    for mode_key, mode_cfg in modes_data.items():
        eval_keys = mode_cfg.get("eval_keys", ("ox", "oy", "ow", "oh"))
        kx, ky, kw, kh = eval_keys
        unf_list = mode_cfg.get("unf", [])
        unh_list = mode_cfg.get("unh", [])
        mode_unf_data[mode_key] = []
        for n in unf_list:
            bx = n.get(kx)
            by = n.get(ky)
            bw = n.get(kw)
            bh = n.get(kh)
            if bx is not None and bw is not None and bw > 0 and bh is not None and bh > 0:
                mode_unf_data[mode_key].append({
                    "bx": bx * 100, "by": by * 100, "bw": bw * 100, "bh": bh * 100,
                })
        mode_unh_data[mode_key] = []
        for n in unh_list:
            bx = n.get(kx)
            by = n.get(ky)
            bw = n.get(kw)
            bh = n.get(kh)
            if bx is not None and bw is not None and bw > 0 and bh is not None and bh > 0:
                mode_unh_data[mode_key].append({
                    "bx": bx * 100, "by": by * 100, "bw": bw * 100, "bh": bh * 100,
                })
    mode_unf_json = json.dumps(mode_unf_data, ensure_ascii=False)
    mode_unh_json = json.dumps(mode_unh_data, ensure_ascii=False)

    # 对齐信息
    align_rounds = r.get("align_rounds", 0)
    align_converged = r.get("align_converged", False)
    align_dx = r.get("align_dx", 0.0)
    align_dy = r.get("align_dy", 0.0)
    n_anchor = r.get("n_anchor", 0)
    residual = r.get("align_residual", 0.0)
    align_failed = r.get("align_failed", False)
    align_rounds_detail = r.get("align_rounds_detail", [])
    align_info_obj = {
        "rounds": align_rounds,
        "converged": align_converged,
        "dx": align_dx,
        "dy": align_dy,
        "n_anchor": n_anchor,
        "residual": residual,
        "failed": align_failed,
        "rounds_detail": align_rounds_detail,
        # 像素换算
        "dx_px": align_dx * r.get("rw_f", 1),
        "dy_px": align_dy * r.get("rh_f", 1),
    }
    align_info_json = json.dumps(align_info_obj, ensure_ascii=False)

    # 每个模式对应的鸿蒙图路径
    mode_img_map = {
        "aligned": "visual/alignment_comparison_post.png",
        "original_aligned": "visual/harmony_normalized.png",
        "original_raw": "visual/harmony_normalized.png",
    }
    # 每个模式对应的匹配结果图
    mode_match_img = {
        "aligned": ("visual/match_result_ref_aligned.png", "visual/match_result_cand_aligned.png"),
        "original_aligned": ("visual/match_result_ref_original.png", "visual/match_result_cand_original.png"),
        "original_raw": ("visual/match_result_ref_baseline.png", "visual/match_result_cand_baseline.png"),
    }
    # Figma 图始终用归一化图
    figma_norm_img_path = "visual/figma_normalized.png"

    H = []
    H.append("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>")
    H.append(f"<meta name='viewport' content='width=device-width,initial-scale=1'>")
    H.append(f"<title>Report {N} - {_esc(r['fname'])}</title>")
    H.append(f"<style>{_HTML_CSS}</style></head><body>")

    # ---- 三流程数据嵌入 ----
    H.append(f"<script>"
             f"const FIDELITY_MODES_DATA={modes_json};"
             f"const FIDELITY_MODE_PAIRS={mode_pairs_json};"
             f"const FIDELITY_MODE_UNF={mode_unf_json};"
             f"const FIDELITY_MODE_UNH={mode_unh_json};"
             f"const FIDELITY_DEFAULT_MODE={json.dumps(default_mode)};"
             f"const FIDELITY_ALIGN_INFO={align_info_json};"
             f"const FIDELITY_MODE_IMG_MAP={json.dumps(mode_img_map)};"
             f"const FIDELITY_MODE_MATCH_IMG={json.dumps(mode_match_img)};"
             f"const FIDELITY_FIGMA_IMG={json.dumps(figma_norm_img_path)};"
             f"</script>")

    H.append("<section><h2>1. 维度得分</h2>")
    # ---- 模式切换器与对齐信息已移至右下角浮动面板 ----
    H.append("<div class='dim-layout'>")
    H.append("<div class='dim-left'><div class='dim-grid'>")
    for k in ["S1", "S2", "S3", "S4", "S5", "S6"]:
        sc = d[k]["score"]
        col = _dim_color(sc)
        H.append(f"<div class='dim-card' id='dim-card-{k}' style='border-left-color:{col}'>"
                 f"<div class='label'>{k} {DIM_NAMES[k]}（权重{int(r['weights'][k]*100)}%）</div>"
                 f"<div class='value'>{sc:.1f}</div>"
                 f"<div class='bar'><div class='bar-fill' style='width:{sc:.0f}%;background:{col}'></div></div>"
                 f"</div>")
    H.append("</div></div>")
    H.append(f"<div class='dim-right'>{_radar_svg(d)}"
             "<div class='radar-cap'>六维度雷达图（满分 100，越接近外圈越好）</div></div>")
    H.append("</div></section>")

    H.append("<section><h2>2. 组件配对可视化</h2>")
    H.append("<div class='controls'>"
             "<button onclick='filterBoxes(\"pass\",this)'>仅合格</button>"
             "<button onclick='filterBoxes(\"fail\",this)'>仅不合格</button>"
             "<button onclick='filterBoxes(\"text\",this)'>仅文本匹配</button>"
             "<button onclick='filterBoxes(\"spatial\",this)'>仅空间匹配</button>"
             "<button onclick='filterBoxes(\"missing-f\",this)'>Figma特有</button>"
             "<button onclick='filterBoxes(\"missing-h\",this)'>鸿蒙特有</button>"
             "<button onclick='toggleLines(this)'>显示连线</button>"
             "</div>")
    unf = r["unf"]
    unh = r["unh"]
    H.append("<div class='image-compare'>")
    H.append("<svg class='pair-svg' id='pair-svg' xmlns='http://www.w3.org/2000/svg'></svg>")
    # 模块 2 图片：Figma 始终用 figma_normalized.png，鸿蒙随模式切换
    default_harmony_img_for_mode = mode_img_map.get(default_mode, cand_norm_img)
    for side, img_src, label in [("figma", figma_norm_img_path if ref_norm_path.exists() else figma_img, "Figma 设计稿"), ("harmony", default_harmony_img_for_mode, "鸿蒙 实现端")]:
        H.append(f"<div class='image-panel'><h3>{label}</h3><div class='image-wrap' id='{side}-img'>")
        H.append(f"<img id='compare-img-{side}' src='{img_src}' alt='{label}'>")
        # 配对框由前端 JS 动态绘制（renderBoxes 函数），随模式切换更新坐标/合格状态
        H.append("</div></div>")
    H.append("</div>")
    H.append("<div class='legend'>"
             "<div class='legend-item'><div class='legend-color' style='border-color:#00b894'></div>合格（位置尺寸在容差内）</div>"
             "<div class='legend-item'><div class='legend-color' style='border-color:#e74c3c'></div>不合格（位置或尺寸超出容差）</div>"
             "<div class='legend-item'><div class='legend-color' style='border-style:solid;border-color:#555'></div>文本匹配</div>"
             "<div class='legend-item'><div class='legend-color' style='border-style:dashed;border-color:#555'></div>空间匹配（无文本，按位置重叠度配对）</div>"
             "<div class='legend-item'><div class='legend-color' style='border-color:#e67e22;border-style:dotted'></div>Figma有/鸿蒙缺失</div>"
             "<div class='legend-item'><div class='legend-color' style='border-color:#9b59b6;border-style:dotted'></div>鸿蒙有/Figma没有</div>"
             "</div>")
    H.append("<script>"
             "function filterBoxes(f,btn){"
             "if(btn.classList.contains('active')){btn.classList.remove('active');document.querySelectorAll('.box').forEach(function(b){b.classList.add('hidden');});drawPairLines();return;}"
             "document.querySelectorAll('.controls button').forEach(function(b){if(b!==btn&&b.textContent.indexOf('连线')===-1)b.classList.remove('active');});btn.classList.add('active');"
             "document.querySelectorAll('.box').forEach(function(b){"
             "var cat=b.dataset.cat||'',ok=b.dataset.ok==='1',m=b.dataset.method||'';"
             "var show=(f==='pass'&&cat==='matched'&&ok)"
             "||(f==='fail'&&cat==='matched'&&!ok)"
             "||(f==='text'&&m.startsWith('文本'))"
             "||(f==='spatial'&&cat==='matched'&&!m.startsWith('文本'))"
             "||(f==='missing-f'&&cat==='missing-f')"
             "||(f==='missing-h'&&cat==='missing-h');"
             "b.classList.toggle('hidden',!show);});"
             "drawPairLines();}"
             "function renderBoxes(mode){"
             "var modePairs=FIDELITY_MODE_PAIRS[mode]||[];"
             "var modeUnf=FIDELITY_MODE_UNF[mode]||[];"
             "var modeUnh=FIDELITY_MODE_UNH[mode]||[];"
             "var fImg=document.getElementById('figma-img');"
             "var hImg=document.getElementById('harmony-img');"
             "if(!fImg||!hImg)return;"
             "fImg.querySelectorAll('.box').forEach(function(b){b.remove();});"
             "hImg.querySelectorAll('.box').forEach(function(b){b.remove();});"
             "modePairs.forEach(function(p){"
             "if(p.fx!=null){"
             "var fb=document.createElement('div');"
             "fb.className='box '+(p.ok?'pass':'fail')+' '+(p.is_text?'text-match':'spatial-match')+' hidden';"
             "fb.setAttribute('data-idx',p.idx);"
             "fb.setAttribute('data-cat','matched');"
             "fb.setAttribute('data-ok',p.ok?'1':'0');"
             "fb.setAttribute('data-method',p.is_text?'文本':'空间');"
             "fb.style.left=p.fx.toFixed(6)+'%';"
             "fb.style.top=p.fy.toFixed(6)+'%';"
             "fb.style.width=p.fw.toFixed(6)+'%';"
             "fb.style.height=p.fh.toFixed(6)+'%';"
             "fb.innerHTML='<span class=\"box-num\">'+p.idx+'</span>';"
             "fImg.appendChild(fb);}"
             "if(p.hx!=null){"
             "var hb=document.createElement('div');"
             "hb.className='box '+(p.ok?'pass':'fail')+' '+(p.is_text?'text-match':'spatial-match')+' hidden';"
             "hb.setAttribute('data-idx',p.idx);"
             "hb.setAttribute('data-cat','matched');"
             "hb.setAttribute('data-ok',p.ok?'1':'0');"
             "hb.setAttribute('data-method',p.is_text?'文本':'空间');"
             "hb.style.left=p.hx.toFixed(6)+'%';"
             "hb.style.top=p.hy.toFixed(6)+'%';"
             "hb.style.width=p.hw.toFixed(6)+'%';"
             "hb.style.height=p.hh.toFixed(6)+'%';"
             "hb.innerHTML='<span class=\"box-num\">'+p.idx+'</span>';"
             "hImg.appendChild(hb);}});"
             "modeUnf.forEach(function(n,i){"
             "var fb=document.createElement('div');"
             "fb.className='box missing-f hidden';"
             "fb.setAttribute('data-cat','missing-f');"
             "fb.style.left=n.bx.toFixed(6)+'%';"
             "fb.style.top=n.by.toFixed(6)+'%';"
             "fb.style.width=n.bw.toFixed(6)+'%';"
             "fb.style.height=n.bh.toFixed(6)+'%';"
             "fb.innerHTML='<span class=\"box-num\">F'+(i+1)+'</span>';"
             "fImg.appendChild(fb);});"
             "modeUnh.forEach(function(n,i){"
             "var hb=document.createElement('div');"
             "hb.className='box missing-h hidden';"
             "hb.setAttribute('data-cat','missing-h');"
             "hb.style.left=n.bx.toFixed(6)+'%';"
             "hb.style.top=n.by.toFixed(6)+'%';"
             "hb.style.width=n.bw.toFixed(6)+'%';"
             "hb.style.height=n.bh.toFixed(6)+'%';"
             "hb.innerHTML='<span class=\"box-num\">H'+(i+1)+'</span>';"
             "hImg.appendChild(hb);});"
             "if(typeof drawPairLines==='function'){drawPairLines();}}"
             "</script>")
    H.append("<script>"
             "document.querySelectorAll('.box').forEach(function(b){b.classList.add('hidden');});"
             "var linesVisible=false;"
             "var svg0=document.getElementById('pair-svg');if(svg0){svg0.style.display='none';}"
             "function toggleLines(btn){"
             "linesVisible=!linesVisible;"
             "var svg=document.getElementById('pair-svg');"
             "if(svg){svg.style.display=linesVisible?'block':'none';}"
             "if(btn){btn.classList.toggle('active');}}"
             "function drawPairLines(){"
             "var svg=document.getElementById('pair-svg');"
             "if(!svg)return;"
             "svg.innerHTML='';"
             "var compare=document.querySelector('.image-compare');"
             "if(!compare)return;"
             "var rect=compare.getBoundingClientRect();"
             "svg.setAttribute('viewBox','0 0 '+rect.width+' '+rect.height);"
             "var fImg=document.getElementById('figma-img');"
             "var hImg=document.getElementById('harmony-img');"
             "if(!fImg||!hImg)return;"
             "var fRect=fImg.getBoundingClientRect();"
             "var hRect=hImg.getBoundingClientRect();"
             "var fBoxes=fImg.querySelectorAll('.box[data-idx]');"
             "fBoxes.forEach(function(fb){"
             "var idx=fb.dataset.idx;"
             "if(!idx)return;"
             "if(fb.classList.contains('hidden'))return;"
             "var hb=hImg.querySelector('.box[data-idx=\"'+idx+'\"]');"
             "if(!hb)return;"
             "if(hb.classList.contains('hidden'))return;"
             "var fbRect=fb.getBoundingClientRect();"
             "var hbRect=hb.getBoundingClientRect();"
             "var x1=fbRect.right-rect.left;"
             "var y1=fbRect.top-rect.top+fbRect.height/2;"
             "var x2=hbRect.left-rect.left;"
             "var y2=hbRect.top-rect.top+hbRect.height/2;"
             "var isPass=fb.classList.contains('pass');"
             "var cls='pair-line '+(isPass?'pass':'fail');"
             "var mx=(x1+x2)/2;"
             "var path=document.createElementNS('http://www.w3.org/2000/svg','path');"
             "path.setAttribute('d','M'+x1+','+y1+' C'+mx+','+y1+' '+mx+','+y2+' '+x2+','+y2);"
             "path.setAttribute('class',cls);"
             "path.setAttribute('data-idx',idx);"
             "var hit=document.createElementNS('http://www.w3.org/2000/svg','path');"
             "hit.setAttribute('d',path.getAttribute('d'));"
             "hit.setAttribute('stroke','transparent');"
             "hit.setAttribute('stroke-width','12');"
             "hit.setAttribute('fill','none');"
             "hit.style.cursor='pointer';"
             "hit.addEventListener('mouseenter',function(){"
             "path.classList.add('highlight');"
             "fb.classList.add('highlight');"
             "hb.classList.add('highlight');});"
             "hit.addEventListener('mouseleave',function(){"
             "path.classList.remove('highlight');"
             "fb.classList.remove('highlight');"
             "hb.classList.remove('highlight');});"
             "svg.appendChild(path);"
             "svg.appendChild(hit);});}"
             "if(document.readyState==='loading'){"
             "document.addEventListener('DOMContentLoaded',drawPairLines);"
             "}else{drawPairLines();}"
             "window.addEventListener('resize',function(){clearTimeout(window._redrawTimer);window._redrawTimer=setTimeout(drawPairLines,200);});"
             "</script>")
    H.append("</section>")

    # ---- 构建文本相似度映射（来自 S2 text_pairs）----
    s2 = d["S2"]
    tp = s2.get("text_pairs", [])
    text_ratio_map = {}
    for p in tp:
        fn, hn = p.get("fn"), p.get("hn")
        if fn and hn:
            text_ratio_map[(fn.get("seq"), hn.get("seq"))] = p.get("ratio", 0.0)

    H.append("<section>")
    H.append(f"<div class='collapsible-header' onclick='toggleSection(this)'>"
             f"<span>3. 组件配对明细（共 <span id='pair-count'>{len(pairs)}</span> 对）</span>"
             f"<span class='arrow'></span></div>")
    H.append("<div class='collapsible-content'>")
    H.append("<div class='detail-layout'>")
    # 左侧：统一组件表
    H.append("<div class='detail-table-area'>")
    H.append("<table id='pair-table'><thead><tr>"
             "<th>#</th><th>类型</th><th>Figma组件</th><th>鸿蒙组件</th>"
             "<th>偏移(dx,dy)<span class='th-help'>?<span class='tip'>位置偏差（归一化），≤"
             f"{POS_TOL} 为合格；括号内为设计稿像素近似值</span></span></th>"
             "<th>尺寸差(Δw,Δh)<span class='th-help'>?<span class='tip'>宽高偏差（归一化），≤"
             f"{SIZE_TOL} 为合格（文本对Δw显示—）；括号内为设计稿像素近似值</span></span></th>"
             "<th>IoU<span class='th-help'>?<span class='tip'>交并比：两端节点位置重叠度，越高越相似</span></span></th>"
             "<th class='th-filter' data-filter='qual'>合格 <span class='th-filter-arrow'>▼</span><span class='th-help'>?<span class='tip'>位置Δx,Δy≤0.015且尺寸Δw,Δh≤0.02为合格；文本对跳过Δw。不合格细分：位置/尺寸/样式</span></span></th></tr></thead><tbody>")
    for p in pairs:
        dw_disp = "—" if p["is_text"] else f"{p['dw']:.4f}"
        dx_cls = " class='bad-val'" if p["dx"] is not None and p["dx"] > POS_TOL else ""
        dy_cls = " class='bad-val'" if p["dy"] is not None and p["dy"] > POS_TOL else ""
        dw_cls = " class='bad-val'" if (not p["is_text"] and p["dw"] is not None and p["dw"] > SIZE_TOL) else ""
        dh_cls = " class='bad-val'" if p["dh"] is not None and p["dh"] > SIZE_TOL else ""
        # data-* 属性用 _pair_data_attrs 统一生成（基于 eval_keys）
        fn, hn = p["fn"], p["hn"]
        # 计算不合格原因（用于 badge 细分显示与筛选）
        fail_reasons = []
        info_reasons = []
        is_interactive_text = p["is_text"] and hn.get("type") in ("TextArea", "TextInput", "TextField")
        if is_interactive_text:
            info_reasons.append("交互组件文本配对，位置/尺寸不参与判定")
        elif not p["ok"]:
            if (p["dx"] is not None and p["dx"] > POS_TOL) or (p["dy"] is not None and p["dy"] > POS_TOL):
                fail_reasons.append("位置不合格")
            size_fail = False
            if not p["is_text"] and p["dw"] is not None and p["dw"] > SIZE_TOL:
                size_fail = True
            if p["dh"] is not None and p["dh"] > SIZE_TOL:
                size_fail = True
            if size_fail:
                fail_reasons.append("尺寸不合格")
        _f_seq = fn.get("seq")
        _h_seq = hn.get("seq")
        _style_key = (_f_seq, _h_seq)
        _ts = text_style_map.get(_style_key, {})
        _nts = non_text_style_map.get(_style_key, {})
        _style_fail = False
        for _dim in ("fontSize", "fontColor", "fontWeight"):
            _d = _ts.get(_dim)
            if _d and _d.get("ok") is False:
                _style_fail = True
        for _dim in ("color", "cornerRadius", "opacity"):
            _d = _nts.get(_dim)
            if _d and _d.get("ok") is False:
                _style_fail = True
        if _style_fail:
            fail_reasons.append("样式不合格")
        # 交互组件文本配对（TextArea/TextInput/TextField 的 placeholder）：
        # 位置/尺寸不参与判定，但样式仍参与；其余配对综合位置/尺寸/样式判定合格
        row_ok = p["ok"] and not _style_fail
        data_attrs = _pair_data_attrs(fn, hn, p["idx"], row_ok, p["iou"], eval_keys=default_eval_keys)
        # 对齐后坐标（始终用 nx/ny，用于对照）
        fnx = f"{fn['nx']*100:.6f}" if fn.get("nx") is not None else ""
        fny = f"{fn['ny']*100:.6f}" if fn.get("ny") is not None else ""
        fnw = f"{fn['nw']*100:.6f}" if fn.get("nw") is not None else ""
        fnh = f"{fn['nh']*100:.6f}" if fn.get("nh") is not None else ""
        hnx = f"{hn['nx']*100:.6f}" if hn.get("nx") is not None else ""
        hny = f"{hn['ny']*100:.6f}" if hn.get("ny") is not None else ""
        hnw = f"{hn['nw']*100:.6f}" if hn.get("nw") is not None else ""
        hnh = f"{hn['nh']*100:.6f}" if hn.get("nh") is not None else ""
        # 原始像素尺寸
        f_wpx = fn.get("w") or 0
        f_hpx = fn.get("h") or 0
        h_wpx = hn.get("w") or 0
        h_hpx = hn.get("h") or 0
        # 像素坐标
        f_xpx = fn.get("x") or 0
        f_ypx = fn.get("y") or 0
        h_xpx = hn.get("x") or 0
        h_ypx = hn.get("y") or 0
        f_type = fn.get("type", "-")
        h_type = hn.get("type", "-")
        f_text = fn.get("text", "") or ""
        h_text = hn.get("text", "") or ""
        f_label = _node_display_label(fn)
        h_label = _node_display_label(hn)
        f_size_str = f"{f_wpx:.0f}×{f_hpx:.0f}"
        h_size_str = f"{h_wpx:.0f}×{h_hpx:.0f}"
        # 文本相似度
        key = (fn.get("seq"), hn.get("seq"))
        ratio = text_ratio_map.get(key)
        ratio_str = f"{ratio:.6f}" if ratio is not None else ""
        # 样式 JSON（供详情面板读取）
        ts_json = _esc(json.dumps(text_style_map.get(key, {}), ensure_ascii=False))
        nts_json = _esc(json.dumps(non_text_style_map.get(key, {}), ensure_ascii=False))
        dx_disp = f"{p['dx']:.4f}" if p['dx'] is not None else "—"
        dy_disp = f"{p['dy']:.4f}" if p['dy'] is not None else "—"
        dy_px_disp = f"{p['dy_px']:.1f}" if p.get('dy_px') is not None else ""
        dx_px_disp = f"{p['dx_px']:.1f}" if p.get('dx_px') is not None else ""
        dw_px_disp = f"{p['dw_px']:.1f}" if p.get('dw_px') is not None else ""
        dh_px_disp = f"{p['dh_px']:.1f}" if p.get('dh_px') is not None else ""
        dw_val = f"{p['dw']:.6f}" if p.get('dw') is not None else ""
        dh_val = f"{p['dh']:.6f}" if p.get('dh') is not None else ""
        dx_val = f"{p['dx']:.6f}" if p.get('dx') is not None else ""
        dy_val = f"{p['dy']:.6f}" if p.get('dy') is not None else ""
        H.append(f"<tr class='{'row-fail' if not row_ok else ''}' "
                 f"{data_attrs} "
                 f"data-fail-reasons='{';'.join(fail_reasons)}' "
                 f"data-info-reasons='{';'.join(info_reasons)}' "
                 f"data-ftype='{_esc(f_type)}' data-htype='{_esc(h_type)}' "
                 f"data-ftext='{_esc(f_text)}' data-htext='{_esc(h_text)}' "
                 f"data-flabel='{_esc(f_label)}' data-hlabel='{_esc(h_label)}' "
                 f"data-hdebugline='{_esc(hn.get('debugLine', ''))}' "
                 f"data-fwpx='{f_wpx:.0f}' data-fhpx='{f_hpx:.0f}' "
                 f"data-hwpx='{h_wpx:.0f}' data-hhpx='{h_hpx:.0f}' "
                 f"data-fxpx='{f_xpx:.0f}' data-fypx='{f_ypx:.0f}' "
                 f"data-hxpx='{h_xpx:.0f}' data-hypx='{h_ypx:.0f}' "
                 f"data-dx='{dx_val}' data-dy='{dy_val}' "
                 f"data-dw='{dw_val}' "
                 f"data-dh='{dh_val}' "
                 f"data-istext='{1 if p['is_text'] else 0}' "
                 f"data-textratio='{ratio_str}' "
                 f"data-method='{_esc(p['method'])}' "
                 f"data-tstyle='{ts_json}' data-ntstyle='{nts_json}'>"
                 f"<td>{p['idx']}</td>"
                 f"<td>{_esc(f_type)}</td>"
                 f"<td class='text-cell'>{_esc(f_label)} {f_size_str}</td>"
                 f"<td class='text-cell'>{_esc(h_label)} {h_size_str}</td>"
                 f"<td><span{dx_cls}>{dx_disp}</span>, <span{dy_cls}>{dy_disp}</span>"
                 f" <span style='font-size:11px;color:#999'>({dx_px_disp},{dy_px_disp}px)</span></td>"
                 f"<td><span{dw_cls}>{dw_disp}</span>, <span{dh_cls}>{p['dh']:.4f}</span>"
                 f" <span style='font-size:11px;color:#999'>({dw_px_disp},{dh_px_disp}px)</span></td>"
                 f"<td>{p['iou']:.3f}</td>"
                 f"<td><span class='badge {'badge-pass' if row_ok else 'badge-fail'}'>"
                 f"{'✓合格' if row_ok else '✗' + '/'.join(fail_reasons or ['不合格'])}</span></td></tr>")
    H.append("</tbody></table>")
    H.append("<div class='pagination' id='pair-table-pagination'></div>")

    # ---- 未匹配节点专区 ----
    H.append("<div class='unmatched-section'>")
    # 左栏：Figma特有
    H.append("<div class='unmatched-side'>")
    H.append(f"<h4>Figma 特有节点（共 {len(unf)} 个）</h4>")
    if unf:
        H.append("<table id='unf-mini-table'><thead><tr>"
                 "<th>#</th><th>类型</th><th>标签</th><th>尺寸</th>"
                 "</tr></thead><tbody>")
        for j, n in enumerate(unf):
            bx, by, bw, bh = _box_pct(n)
            n_type = n.get("type", "-")
            n_label = _node_display_label(n)
            w_px = n.get("w") or 0
            h_px = n.get("h") or 0
            x_px = n.get("x") or 0
            y_px = n.get("y") or 0
            n_text = n.get("text", "") or ""
            n_seq = n.get("seq", "")
            H.append(f"<tr data-idx='F{j+1}' data-ok='0' "
                     f"data-fx='{bx}' data-fy='{by}' data-fw='{bw}' data-fh='{bh}' "
                     f"data-hx='' data-hy='' data-hw='' data-hh='' data-iou='0' "
                     f"data-istext='{1 if n_text else 0}' "
                     f"data-ftype='{_esc(n_type)}' data-htype='' "
                     f"data-ftext='{_esc(n_text)}' data-htext='' "
                     f"data-flabel='{_esc(n_label)}' data-hlabel='' "
                     f"data-fwpx='{w_px:.0f}' data-fhpx='{h_px:.0f}' "
                     f"data-hwpx='' data-hhpx='' "
                     f"data-fxpx='{x_px:.0f}' data-fypx='{y_px:.0f}' "
                     f"data-hxpx='' data-hypx='' "
                     f"data-dx='' data-dy='' data-dw='' data-dh='' "
                     f"data-method='未匹配' data-unmatched='f' "
                     f"data-tstyle='' data-ntstyle=''>"
                     f"<td>F{j+1}</td>"
                     f"<td>{_esc(n_type)}</td>"
                     f"<td class='text-cell'>{_esc(n_label)}</td>"
                     f"<td>{w_px:.0f}×{h_px:.0f}</td></tr>")
        H.append("</tbody></table>")
        H.append("<div class='pagination' id='unf-mini-table-pagination'></div>")
    else:
        H.append("<p style='font-size:12px;color:#888'>无</p>")
    H.append("</div>")
    # 右栏：鸿蒙特有
    H.append("<div class='unmatched-side'>")
    H.append(f"<h4>鸿蒙 特有节点（共 {len(unh)} 个）</h4>")
    if unh:
        H.append("<table id='unh-mini-table'><thead><tr>"
                 "<th>#</th><th>类型</th><th>标签</th><th>尺寸</th>"
                 "</tr></thead><tbody>")
        for j, n in enumerate(unh):
            bx, by, bw, bh = _box_pct(n)
            n_type = n.get("type", "-")
            n_label = _node_display_label(n)
            w_px = n.get("w") or 0
            h_px = n.get("h") or 0
            x_px = n.get("x") or 0
            y_px = n.get("y") or 0
            n_text = n.get("text", "") or ""
            H.append(f"<tr data-idx='H{j+1}' data-ok='0' "
                     f"data-fx='' data-fy='' data-fw='' data-fh='' "
                     f"data-hx='{bx}' data-hy='{by}' data-hw='{bw}' data-hh='{bh}' data-iou='0' "
                     f"data-istext='{1 if n_text else 0}' "
                     f"data-ftype='' data-htype='{_esc(n_type)}' "
                     f"data-ftext='' data-htext='{_esc(n_text)}' "
                     f"data-flabel='' data-hlabel='{_esc(n_label)}' "
                     f"data-hdebugline='{_esc(n.get('debugLine', ''))}' "
                     f"data-fwpx='' data-fhpx='' "
                     f"data-hwpx='{w_px:.0f}' data-hhpx='{h_px:.0f}' "
                     f"data-fxpx='' data-fypx='' "
                     f"data-hxpx='{x_px:.0f}' data-hypx='{y_px:.0f}' "
                     f"data-dx='' data-dy='' data-dw='' data-dh='' "
                     f"data-method='未匹配' data-unmatched='h' "
                     f"data-tstyle='' data-ntstyle=''>"
                     f"<td>H{j+1}</td>"
                     f"<td>{_esc(n_type)}</td>"
                     f"<td class='text-cell'>{_esc(n_label)}</td>"
                     f"<td>{w_px:.0f}×{h_px:.0f}</td></tr>")
        H.append("</tbody></table>")
        H.append("<div class='pagination' id='unh-mini-table-pagination'></div>")
    else:
        H.append("<p style='font-size:12px;color:#888'>无</p>")
    H.append("</div>")
    H.append("</div>")  # unmatched-section 结束

    H.append("</div>")  # detail-table-area 结束

    # 右侧：详情面板
    H.append("<div class='detail-panel' id='detail-panel'>"
             "<div class='detail-panel-header' id='detail-panel-header'>"
             "点击表格行查看详情</div>"
             "<div class='detail-panel-body' id='detail-panel-body'>"
             "<p style='font-size:12px;color:#888'>点击任意配对行或未匹配节点行，查看完整属性对比。</p>"
             "</div></div>")

    H.append("</div>")  # detail-layout 结束

    # S1-S4 评分公式（一行排列）
    _s1 = d["S1"]
    s4 = d["S4"]
    H.append("<div style='display:flex;gap:8px;margin-top:12px;flex-wrap:wrap'>")
    H.append(_formula_box(
        "S1 位置与尺寸评分",
        "合格配对数 / 总配对数 × 100",
        f"{_s1['pass']} / {_s1['total']} × 100",
        _s1['score'],
        extra=f"共 {_s1['total']} 个配对，合格 {_s1['pass']}，不合格 {_s1['total'] - _s1['pass']}",
        box_id="formula-s1",
    ))
    H.append(_formula_box(
        "S2 文本内容评分",
        "精确匹配数 / max(Figma文本数, 鸿蒙文本数) × 100",
        f"{s2['matched']} / max({s2['f_count']}, {s2['h_count']}) × 100",
        s2['score'],
        extra=f"匹配 {s2['matched'] + s2['fuzzy_count']}：精确 {s2['matched']}，模糊 {s2['fuzzy_count']}"
              f"；缺失 {len(s2['missing_nodes'])}；多余 {len(s2['extra_nodes'])}",
        box_id="formula-s2",
    ))
    H.append(_formula_box(
        "S3 样式评分",
        "非文本样式 × 0.2 + 文本样式 × 0.8",
        f"{s3['non_text_score']:.1f} × 0.2 + {s3['text_score']:.1f} × 0.8",
        s3['score'],
        extra=f"非文本：背景色 {s3['color_pass']}/{s3['color_items']}，透明度 {s3['op_pass']}/{s3['op_items']}，圆角 {s3['cr_pass']}/{s3['cr_items']}；"
              f"文本：字号 {s3['fs_pass']}/{s3['fs_items']}，字色 {s3['fc_pass']}/{s3['fc_items']}，字重 {s3['fw_pass']}/{s3['fw_items']}，截断 {s3['tr_pass']}/{s3['tr_items']}",
        box_id="formula-s3",
    ))
    H.append("</div>")
    H.append("</div></section>")

    H.append(f"<div id='pair-popup' class='pair-popup'>"
             f"<button class='popup-close' id='popup-close'>×</button>"
             f"<div class='popup-title' id='popup-title'></div>"
             f"<div class='popup-imgs'>"
             f"<div class='popup-panel'><h4>Figma 设计稿</h4>"
             f"<div class='popup-img-wrap' id='popup-fwrap'>"
             f"<img src='{ref_norm_img}' alt='Figma'>"
             f"<div class='popup-box' id='popup-fbox'></div></div></div>"
             f"<div class='popup-panel'><h4>鸿蒙 实现端</h4>"
             f"<div class='popup-img-wrap' id='popup-hwrap'>"
             f"<img src='{cand_norm_img}' alt='鸿蒙' id='popup-harmony-img'>"
             f"<div class='popup-box' id='popup-hbox'></div></div></div>"
             f"</div></div>")

    # 单图弹窗（用于未匹配节点）
    H.append(f"<div id='unmatched-popup' class='pair-popup'>"
             f"<button class='popup-close' id='unmatched-popup-close'>×</button>"
             f"<div class='popup-title' id='unmatched-popup-title'></div>"
             f"<div class='popup-imgs'>"
             f"<div class='popup-panel'>"
             f"<div class='popup-img-wrap' id='unmatched-popup-wrap'>"
             f"<img id='unmatched-popup-img' src='{ref_norm_img}' alt=''>"
             f"<div class='popup-box' id='unmatched-popup-box'></div></div></div>"
             f"</div></div>")

    s5 = d["S5"]
    # ---- S4 结构与层级明细 ----
    H.append("<section>")
    H.append(f"<div class='collapsible-header' onclick='toggleSection(this)'>"
             f"<span>4. 结构与层级明细</span>"
             f"<span class='arrow'></span></div>")
    H.append("<div class='collapsible-content'>")
    # 层级分布对比表
    H.append(f"<div class='sub-section-title'>层级分布对比（Figma 最大深度 {s4['maxf']} / 鸿蒙 最大深度 {s4['maxh']}）</div>")
    H.append("<div class='dist-legend'><span><span class='dot' style='background:#00b894'></span>Figma</span>"
             "<span><span class='dot' style='background:#3498db'></span>鸿蒙</span></div>")
    flv = s4.get("flv", [])
    hlv = s4.get("hlv", [])
    max_len = max(len(flv), len(hlv))
    f_total = sum(flv) or 1
    h_total = sum(hlv) or 1
    H.append("<table class='dist-table'><thead><tr>"
             "<th>层级</th><th>Figma数量</th><th>Figma占比</th><th>鸿蒙数量</th><th>鸿蒙占比</th><th>占比对比</th>"
             "</tr></thead><tbody>")
    for i in range(max_len):
        fv = flv[i] if i < len(flv) else 0
        hv = hlv[i] if i < len(hlv) else 0
        fpct = fv / f_total * 100 if f_total else 0
        hpct = hv / h_total * 100 if h_total else 0
        H.append(f"<tr><td>L{i}</td><td>{fv}</td><td>{fpct:.1f}%</td>"
                 f"<td>{hv}</td><td>{hpct:.1f}%</td>"
                 f"<td><div class='dual-bar'>"
                 f"<div class='dual-bar-f' style='width:{fpct:.1f}%'></div>"
                 f"<div class='dual-bar-h' style='width:{hpct:.1f}%'></div>"
                 f"</div></td></tr>")
    H.append("</tbody></table>")
    # 父子保持率明细表
    parent_details = s4.get("parent_details", [])
    H.append(f"<div class='sub-section-title' style='margin-top:16px'>"
             f"父子保持率明细（{s4['preserved']}/{s4['checked']} 保持）</div>")
    if parent_details:
        H.append("<table class='data-table' id='s4-parent-table'><thead><tr>"
                 "<th>#</th><th>Figma节点</th><th>鸿蒙节点</th>"
                 "<th>Figma父节点</th><th>鸿蒙父节点</th>"
                 "<th>父子是否保持</th></tr></thead><tbody>")
        for i, pd in enumerate(parent_details):
            fn = pd["fn"]
            hn = pd["hn"]
            fp = pd.get("fp")
            hp = pd.get("hp")
            kept = pd["preserved"]
            fn_label = f"{fn.get('name','')[:20]}" if fn.get('name') else f"#{fn.get('seq','')}"
            hn_label = f"{hn.get('name','')[:20]}" if hn.get('name') else f"#{hn.get('seq','')}"
            fp_label = f"{fp.get('name','')[:20]}" if fp and fp.get('name') else (f"#{fp.get('seq','')}" if fp else "—")
            hp_label = f"{hp.get('name','')[:20]}" if hp and hp.get('name') else (f"#{hp.get('seq','')}" if hp else "—")
            # 子节点坐标（用于弹窗画框）
            fpx = f"{fn['ox']*100:.6f}" if fn.get('ox') is not None else ""
            fpy = f"{fn['oy']*100:.6f}" if fn.get('oy') is not None else ""
            fpw = f"{fn['ow']*100:.6f}" if fn.get('ow') is not None else ""
            fph = f"{fn['oh']*100:.6f}" if fn.get('oh') is not None else ""
            hpx = f"{hn['ox']*100:.6f}" if hn.get('ox') is not None else ""
            hpy = f"{hn['oy']*100:.6f}" if hn.get('oy') is not None else ""
            hpw = f"{hn['ow']*100:.6f}" if hn.get('ow') is not None else ""
            hph = f"{hn['oh']*100:.6f}" if hn.get('oh') is not None else ""
            # 父节点坐标（用于弹窗画父框）
            fppx = f"{fp['ox']*100:.6f}" if fp and fp.get('ox') is not None else ""
            fppy = f"{fp['oy']*100:.6f}" if fp and fp.get('oy') is not None else ""
            fppw = f"{fp['ow']*100:.6f}" if fp and fp.get('ow') is not None else ""
            fpph = f"{fp['oh']*100:.6f}" if fp and fp.get('oh') is not None else ""
            hppx = f"{hp['ox']*100:.6f}" if hp and hp.get('ox') is not None else ""
            hppy = f"{hp['oy']*100:.6f}" if hp and hp.get('oy') is not None else ""
            hppw = f"{hp['ow']*100:.6f}" if hp and hp.get('ow') is not None else ""
            hpph = f"{hp['oh']*100:.6f}" if hp and hp.get('oh') is not None else ""
            # 层级深度
            fd = fn.get('depth', 0)
            hd = hn.get('depth', 0)
            fpd = fp.get('depth', 0) if fp else 0
            hpd = hp.get('depth', 0) if hp else 0
            H.append(f"<tr data-fpx='{fpx}' data-fpy='{fpy}' data-fpw='{fpw}' data-fph='{fph}'"
                     f" data-hpx='{hpx}' data-hpy='{hpy}' data-hpw='{hpw}' data-hph='{hph}'"
                     f" data-fppx='{fppx}' data-fppy='{fppy}' data-fppw='{fppw}' data-fpph='{fpph}'"
                     f" data-hppx='{hppx}' data-hppy='{hppy}' data-hppw='{hppw}' data-hpph='{hpph}'"
                     f" data-fdepth='{fd}' data-hdepth='{hd}' data-fpdepth='{fpd}' data-hpdepth='{hpd}'"
                     f" data-ok='{'1' if kept else '0'}'>"
                     f"<td>{i+1}</td>"
                     f"<td class='text-cell'>{fn_label}</td>"
                     f"<td class='text-cell'>{hn_label}</td>"
                     f"<td class='text-cell'>{fp_label}</td>"
                     f"<td class='text-cell'>{hp_label}</td>"
                     f"<td><span class='badge {'badge-pass' if kept else 'badge-fail'}'>"
                     f"{'✓保持' if kept else '✗未保持'}</span></td></tr>")
        H.append("</tbody></table>")
        H.append("<div class='pagination' id='s4-parent-table-pagination'></div>")
    else:
        H.append("<p style='color:#999;font-size:13px'>无父子关系可检查</p>")
    # S4 评分公式
    H.append("<div style='margin-top:16px'>")
    H.append(_formula_box(
        "S4 结构与层级评分",
        "(0.4 × 深度相似度 + 0.3 × 层级分布余弦 + 0.3 × 父子保持率) × 100",
        f"(0.4 × {s4['depth_sim']:.3f} + 0.3 × {s4['level_cos']:.3f} + 0.3 × {s4['parent_pres']:.3f}) × 100",
        s4['score'],
        extra=f"深度相似度={s4['depth_sim']:.3f}（1 - |{s4['maxf']}-{s4['maxh']}| / {max(s4['maxf'], s4['maxh']) or 1}），"
              f"层级余弦={s4['level_cos']:.3f}，父子保持率={s4['parent_pres']:.3f}（{s4['preserved']}/{s4['checked']}）",
        box_id="formula-s4",
    ))
    H.append("</div>")
    H.append("</div></section>")

    H.append("<section>")
    H.append(f"<div class='collapsible-header' onclick='toggleSection(this)'>"
             f"<span>5. 类型分布配对明细</span>"
             f"<span class='arrow'></span></div>")
    H.append("<div class='collapsible-content'>")
    H.append(f"<div class='sub-section-title'>类别分布对比（Figma {s5['ftot']} 节点 / 鸿蒙 {s5['htot']} 节点）</div>")
    H.append("<div class='dist-legend'><span><span class='dot' style='background:#00b894'></span>Figma</span>"
             "<span><span class='dot' style='background:#3498db'></span>鸿蒙</span></div>")
    H.append("<table class='dist-table'><thead><tr>"
             "<th>类别</th><th>Figma数量</th><th>Figma占比</th><th>鸿蒙数量</th><th>鸿蒙占比</th><th>占比对比</th>"
             "</tr></thead><tbody>")
    cats5 = ["Container", "Text", "Visual", "Interactive", "Other"]
    cat_names = {"Container": "容器", "Text": "文本", "Visual": "视觉", "Interactive": "交互", "Other": "其他"}
    for c in cats5:
        fc5 = s5["fc"][c]
        hc5 = s5["hc"][c]
        fpct = fc5 / s5["ftot"] * 100 if s5["ftot"] else 0
        hpct = hc5 / s5["htot"] * 100 if s5["htot"] else 0
        H.append(f"<tr><td>{cat_names[c]}</td><td>{fc5}</td><td>{fpct:.1f}%</td>"
                 f"<td>{hc5}</td><td>{hpct:.1f}%</td>"
                 f"<td><div class='dual-bar'>"
                 f"<div class='dual-bar-f' style='width:{fpct:.1f}%'></div>"
                 f"<div class='dual-bar-h' style='width:{hpct:.1f}%'></div>"
                 f"</div></td></tr>")
    H.append("</tbody></table>")
    _s5_cats = ["Container", "Text", "Visual", "Interactive", "Other"]
    _s5_cat_names = {"Container": "容器", "Text": "文本", "Visual": "视觉", "Interactive": "交互", "Other": "其他"}
    _s5_fvec = [f"{s5['fc'][c]/s5['ftot']:.3f}" for c in _s5_cats]
    _s5_hvec = [f"{s5['hc'][c]/s5['htot']:.3f}" for c in _s5_cats]
    H.append(_formula_box(
        "S5 类型分布评分",
        "余弦相似度(Figma占比向量, 鸿蒙占比向量) × 100",
        f"cos([{', '.join(_s5_fvec)}], [{', '.join(_s5_hvec)}]) × 100",
        s5['score'],
        extra=f"五类：容器/文本/视觉/交互/其他，占比 = 该类节点数 / 总节点数；Figma {s5['ftot']} / 鸿蒙 {s5['htot']}",
        box_id="formula-s5",
    ))
    H.append("</div></section>")

    s6 = d["S6"]
    H.append("<section>")
    H.append(f"<div class='collapsible-header' onclick='toggleSection(this)'>"
             f"<span>6. 节点数量明细</span>"
             f"<span class='arrow'></span></div>")
    H.append("<div class='collapsible-content'>")
    max_nc = max(s6["nf"], s6["nh"]) or 1
    H.append("<div class='dist-legend'><span><span class='dot' style='background:#00b894'></span>Figma</span>"
             "<span><span class='dot' style='background:#3498db'></span>鸿蒙</span></div>")
    H.append("<table class='dist-table'><thead><tr>"
             "<th>指标</th><th>数量</th><th>对比</th>"
             "</tr></thead><tbody>")
    for lbl, val in [("Figma 总节点数", s6["nf"]), ("鸿蒙 总节点数", s6["nh"])]:
        wp = val / max_nc * 100
        bar_cls = "dual-bar-f" if "Figma" in lbl else "dual-bar-h"
        H.append(f"<tr><td>{lbl}</td><td>{val}</td>"
                 f"<td><div class='dual-bar'><div class='{bar_cls}' style='width:{wp:.1f}%'></div></div></td></tr>")
    diff6 = abs(s6["nh"] - s6["nf"])
    H.append("</tbody></table>")
    H.append(f"<div class='metric-grid'>"
             f"<div class='metric-item'><span>数量差</span><b>{diff6}</b></div>"
             f"<div class='metric-item'><span>得分</span><b>{s6['score']:.1f}</b></div>"
             f"</div>")
    H.append(_formula_box(
        "S6 节点数量评分",
        "(1 - |鸿蒙数 - Figma数| / max(两者)) × 100",
        f"(1 - |{s6['nh']} - {s6['nf']}| / max({s6['nh']}, {s6['nf']})) × 100",
        s6['score'],
        extra=f"Figma {s6['nf']} 节点，鸿蒙 {s6['nh']} 节点",
        box_id="formula-s6",
    ))
    H.append("</div></section>")

    if all_f:
        H.append("<section>")
        H.append(f"<div class='collapsible-header' onclick='toggleSection(this)'>"
                 f"<span style='color:#e67e22'>7. Figma 全量组件（共 {len(all_f)} 个）</span>"
                 f"<span class='arrow'></span></div>")
        H.append("<div class='collapsible-content'>")
        H.append("<table id='unf-table'><thead><tr>"
                 "<th>#</th>"
                 "<th class='th-filter' data-filter='type'>类型 <span class='th-filter-arrow'>▼</span></th>"
                 "<th>节点</th><th>位置(归一化)</th>"
                 "<th>长<span class='th-help'>?<span class='tip'>节点原始像素高度</span></span></th>"
                 "<th>宽<span class='th-help'>?<span class='tip'>节点原始像素宽度</span></span></th>"
                 "<th>IoU<span class='th-help'>?<span class='tip'>与匹配的鸿蒙组件的交并比，未匹配为 —</span></span></th>"
                 "<th>鸿蒙组件编号<span class='th-help'>?<span class='tip'>三阶段节点匹配（匈牙利全局最优分配：文本精确/文本模糊/空间IoU+CAN_PAIR）对应的鸿蒙表#列编号，未匹配为 —</span></span></th>"
                 "<th class='th-filter' data-filter='qual'>合格 <span class='th-filter-arrow'>▼</span><span class='th-help'>?<span class='tip'>已匹配到鸿蒙组件为合格，未匹配为不合格</span></span></th>"
                 "</tr></thead><tbody>")
        for j, item in enumerate(all_f):
            n = item["node"]
            bx, by, bw, bh = _box_pct(n)
            cat = figma_super_category(n)
            h_idx_text = f"H{item['h_idx']+1}" if item.get("h_idx") is not None else "—"
            iou_text = f"{item['iou']:.3f}" if item["matched"] else "—"
            qual_html = "<span class='badge badge-pass'>✓已匹配</span>" if item["qualified"] else "<span class='badge badge-fail'>✗未匹配</span>"
            w_px = n.get("w") or 0
            h_px = n.get("h") or 0
            x_px = n.get("x") or 0
            y_px = n.get("y") or 0
            H.append(f"<tr data-idx='F{j+1}' data-x='{bx}' data-y='{by}' data-w='{bw}' data-h='{bh}' "
                     f"data-ok='{1 if item['qualified'] else 0}' data-cat='{cat}' data-type='{_esc(n.get('type',''))}'>"
                     f"<td>F{j+1}</td>"
                     f"<td>{_esc(n.get('type',''))}</td>"
                     f"<td class='text-cell'>{_esc(_table_label(n))}</td>"
                     f"<td>({n.get('ox',0):.3f}, {n.get('oy',0):.3f}) {n.get('ow',0):.3f}×{n.get('oh',0):.3f}"
                     f" <span style='font-size:11px;color:#999'>({x_px:.0f}px, {y_px:.0f}px) {w_px:.0f}×{h_px:.0f}</span></td>"
                     f"<td>{h_px:.0f}</td>"
                     f"<td>{w_px:.0f}</td>"
                     f"<td>{iou_text}</td>"
                     f"<td>{h_idx_text}</td>"
                     f"<td>{qual_html}</td></tr>")
        H.append("</tbody></table>")
        H.append("<div class='pagination' id='unf-table-pagination'></div>")
        H.append("</div></section>")

    if all_h:
        H.append("<section>")
        H.append(f"<div class='collapsible-header' onclick='toggleSection(this)'>"
                 f"<span style='color:#9b59b6'>{8 if all_f else 7}. 鸿蒙 全量组件（共 {len(all_h)} 个）</span>"
                 f"<span class='arrow'></span></div>")
        H.append("<div class='collapsible-content'>")
        H.append("<table id='unh-table'><thead><tr>"
                 "<th>#</th>"
                 "<th class='th-filter' data-filter='type'>类型 <span class='th-filter-arrow'>▼</span></th>"
                 "<th>节点</th><th>位置(归一化)</th>"
                 "<th>长<span class='th-help'>?<span class='tip'>节点原始像素高度</span></span></th>"
                 "<th>宽<span class='th-help'>?<span class='tip'>节点原始像素宽度</span></span></th>"
                 "<th>IoU<span class='th-help'>?<span class='tip'>与匹配的Figma组件的交并比，未匹配为 —</span></span></th>"
                 "<th>Figma组件编号<span class='th-help'>?<span class='tip'>三阶段节点匹配（匈牙利全局最优分配：文本精确/文本模糊/空间IoU+CAN_PAIR）对应的Figma表#列编号，未匹配为 —</span></span></th>"
                 "<th class='th-filter' data-filter='qual'>合格 <span class='th-filter-arrow'>▼</span><span class='th-help'>?<span class='tip'>已匹配到Figma组件为合格，未匹配为不合格</span></span></th>"
                 "</tr></thead><tbody>")
        for j, item in enumerate(all_h):
            n = item["node"]
            bx, by, bw, bh = _box_pct(n)
            cat = harmony_super_category(n)
            f_idx_text = f"F{item['f_idx']+1}" if item.get("f_idx") is not None else "—"
            iou_text = f"{item['iou']:.3f}" if item["matched"] else "—"
            qual_html = "<span class='badge badge-pass'>✓已匹配</span>" if item["qualified"] else "<span class='badge badge-fail'>✗未匹配</span>"
            w_px = n.get("w") or 0
            h_px = n.get("h") or 0
            x_px = n.get("x") or 0
            y_px = n.get("y") or 0
            H.append(f"<tr data-idx='H{j+1}' data-x='{bx}' data-y='{by}' data-w='{bw}' data-h='{bh}' "
                     f"data-ok='{1 if item['qualified'] else 0}' data-cat='{cat}' data-type='{_esc(n.get('type',''))}'>"
                     f"<td>H{j+1}</td>"
                     f"<td>{_esc(n.get('type',''))}</td>"
                     f"<td class='text-cell'>{_esc(_table_label(n))}</td>"
                     f"<td>({n.get('ox',0):.3f}, {n.get('oy',0):.3f}) {n.get('ow',0):.3f}×{n.get('oh',0):.3f}"
                     f" <span style='font-size:11px;color:#999'>({x_px:.0f}px, {y_px:.0f}px) {w_px:.0f}×{h_px:.0f}</span></td>"
                     f"<td>{h_px:.0f}</td>"
                     f"<td>{w_px:.0f}</td>"
                     f"<td>{iou_text}</td>"
                     f"<td>{f_idx_text}</td>"
                     f"<td>{qual_html}</td></tr>")
        H.append("</tbody></table>")
        H.append("<div class='pagination' id='unh-table-pagination'></div>")
        H.append("</div></section>")

    # ---- 视觉分析过程（Step 1-3）：覆盖度图 + 节点提取图（共享，不切换）----
    H.append("<section id='module-visual-step1-3'>")
    H.append("<div class='collapsible-header' onclick='toggleSection(this)'>"
             "<span>视觉分析过程</span>"
             "<span class='arrow'></span></div>")
    H.append("<div class='collapsible-content'>")
    vis_products_step13 = [
        ("ref_coverage.png", "参考端覆盖度角色图", "红=visual_leaf / 黄=visual_container / 绿=transparent / 灰=noise"),
        ("cand_coverage.png", "实现端覆盖度角色图", "红=visual_leaf / 黄=visual_container / 绿=transparent / 灰=noise"),
        ("ref_nodes.png", "参考端节点提取标注", "蓝框=参与配对的节点"),
        ("cand_nodes.png", "实现端节点提取标注", "蓝框=参与配对的节点"),
    ]
    H.append("<div class='vis-product-scroll'>")
    for img_name, title, desc in vis_products_step13:
        img_path = out_dir / "visual" / img_name
        if img_path.exists():
            H.append("<div class='vis-product-item'>")
            H.append(f"<h4>{title}</h4>")
            H.append(f"<img src='visual/{img_name}' alt='{title}' onclick=\"window.open('visual/{img_name}')\" />")
            H.append(f"<p style='font-size:11px;color:#888'>{desc}</p>")
            H.append(f"</div>")
    H.append("</div>")
    H.append("<p class='vis-product-desc'>"
             "以上图片展示对比流程的可视化中间产物，"
             "包括视觉覆盖度角色分类、节点提取标注。三流程共享同一套前序产物。</p>")
    H.append("</div></section>")
    # ---- 坐标对齐过程 ----
    H.append("<section id='module-align-process'>")
    H.append("<div class='collapsible-header' onclick='toggleSection(this)'>"
             "<span>坐标对齐过程</span>"
             "<span class='arrow'></span></div>")
    H.append("<div class='collapsible-content'>")
    dx = r.get("align_dx", 0.0)
    dy = r.get("align_dy", 0.0)
    n_anchor = r.get("n_anchor", 0)
    residual = r.get("align_residual", 0.0)
    align_failed = r.get("align_failed", False)
    fail_cls = " fail" if align_failed else ""
    status_badge = "<span class='badge red'>对齐失败</span>" if align_failed else "<span class='badge green'>对齐成功</span>"
    figma_align = out_dir / "visual" / "alignment_comparison_figma.png"
    pre_align = out_dir / "visual" / "alignment_comparison_pre.png"
    post_align = out_dir / "visual" / "alignment_comparison_post.png"
    # 对齐信息（锚点与残差）
    rounds_detail = r.get("align_rounds_detail", [])
    align_rounds = r.get("align_rounds", 0)
    align_converged = r.get("align_converged", False)
    # 只有 rounds_detail 长度 > 1 才走多轮展示（避免残留旧文件误触发）
    has_round_imgs = len(rounds_detail) > 1 and any(
        (out_dir / "visual" / f"alignment_comparison_pre_r{i+1}.png").exists()
        for i in range(len(rounds_detail))
    )
    if has_round_imgs:
        # 多轮逐轮展示：
        # ① Figma → ②对齐前(画r1锚点+向量) → ③第1轮对齐后(画r2锚点+向量) → ... → 末轮对齐后(最终，无锚点)
        H.append("<div class='align-compare-grid align-grid-3'>")
        if figma_align.exists():
            H.append("<div class='align-cell'>")
            H.append("<h4>① Figma 参考端（基准）</h4>")
            H.append(f"<img src='visual/alignment_comparison_figma.png' alt='Figma基准' "
                     f"onclick=\"window.open('visual/alignment_comparison_figma.png')\" />")
            H.append("</div>")
        n_rounds = len(rounds_detail)
        # ② 对齐前：第1轮锚点+偏移向量（pre_r1）
        pre_r1 = out_dir / "visual" / "alignment_comparison_pre_r1.png"
        if pre_r1.exists():
            H.append("<div class='align-cell'>")
            H.append("<h4>② 鸿蒙端对齐前</h4>")
            H.append(f"<img src='visual/alignment_comparison_pre_r1.png' alt='鸿蒙对齐前' "
                     f"onclick=\"window.open('visual/alignment_comparison_pre_r1.png')\" />")
            H.append("</div>")
        # 逐轮对齐后：每轮 post_r{i}，末轮是最终结果（无锚点），非末轮带下一轮锚点+向量
        for i in range(n_rounds):
            post_r = out_dir / "visual" / f"alignment_comparison_post_r{i+1}.png"
            if not post_r.exists():
                continue
            H.append("<div class='align-cell'>")
            seq_num = chr(0x2461 + i + 1)  # ③④⑤... 圈数字
            if i == n_rounds - 1:
                # 末轮 = 最终对齐结果
                H.append(f"<h4>{seq_num} 鸿蒙端第{i+1}轮对齐后（最终）</h4>")
            else:
                H.append(f"<h4>{seq_num} 鸿蒙端第{i+1}轮对齐后（第{i+2}轮锚点+偏移向量）</h4>")
            H.append(f"<img src='visual/alignment_comparison_post_r{i+1}.png' alt='第{i+1}轮对齐后' "
                     f"onclick=\"window.open('visual/alignment_comparison_post_r{i+1}.png')\" />")
            H.append("</div>")
        H.append("</div>")
        H.append("<p class='vis-product-desc'>"
                 "① Figma 参考端基准：绿框=配对且位置合格，橙框=配对但位置不合格（S1 超容差），红框=未配对；"
                 "② 鸿蒙端对齐前：红点=第1轮文本锚点位置，绿色箭头=第1轮对齐方向（图片需平移的方向与距离）；"
                 "③ 第1轮对齐后：已平移第1轮偏移量，并标注第2轮锚点+偏移向量（若存在第2轮）；"
                 "末轮对齐后（最终）：累计平移完成，鸿蒙端坐标系与 Figma 端对齐，IoU/偏差评分基于此坐标系计算。不再画锚点（对齐已结束）。</p>"
                 "<p class='vis-product-desc' style='color:#c0392b;margin-top:4px'>"
                 "注：全局平移对齐对底部/顶部边缘组件可能产生副作用——这些组件原本位置接近，平移后反而偏移（如橙色框节点）。"
                 "配对明细表中的 Δx/Δy/Δw/Δh 和 IoU 反映对齐后的真实偏差。</p>")
    elif pre_align.exists() or post_align.exists():
        # 单轮兼容模式
        H.append("<div class='align-compare-grid align-grid-3'>")
        if figma_align.exists():
            H.append("<div class='align-cell'>")
            H.append("<h4>① Figma 参考端（基准）</h4>")
            H.append(f"<img src='visual/alignment_comparison_figma.png' alt='Figma基准' "
                     f"onclick=\"window.open('visual/alignment_comparison_figma.png')\" />")
            H.append("</div>")
        if pre_align.exists():
            H.append("<div class='align-cell'>")
            H.append("<h4>② 鸿蒙端对齐前</h4>")
            H.append(f"<img src='visual/alignment_comparison_pre.png' alt='鸿蒙对齐前' "
                     f"onclick=\"window.open('visual/alignment_comparison_pre.png')\" />")
            H.append("</div>")
        if post_align.exists():
            H.append("<div class='align-cell'>")
            H.append("<h4>③ 鸿蒙端对齐后</h4>")
            H.append(f"<img src='visual/alignment_comparison_post.png' alt='鸿蒙对齐后' "
                     f"onclick=\"window.open('visual/alignment_comparison_post.png')\" />")
            H.append("</div>")
        H.append("</div>")
        H.append("<p class='vis-product-desc'>"
                 "① Figma 参考端基准：绿框=配对且位置合格，橙框=配对但位置不合格（S1 超容差），红框=未配对；"
                 "② 鸿蒙端对齐前：红点=文本锚点位置，绿色箭头=对齐方向（图片需平移的方向与距离）；"
                 "③ 鸿蒙端对齐后：图片按对齐方向平移后的状态，此时鸿蒙端坐标系与 Figma 端对齐，IoU/偏差评分基于此坐标系计算。</p>"
                 "<p class='vis-product-desc' style='color:#c0392b;margin-top:4px'>"
                 "注：全局平移对齐对底部/顶部边缘组件可能产生副作用——这些组件原本位置接近，平移后反而偏移（如橙色框节点）。"
                 "配对明细表中的 Δx/Δy/Δw/Δh 和 IoU 反映对齐后的真实偏差。</p>")
        H.append(f"<div class='align-compare-info{fail_cls}' style='margin-top:12px'>"
                 f"<b>对齐状态</b>：{'已对齐' if not align_failed else '对齐失败'}"
                 f"　<b>系统性偏移</b>：dx={dx:.4f}({dx * r.get('rw_f', 1):.1f}px) dy={dy:.4f}({dy * r.get('rh_f', 1):.1f}px)"
                 f"（{dy*100:.2f}% 屏幕高度）"
                 f"　<b>锚点数</b>：{n_anchor}"
                 f"　<b>残差中位数</b>：{residual:.4f}"
                 f"　<b>状态</b>：{status_badge}</div>")
        # 对齐策略说明
        H.append("<p class='vis-product-desc' style='margin-top:4px'>"
                 "对齐策略：文本锚点对齐（IQR 中位数纯平移）。"
                 "两端文本经归一化（去空格/转小写/去标点）后完全一致的节点作为锚点，"
                 "计算锚点中心偏差的中位数作为系统性偏移量，应用到鸿蒙端坐标。</p>")
    else:
        H.append("<p style='color:#999;font-size:13px'>本页无对齐对比产物（可能未提供截图或为叶子模式）</p>")
    H.append("</div></section>")


    # ---- 匹配结果过程（Step 5-6）：匹配结果图（随模式切换）----
    H.append("<section id='module-match-result'>")
    H.append("<div class='collapsible-header' onclick='toggleSection(this)'>"
             "<span>匹配结果过程</span>"
             "<span class='arrow'></span></div>")
    H.append("<div class='collapsible-content'>")
    # 默认模式的匹配结果图
    default_match_imgs = mode_match_img.get(default_mode, ("visual/match_result_ref.png", "visual/match_result_cand.png"))
    H.append("<div class='vis-product-scroll' id='match-result-scroll'>")
    for img_name, title, desc in [
        (default_match_imgs[0], "参考端图匹配结果", "绿=配对且合格 / 橙=配对但位置不合格 / 红=未配对"),
        (default_match_imgs[1], "实现端图匹配结果", "绿=配对且合格 / 橙=配对但位置不合格 / 红=未配对"),
    ]:
        # 去掉 "visual/" 前缀用于检查文件存在
        img_basename = img_name.replace("visual/", "") if img_name.startswith("visual/") else img_name
        img_path = out_dir / "visual" / img_basename
        if img_path.exists():
            H.append("<div class='vis-product-item'>")
            H.append(f"<h4>{title}</h4>")
            H.append(f"<img id='match-img-{'ref' if 'ref' in img_basename else 'cand'}' src='{img_name}' alt='{title}' onclick=\"window.open('{img_name}')\" />")
            H.append(f"<p style='font-size:11px;color:#888'>{desc}</p>")
            H.append(f"</div>")
    H.append("</div>")
    H.append("<p class='vis-product-desc'>"
             "以上图片展示图匹配结果（绿=配对且合格，橙=配对但位置不合格，红=未配对）。"
             "图片随评测模式切换：修正模式=aligned 配对结果，诊断模式=original 配对结果，基准模式=baseline 独立配对结果。</p>")
    H.append("</div></section>")

    # ---- 对比依据 ----
    H.append("<section><h2>对比依据</h2><div class='basis-box'>")
    H.append("<p><b>坐标归一化</b>：两端画布尺度不同（Figma ~393×852 / 鸿蒙 ~1320×2856），"
             "统一归一化到 [0,1] 空间后比较。归一化坐标同时用作组件对比可视化的百分比定位。</p>")
    H.append(f"<ul><li>尺度比：宽 {r['scale_x']:.3f} / 高 {r['scale_y']:.3f}，宽高比误差 {r['aspect_err']*100:.2f}%</li>"
             f"<li>系统性偏移：dx={r['align_dx']:.4f}，dy={r['align_dy']:.4f}（鸿蒙端相对 Figma 端的整体偏移）</li></ul>")
    H.append("<p style='margin-top:8px'><b>坐标对齐</b>：</p><ul>"
             "<li>文本锚点对齐：两端文本经归一化后完全一致的节点作为锚点，IQR 中位数纯平移</li>"
             "<li>纯平移单轮即最优（两端已归一化到 [0,1]，无 scale 差异）</li></ul>")
    H.append("<p style='margin-top:8px'><b>评测模式（三流程可切换）</b>：</p><ul>"
             "<li><b>修正模式</b>（aligned）: 对齐后评测，看组件本身差异（扣除系统性偏移），鸿蒙图用对齐后图</li>"
             "<li><b>诊断模式</b>（original_aligned，默认）: 对齐前评测，看实现端真实偏移（含系统性偏移），鸿蒙图用原始图</li>"
             "<li><b>基准模式</b>（original_raw）: 不对齐评测，两端原点已对齐时使用，鸿蒙图用原始图</li></ul>")
    H.append("<p style='margin-top:8px'><b>视觉锚定压平</b>：用截图给每个布局树节点算像素覆盖度，"
             "按覆盖度+节点类型分类视觉角色：</p><ul>"
             "<li><b>visual_leaf</b>（红框）：视觉叶子节点，直接渲染像素（文字/图标/图片/形状），覆盖度高</li>"
             "<li><b>visual_container</b>（黄框）：视觉容器，有背景渲染但内容由子节点提供</li>"
             "<li><b>transparent</b>（绿框）：透明布局容器，纯包装结构，不渲染像素</li>"
             "<li><b>noise</b>（灰框）：噪音节点，覆盖度过低的叶子，忽略</li></ul>"
             "<p>三路对比共用同一棵压平树：原始树（raw，全树）/ 过滤树（denoised，leaf+container）/ 纯叶子（leaf，仅leaf）</p>")
    H.append("<p style='margin-top:8px'><b>候选构造与图匹配</b>：</p><ul>"
             "<li><b>候选条件</b>：文本完全一致 或 文本相似度≥0.8；无文本节点要求类型兼容+中心距离≤0.15+长宽比匹配≥0.3</li>"
             "<li><b>图匹配</b>：贪心迭代优化，以属性相似度（文本0.25+中心0.15+尺寸0.25+类型0.10+长宽比0.25）排序，"
             "结合结构正则性（父子一致性、兄弟一致性）约束，迭代收敛后确定最终配对</li></ul>")
    H.append("<p style='margin-top:8px'><b>六维度评分</b>：</p><ul>"
             f"<li><b>S1 位置与尺寸({int(r['weights']['S1']*100)}%)</b>：Δx,Δy ≤ {POS_TOL}，Δw,Δh ≤ {SIZE_TOL} 为合格（归一化比例，明细中括号内为设计稿像素近似值）；文本对跳过 Δw</li>"
             f"<li><b>S2 文本内容({int(r['weights']['S2']*100)}%)</b>：精确匹配数 / max(两端文本数)</li>"
             f"<li><b>S3 样式({int(r['weights']['S3']*100)}%)</b>：非文本样式（背景色 CIE76 ΔE ≤ {COLOR_DE}，透明度差 ≤ {OPACITY_TOL}，圆角差 ≤ 2px）× 0.2 "
             f"+ 文本样式（字号差 ≤ {FONT_SIZE_TOL}fp，字色 ΔE ≤ {COLOR_DE}，字重差 ≤ {FONT_WEIGHT_TOL}，截断压缩比评估）× 0.8</li>"
             f"<li><b>S4 结构与层级({int(r['weights']['S4']*100)}%)</b>：深度相似度40% + 层级分布余弦30% + 父子保持率30%</li>"
             f"<li><b>S5 类型分布({int(r['weights']['S5']*100)}%)</b>：五类节点占比向量的余弦相似度</li>"
             f"<li><b>S6 节点数量({int(r['weights']['S6']*100)}%)</b>：1 - |数量差| / max(数量)</li></ul>")
    H.append("</div></section>")

    if all_f:
        H.append(f"<div id='unf-popup' class='pair-popup'>"
                 f"<button class='popup-close' id='unf-popup-close'>×</button>"
                 f"<div class='popup-title' id='unf-popup-title'></div>"
                 f"<div class='popup-imgs'>"
                 f"<div class='popup-panel'><h4>Figma 设计稿</h4>"
                 f"<div class='popup-img-wrap'>"
                 f"<img src='{ref_norm_img}' alt='Figma'>"
                 f"<div class='popup-box' id='unf-popup-box'></div></div></div>"
                 f"</div></div>")
    if all_h:
        H.append(f"<div id='unh-popup' class='pair-popup'>"
                 f"<button class='popup-close' id='unh-popup-close'>×</button>"
                 f"<div class='popup-title' id='unh-popup-title'></div>"
                 f"<div class='popup-imgs'>"
                 f"<div class='popup-panel'><h4>鸿蒙 实现端</h4>"
                 f"<div class='popup-img-wrap'>"
                 f"<img src='{cand_norm_img}' alt='鸿蒙'>"
                 f"<div class='popup-box' id='unh-popup-box'></div></div></div>"
                 f"</div></div>")

    H.append("<script>"
             "function toggleSection(btn){"
             "btn.classList.toggle('collapsed');"
             "btn.nextElementSibling.classList.toggle('collapsed');}"
             "var PAGE_SIZE=15;"
             f"var RW_F={r.get('rw_f', 1)};"
             f"var RH_F={r.get('rh_f', 1)};"
             "var FIDELITY_CURRENT_MODE=FIDELITY_DEFAULT_MODE;"
             "function dimColor(score){"
             "if(score>=85) return '#00b894';"
             "if(score>=70) return '#55b87a';"
             "if(score>=60) return '#f0a020';"
             "return '#e74c3c';}"
             "function updateDimScores(mode){"
             "var md=FIDELITY_MODES_DATA[mode];"
             "if(!md){return;}"
             "var dims=md.dims;"
             "for(var k in dims){"
             "var sc=dims[k];"
             "var card=document.getElementById('dim-card-'+k);"
             "if(card){"
             "var valEl=card.querySelector('.value');"
             "if(valEl){valEl.textContent=sc.toFixed(1);}"
             "var barFill=card.querySelector('.bar-fill');"
             "if(barFill){barFill.style.width=sc.toFixed(0)+'%';barFill.style.background=dimColor(sc);}"
             "card.style.borderLeftColor=dimColor(sc);"
             "}}"
             "var gs=document.getElementById('grade-stars');"
             "if(gs){gs.innerHTML=gradeStars(md.total);}"
             "updateFormulaBoxes(mode);"
             "}"
             "function scoreColor(s){if(s>=90)return '#16a34a';if(s>=80)return '#2563eb';if(s>=70)return '#ea580c';return '#dc2626';}"
             "function setFormulaBox(id,substitution,score,extra){"
             "var box=document.getElementById(id);if(!box)return;"
             "var col=scoreColor(score);"
             "var html='<div style=\"font-size:11px;color:#555;line-height:1.6\">';"
             "html+='<span style=\"color:#888\">公式：</span><code style=\"font-size:11px\">'+box.getAttribute('data-formula')+'</code><br>';"
             "html+='<span style=\"color:#888\">代入：</span><code style=\"font-size:11px\">'+substitution+'</code><br>';"
             "html+='<span style=\"color:#888\">结果：</span><b style=\"color:'+col+';font-size:13px\">'+score.toFixed(1)+'</b>';"
             "if(extra){html+='<br><span style=\"color:#888\">说明：</span><span style=\"font-size:10px\">'+extra+'</span>'}"
             "html+='</div>';"
             "var old=box.querySelector('div:nth-child(2)');if(old){old.outerHTML=html;}"
             "}"
             "function updateFormulaBoxes(mode){"
             "var md=FIDELITY_MODES_DATA[mode];if(!md||!md.dims_detail){return;}"
             "var dd=md.dims_detail;"
             "if(dd.S1){var s=dd.S1;setFormulaBox('formula-s1',s.pass+' / '+s.total+' × 100',s.score,'共 '+s.total+' 个配对，合格 '+s.pass+'，不合格 '+(s.total-s.pass));}"
             "if(dd.S2){var s=dd.S2;var miss=(s.missing||[]).length,extr=(s.extra||[]).length;setFormulaBox('formula-s2',s.matched+' / max('+s.f_count+', '+s.h_count+') × 100',s.score,'匹配 '+(s.matched+s.fuzzy_count)+'：精确 '+s.matched+'，模糊 '+s.fuzzy_count+'；缺失 '+miss+'；多余 '+extr);}"
             "if(dd.S3){var s=dd.S3;setFormulaBox('formula-s3',s.non_text_score.toFixed(1)+' × 0.2 + '+s.text_score.toFixed(1)+' × 0.8',s.score,'非文本：背景色 '+s.color_pass+'/'+s.color_items+'，透明度 '+s.op_pass+'/'+s.op_items+'，圆角 '+s.cr_pass+'/'+s.cr_items+'；文本：字号 '+s.fs_pass+'/'+s.fs_items+'，字色 '+s.fc_pass+'/'+s.fc_items+'，字重 '+s.fw_pass+'/'+s.fw_items+'，截断 '+s.tr_pass+'/'+s.tr_items);}"
             "if(dd.S4){var s=dd.S4;setFormulaBox('formula-s4','(0.4 × '+s.depth_sim.toFixed(3)+' + 0.3 × '+s.level_cos.toFixed(3)+' + 0.3 × '+s.parent_pres.toFixed(3)+') × 100',s.score,'深度相似度='+s.depth_sim.toFixed(3)+'（1 - |'+s.maxf+'-'+s.maxh+'| / '+(Math.max(s.maxf,s.maxh)||1)+'），层级余弦='+s.level_cos.toFixed(3)+'，父子保持率='+s.parent_pres.toFixed(3)+'（'+s.preserved+'/'+s.checked+'）');}"
             "if(dd.S5){var s=dd.S5;var cats=['Container','Text','Visual','Interactive','Other'];var fv=cats.map(function(c){return (s.fc[c]/s.ftot).toFixed(3);});var hv=cats.map(function(c){return (s.hc[c]/s.htot).toFixed(3);});setFormulaBox('formula-s5','cos(['+fv.join(', ')+'], ['+hv.join(', ')+']) × 100',s.score,'五类：容器/文本/视觉/交互/其他，占比 = 该类节点数 / 总节点数；Figma '+s.ftot+' / 鸿蒙 '+s.htot);}"
             "if(dd.S6){var s=dd.S6;setFormulaBox('formula-s6','(1 - |'+s.nh+' - '+s.nf+'| / max('+s.nh+', '+s.nf+')) × 100',s.score,'Figma '+s.nf+' 节点，鸿蒙 '+s.nh+' 节点');}"
             "}"
             "function gradeStars(score){"
             "var full=Math.floor(score/20);"
             "var half=(score/20-full)>=0.5?1:0;"
             "var empty=5-full-half;"
             "var s='';"
             "for(var i=0;i<full;i++){s+='<span>★</span>';}"
             "if(half){s+='<span class=\"star-half\">★</span>';}"
             "for(var i=0;i<empty;i++){s+='<span class=\"star-empty\">★</span>';}"
             "return s;}"
             "function updateAlignInfo(mode){"
             "var card=document.getElementById('align-info-card');"
             "if(!card){return;}"
             "var info=FIDELITY_ALIGN_INFO;"
             "var html='';"
             "if(mode==='original_raw'){"
             "html='<div class=\"align-info-row\"><b>对齐状态</b>：未对齐（基准模式）</div>';"
             "html+='<div class=\"align-info-row\"><b>评测坐标</b>：对齐前(ox/oy)</div>';"
             "}else{"
             "var statusStr=info.failed?'对齐失败':'已对齐'+(info.converged?'（收敛）':'（未收敛）');"
             "html='<div class=\"align-info-row\"><b>对齐状态</b>：'+statusStr+'</div>';"
             "html+='<div class=\"align-info-row\"><b>系统性偏移</b>：dx='+info.dx.toFixed(4)+'('+(info.dx*RW_F).toFixed(1)+'px) dy='+info.dy.toFixed(4)+'('+(info.dy*RH_F).toFixed(1)+'px)</div>';"
             "html+='<div class=\"align-info-row\"><b>锚点数</b>：'+info.n_anchor+'  <b>残差</b>：'+info.residual.toFixed(4)+'</div>';"
             "if(mode==='aligned'){"
             "html+='<div class=\"align-info-row\"><b>评测坐标</b>：对齐后(nx/ny)</div>';"
             "}else{"
             "html+='<div class=\"align-info-row\"><b>评测坐标</b>：对齐前(ox/oy)</div>';"
             "}"
             "if(info.rounds_detail&&info.rounds_detail.length>0){"
             "html+='<div class=\"align-info-row\" style=\"margin-top:6px;font-size:12px;color:#555\"><b>对齐明细</b>：';"
             "info.rounds_detail.forEach(function(rd,i){"
             "html+='tx='+rd.tx.toFixed(4)+', ty='+rd.ty.toFixed(4)+', 锚点='+rd.n_anchors+', 残差='+rd.residual_median.toFixed(4)+'　';"
             "});"
             "html+='</div>';"
             "}}"
             "card.innerHTML=html;"
             "var desc=document.getElementById('mode-desc');"
             "if(desc){"
             "var descs={"
             "'aligned':'<b>修正模式</b>：对齐后用 nx/ny 评测。<br>· 配对坐标：nx/ny（对齐后）<br>· 评测坐标：nx/ny（对齐后）<br>· 鸿蒙端图片：对齐后<br>· 适用：设计稿缺顶部栏等系统性偏移场景',"
             "'original_aligned':'<b>诊断模式</b>：对齐前评测。<br>· 配对坐标：nx/ny（对齐后，提升配对率）<br>· 评测坐标：ox/oy（对齐前，反映真实偏移）<br>· 鸿蒙端图片：原始<br>· 适用：同分辨率+实现端有偏移的场景',"
             "'original_raw':'<b>基准模式</b>：不对齐评测。<br>· 配对坐标：ox/oy（原始）<br>· 评测坐标：ox/oy（原始）<br>· 鸿蒙端图片：原始<br>· 适用：无系统性偏移的场景'"
             "};"
             "desc.innerHTML=descs[mode]||'';"
             "}"
             "}"
             "function updateImages(mode){"
             "var harmonyImg=FIDELITY_MODE_IMG_MAP[mode]||'visual/harmony_normalized.png';"
             "var imgH=document.getElementById('compare-img-harmony');"
             "if(imgH){imgH.src=harmonyImg;}"
             "var imgF=document.getElementById('compare-img-figma');"
             "if(imgF){imgF.src=FIDELITY_FIGMA_IMG;}"
             "/* 弹框里的鸿蒙图片也要同步切换 */"
             "var popupH=document.getElementById('popup-harmony-img');"
             "if(popupH){popupH.src=harmonyImg;}"
             "if(typeof drawPairLines==='function'){setTimeout(drawPairLines,50);}"
             "var matchImgs=FIDELITY_MODE_MATCH_IMG[mode];"
             "if(matchImgs){"
             "var refImg=document.getElementById('match-img-ref');"
             "var candImg=document.getElementById('match-img-cand');"
             "if(refImg){refImg.src=matchImgs[0];refImg.setAttribute('onclick','window.open(\\''+matchImgs[0]+'\\')');}"
             "if(candImg){candImg.src=matchImgs[1];candImg.setAttribute('onclick','window.open(\\''+matchImgs[1]+'\\')');}"
             "}"
             "}"
             "function updateModuleVisibility(mode){"
             "var alignModule=document.getElementById('module-align-process');"
             "if(alignModule){alignModule.style.display=(mode==='original_raw')?'none':'';}"
             "}"
             "function updatePairTable(mode){"
            "var modeData=FIDELITY_MODE_PAIRS[mode];"
            "if(!modeData){return;}"
            "var rows=document.querySelectorAll('#pair-table tbody tr');"
            "rows.forEach(function(r,i){"
            "var p=modeData[i];"
            "if(!p){r.classList.add('filter-hidden');return;}"
            "r.classList.remove('filter-hidden');"
            "r.setAttribute('data-idx',p.idx);"
            "r.setAttribute('data-ok',p.ok?'1':'0');"
            "r.setAttribute('data-fail-reasons',(p.fail_reasons&&p.fail_reasons.length)?p.fail_reasons.join(';'):'');"
            "r.setAttribute('data-info-reasons',(p.info_reasons&&p.info_reasons.length)?p.info_reasons.join(';'):'');"
            "r.setAttribute('data-fx',p.fx!=null?p.fx.toFixed(6):'');"
            "r.setAttribute('data-fy',p.fy!=null?p.fy.toFixed(6):'');"
            "r.setAttribute('data-fw',p.fw!=null?p.fw.toFixed(6):'');"
            "r.setAttribute('data-fh',p.fh!=null?p.fh.toFixed(6):'');"
            "r.setAttribute('data-hx',p.hx!=null?p.hx.toFixed(6):'');"
            "r.setAttribute('data-hy',p.hy!=null?p.hy.toFixed(6):'');"
            "r.setAttribute('data-hw',p.hw!=null?p.hw.toFixed(6):'');"
            "r.setAttribute('data-hh',p.hh!=null?p.hh.toFixed(6):'');"
            "r.setAttribute('data-iou',p.iou.toFixed(3));"
            "r.setAttribute('data-dx',p.dx!=null?p.dx.toFixed(6):'');"
            "r.setAttribute('data-dy',p.dy!=null?p.dy.toFixed(6):'');"
            "r.setAttribute('data-dw',p.dw!=null?p.dw.toFixed(6):'');"
            "r.setAttribute('data-dh',p.dh!=null?p.dh.toFixed(6):'');"
            "r.setAttribute('data-textratio',p.text_ratio!=null?p.text_ratio.toFixed(6):'');"
            "r.setAttribute('data-ftype',p.f_type||'');"
            "r.setAttribute('data-htype',p.h_type||'');"
            "r.setAttribute('data-flabel',p.f_label||'');"
            "r.setAttribute('data-hlabel',p.h_label||'');"
            "r.setAttribute('data-ftext',p.f_text||'');"
            "r.setAttribute('data-htext',p.h_text||'');"
            "r.setAttribute('data-fwpx',p.f_wpx!=null?p.f_wpx:'');"
            "r.setAttribute('data-fhpx',p.f_hpx!=null?p.f_hpx:'');"
            "r.setAttribute('data-hwpx',p.h_wpx!=null?p.h_wpx:'');"
            "r.setAttribute('data-hhpx',p.h_hpx!=null?p.h_hpx:'');"
            "r.setAttribute('data-fxpx',p.f_xpx!=null?p.f_xpx:'');"
            "r.setAttribute('data-fypx',p.f_ypx!=null?p.f_ypx:'');"
            "r.setAttribute('data-hxpx',p.h_xpx!=null?p.h_xpx:'');"
            "r.setAttribute('data-hypx',p.h_ypx!=null?p.h_ypx:'');"
            "r.setAttribute('data-fnx',p.f_nx!=null?p.f_nx:'');"
            "r.setAttribute('data-fny',p.f_ny!=null?p.f_ny:'');"
            "r.setAttribute('data-hnx',p.h_nx!=null?p.h_nx:'');"
            "r.setAttribute('data-hny',p.h_ny!=null?p.h_ny:'');"
            "if(p.ok){r.classList.remove('row-fail');}else{r.classList.add('row-fail');}"
            "var tds=r.querySelectorAll('td');"
            "if(tds.length>=8){"
            "tds[0].textContent=p.idx;"
            "tds[1].textContent=p.f_type||'-';"
            "tds[2].textContent=(p.f_label||'-')+' '+(p.f_size_str||'');"
            "tds[3].textContent=(p.h_label||'-')+' '+(p.h_size_str||'');"
            "var dxDisp=p.dx!=null?p.dx.toFixed(4):'—';"
            "var dyDisp=p.dy!=null?p.dy.toFixed(4):'—';"
            "var dxPx=p.dx_px!=null?'('+p.dx_px.toFixed(1):'';"
            "var dyPx=p.dy_px!=null?','+p.dy_px.toFixed(1)+'px)':'';"
            "tds[4].innerHTML='<span'+(p.dx!=null&&p.dx>0.015?' class=\"bad-val\"':'')+'>'+dxDisp+'</span>, <span'+(p.dy!=null&&p.dy>0.015?' class=\"bad-val\"':'')+'>'+dyDisp+'</span> <span style=\"font-size:11px;color:#999\">'+dxPx+dyPx+'</span>';"
            "var dwDisp=p.is_text?'—':(p.dw!=null?p.dw.toFixed(4):'—');"
            "var dhDisp=p.dh!=null?p.dh.toFixed(4):'—';"
            "var dwPx=p.dw_px!=null?'('+p.dw_px.toFixed(1):'';"
            "var dhPx=p.dh_px!=null?','+p.dh_px.toFixed(1)+'px)':'';"
            "tds[5].innerHTML='<span'+(!p.is_text&&p.dw!=null&&p.dw>0.02?' class=\"bad-val\"':'')+'>'+dwDisp+'</span>, <span'+(p.dh!=null&&p.dh>0.02?' class=\"bad-val\"':'')+'>'+dhDisp+'</span> <span style=\"font-size:11px;color:#999\">'+dwPx+dhPx+'</span>';"
            "tds[6].textContent=p.iou.toFixed(3);"
            "tds[7].innerHTML='<span class=\"badge '+(p.ok?'badge-pass':'badge-fail')+'\">'+(p.ok?'✓合格':'✗'+(p.fail_reasons&&p.fail_reasons.length?p.fail_reasons.join('/'):'不合格'))+'</span>';"
            "}"
            "});"
            "if(document.getElementById('pair-table')){paginate('pair-table',1);}"
            "}"
             "function switchMode(mode){"
             "if(!FIDELITY_MODES_DATA[mode]){return;}"
             "FIDELITY_CURRENT_MODE=mode;"
             "document.querySelectorAll('.mode-tab').forEach(function(t){t.classList.remove('active');});"
             "var activeTab=document.querySelector('.mode-tab[data-mode=\"'+mode+'\"]');"
             "if(activeTab){activeTab.classList.add('active');}"
             "var md=FIDELITY_MODES_DATA[mode];"
             "var scoreEl=document.getElementById('float-mode-score');"
             "if(scoreEl){scoreEl.textContent=md.total.toFixed(1);}"
             "var pcEl=document.getElementById('pair-count');"
             "if(pcEl){pcEl.textContent=md.n_pairs;}"
             "updateFormulas(mode);"
             "updateDimScores(mode);"
             "updateAlignInfo(mode);"
             "updatePairTable(mode);"
             "updateImages(mode);"
             "renderBoxes(mode);"
             "updateModuleVisibility(mode);"
             "resetVisControls();"
             "}"
             "function updateFormulas(mode){"
             "var md=FIDELITY_MODES_DATA[mode];if(!md)return;"
             "var dd=md.dims_detail,d=dd.S1||{};"
             "setFormulaBox('formula-s1',d.pass+' / '+d.total+' × 100',md.dims.S1,'共 '+d.total+' 个配对，合格 '+d.pass+'，不合格 '+(d.total-d.pass));"
             "d=dd.S2||{};"
             "var m2=d.missing||0,e2=d.extra||0;"
             "if(Array.isArray(m2)){m2=m2.length;}if(Array.isArray(e2)){e2=e2.length;}"
             "setFormulaBox('formula-s2',d.matched+' / max('+d.f_count+', '+d.h_count+') × 100',md.dims.S2,'匹配 '+(d.matched+d.fuzzy_count)+'：精确 '+d.matched+'，模糊 '+d.fuzzy_count+'；缺失 '+m2+'；多余 '+e2);"
             "d=dd.S3||{};"
             "setFormulaBox('formula-s3',d.non_text_score.toFixed(1)+' × 0.2 + '+d.text_score.toFixed(1)+' × 0.8',md.dims.S3,'非文本：背景色 '+d.color_pass+'/'+d.color_items+'，透明度 '+d.op_pass+'/'+d.op_items+'，圆角 '+d.cr_pass+'/'+d.cr_items+'；文本：字号 '+d.fs_pass+'/'+d.fs_items+'，字色 '+d.fc_pass+'/'+d.fc_items+'，字重 '+d.fw_pass+'/'+d.fw_items+'，截断 '+d.tr_pass+'/'+d.tr_items);"
             "d=dd.S4||{};"
             "setFormulaBox('formula-s4','(0.4 × '+d.depth_sim.toFixed(3)+' + 0.3 × '+d.level_cos.toFixed(3)+' + 0.3 × '+d.parent_pres.toFixed(3)+') × 100',md.dims.S4,'深度相似度='+d.depth_sim.toFixed(3)+'（1 - |'+d.maxf+'-'+d.maxh+'| / '+(Math.max(d.maxf,d.maxh)||1)+'），层级余弦='+d.level_cos.toFixed(3)+'，父子保持率='+d.parent_pres.toFixed(3)+'（'+d.preserved+'/'+d.checked+'）');"
             "d=dd.S5||{};"
             "var fc=d.fc||{},hc=d.hc||{};"
             "var cats=['Container','Text','Visual','Interactive','Other'];"
             "var fv=cats.map(function(c){return fc[c]?(fc[c]/d.ftot).toFixed(3):'0.000';}).join(', ');"
             "var hv=cats.map(function(c){return hc[c]?(hc[c]/d.htot).toFixed(3):'0.000';}).join(', ');"
             "setFormulaBox('formula-s5','cos(['+fv+'], ['+hv+']) × 100',md.dims.S5,'五类：容器/文本/视觉/交互/其他，占比 = 该类节点数 / 总节点数；Figma '+d.ftot+' / 鸿蒙 '+d.htot);"
             "d=dd.S6||{};"
             "setFormulaBox('formula-s6','(1 - |'+d.nh+' - '+d.nf+'| / max('+d.nh+', '+d.nf+')) × 100',md.dims.S6,'Figma '+d.nf+' 节点，鸿蒙 '+d.nh+' 节点');"
             "}"
             "function switchRangeParent(range,btn){"
             "if(btn){document.querySelectorAll('#range-switcher .range-btn').forEach(function(b){b.classList.remove('active');});btn.classList.add('active');}"
             "updateRangeDesc(range);"
             "try{if(window.parent&&window.parent!==window){window.parent.postMessage({type:'switchRange',range:range},'*');}}catch(e){}"
             "}"
             "var RANGE_DESCS={"
             "'original':'<b>原始树</b>：全树参与对比（visual_leaf + visual_container + transparent + noise），适合全貌概览',"
             "'denoised':'<b>过滤树</b>：仅 visual_leaf + visual_container 参与对比，过滤透明容器和噪音节点',"
             "'leaf':'<b>纯叶子</b>：仅 visual_leaf 参与对比，只看直接渲染像素的叶子节点'"
             "};"
             "function updateRangeDesc(range){"
             "var el=document.getElementById('range-desc');if(!el)return;"
             "var desc=RANGE_DESCS[range]||'';"
             "el.innerHTML=desc?"
             "'<div style=\"font-weight:600;color:#2d3436;margin-bottom:4px\">当前对比范围</div>'+desc:"
             "\"\";"
             "}"
             "function initRangeSwitcher(){"
             "var rs=document.getElementById('range-switcher');if(!rs)return;"
             "rs.style.display='flex';"
             "var activeBtn=rs.querySelector('.range-btn.active');"
             "if(!activeBtn){var firstBtn=rs.querySelector('.range-btn');if(firstBtn){firstBtn.classList.add('active');}};"
             "var curRange=rs.querySelector('.range-btn.active');if(curRange){updateRangeDesc(curRange.dataset.range);}"
             "}"
             "window.addEventListener('message',function(e){"
             "if(e.data&&e.data.type==='syncRange'&&e.data.range){"
             "var rs=document.getElementById('range-switcher');if(!rs)return;"
             "rs.querySelectorAll('.range-btn').forEach(function(b){b.classList.remove('active');});"
             "var myBtn=rs.querySelector('.range-btn[data-range=\"'+e.data.range+'\"]');if(myBtn){myBtn.classList.add('active');}"
             "updateRangeDesc(e.data.range);"
             "}"
             "});"
             "function resetVisControls(){"
             "var ctrls=document.querySelector('.controls');"
             "if(!ctrls)return;"
             "ctrls.querySelectorAll('button').forEach(function(b){b.classList.remove('active');});"
             "document.querySelectorAll('.box').forEach(function(b){b.classList.add('hidden');});"
             "var svg=document.getElementById('pair-svg');"
             "if(svg){svg.style.display='none';svg.innerHTML='';}"
             "if(typeof linesVisible!=='undefined'){linesVisible=false;}}"

             "document.addEventListener('DOMContentLoaded',function(){"
             "switchMode(FIDELITY_DEFAULT_MODE);"
             "initRangeSwitcher();"
             "});"
             "function paginate(tableId,page){"
             "var rows=document.querySelectorAll('#'+tableId+' tbody tr');"
             "var visibleRows=Array.prototype.filter.call(rows,function(r){return !r.classList.contains('filter-hidden');});"
             "var total=visibleRows.length;"
             "var totalPages=Math.ceil(total/PAGE_SIZE)||1;"
             "if(page<1)page=1;if(page>totalPages)page=totalPages;"
             "rows.forEach(function(r){r.style.display='none';});"
             "visibleRows.forEach(function(r,i){r.style.display=(i>=(page-1)*PAGE_SIZE&&i<page*PAGE_SIZE)?'':'none';});"
             "var pag=document.getElementById(tableId+'-pagination');"
             "if(!pag)return;"
             "pag.innerHTML='';"
             "var first=document.createElement('button');"
             "first.textContent='首页';"
             "first.disabled=page<=1;"
             "first.onclick=function(){paginate(tableId,1);};"
             "pag.appendChild(first);"
             "var prev=document.createElement('button');"
             "prev.textContent='上一页';"
             "prev.disabled=page<=1;"
             "prev.onclick=function(){paginate(tableId,page-1);};"
             "pag.appendChild(prev);"
             "var info=document.createElement('span');"
             "info.className='page-info';"
             "info.textContent='第 '+page+' / '+totalPages+' 页（共 '+total+' 条）';"
             "pag.appendChild(info);"
             "var next=document.createElement('button');"
             "next.textContent='下一页';"
             "next.disabled=page>=totalPages;"
             "next.onclick=function(){paginate(tableId,page+1);};"
             "pag.appendChild(next);"
             "var last=document.createElement('button');"
             "last.textContent='尾页';"
             "last.disabled=page>=totalPages;"
             "last.onclick=function(){paginate(tableId,totalPages);};"
             "pag.appendChild(last);}"
             "function filterTableRows(tableId,filter,btn){"
             "var rows=document.querySelectorAll('#'+tableId+' tbody tr');"
             "rows.forEach(function(r){"
             "var ok=r.getAttribute('data-ok')==='1',cat=r.getAttribute('data-cat')||'';"
             "var show=(filter==='all')"
             "||(filter==='pass'&&ok)"
             "||(filter==='fail'&&!ok)"
             "||(filter===cat);"
             "r.classList.toggle('filter-hidden',!show);});"
             "if(btn){btn.parentNode.querySelectorAll('button').forEach(function(b){b.classList.remove('active');});btn.classList.add('active');}"
             "paginate(tableId,1);}"
             "function initThFilters(){"
             "document.querySelectorAll('.th-filter').forEach(function(th){"
             "var tableId=th.closest('table').id;var filterType=th.getAttribute('data-filter');"
             "if(!filterType||!tableId)return;"
             "th.addEventListener('click',function(e){"
             "if(e.target.closest('.th-help'))return;"
             "e.stopPropagation();e.preventDefault();"
             "document.querySelectorAll('.th-filter-menu.show').forEach(function(m){if(m.parentNode!==th)m.classList.remove('show');});"
             "var menu=th.querySelector('.th-filter-menu');"
             "if(!menu){"
             "menu=document.createElement('div');menu.className='th-filter-menu';"
             "var options=[];"
             "if(filterType==='type'){"
             "var vals={};document.querySelectorAll('#'+tableId+' tbody tr').forEach(function(r){var v=r.getAttribute('data-type')||'';if(v)vals[v]=true;});"
             "options=[['all','全部']];Object.keys(vals).sort().forEach(function(v){options.push([v,v]);});"
             "}else if(filterType==='qual'){"
            "if(tableId==='pair-table'){options=[['all','全部'],['pass','合格'],['位置不合格','位置不合格'],['尺寸不合格','尺寸不合格'],['样式不合格','样式不合格']];}"
            "else{options=[['all','全部'],['pass','已匹配'],['fail','未匹配']];}"
            "}"
             "options.forEach(function(o){var d=document.createElement('div');d.setAttribute('data-val',o[0]);d.textContent=o[1];d.addEventListener('click',function(e){e.stopPropagation();thFilterRows(tableId,filterType,o[0]);menu.querySelectorAll('div').forEach(function(x){x.classList.remove('checked');});d.classList.add('checked');menu.classList.remove('show');});menu.appendChild(d);});"
             "th.appendChild(menu);"
             "}"
             "menu.classList.toggle('show');"
             "});"
             "});"
             "document.addEventListener('click',function(){document.querySelectorAll('.th-filter-menu.show').forEach(function(m){m.classList.remove('show');});});"
             "}"
             "function initThHelpTips(){"
             "document.querySelectorAll('.th-help').forEach(function(el){"
             "el.addEventListener('mouseenter',function(){"
             "var tip=el.querySelector('.tip');if(!tip||!tip.textContent)return;"
             "var f=document.createElement('div');f.className='th-tip-floating';f.textContent=tip.textContent;document.body.appendChild(f);"
             "var r=el.getBoundingClientRect();"
             "f.style.left=(r.left+r.width/2-f.offsetWidth/2)+'px';"
             "f.style.top=(r.top-f.offsetHeight-8)+'px';"
             "el._tipFloating=f;"
             "});"
             "el.addEventListener('mouseleave',function(){if(el._tipFloating){el._tipFloating.remove();el._tipFloating=null;}});"
             "});"
             "}"
             "function thFilterRows(tableId,filterType,val){"
             "var rows=document.querySelectorAll('#'+tableId+' tbody tr');"
             "rows.forEach(function(r){"
             "var show=true;"
             "if(filterType==='type'){var tv=r.getAttribute('data-type')||'';show=(val==='all')||(tv===val);}"
            "else if(filterType==='qual'){var ok=r.getAttribute('data-ok')==='1';show=(val==='all')||(val==='pass'&&ok)||(val==='fail'&&!ok);if(!ok&&val!=='all'&&val!=='pass'&&val!=='fail'){var fr=r.getAttribute('data-fail-reasons')||'';show=fr.indexOf(val)>=0;}}"
             "r.classList.toggle('filter-hidden',!show);"
             "});"
             "paginate(tableId,1);"
             "}"
             "document.addEventListener('DOMContentLoaded',function(){"
             "document.querySelectorAll('section > h2').forEach(function(h){"
             "h.addEventListener('click',function(){h.parentNode.classList.toggle('collapsed');});"
             "});"
             "document.querySelectorAll('table').forEach(function(t){"
             "if(t.parentNode.classList.contains('table-wrap'))return;"
             "var w=document.createElement('div');w.className='table-wrap';"
             "t.parentNode.insertBefore(w,t);w.appendChild(t);});"
             "['pair-table','unf-mini-table','unh-mini-table','unf-table','unh-table','s4-parent-table'].forEach(function(id){"
             "if(document.getElementById(id)){paginate(id,1);}});"
             "initThFilters();"
             "initThHelpTips();"
             "function setBox(el,x,y,w,h,ok){"
             "if(x===''){el.style.display='none';return;}"
             "el.style.display='block';"
             "el.className='popup-box '+(ok?'pass':'fail');"
             "el.style.left=x+'%';el.style.top=y+'%';el.style.width=w+'%';el.style.height=h+'%';}"
             "var popups=[];"
             "function hideAllPopups(){"
             "popups.forEach(function(p){p.el.classList.remove('show');"
             "if(p.active){p.active.classList.remove('row-active');p.active=null;}});"
             "document.querySelectorAll('.anno-line,.anno-panel,.popup-box-other,.popup-box-parent,.depth-label').forEach(function(e){e.remove();});"
             "document.querySelectorAll('.popup-box').forEach(function(e){"
             "if(e.id==='popup-fbox'||e.id==='popup-hbox'||e.id==='unf-popup-box'||e.id==='unh-popup-box'||e.id==='unmatched-popup-box'){e.style.display='none';e.style.borderStyle='';e.style.borderColor='';e.style.background='';e.style.boxShadow='';}"
             "else{e.remove();}});}"
             "function setAnnotations(wrapId,x,y,w,h,ox,oy,ow,oh,iou,vx,vy,vw,vh){"
             "var wrap=document.getElementById(wrapId);if(!wrap)return;"
             "wrap.querySelectorAll('.anno-line,.anno-panel,.popup-box-other,.popup-box-parent,.depth-label').forEach(function(e){e.remove();});"
             "if(!x||x==='')return;"
             "var xf=parseFloat(x),yf=parseFloat(y),wf=parseFloat(w),hf=parseFloat(h);"
             "var xL=document.createElement('div');xL.className='anno-line h-dash';xL.style.left='0%';xL.style.top=y+'%';xL.style.width=x+'%';wrap.appendChild(xL);"
             "var yL=document.createElement('div');yL.className='anno-line v-dash';yL.style.left=x+'%';yL.style.top='0%';yL.style.height=y+'%';wrap.appendChild(yL);"
             "var wL=document.createElement('div');wL.className='anno-line h-dash green';wL.style.left=x+'%';wL.style.top=(yf+hf)+'%';wL.style.width=w+'%';wrap.appendChild(wL);"
             "var hL=document.createElement('div');hL.className='anno-line v-dash green';hL.style.left=(xf+wf)+'%';hL.style.top=y+'%';hL.style.height=h+'%';wrap.appendChild(hL);"
             "if(ox&&ox!==''){"
             "var oB=document.createElement('div');oB.className='popup-box-other';oB.style.display='block';oB.style.left=ox+'%';oB.style.top=oy+'%';oB.style.width=ow+'%';oB.style.height=oh+'%';wrap.appendChild(oB);}"
             "var p=document.createElement('div');p.className='anno-panel';"
             "function ai(k,c,v){var it=document.createElement('div');it.className='anno-item';"
             "var ks=document.createElement('span');ks.className='anno-key';ks.style.color=c;ks.textContent=k;"
             "var vs=document.createElement('span');vs.className='anno-val';vs.textContent=v;"
             "it.appendChild(ks);it.appendChild(vs);p.appendChild(it);}"
             "ai('x','#2980b9',vx?(parseFloat(vx)/100).toFixed(4):(xf/100).toFixed(4));ai('y','#2980b9',vy?(parseFloat(vy)/100).toFixed(4):(yf/100).toFixed(4));"
             "ai('w','#27ae60',vw?(parseFloat(vw)/100).toFixed(4):(wf/100).toFixed(4));ai('h','#27ae60',vh?(parseFloat(vh)/100).toFixed(4):(hf/100).toFixed(4));"
             "if(ox&&ox!==''){ai('IoU','#8e44ad',parseFloat(iou).toFixed(3));}"
             "wrap.appendChild(p);}"
             "function setAnnotationsPosSize(wrapId,x,y,w,h,ox,oy,ow,oh,iou,vx,vy,vw,vh){"
             "var wrap=document.getElementById(wrapId);if(!wrap)return;"
             "wrap.querySelectorAll('.anno-line,.anno-panel,.popup-box-other,.popup-box-parent,.depth-label').forEach(function(e){e.remove();});"
             "if(!x||x==='')return;"
             "var xf=parseFloat(x),yf=parseFloat(y),wf=parseFloat(w),hf=parseFloat(h);"
             "var xL=document.createElement('div');xL.className='anno-line h-dash';xL.style.left='0%';xL.style.top=y+'%';xL.style.width=x+'%';wrap.appendChild(xL);"
             "var yL=document.createElement('div');yL.className='anno-line v-dash';yL.style.left=x+'%';yL.style.top='0%';yL.style.height=y+'%';wrap.appendChild(yL);"
             "if(ox&&ox!==''){"
             "var oB=document.createElement('div');oB.className='popup-box-other';oB.style.display='block';oB.style.left=ox+'%';oB.style.top=oy+'%';oB.style.width=ow+'%';oB.style.height=oh+'%';wrap.appendChild(oB);}"
             "var p=document.createElement('div');p.className='anno-panel';"
             "function ai(k,c,v){var it=document.createElement('div');it.className='anno-item';"
             "var ks=document.createElement('span');ks.className='anno-key';ks.style.color=c;ks.textContent=k;"
             "var vs=document.createElement('span');vs.className='anno-val';vs.textContent=v;"
             "it.appendChild(ks);it.appendChild(vs);p.appendChild(it);}"
             "ai('x','#2980b9',vx?(parseFloat(vx)/100).toFixed(4):(xf/100).toFixed(4));ai('y','#2980b9',vy?(parseFloat(vy)/100).toFixed(4):(yf/100).toFixed(4));"
             "ai('w','#27ae60',vw?(parseFloat(vw)/100).toFixed(4):(wf/100).toFixed(4));ai('h','#27ae60',vh?(parseFloat(vh)/100).toFixed(4):(hf/100).toFixed(4));"
             "if(ox&&ox!==''){ai('IoU','#8e44ad',parseFloat(iou).toFixed(3));}"
             "wrap.appendChild(p);}"
             "function setAnnotationsTextStyle(wrapId,x,y,w,h,ox,oy,ow,oh,iou,vx,vy,vw,vh,tstyle){"
             "var wrap=document.getElementById(wrapId);if(!wrap)return;"
             "wrap.querySelectorAll('.anno-line,.anno-panel,.popup-box-other,.popup-box-parent,.depth-label').forEach(function(e){e.remove();});"
             "if(!x||x==='')return;"
             "var p=document.createElement('div');p.className='anno-panel';"
             "function ai(k,c,v){var it=document.createElement('div');it.className='anno-item';var ks=document.createElement('span');ks.className='anno-key';ks.style.color=c;ks.textContent=k;var vs=document.createElement('span');vs.className='anno-val';vs.textContent=v;it.appendChild(ks);it.appendChild(vs);p.appendChild(it);}"
             "if(tstyle){var ts=JSON.parse(tstyle);"
             "if(ts.fontSize)ai('字号','#2980b9',ts.fontSize.f_val+'px→'+ts.fontSize.h_val+'fp (换算'+ts.fontSize.figma_fp+'fp,差'+ts.fontSize.diff+') '+(ts.fontSize.ok?'✓':'✗'));"
             "if(ts.fontColor)ai('字色','#e74c3c',ts.fontColor.f_val+'→'+ts.fontColor.h_val+' (ΔE'+ts.fontColor.de+') '+(ts.fontColor.ok?'✓':'✗'));"
             "if(ts.fontWeight)ai('字重','#8e44ad',ts.fontWeight.f_val+'→'+ts.fontWeight.h_val+' (差'+ts.fontWeight.diff+') '+(ts.fontWeight.ok?'✓':'✗'));"
             "if(ts.truncation)ai('截断','#e67e22','压缩比'+ts.truncation.width_ratio+' '+ts.truncation.risk+' ('+ts.truncation.score+'分)');}"
             "wrap.appendChild(p);}"
             "function setAnnotationsNonText(wrapId,x,y,w,h,ox,oy,ow,oh,iou,vx,vy,vw,vh,ntstyle){"
             "var wrap=document.getElementById(wrapId);if(!wrap)return;"
             "wrap.querySelectorAll('.anno-line,.anno-panel,.popup-box-other,.popup-box-parent,.depth-label').forEach(function(e){e.remove();});"
             "if(!x||x==='')return;"
             "var p=document.createElement('div');p.className='anno-panel';"
             "function ai(k,c,v){var it=document.createElement('div');it.className='anno-item';var ks=document.createElement('span');ks.className='anno-key';ks.style.color=c;ks.textContent=k;var vs=document.createElement('span');vs.className='anno-val';vs.textContent=v;it.appendChild(ks);it.appendChild(vs);p.appendChild(it);}"
             "if(ntstyle){var ts=JSON.parse(ntstyle);"
             "if(ts.color)ai('背景色','#e74c3c',ts.color.f_val+'→'+ts.color.h_val+' (ΔE'+ts.color.de+') '+(ts.color.ok?'✓':'✗'));"
             "if(ts.cornerRadius)ai('圆角','#8e44ad',ts.cornerRadius.f_val+'→'+ts.cornerRadius.h_val+' (差'+ts.cornerRadius.diff+') '+(ts.cornerRadius.ok?'✓':'✗'));"
             "if(ts.opacity)ai('透明度','#2980b9',ts.opacity.f_val+'→'+ts.opacity.h_val+' (差'+ts.opacity.diff+') '+(ts.opacity.ok?'✓':'✗'));}"
             "wrap.appendChild(p);}"
             "function bindPopup(tableId,popupId,titleId,closeId,boxes,titleFn,onShow){"
             "var popup=document.getElementById(popupId);if(!popup)return;"
             "var title=document.getElementById(titleId);"
             "var closeBtn=document.getElementById(closeId);"
             "var state={el:popup,active:null};popups.push(state);"
             "document.querySelectorAll('#'+tableId+' tbody tr').forEach(function(tr){"
             "tr.addEventListener('click',function(e){"
             "e.stopPropagation();var wasActive=(state.active===tr);hideAllPopups();"
             "if(wasActive)return;"
             "state.active=tr;tr.classList.add('row-active');"
             "title.textContent=titleFn(tr);"
             "boxes.forEach(function(b){var ok=(typeof b.ok==='function')?b.ok(tr):b.ok;"
             "setBox(b.el,tr.getAttribute(b.x),tr.getAttribute(b.y),tr.getAttribute(b.w),tr.getAttribute(b.h),ok);});"
             "if(onShow)onShow(tr);"
             "popup.classList.add('show');});});"
             "if(closeBtn){closeBtn.addEventListener('click',function(e){e.stopPropagation();hideAllPopups();});}"
             "popup.addEventListener('click',function(e){e.stopPropagation();});}"
             "var pairBoxes=["
             "{el:document.getElementById('popup-fbox'),x:'data-fx',y:'data-fy',w:'data-fw',h:'data-fh',ok:function(tr){return tr.getAttribute('data-ok')==='1';}},"
             "{el:document.getElementById('popup-hbox'),x:'data-hx',y:'data-hy',w:'data-hw',h:'data-hh',ok:function(tr){return tr.getAttribute('data-ok')==='1';}}];"
             "function pairTitleFn(tr){var idx=tr.getAttribute('data-idx');var ok=tr.getAttribute('data-ok')==='1';"
             "return '#'+idx+(ok?'  \\u2713\\u5408\\u683c':'  \\u2717\\u4e0d\\u5408\\u683c');}"
             "function pairOnShow(tr){"
             "setAnnotations('popup-fwrap',tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-iou'),tr.getAttribute('data-fnx'),tr.getAttribute('data-fny'),tr.getAttribute('data-fnw'),tr.getAttribute('data-fnh'));"
             "setAnnotations('popup-hwrap',tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-iou'),tr.getAttribute('data-hnx'),tr.getAttribute('data-hny'),tr.getAttribute('data-hnw'),tr.getAttribute('data-hnh'));}"
             "function posSizeOnShow(tr){"
             "setAnnotationsPosSize('popup-fwrap',tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-iou'),tr.getAttribute('data-fnx'),tr.getAttribute('data-fny'),tr.getAttribute('data-fnw'),tr.getAttribute('data-fnh'));"
             "setAnnotationsPosSize('popup-hwrap',tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-iou'),tr.getAttribute('data-hnx'),tr.getAttribute('data-hny'),tr.getAttribute('data-hnw'),tr.getAttribute('data-hnh'));"
             "var fb=document.getElementById('popup-fbox'),hb=document.getElementById('popup-hbox');"
             "if(fb&&fb.style.display!=='none'){fb.style.borderColor='#2980b9';}"
             "if(hb&&hb.style.display!=='none'){hb.style.borderColor='#2980b9';}}"
             "function structureOnShow(tr){"
             "var fw=document.getElementById('popup-fwrap'),hw=document.getElementById('popup-hwrap');"
             "var fbox=document.getElementById('popup-fbox'),hbox=document.getElementById('popup-hbox');"
             "if(fbox)fbox.style.display='none';if(hbox)hbox.style.display='none';"
             "var fpx=tr.getAttribute('data-fpx'),fpy=tr.getAttribute('data-fpy'),fpw=tr.getAttribute('data-fpw'),fph=tr.getAttribute('data-fph');"
             "var hpx=tr.getAttribute('data-hpx'),hpy=tr.getAttribute('data-hpy'),hpw=tr.getAttribute('data-hpw'),hph=tr.getAttribute('data-hph');"
             "var fppx=tr.getAttribute('data-fppx'),fppy=tr.getAttribute('data-fppy'),fppw=tr.getAttribute('data-fppw'),fpph=tr.getAttribute('data-fpph');"
             "var hppx=tr.getAttribute('data-hppx'),hppy=tr.getAttribute('data-hppy'),hppw=tr.getAttribute('data-hppw'),hpph=tr.getAttribute('data-hpph');"
             "function dashChild(el){if(el&&el.style.display!=='none'){el.style.borderStyle='dashed';el.style.borderColor='#2980b9';}}"
             "dashChild(fbox);dashChild(hbox);"
             "function addPBox(wrap,x,y,w,h,cls){if(!x||x==='')return;var b=document.createElement('div');b.className=cls||'popup-box-parent';b.style.display='block';b.style.left=x+'%';b.style.top=y+'%';b.style.width=w+'%';b.style.height=h+'%';if(cls==='popup-box'){b.style.borderColor='#2980b9';}wrap.appendChild(b);}"
             "addPBox(fw,fpx,fpy,fpw,fph,'popup-box');addPBox(hw,hpx,hpy,hpw,hph,'popup-box');"
             "addPBox(fw,fppx,fppy,fppw,fpph,'popup-box-parent');addPBox(hw,hppx,hppy,hppw,hpph,'popup-box-parent');"
             "var fd=tr.getAttribute('data-fdepth'),hd=tr.getAttribute('data-hdepth'),fpd=tr.getAttribute('data-fpdepth'),hpd=tr.getAttribute('data-hpdepth');"
             "var ok=tr.getAttribute('data-ok')==='1';"
             "function addPanel(wrap,cd,pd){var p=document.createElement('div');p.className='anno-panel';"
             "function ai(k,c,v){var it=document.createElement('div');it.className='anno-item';var ks=document.createElement('span');ks.className='anno-key';ks.style.color=c;ks.textContent=k;var vs=document.createElement('span');vs.className='anno-val';vs.textContent=v;it.appendChild(ks);it.appendChild(vs);p.appendChild(it);}"
             "ai('\\u5b50\\u5c42\\u7ea7','#2980b9','L'+cd);ai('\\u7236\\u5c42\\u7ea7','#e67e22','L'+pd);"
             "ai('\\u4fdd\\u6301','#00b894',ok?'\\u2713 \\u662f':'\\u2717 \\u5426');wrap.appendChild(p);}"
             "addPanel(fw,fd,fpd);addPanel(hw,hd,hpd);}"
            "function textStyleOnShow(tr){"
            "var ts=tr.getAttribute('data-tstyle');"
            "setAnnotationsTextStyle('popup-fwrap',tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-iou'),tr.getAttribute('data-fnx'),tr.getAttribute('data-fny'),tr.getAttribute('data-fnw'),tr.getAttribute('data-fnh'),ts);"
            "setAnnotationsTextStyle('popup-hwrap',tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-iou'),tr.getAttribute('data-hnx'),tr.getAttribute('data-hny'),tr.getAttribute('data-hnw'),tr.getAttribute('data-hnh'),ts);}"
            "function nonTextOnShow(tr){"
            "var ts=tr.getAttribute('data-ntstyle');"
            "setAnnotationsNonText('popup-fwrap',tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-iou'),tr.getAttribute('data-fnx'),tr.getAttribute('data-fny'),tr.getAttribute('data-fnw'),tr.getAttribute('data-fnh'),ts);"
            "setAnnotationsNonText('popup-hwrap',tr.getAttribute('data-hx'),tr.getAttribute('data-hy'),tr.getAttribute('data-hw'),tr.getAttribute('data-hh'),tr.getAttribute('data-fx'),tr.getAttribute('data-fy'),tr.getAttribute('data-fw'),tr.getAttribute('data-fh'),tr.getAttribute('data-iou'),tr.getAttribute('data-hnx'),tr.getAttribute('data-hny'),tr.getAttribute('data-hnw'),tr.getAttribute('data-hnh'),ts);}"
            "bindPopup('pair-table','pair-popup','popup-title','popup-close',pairBoxes,pairTitleFn,posSizeOnShow);"
             "bindPopup('s4-parent-table','pair-popup','popup-title','popup-close',"
             "[],"
             "function(tr){return 'S4 \\u7236\\u5b50\\u4fdd\\u6301\\u660e\\u7ec6';},"
             "structureOnShow);"
             "bindPopup('unf-mini-table','unmatched-popup','unmatched-popup-title','unmatched-popup-close',"
             "[{el:document.getElementById('unmatched-popup-box'),x:'data-fx',y:'data-fy',w:'data-fw',h:'data-fh',ok:function(){return false;}}],"
             "function(tr){var idx=tr.getAttribute('data-idx');return '#'+idx+'  Figma \\u7279\\u6709\\u8282\\u70b9';},"
             "function(tr){var img=document.getElementById('unmatched-popup-img');"
             "if(img){img.src='visual/figma_normalized.png';}"
             "var box=document.getElementById('unmatched-popup-box');"
             "if(box){box.style.borderStyle='dashed';box.style.borderColor='#e67e22';}});"
             "bindPopup('unh-mini-table','unmatched-popup','unmatched-popup-title','unmatched-popup-close',"
             "[{el:document.getElementById('unmatched-popup-box'),x:'data-hx',y:'data-hy',w:'data-hw',h:'data-hh',ok:function(){return false;}}],"
             "function(tr){var idx=tr.getAttribute('data-idx');return '#'+idx+'  \\u9e3f\\u8499 \\u7279\\u6709\\u8282\\u70b9';},"
             "function(tr){var img=document.getElementById('unmatched-popup-img');"
             "if(img){img.src='visual/harmony_normalized.png';}"
             "var box=document.getElementById('unmatched-popup-box');"
             "if(box){box.style.borderStyle='dashed';box.style.borderColor='#9b59b6';}});"
             "bindPopup('unf-table','unf-popup','unf-popup-title','unf-popup-close',"
             "[{el:document.getElementById('unf-popup-box'),x:'data-x',y:'data-y',w:'data-w',h:'data-h',ok:function(tr){return tr.getAttribute('data-ok')==='1';}}],"
             "function(tr){var idx=tr.getAttribute('data-idx');var ok=tr.getAttribute('data-ok')==='1';"
             "return '#'+idx+(ok?'  \\u2713\\u5408\\u683c':'  \\u2717\\u4e0d\\u5408\\u683c')+'  Figma \\u5168\\u91cf\\u7ec4\\u4ef6';});"
             "bindPopup('unh-table','unh-popup','unh-popup-title','unh-popup-close',"
             "[{el:document.getElementById('unh-popup-box'),x:'data-x',y:'data-y',w:'data-w',h:'data-h',ok:function(tr){return tr.getAttribute('data-ok')==='1';}}],"
             "function(tr){var idx=tr.getAttribute('data-idx');var ok=tr.getAttribute('data-ok')==='1';"
             "return '#'+idx+(ok?'  \\u2713\\u5408\\u683c':'  \\u2717\\u4e0d\\u5408\\u683c')+'  \\u9e3f\\u8499 \\u5168\\u91cf\\u7ec4\\u4ef6';});"
             "/* 详情面板：为统一表格和未匹配节点表格绑定点击事件 */\n"
             "function showDetail(tr){"
             "var header=document.getElementById('detail-panel-header');"
             "var body=document.getElementById('detail-panel-body');"
             "if(!header||!body)return;"
             "var idx=tr.getAttribute('data-idx')||'';"
             "var ok=tr.getAttribute('data-ok')==='1';"
             "var unmatched=tr.getAttribute('data-unmatched')||'';"
             "var ftype=tr.getAttribute('data-ftype')||'';"
             "var htype=tr.getAttribute('data-htype')||'';"
             "var ftext=tr.getAttribute('data-ftext')||'';"
             "var htext=tr.getAttribute('data-htext')||'';"
             "var flabel=tr.getAttribute('data-flabel')||'';"
             "var hlabel=tr.getAttribute('data-hlabel')||'';"
             "var fwpx=tr.getAttribute('data-fwpx')||'';"
             "var fhpx=tr.getAttribute('data-fhpx')||'';"
             "var hwpx=tr.getAttribute('data-hwpx')||'';"
             "var hhpx=tr.getAttribute('data-hhpx')||'';"
             "var fxpx=tr.getAttribute('data-fxpx')||'';"
             "var fypx=tr.getAttribute('data-fypx')||'';"
             "var hxpx=tr.getAttribute('data-hxpx')||'';"
             "var hypx=tr.getAttribute('data-hypx')||'';"
             "var fnx=tr.getAttribute('data-fnx')||'';"
             "var fny=tr.getAttribute('data-fny')||'';"
             "var hnx=tr.getAttribute('data-hnx')||'';"
             "var hny=tr.getAttribute('data-hny')||'';"
             "var dx=tr.getAttribute('data-dx')||'';"
             "var dy=tr.getAttribute('data-dy')||'';"
             "var dw=tr.getAttribute('data-dw')||'';"
             "var dh=tr.getAttribute('data-dh')||'';"
             "var iou=tr.getAttribute('data-iou')||'';"
             "var method=tr.getAttribute('data-method')||'';"
             "var istext=tr.getAttribute('data-istext')==='1';"
             "var textratio=tr.getAttribute('data-textratio')||'';"
             "var tstyleStr=tr.getAttribute('data-tstyle')||'';"
             "var ntstyleStr=tr.getAttribute('data-ntstyle')||'';"
             "var tstyle=tstyleStr?JSON.parse(tstyleStr):{};"
             "var ntstyle=ntstyleStr?JSON.parse(ntstyleStr):{};"
             "/* 头部 */\n"
             "header.innerHTML='#'+idx+(ok?'  \\u2713\\u5408\\u683c':'  \\u2717\\u4e0d\\u5408\\u683c');"
             "function detailRow(label,val){return '<div class=\\\"detail-row\\\"><span class=\\\"detail-label\\\">'+label+'</span><span class=\\\"detail-value\\\">'+val+'</span></div>';}"
             "/* 未匹配节点只显示基础对照 */\n"
             "if(unmatched==='f'||unmatched==='h'){"
             "var sideTitle=unmatched==='f'?'Figma':'\\u9e3f\\u8499';"
             "var sideType=unmatched==='f'?ftype:htype;"
             "var sideWpx=unmatched==='f'?fwpx:hwpx;"
             "var sideHpx=unmatched==='f'?fhpx:hhpx;"
             "var sideXpx=unmatched==='f'?fxpx:hxpx;"
             "var sideYpx=unmatched==='f'?fypx:hypx;"
             "var sideNx=unmatched==='f'?fnx:hnx;"
             "var sideNy=unmatched==='f'?fny:hny;"
             "var sideText=unmatched==='f'?ftext:htext;"
             "var sideSize=sideWpx&&sideHpx?sideWpx+'\\u00d7'+sideHpx+'px':'\\u2014';"
             "var sideCoord=sideXpx&&sideYpx?'('+sideXpx+','+sideYpx+')px':'\\u2014';"
             "var sideNorm=sideNx&&sideNy?'('+parseFloat(sideNx).toFixed(2)+'%,'+parseFloat(sideNy).toFixed(2)+'%)':'\\u2014';"
             "var sRows=detailRow('\\u7c7b\\u578b',sideType||'\\u2014')+detailRow('\\u5c3a\\u5bf8',sideSize)+detailRow('\\u5750\\u6807',sideCoord)+detailRow('\\u5f52\\u4e00\\u5316',sideNorm)+detailRow('\\u6587\\u672c',sideText||'\\u2014');"
             "var sDebugLine=tr.getAttribute('data-hdebugline')||'';"
             "if(unmatched==='h'&&sDebugLine){sRows+=detailRow('\\u9e3f\\u8499\\u8c03\\u8bd5\\u884c',sDebugLine);}"
             "body.innerHTML='<div class=\\\"detail-block\\\"><div class=\\\"detail-block-title\\\">\\u57fa\\u7840\\u5bf9\\u7167</div><div class=\\\"detail-pair-basic\\\"><div class=\\\"detail-side\\\"><h5>'+sideTitle+' \\u5bf9\\u7aef\\u7f3a\\u5931</h5>'+sRows+'</div></div></div>';"
             "return;}"
             "function sideBasic(title,type,size,coord,norm,text,hasData){"
             "if(!hasData){return '<div class=\\\"detail-side\\\"><h5>'+title+' \\u5bf9\\u7aef\\u7f3a\\u5931</h5><p style=\\\"color:#888;font-size:12px\\\">\\u2014</p></div>';}"
             "var rows='';"
             "rows+=detailRow('\\u7c7b\\u578b',type||'\\u2014');"
             "rows+=detailRow('\\u5c3a\\u5bf8',size||'\\u2014');"
             "rows+=detailRow('\\u5750\\u6807',coord||'\\u2014');"
             "rows+=detailRow('\\u5f52\\u4e00\\u5316',norm||'\\u2014');"
             "rows+=detailRow('\\u6587\\u672c',text||'\\u2014');"
             "return '<div class=\\\"detail-side\\\"><h5>'+title+'</h5>'+rows+'</div>';}"
             "var fHas=unmatched!=='h';"
             "var hHas=unmatched!=='f';"
             "var fSize=fwpx&&fhpx?fwpx+'\\u00d7'+fhpx+'px':'\\u2014';"
             "var hSize=hwpx&&hhpx?hwpx+'\\u00d7'+hhpx+'px':'\\u2014';"
             "var fCoord=fxpx&&fypx?'('+fxpx+','+fypx+')px':'\\u2014';"
             "var hCoord=hxpx&&hypx?'('+hxpx+','+hypx+')px':'\\u2014';"
             "var fNorm=fnx&&fny?'('+parseFloat(fnx).toFixed(2)+'%,'+parseFloat(fny).toFixed(2)+'%)':'\\u2014';"
             "var hNorm=hnx&&hny?'('+parseFloat(hnx).toFixed(2)+'%,'+parseFloat(hny).toFixed(2)+'%)':'\\u2014';"
             "/* 块1：两端基础对照 */\n"
             "var html='<div class=\\\"detail-block\\\">';"
             "html+='<div class=\\\"detail-block-title\\\">\\u57fa\\u7840\\u5bf9\\u7167</div>';"
             "html+='<div class=\\\"detail-pair-basic\\\">';"
             "html+=sideBasic('Figma',ftype,fSize,fCoord,fNorm,ftext,fHas);"
             "html+=sideBasic('\\u9e3f\\u8499',htype,hSize,hCoord,hNorm,htext,hHas);"
             "html+='</div></div>';"
             "/* 块2：差异摘要 */\n"
             "function diffRow3(label,fv,hv,dv,ok){"
             "var cls='detail-value';"
             "if(ok===true)cls+=' detail-ok';"
             "else if(ok===false)cls+=' detail-fail';"
             "else if(ok===null)cls+=' detail-skip';"
             "return '<div class=\\\"detail-row\\\"><span class=\\\"detail-label\\\">'+label+'</span><span class=\\\"detail-value\\\">'+(fv||'\\u2014')+'</span><span class=\\\"detail-value\\\">'+(hv||'\\u2014')+'</span><span class=\\\"'+cls+'\\\">'+(dv||'\\u2014')+'</span></div>';}"
             "html+='<div class=\\\"detail-block\\\"><div class=\\\"detail-block-title\\\">\\u5dee\\u5f02\\u6458\\u8981</div>';"
             "html+='<div class=\\\"detail-diff\\\">';"
             "html+='<div class=\\\"detail-row\\\" style=\\\"font-weight:600;color:#888;font-size:11px\\\"><span class=\\\"detail-label\\\">\\u7ef4\\u5ea6</span><span class=\\\"detail-value\\\">Figma</span><span class=\\\"detail-value\\\">\\u9e3f\\u8499</span><span class=\\\"detail-value\\\">\\u5dee\\u503c</span></div>';"
             "/* x\\u504f\\u79fb\\uff08\\u4e24\\u4fa7\\u503c\\u4e0e\\u5dee\\u503c\\u5747\\u4f7f\\u7528 eval_keys \\u6307\\u5b9a\\u7684\\u8bc4\\u6d4b\\u5750\\u6807 fx/hx\\uff0c\\u4e0e dx \\u540c\\u6e90\\uff09*/\n"
             "var fxv=tr.getAttribute('data-fx')||'';var hxv=tr.getAttribute('data-hx')||'';"
             "var fval_dx=fxv?(parseFloat(fxv)/100).toFixed(4):'\\u2014';var hval_dx=hxv?(parseFloat(hxv)/100).toFixed(4):'\\u2014';"
             "var ddx=dx?parseFloat(dx).toFixed(4):'\\u2014';var ddxpx=dx?'('+(parseFloat(dx)*RW_F).toFixed(1)+'px)':'\\u2014';"
             "html+=diffRow3('x\\u504f\\u79fb',fval_dx,hval_dx,ddx+' '+ddxpx,dx?parseFloat(dx)<=0.015:null);"
             "/* y\\u504f\\u79fb\\uff08\\u4e24\\u4fa7\\u503c\\u4e0e\\u5dee\\u503c\\u5747\\u4f7f\\u7528\\u8bc4\\u6d4b\\u5750\\u6807 fy/hy\\uff0c\\u4e0e dy \\u540c\\u6e90\\uff09*/\n"
             "var fyv=tr.getAttribute('data-fy')||'';var hyv=tr.getAttribute('data-hy')||'';"
             "var fval_dy=fyv?(parseFloat(fyv)/100).toFixed(4):'\\u2014';var hval_dy=hyv?(parseFloat(hyv)/100).toFixed(4):'\\u2014';"
             "var ddy=dy?parseFloat(dy).toFixed(4):'\\u2014';var ddypy=dy?'('+(parseFloat(dy)*RH_F).toFixed(1)+'px)':'\\u2014';"
             "html+=diffRow3('y\\u504f\\u79fb',fval_dy,hval_dy,ddy+' '+ddypy,dy?parseFloat(dy)<=0.015:null);"
             "/* \\u5bbd\\u5ea6\\u5dee\\uff08\\u6587\\u672c\\u5bf9\\u8df3\\u8fc7\\uff1b\\u4e24\\u4fa7\\u503c\\u4e0e\\u5dee\\u503c\\u5747\\u4f7f\\u7528 eval_keys \\u6307\\u5b9a\\u7684\\u8bc4\\u6d4b\\u5750\\u6807 fw/hw\\uff0c\\u4e0e dw \\u540c\\u6e90\\uff09*/\n"
             "if(!istext){"
             "var fwv=tr.getAttribute('data-fw')||'';var hwv=tr.getAttribute('data-hw')||'';"
             "var fval_dw=fwv?(parseFloat(fwv)/100).toFixed(4):'\\u2014';var hval_dw=hwv?(parseFloat(hwv)/100).toFixed(4):'\\u2014';"
             "var ddw=(!istext&&dw)?parseFloat(dw).toFixed(4):'\\u2014';var ddwpx=(!istext&&dw)?'('+(parseFloat(dw)*RW_F).toFixed(1)+'px)':'\\u2014';"
             "html+=diffRow3('\\u5bbd\\u5ea6\\u5dee',fval_dw,hval_dw,ddw+' '+ddwpx,dw?parseFloat(dw)<=0.02:null);"
             "}"
             "/* \\u9ad8\\u5ea6\\u5dee\\uff08\\u4e24\\u4fa7\\u503c\\u4e0e\\u5dee\\u503c\\u5747\\u4f7f\\u7528 eval_keys \\u6307\\u5b9a\\u7684\\u8bc4\\u6d4b\\u5750\\u6807 fh/hh\\uff0c\\u4e0e dh \\u540c\\u6e90\\uff09*/\n"
             "var fhv=tr.getAttribute('data-fh')||'';var hhv=tr.getAttribute('data-hh')||'';"
             "var fval_dh=fhv?(parseFloat(fhv)/100).toFixed(4):'\\u2014';var hval_dh=hhv?(parseFloat(hhv)/100).toFixed(4):'\\u2014';"
             "var ddh=dh?parseFloat(dh).toFixed(4):'\\u2014';var ddhpx=dh?'('+(parseFloat(dh)*RH_F).toFixed(1)+'px)':'\\u2014';"
             "html+=diffRow3('\\u9ad8\\u5ea6\\u5dee',fval_dh,hval_dh,ddh+' '+ddhpx,dh?parseFloat(dh)<=0.02:null);"
             "/* \\u5b57\\u53f7 */\n"
             "if(tstyle&&tstyle.fontSize){"
             "html+=diffRow3('\\u5b57\\u53f7',tstyle.fontSize.f_val+'px',tstyle.fontSize.h_val+'fp','\\u0394'+tstyle.fontSize.diff.toFixed(2),tstyle.fontSize.ok);"
             "}"
             "/* \\u5b57\\u91cd */\n"
             "if(tstyle&&tstyle.fontWeight){"
             "html+=diffRow3('\\u5b57\\u91cd',tstyle.fontWeight.f_val,tstyle.fontWeight.h_val,'\\u0394'+tstyle.fontWeight.diff,tstyle.fontWeight.ok);"
             "}"
             "/* \\u5b57\\u8272 */\n"
             "if(tstyle&&tstyle.fontColor){"
             "html+=diffRow3('\\u5b57\\u8272',tstyle.fontColor.f_val,tstyle.fontColor.h_val,'\\u0394E='+tstyle.fontColor.de.toFixed(2),tstyle.fontColor.ok);"
             "}"
             "/* \\u80cc\\u666f\\u8272 */\n"
             "if(ntstyle&&ntstyle.color){"
             "html+=diffRow3('\\u80cc\\u666f\\u8272',ntstyle.color.f_val,ntstyle.color.h_val,'\\u0394E='+ntstyle.color.de.toFixed(2),ntstyle.color.ok);"
             "}"
             "/* \\u5706\\u89d2 */\n"
             "if(ntstyle&&ntstyle.cornerRadius){"
             "html+=diffRow3('\\u5706\\u89d2',ntstyle.cornerRadius.f_val,ntstyle.cornerRadius.h_val,'\\u0394'+ntstyle.cornerRadius.diff.toFixed(1),ntstyle.cornerRadius.ok);"
             "}"
             "/* \\u900f\\u660e\\u5ea6 */\n"
             "if(ntstyle&&ntstyle.opacity){"
             "html+=diffRow3('\\u900f\\u660e\\u5ea6',ntstyle.opacity.f_val,ntstyle.opacity.h_val,'\\u0394'+ntstyle.opacity.diff.toFixed(4),ntstyle.opacity.ok);"
             "}"
             "html+='</div></div>';"
             "/* 块3：其他信息 */\n"
             "var otherHtml='';"
             "if(textratio){otherHtml+=detailRow('\\u6587\\u672c\\u76f8\\u4f3c\\u5ea6',parseFloat(textratio).toFixed(3));}"
             "if(iou){otherHtml+=detailRow('IoU',parseFloat(iou).toFixed(3));}"
             "if(method){otherHtml+=detailRow('\\u5339\\u914d\\u65b9\\u5f0f',method);}"
             "var hdebugline=tr.getAttribute('data-hdebugline')||'';"
             "if(hdebugline){otherHtml+=detailRow('\\u9e3f\\u8499\\u8c03\\u8bd5\\u884c',hdebugline);}"
             "if(otherHtml){html+='<div class=\\\"detail-block\\\"><div class=\\\"detail-block-title\\\">\\u5176\\u4ed6\\u4fe1\\u606f</div><div class=\\\"detail-diff\\\">'+otherHtml+'</div></div>';}"
             "/* 块4：不合格原因 */\n"
             "var failReasonsStr=tr.getAttribute('data-fail-reasons')||'';"
             "var failArr=failReasonsStr?failReasonsStr.split(';'):[];"
             "var infoReasonsStr=tr.getAttribute('data-info-reasons')||'';"
             "var infoArr=infoReasonsStr?infoReasonsStr.split(';'):[];"
             "html+='<div class=\\\"detail-block\\\"><div class=\\\"detail-block-title\\\">\\u5408\\u683c\\u5224\\u65ad</div>';"
             "html+='<div class=\\\"detail-reasons\\\">';"
             "if(infoArr.length){infoArr.forEach(function(r){html+='<span class=\\\"reason-badge reason-info\\\">\\u24d8 '+r+'</span>';});}"
             "else if(ok){html+='<span class=\\\"reason-badge reason-pass\\\">\\u2713 \\u5408\\u683c</span>';}"
             "else if(failArr.length){failArr.forEach(function(r){html+='<span class=\\\"reason-badge reason-fail\\\">\\u2717 '+r+'</span>';});}"
             "else{html+='<span class=\\\"reason-badge reason-fail\\\">\\u2717 \\u4e0d\\u5408\\u683c</span>';}"
             "html+='</div></div>';"
             "body.innerHTML=html;}"
             "/* 为统一表格和未匹配节点表格行绑定详情面板点击 */\n"
             "function bindDetail(tableId){"
             "var tbl=document.getElementById(tableId);if(!tbl)return;"
             "tbl.querySelectorAll('tbody tr').forEach(function(tr){"
             "tr.addEventListener('click',function(e){showDetail(tr);});});}"
             "bindDetail('pair-table');"
             "bindDetail('unf-mini-table');"
             "bindDetail('unh-mini-table');"
             "document.addEventListener('click',hideAllPopups);"
             "});"
             "</script>")
    # ---- 右下角浮动模式面板（按钮始终显示，详情可折叠）----
    H.append("<div class='mode-float-panel detail-collapsed' id='mode-float-panel'>"
             "<div class='float-header'>"
             "<span class='float-title'>对比模式</span>"
             f"<span style='font-size:9px;color:#999;white-space:nowrap'>生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}</span>"
             "</div>"
             "<div class='range-switcher' id='range-switcher'>"
             "<button class='range-btn' data-range='original' onclick=\"switchRangeParent('original',this)\">原始树</button>"
             "<button class='range-btn' data-range='denoised' onclick=\"switchRangeParent('denoised',this)\">过滤树</button>"
             "<button class='range-btn' data-range='leaf' onclick=\"switchRangeParent('leaf',this)\">纯叶子</button>"
             "</div>"
             "<div class='mode-switcher'>"
             "<button class='mode-tab' data-mode='aligned' onclick=\"switchMode('aligned')\">修正模式</button>"
             "<button class='mode-tab' data-mode='original_aligned' onclick=\"switchMode('original_aligned')\">诊断模式</button>"
             "<button class='mode-tab' data-mode='original_raw' onclick=\"switchMode('original_raw')\">基准模式</button>"
             "<span class='float-mode-score' id='float-mode-score'>-</span>"
             "</div>"
             "<div class='float-detail-header' onclick=\"document.getElementById('mode-float-panel').classList.toggle('detail-collapsed');var arrow=this.querySelector('.float-detail-arrow');if(arrow){arrow.style.transform=(document.getElementById('mode-float-panel').classList.contains('detail-collapsed')?'rotate(-90deg)':'rotate(0deg)');}\">"
             "<span>模式详情</span>"
             "<span class='float-detail-arrow' style='transform:rotate(-90deg)'>▼</span>"
             "</div>"
             "<div class='float-detail-body'>"
             "<div id='align-info-card' class='align-info-card'></div>"
             "<div class='mode-desc' id='mode-desc'></div>"
             "<div class='range-desc' id='range-desc' style='margin-top:8px;padding-top:6px;border-top:1px dashed #eee;color:#636e72;font-size:11px;line-height:1.6'></div>"
             f"<div style='margin-top:8px;padding-top:6px;border-top:1px dashed #eee;display:flex;align-items:center;gap:8px;flex-wrap:nowrap'>"
             f"<span class='stars' id='grade-stars'>{_grade_stars(r['total'])}</span>"
             f"</div>"
             "</div>"
             "</div>")
    H.append("</body></html>")
    path.write_text("\n".join(H), encoding="utf-8")
    return path


# ============================================================
# 汇总报告与 Tab 切换壳
# ============================================================

def build_tab_shell(N, out_dir, figma_dir=None, harmony_dir=None, page_label="页面"):
    """生成单页两级 Tab 壳（侧边栏一级 + 顶部按钮组二级）。

    Args:
        N: 页面编号
        out_dir: 输出目录
        figma_dir: Figma 原始/清洗后 JSON 所在目录（用于构建视图树数据）
        harmony_dir: 鸿蒙原始/清洗后 JSON 所在目录
        page_label: 页面标签（视图树弹窗标题用）
    """
    path = out_dir / f"report.html"
    H = []
    H.append("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>")
    H.append(f"<meta name='viewport' content='width=device-width,initial-scale=1'>")
    H.append(f"<title>Report {N}</title>")
    H.append(f"<style>{_MAIN_TAB_CSS}</style></head><body>")
    H.append("<div class='app-layout'>")
    # 侧边栏（一级导航）
    H.append("<div class='sidebar'>")
    H.append("<button class='main-tab active' data-tab='layout' onclick=\"switchMainTab('layout',this)\">布局分析</button>")
    H.append("<button class='main-tab' data-tab='visual' onclick=\"switchMainTab('visual',this)\">元素分析</button>")
    H.append("</div>")
    # 右侧区域
    H.append("<div class='main-area'>")
    # 隐藏的页面分段器（单页，openTreeModal 依赖 .page-tab.active）
    page_id = f"page-{N}"
    H.append(f"<div class='page-bar' style='display:none'><button class='page-tab active' data-page='{page_id}'>{page_label}</button></div>")
    # 布局分析面板
    H.append("<div id='main-layout' class='main-tab-content active'>")
    H.append(f"<div id='sub-original' class='sub-tab-content active'><iframe src='report_raw.html'></iframe></div>")
    H.append(f"<div id='sub-denoised' class='sub-tab-content'><iframe src='report_denoised.html'></iframe></div>")
    H.append(f"<div id='sub-leaf' class='sub-tab-content'><iframe src='report_leaf.html'></iframe></div>")
    H.append("</div>")
    # 元素分析面板
    H.append(f"<div id='main-visual' class='main-tab-content'><iframe src='visual_report.html'></iframe></div>")
    H.append("</div>")  # end main-area
    H.append("</div>")  # end app-layout
    # ---- 视图树悬浮按钮 + 弹窗 ----
    H.append("<button class='vt-fab' onclick='openTreeModal()'>"
             "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'>"
             "<path d='M3 6h18M3 12h18M3 18h18M7 6v12M17 6v12'/></svg>"
             "视图树</button>")
    H.append("<div id='vt-overlay' class='vt-overlay' onclick=\"if(event.target===this)closeTreeModal()\">")
    H.append("<div class='vt-modal'>")
    H.append("<div class='vt-header'>"
             "<span id='vt-title' class='vt-title'>视图树</span>"
             "<button class='vt-close' onclick='closeTreeModal()'>×</button>"
             "</div>")
    H.append("<div class='vt-body'>")
    # Figma 图片
    H.append("<div class='vt-img-col'>")
    H.append("<div id='vt-img-wrap-figma' class='vt-img-wrap'>"
             "<img id='vt-figma-img' onclick='onVtImageClick(event,\"figma\")'></div>")
    H.append("</div>")
    # Figma 布局树
    H.append("<div class='vt-tree-col'>")
    H.append("<div class='vt-search'>"
             "<input id='vt-search-figma' placeholder='搜索节点...' onkeydown=\"if(event.key==='Enter')searchVtTree('figma')\">"
             "<button onclick=\"searchVtTree('figma')\">搜索</button>"
             "</div>")
    H.append("<div id='vt-tree-figma' class='vt-tree'></div>")
    H.append("<div id='vt-attrs-figma' class='vt-attrs'></div>")
    H.append("</div>")
    # 鸿蒙 实现图
    H.append("<div class='vt-img-col'>")
    H.append("<div id='vt-img-wrap-harmony' class='vt-img-wrap'>"
             "<img id='vt-harmony-img' onclick='onVtImageClick(event,\"harmony\")'></div>")
    H.append("</div>")
    # 鸿蒙 布局树
    H.append("<div class='vt-tree-col'>")
    H.append("<div class='vt-search'>"
             "<input id='vt-search-harmony' placeholder='搜索节点...' onkeydown=\"if(event.key==='Enter')searchVtTree('harmony')\">"
             "<button onclick=\"searchVtTree('harmony')\">搜索</button>"
             "</div>")
    H.append("<div id='vt-tree-harmony' class='vt-tree'></div>")
    H.append("<div id='vt-attrs-harmony' class='vt-attrs'></div>")
    H.append("</div>")
    H.append("</div>")  # end vt-body
    H.append("</div>")  # end vt-modal
    H.append("</div>")  # end vt-overlay
    # 嵌入页面数据 + 视图树数据 + JS
    page_data = {page_id: {"id": page_id, "label": page_label}}
    page_json = json.dumps(page_data, ensure_ascii=False)
    tree_data = {}
    if figma_dir and harmony_dir:
        try:
            td = build_tree_data(Path(figma_dir), Path(harmony_dir), N)
            if td:
                tree_data[page_id] = td
        except Exception as e:
            print(f"  [视图树] 页面 {N} 数据构建失败: {e}")
    tree_json = json.dumps(tree_data, ensure_ascii=False)
    H.append(f"<script>const PAGE_DATA={page_json};const TREE_DATA={tree_json};{_MAIN_TAB_JS}</script>")
    H.append("</body></html>")
    path.write_text("\n".join(H), encoding="utf-8")
    return path


# ============================================================
# 视图树：树数据构建
# ============================================================

import re as _re


def _parse_harmony_bounds(bounds_str):
    """解析鸿蒙 bounds 字符串 '[x1,y1][x2,y2]' 返回 (x1, y1, x2, y2)。"""
    if not bounds_str or not isinstance(bounds_str, str):
        return None
    m = _re.match(r'\[([\d.]+),([\d.]+)\]\[([\d.]+),([\d.]+)\]', bounds_str)
    if not m:
        return None
    return float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4))


def _extract_props(node, exclude=None):
    """提取节点的所有属性（排除指定键），用于属性面板展示。"""
    exclude = exclude or set()
    props = {}
    for k, v in node.items():
        if k in exclude:
            continue
        props[k] = v
    return props


def _build_figma_tree_raw(node, rx, ry, rw, rh):
    """从原始 Figma JSON 节点构建树（读 absoluteBoundingBox）。"""
    bbox = node.get("absoluteBoundingBox") or {}
    x, y = bbox.get("x"), bbox.get("y")
    w, h = bbox.get("width"), bbox.get("height")
    nx = round((x - rx) / rw, 6) if x is not None and rw else 0
    ny = round((y - ry) / rh, 6) if y is not None and rh else 0
    nw = round(w / rw, 6) if w is not None and rw else 0
    nh = round(h / rh, 6) if h is not None and rh else 0
    return {
        "name": node.get("name", ""),
        "type": node.get("type", ""),
        "text": node.get("characters", "") if node.get("type") == "TEXT" else "",
        "nx": nx, "ny": ny, "nw": nw, "nh": nh,
        "px": round(x - rx) if x is not None else 0, "py": round(y - ry) if y is not None else 0,
        "pw": round(w) if w is not None else 0, "ph": round(h) if h is not None else 0,
        "childCount": len(node.get("children") or []),
        "props": _extract_props(node, {"children"}),
        "children": [_build_figma_tree_raw(c, rx, ry, rw, rh)
                      for c in (node.get("children") or [])],
    }


def _build_figma_tree_cleaned(node, rx, ry, rw, rh):
    """从清洗后 Figma JSON 节点构建树（读 position/size）。"""
    pos = node.get("position") or {}
    size = node.get("size") or {}
    x, y = pos.get("x"), pos.get("y")
    w, h = size.get("width"), size.get("height")
    nx = round((x - rx) / rw, 6) if x is not None and rw else 0
    ny = round((y - ry) / rh, 6) if y is not None and rh else 0
    nw = round(w / rw, 6) if w is not None and rw else 0
    nh = round(h / rh, 6) if h is not None and rh else 0
    return {
        "name": node.get("name", ""),
        "type": node.get("type", ""),
        "text": node.get("content", ""),
        "nx": nx, "ny": ny, "nw": nw, "nh": nh,
        "px": round(x - rx) if x is not None else 0, "py": round(y - ry) if y is not None else 0,
        "pw": round(w) if w is not None else 0, "ph": round(h) if h is not None else 0,
        "childCount": len(node.get("children") or []),
        "props": _extract_props(node, {"children"}),
        "children": [_build_figma_tree_cleaned(c, rx, ry, rw, rh)
                      for c in (node.get("children") or [])],
    }


def _build_harmony_tree(node, rx1, ry1, rw, rh):
    """从鸿蒙 JSON 节点构建树（读 attributes.bounds）。"""
    attrs = node.get("attributes") or {}
    bounds = _parse_harmony_bounds(attrs.get("bounds", ""))
    if bounds:
        x1, y1, x2, y2 = bounds
        nx = round((x1 - rx1) / rw, 6) if rw else 0
        ny = round((y1 - ry1) / rh, 6) if rh else 0
        nw = round((x2 - x1) / rw, 6) if rw else 0
        nh = round((y2 - y1) / rh, 6) if rh else 0
        px, py, pw, ph = round(x1 - rx1), round(y1 - ry1), round(x2 - x1), round(y2 - y1)
    else:
        nx = ny = nw = nh = 0
        px = py = pw = ph = 0
    return {
        "name": attrs.get("type", ""),
        "type": attrs.get("type", ""),
        "text": attrs.get("text", ""),
        "nx": nx, "ny": ny, "nw": nw, "nh": nh,
        "px": px, "py": py, "pw": pw, "ph": ph,
        "childCount": len(node.get("children") or []),
        "props": _extract_props(attrs),
        "children": [_build_harmony_tree(c, rx1, ry1, rw, rh)
                      for c in (node.get("children") or [])],
    }


def _get_figma_root_coords_raw(root):
    """获取原始 Figma JSON 根节点坐标。"""
    bbox = root.get("absoluteBoundingBox") or {}
    return bbox.get("x", 0), bbox.get("y", 0), bbox.get("width", 1), bbox.get("height", 1)


def _get_figma_root_coords_cleaned(root):
    """获取清洗后 Figma JSON 根节点坐标。"""
    pos = root.get("position") or {}
    size = root.get("size") or {}
    return pos.get("x", 0), pos.get("y", 0), size.get("width", 1), size.get("height", 1)


def _get_harmony_root_coords(root):
    """获取鸿蒙 JSON 根节点坐标。"""
    attrs = root.get("attributes") or {}
    bounds = _parse_harmony_bounds(attrs.get("bounds", ""))
    if bounds:
        return bounds[0], bounds[1], bounds[2] - bounds[0], bounds[3] - bounds[1]
    return 0, 0, 1, 1


def _is_harmony_format(root):
    """检测 JSON 是否为鸿蒙/React 格式（attributes/children）。

    React 布局树格式与鸿蒙一致，都用 attributes.bounds。
    """
    return isinstance(root, dict) and "attributes" in root


def build_tree_data(figma_dir, harmony_dir, N):
    """为页面 N 构建三种模式的树数据。

    Returns:
        {original: {figmaTree, harmonyTree}, denoised: {...}, leaf: {...}}
    """
    result = {}
    # 全量对比：原始 JSON
    figma_raw_path = figma_dir / "raw.json"
    harmony_raw_path = harmony_dir / "raw.json"
    if figma_raw_path.exists() and harmony_raw_path.exists():
        with open(figma_raw_path, encoding="utf-8") as f:
            froot = json.load(f)
        with open(harmony_raw_path, encoding="utf-8") as f:
            hroot = json.load(f)
        hx, hy, hw, hh = _get_harmony_root_coords(hroot)
        # 自动检测 reference 端格式：React 布局树格式与鸿蒙一致
        if _is_harmony_format(froot):
            fx, fy, fw, fh = _get_harmony_root_coords(froot)
            result["original"] = {
                "figmaTree": _build_harmony_tree(froot, fx, fy, fw, fh),
                "harmonyTree": _build_harmony_tree(hroot, hx, hy, hw, hh),
            }
        else:
            fx, fy, fw, fh = _get_figma_root_coords_raw(froot)
            result["original"] = {
                "figmaTree": _build_figma_tree_raw(froot, fx, fy, fw, fh),
                "harmonyTree": _build_harmony_tree(hroot, hx, hy, hw, hh),
            }
    # 清洗对比 + 内容元素对比：清洗后 JSON
    figma_cleaned_path = figma_dir / "cleaned.json"
    harmony_cleaned_path = harmony_dir / "cleaned.json"
    if figma_cleaned_path.exists() and harmony_cleaned_path.exists():
        with open(figma_cleaned_path, encoding="utf-8") as f:
            froot = json.load(f)
        with open(harmony_cleaned_path, encoding="utf-8") as f:
            hroot = json.load(f)
        hx, hy, hw, hh = _get_harmony_root_coords(hroot)
        # 自动检测 reference 端格式
        if _is_harmony_format(froot):
            fx, fy, fw, fh = _get_harmony_root_coords(froot)
            cleaned_data = {
                "figmaTree": _build_harmony_tree(froot, fx, fy, fw, fh),
                "harmonyTree": _build_harmony_tree(hroot, hx, hy, hw, hh),
            }
        else:
            fx, fy, fw, fh = _get_figma_root_coords_cleaned(froot)
            cleaned_data = {
                "figmaTree": _build_figma_tree_cleaned(froot, fx, fy, fw, fh),
                "harmonyTree": _build_harmony_tree(hroot, hx, hy, hw, hh),
            }
        result["denoised"] = cleaned_data
        result["leaf"] = cleaned_data  # 内容元素对比使用相同树数据
    return result


# ============================================================
# 元素分析（像素级视觉对比）报告
# ============================================================

def write_visual_report(r, out_dir):
    """生成单页元素分析 HTML 报告。"""
    out_dir = Path(out_dir)
    N = r["id"]
    path = out_dir / f"visual_report.html"

    score = r["final_baseline_score"]
    score_color = _dim_color(score)

    # 指标明细表
    metric_rows = []
    metrics_info = [
        ("SSIM 结构相似度", r["ssim"], r["ssim_score"], r["weights"]["ssim"], "[-1, 1]，越高越相似"),
        ("Edge SSIM 边缘相似度", r["edge_ssim"], r["edge_score"], r["weights"]["edge"], "[-1, 1]，越高越相似"),
        ("MAE 平均绝对误差", r["mean_abs_error"], r["mae_score"], r["weights"]["mae"], "[0, 255]，越低越好"),
        ("Color Distance 色差", r["average_color_distance"], r["color_score"], r["weights"]["color"], "RGB 欧氏距离，越低越好"),
        ("Height Delta 高度差", r["normalized_height_delta_ratio"], r["height_score"], r["weights"]["height"], "高度差异比，越低越好"),
    ]
    for name, raw, sub, weight, desc in metrics_info:
        metric_rows.append(
            f"<tr onclick=\"showMetricDetail('{_esc(name)}')\" style='cursor:pointer'>"
            f"<td>{_esc(name)}</td>"
            f"<td>{raw}</td>"
            f"<td style='color:{_dim_color(sub)};font-weight:600'>{sub}</td>"
            f"<td>{weight*100:.0f}%</td>"
            f"<td style='color:#888;font-size:12px'>{_esc(desc)}</td>"
            f"</tr>"
        )

    # 分带指标表
    band_rows = []
    for bname, bdata in r["band_metrics"].items():
        y0, y1 = bdata["y_range"]
        band_rows.append(
            f"<tr onclick=\"showBandDetail('{_esc(bname)}',{y0},{y1})\" style='cursor:pointer'>"
            f"<td>{_esc(bname)}</td>"
            f"<td>{y0}-{y1}px</td>"
            f"<td>{bdata['ssim']}</td>"
            f"<td style='color:{_dim_color(bdata['ssim_score'])}'>{bdata['ssim_score']}</td>"
            f"<td>{bdata['edge_ssim']}</td>"
            f"<td style='color:{_dim_color(bdata['edge_score'])}'>{bdata['edge_score']}</td>"
            f"<td>{bdata['mae']}</td>"
            f"</tr>"
        )

    # 问题提示
    hints_html = ""
    if r.get("issue_hints"):
        hints_items = []
        for h in r["issue_hints"]:
            sev_color = {"high": "#e74c3c", "medium": "#f39c12", "info": "#3498db"}.get(h["severity"], "#888")
            hints_items.append(
                f"<div style='border-left:3px solid {sev_color};padding:5px 10px;margin:4px 0;background:#f8f8f8'>"
                f"<span style='color:{sev_color};font-weight:600;font-size:10px'>[{h['severity'].upper()}]</span> "
                f"<strong style='font-size:11px'>{_esc(h['area'])}</strong>: <span style='font-size:11px'>{_esc(h['hint'])}</span>"
                f"</div>"
            )
        hints_html = "".join(hints_items)
    else:
        hints_html = "<p style='color:#888'>未检测到明显问题</p>"

    # 图片相对路径：优先使用 report 目录内已拷贝的图片 (visual/)，
    # 这样通过 artifacts API 单文件服务时相对路径能正确解析。
    def rel(p):
        try:
            return str(Path(p).resolve().relative_to(out_dir.resolve())).replace("\\", "/")
        except Exception:
            # Fall back to the in-report copy at visual/<basename>
            base = Path(p).name
            in_report = out_dir / "visual" / base
            if in_report.exists():
                return f"visual/{base}"
            return str(p).replace("\\", "/")

    ref_img = rel(r["artifacts"]["reference_normalized"])
    cand_img = rel(r["artifacts"]["candidate_normalized"])
    heatmap_img = rel(r["artifacts"]["diff_heatmap"])

    # 指标对比弹窗
    ref_h = r['reference_normalized_size'][1]
    cand_h = r['candidate_normalized_size'][1]
    common_h = r['common_compared_height']
    modal_css = """
.metric-modal{position:fixed;z-index:9999;display:none;top:50%;left:50%;transform:translate(-50%,-50%);background:rgba(255,255,255,.96);border:1px solid #ccc;border-radius:10px;box-shadow:0 8px 30px rgba(0,0,0,.3);padding:14px;max-width:680px;backdrop-filter:blur(4px)}
.metric-modal.show{display:block}
.metric-modal .modal-title{font-size:13px;font-weight:600;margin-bottom:8px;color:#333}
.metric-modal .modal-imgs{display:flex;gap:12px}
.metric-modal .modal-panel{flex:1;min-width:0}
.metric-modal .modal-panel h4{font-size:12px;margin-bottom:4px;color:#666;text-align:center}
.modal-img-wrap{position:relative;display:inline-block;width:100%;border:1px solid #ddd;border-radius:4px;overflow:hidden}
.modal-img-wrap img{display:block;width:100%;height:auto}
.modal-box{position:absolute;left:0;right:0;border:3px solid #e74c3c;border-radius:2px;pointer-events:none;background:rgba(231,76,60,.22);box-shadow:0 0 0 1px rgba(231,76,60,.4)}
.modal-close{position:absolute;top:8px;right:10px;width:24px;height:24px;border:none;border-radius:50%;background:#eee;color:#666;font-size:16px;cursor:pointer;line-height:1;display:flex;align-items:center;justify-content:center}
.modal-close:hover{background:#ddd;color:#333}
"""
    modal_html = """
<div id="metric-modal" class="metric-modal">
  <button class="modal-close" onclick="closeModal()">&times;</button>
  <div class="modal-title" id="modal-title">指标对比</div>
  <div class="modal-imgs" id="modal-content"></div>
</div>
<script>
const REF_IMG='__REF_IMG__';
const CAND_IMG='__CAND_IMG__';
const REF_HEIGHT=__REF_H__;
const CAND_HEIGHT=__CAND_H__;
const COMMON_HEIGHT=__COMMON_H__;
function showMetricDetail(title){showOverlay(title,0,COMMON_HEIGHT)}
function showBandDetail(title,y0,y1){showOverlay(title,y0,y1)}
function showOverlay(title,y0,y1){
  var refTop=(y0/REF_HEIGHT*100).toFixed(2);
  var refH=((y1-y0)/REF_HEIGHT*100).toFixed(2);
  var candTop=(y0/CAND_HEIGHT*100).toFixed(2);
  var candH=((y1-y0)/CAND_HEIGHT*100).toFixed(2);
  document.getElementById('modal-title').textContent=title;
  document.getElementById('modal-content').innerHTML=
    '<div class="modal-panel"><h4>设计稿</h4>'+
    '<div class="modal-img-wrap"><img src="'+REF_IMG+'">'+
    '<div class="modal-box" style="top:'+refTop+'%;height:'+refH+'%"></div></div></div>'+
    '<div class="modal-panel"><h4>实现截图</h4>'+
    '<div class="modal-img-wrap"><img src="'+CAND_IMG+'">'+
    '<div class="modal-box" style="top:'+candTop+'%;height:'+candH+'%"></div></div></div>';
  document.getElementById('metric-modal').classList.add('show');
}
function closeModal(){document.getElementById('metric-modal').classList.remove('show')}
document.addEventListener('click',function(e){
  var modal=document.getElementById('metric-modal');
  if(e.target===modal)modal.classList.remove('show');
});
</script>
"""
    modal_html = (modal_html
        .replace('__REF_IMG__', ref_img.replace('\\', '/'))
        .replace('__CAND_IMG__', cand_img.replace('\\', '/'))
        .replace('__REF_H__', str(ref_h))
        .replace('__CAND_H__', str(cand_h))
        .replace('__COMMON_H__', str(common_h)))

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Visual Report - Page {N}</title>
<style>
{_HTML_CSS}
.score-card{{text-align:center;padding:30px;background:linear-gradient(135deg,#1a1a2e,#0f3460);color:#fff;border-radius:12px;margin:20px 0}}
.score-card .score{{font-size:56px;font-weight:700;color:{score_color}}}
.score-card .label{{font-size:14px;color:#aaa;margin-top:4px}}
.score-card .sub{{font-size:13px;color:#888;margin-top:8px}}
.metric-table{{width:100%;border-collapse:collapse;margin:16px 0}}
.metric-table th{{background:#1a1a2e;color:#fff;padding:10px;text-align:left;font-size:13px}}
.metric-table td{{padding:8px 10px;border-bottom:1px solid #e0e0e0;font-size:13px}}
.metric-table tr:hover{{background:#f5f5f5}}
.band-table{{width:100%;border-collapse:collapse;margin:16px 0}}
.band-table th{{background:#16213e;color:#fff;padding:10px;text-align:left;font-size:13px}}
.band-table td{{padding:8px 10px;border-bottom:1px solid #e0e0e0;font-size:13px}}
.band-table tr:hover{{background:#f5f5f5}}
.artifact-img{{max-width:100%;border:1px solid #ddd;border-radius:8px;margin:8px 0}}
.section-title{{font-size:18px;font-weight:700;color:#1a1a2e;margin:24px 0 8px;padding-bottom:6px;border-bottom:2px solid #0f3460}}
.info-box{{background:#f0f4ff;border-radius:8px;padding:12px 16px;margin:12px 0;font-size:13px;color:#333}}
{modal_css}
</style>
</head>
<body>
<div style="max-width:960px;margin:0 auto;padding:20px">

<!-- 评分卡片 -->
<div class="score-card">
  <div class="score">{score:.1f}</div>
  <div class="label">视觉还原度</div>
</div>

<!-- 指标明细 -->
<h2 class="section-title">指标明细</h2>
<table class="metric-table">
<thead><tr><th>指标</th><th>原始值</th><th>评分</th><th>权重</th><th>说明</th></tr></thead>
<tbody>
{''.join(metric_rows)}
</tbody>
</table>
<div class="info-box">
  <p style="margin:0 0 6px"><strong>评分规则</strong>：各项原始指标按以下公式换算为 0-100 分，再按权重加权求和得到总分。</p>
  <ul style="margin:0;padding-left:20px;font-size:12px;color:#555;line-height:1.8">
    <li><strong>SSIM 评分</strong> = (SSIM + 1) × 50，SSIM ∈ [-1, 1] → 评分 ∈ [0, 100]</li>
    <li><strong>Edge SSIM 评分</strong> = (Edge SSIM + 1) × 50，同上</li>
    <li><strong>MAE 评分</strong> = 100 - MAE × 1.25，MAE ∈ [0, 255]，越低越好</li>
    <li><strong>色差评分</strong> = 100 - 色差 × 1.1，RGB 欧氏距离，越低越好</li>
    <li><strong>高度差评分</strong> = 100 - 高度差异比 × 180，越低越好</li>
  </ul>
  <p style="margin:6px 0 0;font-size:12px;color:#555"><strong>总分</strong> = SSIM评分×34% + Edge评分×22% + 色差评分×16% + MAE评分×16% + 高度差评分×12%</p>
</div>

<!-- 分带指标 -->
<h2 class="section-title">分带指标明细</h2>
<table class="band-table">
<thead><tr><th>区域</th><th>Y 范围</th><th>SSIM</th><th>SSIM 评分</th><th>Edge SSIM</th><th>Edge 评分</th><th>MAE</th></tr></thead>
<tbody>
{''.join(band_rows)}
</tbody>
</table>
<p style="color:#888;font-size:12px">将截图按高度分为 5 个带状区域，分别计算各区域视觉指标。点击任意行可查看该区域对比详情。</p>
<div class="info-box" style="font-size:12px;color:#555">
  <p style="margin:0"><strong>分带评分规则</strong>：各带状区域独立计算 SSIM 和 Edge SSIM，评分公式与全局一致：评分 = (指标值 + 1) × 50，映射到 [0, 100]。分带指标仅用于定位问题区域，不直接参与总分计算。</p>
</div>

<!-- 可视化产物 -->
<h2 class="section-title">可视化对比</h2>
<div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-start">
  <div style="flex:1;min-width:200px;text-align:center">
    <h3 style="color:#333;font-size:15px;margin-bottom:4px">设计稿</h3>
    <img class="artifact-img" src="{_esc(ref_img)}" alt="reference" style="max-width:100%">
  </div>
  <div style="flex:1;min-width:200px;text-align:center">
    <h3 style="color:#333;font-size:15px;margin-bottom:4px">实现截图</h3>
    <img class="artifact-img" src="{_esc(cand_img)}" alt="candidate" style="max-width:100%">
  </div>
  <div style="flex:1;min-width:200px;text-align:center">
    <h3 style="color:#333;font-size:15px;margin-bottom:4px">差异热力图</h3>
    <img class="artifact-img" src="{_esc(heatmap_img)}" alt="heatmap" style="max-width:100%">
  </div>
</div>

<!-- 问题提示 -->
<h2 class="section-title">问题提示</h2>
{hints_html}

<!-- 图片信息 -->
<h2 class="section-title">图片信息</h2>
<div class="info-box">
  <p><strong>设计稿尺寸</strong>: {r['reference_size'][0]}×{r['reference_size'][1]} · <strong>实现截图尺寸</strong>: {r['candidate_size'][0]}×{r['candidate_size'][1]}</p>
  <p><strong>归一化宽度</strong>: {r['normalized_width']}px · <strong>忽略顶部</strong>: {r['ignored_top_status_px']}px</p>
  <p><strong>设计稿归一化尺寸</strong>: {r['reference_normalized_size'][0]}×{r['reference_normalized_size'][1]} · <strong>实现截图归一化尺寸</strong>: {r['candidate_normalized_size'][0]}×{r['candidate_normalized_size'][1]}</p>
  <p><strong>平均RGB（设计稿）</strong>: rgb({r['average_rgb_reference'][0]},{r['average_rgb_reference'][1]},{r['average_rgb_reference'][2]}) · <strong>平均RGB（实现）</strong>: rgb({r['average_rgb_candidate'][0]},{r['average_rgb_candidate'][1]},{r['average_rgb_candidate'][2]})</p>
</div>

</div>
{modal_html}
</body>
</html>"""
    path.write_text(doc, encoding="utf-8")
    return path
