"""report_md.py — Markdown 诊断报告生成模块。

将对比结果输出为单一 Markdown 诊断报告，整合所有维度的客观数据。
基于诊断模式(original_aligned) + 过滤树(denoised)数据，聚焦不合格项明细，
供 LLM 分析修复使用。

主要函数：
  write_diagnostic_report — 生成还原度诊断报告（含配对总览 + 不合格明细 + 结构概览 + 修复优先级）
"""

from datetime import datetime

from .constants import DIM_NAMES, POS_TOL, SIZE_TOL


# ============================================================
# 内部工具函数（供分维度报告共用）
# ============================================================

def _recover_density(r):
    """从 leaf_pairs/container_pairs 的 width_vp 反推 density。

    优先使用 r['density']；缺失时从配对节点的 width_vp / w 反推。
    """
    density = r.get("density")
    if density and density > 0:
        return density
    for pair in r.get("leaf_pairs", []) + r.get("container_pairs", []):
        if isinstance(pair, (list, tuple)):
            hn = pair[1] if len(pair) > 1 else None
        elif isinstance(pair, dict):
            hn = pair.get("hn")
        else:
            continue
        if not hn:
            continue
        wvp = hn.get("width_vp")
        if wvp and wvp > 0 and hn.get("w") and hn["w"] > 0:
            return hn["w"] / wvp
    return 1.0


def _f_to_vp_factors(r, density):
    """设计稿 px → vp 换算系数 (fx, fy)。"""
    rw_f = r.get("rw_f", 1)
    rh_f = r.get("rh_f", 1)
    rw_h = r.get("rw_h", rw_f * density)
    rh_h = r.get("rh_h", rh_f * density)
    fx = (rw_h / density) / rw_f if rw_f else 1.0
    fy = (rh_h / density) / rh_f if rh_f else 1.0
    return fx, fy


def _locator(hn):
    """生成鸿蒙节点定位字符串，优先使用 debugLine，否则回退到 seq/parent/depth/type。"""
    debug_line = hn.get("debugLine", "")
    base = (
        f"seq={hn.get('seq', '?')}/parent={hn.get('parent_seq', '?')}/"
        f"d{hn.get('depth', '?')}/{hn.get('type', '?')}"
    )
    if debug_line:
        return f"{debug_line} | {base}"
    return base


def _node_name(n, limit=24):
    """取节点显示名（name 优先，次选 text）。"""
    return (n.get("name") or n.get("text") or "-")[:limit]


# ============================================================
# 诊断报告（单一报告，整合所有维度）
# ============================================================

def write_diagnostic_report(r, out_dir, filename=None, range_label="过滤树(denoised)"):
    """生成还原度诊断报告（含配对总览 + 不合格明细 + 结构概览 + 修复优先级）。

    Args:
        r: 重建结果 dict，顶层字段=诊断模式数据（denoised/raw/leaf 均可）
        out_dir: 输出目录
        filename: 输出文件名，默认为 "还原度诊断报告.md"
        range_label: 对比范围标签，用于报告头部描述

    Returns:
        生成的文件路径
    """
    path = out_dir / (filename or "diagnostic_report.md")
    dims = r["dims"]
    s4_pres = dims.get("S4", {}).get("parent_pres", 1.0)
    weights = r.get("weights", {})
    total = r.get("total", 0)
    grade = r.get("grade", "")
    density = _recover_density(r)
    rw_f = r.get("rw_f", 1)
    rh_f = r.get("rh_f", 1)
    fx, fy = _f_to_vp_factors(r, density)

    dim_names = {"S1": "位置与尺寸", "S2": "文本内容", "S3": "样式",
                 "S4": "结构层级", "S5": "类型分布", "S6": "节点数量"}

    L = [f"# 还原度诊断报告：{r['fname']} / {r['hname']}\n",
         f"> 生成时间：{datetime.now()}",
         f"> 对比范围：{range_label} | 对比模式：诊断模式(original_aligned)",
         f"> 综合得分：**{total:.1f}**（{grade}） 密度(px/vp)：{density:.3f} "
         f"尺度比：宽{r.get('rw_h',1)/rw_f:.3f}/高{r.get('rh_h',1)/rh_f:.3f}\n"]

    # =========================================================
    # 一、组件配对总览
    # =========================================================
    leaf_pairs = r.get("leaf_pairs", [])
    container_pairs = r.get("container_pairs", [])
    unf = r.get("unf", [])
    unh = r.get("unh", [])

    methods = {}
    for p in leaf_pairs + container_pairs:
        if isinstance(p, (list, tuple)):
            m = p[2] if len(p) > 2 else None
        elif isinstance(p, dict):
            m = p.get("m")
        else:
            m = None
        if m is not None:
            methods[m] = methods.get(m, 0) + 1

    L += ["## 一、组件配对总览\n",
          f"- 配对总数：{r.get('n_pairs', len(leaf_pairs)+len(container_pairs))}"
          f"（leaf {len(leaf_pairs)} + container {len(container_pairs)}）",
          f"- 匹配方式分布：{methods}",
          f"- 未匹配：Figma端 {len(unf)} 个 / 鸿蒙端 {len(unh)} 个\n",
          "六维度得分速览：\n",
          "| 维度 | 名称 | 得分 | 权重 | 加权 | 状态 |",
          "|---|---|---|---|---|---|"]
    for k in ["S1", "S2", "S3", "S4", "S5", "S6"]:
        sc = dims[k].get("score", 0)
        w = weights.get(k, 0)
        status = "优秀" if sc >= 90 else "良好" if sc >= 80 else "一般" if sc >= 70 else "待改进"
        L.append(f"| {k} | {dim_names[k]} | {sc:.1f} | {w} | {sc*w:.2f} | {status} |")
    L.append(f"| **合计** | | | **1.00** | **{total:.2f}** | {grade} |")
    L.append("")

    # =========================================================
    # 二、组件配对不合格明细（供 LLM 分析修复）
    # =========================================================
    L.append("## 二、组件配对不合格明细（供 LLM 分析修复）\n")

    # ---- 2.1 位置与尺寸（S1）----
    s1 = dims["S1"]
    L.append(f"### 2.1 位置与尺寸不合格（S1，得分 {s1['score']:.1f}）\n")
    if s4_pres < 0.5:
        L.append(f"> 父子保持率={s4_pres:.3f} 偏低，部分位置偏差可能源于结构不一致而非 padding\n")
    L.append("仅列不合格项 s1[\"top\"] 中 ok=False 的项，按偏差降序。\n")

    fails = [t for t in s1["top"] if not t[9]]
    if not fails:
        L.append("无不合格项。\n")
    else:
        non_text_fails = [t for t in fails if not t[10]]
        text_fails = [t for t in fails if t[10]]

        # 非文本节点表
        L.append("#### 非文本节点\n")
        if not non_text_fails:
            L.append("无不合格项。\n")
        else:
            L.append("| # | 鸿蒙节点 | 参考坐标(ox,oy,ow,oh) | 实现坐标(ox,oy,ow,oh) | Δx(vp) | Δy(vp) | Δw(vp) | Δh(vp) | IoU | locator |")
            L.append("|---|---|---|---|---|---|---|---|---|---|")
            for idx, t in enumerate(non_text_fails, 1):
                _max_dev, fn, hn, m, dx, dy, dw, dh, v, _ok, is_text = t
                h_name = _node_name(hn)
                dx_px, dy_px = dx * rw_f, dy * rh_f
                dx_vp, dy_vp, dh_vp = dx_px * fx, dy_px * fy, dh * rh_f * fy
                dw_vp = dw * rw_f * fx
                f_box = f"{fn.get('ox',0):.3f},{fn.get('oy',0):.3f},{fn.get('ow',0):.3f},{fn.get('oh',0):.3f}"
                h_box = f"{hn.get('ox',0):.3f},{hn.get('oy',0):.3f},{hn.get('ow',0):.3f},{hn.get('oh',0):.3f}"
                L.append(
                    f"| {idx} | {h_name} | {f_box} | {h_box} | {dx_vp:.1f} | {dy_vp:.1f} | {dw_vp:.1f} | {dh_vp:.1f} | {v:.3f} | {_locator(hn)} |"
                )
            L.append(f"\n> 共 {len(non_text_fails)} 项不合格（非文本节点，Δx/Δy/Δw/Δh 参与判定，IoU 仅参考）\n")

        # 文本节点表（仅校验 Δx/Δy/Δh，跳过 Δw）
        L.append("#### 文本节点（仅校验 Δx/Δy/Δh，跳过 Δw）\n")
        if not text_fails:
            L.append("无不合格项。\n")
        else:
            L.append("| # | 鸿蒙节点 | 参考坐标(ox,oy,oh) | 实现坐标(ox,oy,oh) | Δx(vp) | Δy(vp) | Δh(vp) | locator |")
            L.append("|---|---|---|---|---|---|---|---|")
            for idx, t in enumerate(text_fails, 1):
                _max_dev, fn, hn, m, dx, dy, dw, dh, v, _ok, is_text = t
                h_name = _node_name(hn)
                dx_px, dy_px = dx * rw_f, dy * rh_f
                dx_vp, dy_vp, dh_vp = dx_px * fx, dy_px * fy, dh * rh_f * fy
                f_box = f"{fn.get('ox',0):.3f},{fn.get('oy',0):.3f},{fn.get('oh',0):.3f}"
                h_box = f"{hn.get('ox',0):.3f},{hn.get('oy',0):.3f},{hn.get('oh',0):.3f}"
                L.append(
                    f"| {idx} | {h_name} | {f_box} | {h_box} | {dx_vp:.1f} | {dy_vp:.1f} | {dh_vp:.1f} | {_locator(hn)} |"
                )
            L.append(f"\n> 共 {len(text_fails)} 项不合格（文本节点，仅校验 Δx/Δy/Δh，跳过 Δw，IoU 不参与判定）\n")

    # ---- 2.2 文本内容差异（S2）----
    s2 = dims["S2"]
    L.append(f"### 2.2 文本内容差异（S2，得分 {s2['score']:.2f}）\n")

    # 文本差异统计
    missing = s2.get("missing", [])
    extra = s2.get("extra", [])
    fuzzy = s2.get("fuzzy", [])
    L.append(f"精确匹配 {s2.get('matched', 0)} 个，模糊匹配 {len(fuzzy)} 个，"
             f"缺失 {len(missing)} 个，多余 {len(extra)} 个\n")

    if missing:
        L.append(f"缺失文本（参考端有、鸿蒙未实现，共 {len(missing)} 个）：")
        L.append("| # | 文本内容 | type | seq | parent | depth |")
        L.append("|---|---|---|---|---|---|")
        for idx, item in enumerate(missing[:10], 1):
            if isinstance(item, dict):
                txt = item.get("text", "?")
                tp = item.get("type", "?")
                seq = item.get("seq", "?")
                parent = item.get("parent_seq", "?")
                depth = item.get("depth", "?")
            else:
                txt = str(item)
                tp = seq = parent = depth = "?"
            L.append(f"| {idx} | {txt} | {tp} | {seq} | {parent} | {depth} |")
        if len(missing) > 10:
            L.append(f"\n> 仅列前 10 个，共 {len(missing)} 个缺失文本\n")
        else:
            L.append("")
    if extra:
        L.append(f"多余文本（鸿蒙有、参考端没有，共 {len(extra)} 个）：")
        L.append("| # | 文本内容 | type | seq | parent | depth |")
        L.append("|---|---|---|---|---|---|")
        for idx, item in enumerate(extra[:10], 1):
            if isinstance(item, dict):
                txt = item.get("text", "?")
                tp = item.get("type", "?")
                seq = item.get("seq", "?")
                parent = item.get("parent_seq", "?")
                depth = item.get("depth", "?")
            else:
                txt = str(item)
                tp = seq = parent = depth = "?"
            L.append(f"| {idx} | {txt} | {tp} | {seq} | {parent} | {depth} |")
        if len(extra) > 10:
            L.append(f"\n> 仅列前 10 个，共 {len(extra)} 个多余文本\n")
        else:
            L.append("")
    if fuzzy:
        L.append("模糊匹配文本对：\n")
        L.append("| # | 参考文本 | 实现文本 | 相似度 |")
        L.append("|---|---|---|---|")
        for idx, (ft, ht, ratio) in enumerate(fuzzy[:10], 1):
            L.append(f"| {idx} | {ft} | {ht} | {ratio:.2f} |")
        if len(fuzzy) > 10:
            L.append(f"\n> 仅列前 10 对，共 {len(fuzzy)} 对模糊匹配\n")
        L.append("")

    # ---- 2.3 非文本样式不合格（S3）----
    s3 = dims["S3"]
    L.append(f"### 2.3 非文本样式不合格（S3，得分 {s3.get('non_text_score', 0):.1f}）\n")

    details = s3.get("non_text_details", [])
    non_text_fails = []
    for d in details:
        bad = []
        c = d.get("color")
        if c and c.get("ok") is False:
            bad.append(("颜色", c.get("f_val"), c.get("h_val"), f"ΔE={c.get('de',0):.1f}"))
        cr = d.get("cornerRadius")
        if cr and cr.get("ok") is False:
            bad.append(("圆角", cr.get("f_val"), cr.get("h_val"), f"diff={cr.get('diff',0):.1f}"))
        op = d.get("opacity")
        if op and op.get("ok") is False:
            bad.append(("透明度", op.get("f_val"), op.get("h_val"), f"diff={op.get('diff',0):.2f}"))
        if bad:
            non_text_fails.append((d, bad))

    if not non_text_fails:
        L.append("无不合格项。\n")
    else:
        L.append("| # | 鸿蒙节点 | 类型 | 参考值 | 鸿蒙值 | 差异 | locator |")
        L.append("|---|---|---|---|---|---|---|")
        for idx, (d, bads) in enumerate(non_text_fails, 1):
            hn = d.get("hn", {})
            for stype, fval, hval, diff in bads:
                L.append(f"| {idx} | {_node_name(hn)} | {stype} | {fval} | {hval} | {diff} | {_locator(hn)} |")
        L.append(f"\n> 共 {len(non_text_fails)} 个节点存在样式不合格\n")

        # 同源问题聚类表
        L.append("同源问题聚类表：\n")
        total_non_text_fails = sum(len(bads) for _, bads in non_text_fails)
        L.append("| 聚类 | 差异模式 | 参考值 | 鸿蒙值 | 项数 | 占比 | locator 列表 |")
        L.append("|---|---|---|---|---|---|---|")
        clusters = {}
        for idx, (d, bads) in enumerate(non_text_fails, 1):
            hn = d.get("hn", {})
            loc = _locator(hn)
            for stype, fval, hval, diff in bads:
                if stype == "圆角" and str(hval) == "999.0":
                    pattern = "cornerRadius=999"
                elif stype == "颜色" and str(hval) == "#00000000":
                    pattern = "color=transparent"
                else:
                    pattern = f"{stype}={hval}"
                clusters.setdefault((stype, pattern, fval, hval), []).append(loc)
        for gid, (key, locs) in enumerate(sorted(clusters.items(), key=lambda x: -len(x[1])), 1):
            stype, pattern, fval, hval = key
            uniq_locs = sorted(set(locs))
            pct = f"{len(uniq_locs)}/{total_non_text_fails}" if total_non_text_fails else "—"
            locs_str = "; ".join(uniq_locs[:5])
            if len(uniq_locs) > 5:
                locs_str += f" ... (+{len(uniq_locs)-5})"
            L.append(f"| G{gid} | {pattern} | {fval} | {hval} | {len(uniq_locs)} | {pct} | {locs_str} |")
        L.append("")

    # ---- 2.4 文本样式不合格（S3）----
    L.append(f"### 2.4 文本样式不合格（S3，得分 {s3.get('text_score', 0):.2f}）\n")

    text_details = s3.get("text_details", [])
    text_fails = []
    for d in text_details:
        bad = []
        fs = d.get("fontSize")
        if fs and not fs.get("ok", True):
            bad.append(("fontSize", fs.get("f_val"), fs.get("h_val"),
                        f"diff={fs.get('diff',0):.1f} (figma_fp={fs.get('figma_fp','?')})"))
        fc = d.get("fontColor")
        if fc and not fc.get("ok", True):
            bad.append(("fontColor", fc.get("f_val"), fc.get("h_val"),
                        f"ΔE={fc.get('de',0):.1f}"))
        fw = d.get("fontWeight")
        if fw and not fw.get("ok", True):
            bad.append(("fontWeight", fw.get("f_val"), fw.get("h_val"),
                        f"diff={fw.get('diff',0)}"))
        if bad:
            text_fails.append((d, bad))

    if not text_fails:
        L.append("无不合格项。\n")
    else:
        L.append("| # | 鸿蒙节点 | 类型 | 参考值 | 鸿蒙值 | 差异 | locator |")
        L.append("|---|---|---|---|---|---|---|")
        for idx, (d, bads) in enumerate(text_fails, 1):
            hn = d.get("hn", {})
            for stype, fval, hval, diff in bads:
                L.append(f"| {idx} | {_node_name(hn)} | {stype} | {fval} | {hval} | {diff} | {_locator(hn)} |")
        L.append(f"\n> 共 {len(text_fails)} 个文本节点存在样式不合格\n")

        # 同源问题聚类表
        L.append("同源问题聚类表：\n")
        total_text_fails = sum(len(bads) for _, bads in text_fails)
        L.append("| 聚类 | 差异模式 | 参考值 | 鸿蒙值 | 项数 | 占比 | locator 列表 |")
        L.append("|---|---|---|---|---|---|---|")
        clusters = {}
        for idx, (d, bads) in enumerate(text_fails, 1):
            hn = d.get("hn", {})
            loc = _locator(hn)
            for stype, fval, hval, diff in bads:
                pattern = f"{stype}={hval}"
                clusters.setdefault((stype, pattern, fval, hval), []).append(loc)
        for gid, (key, locs) in enumerate(sorted(clusters.items(), key=lambda x: -len(x[1])), 1):
            stype, pattern, fval, hval = key
            uniq_locs = sorted(set(locs))
            pct = f"{len(uniq_locs)}/{total_text_fails}" if total_text_fails else "—"
            locs_str = "; ".join(uniq_locs[:5])
            if len(uniq_locs) > 5:
                locs_str += f" ... (+{len(uniq_locs)-5})"
            L.append(f"| G{gid} | {pattern} | {fval} | {hval} | {len(uniq_locs)} | {pct} | {locs_str} |")
        L.append("")

    # ---- 2.5 未匹配节点 ----
    L.append("### 2.5 未匹配节点\n")
    if unf:
        # 按面积降序排列，取 Top3
        sorted_unf = sorted(unf, key=lambda n: (n.get("w", 0) or 0) * (n.get("h", 0) or 0), reverse=True)
        L.append(f"参考端缺失 {len(unf)} 个，按面积 Top3：\n")
        L.append("| # | 节点名 | 尺寸 | depth/type | seq | parent | 缺失类型 |")
        L.append("|---|---|---|---|---|---|---|")
        for idx, n in enumerate(sorted_unf[:3], 1):
            w = n.get("w", 0) or 0
            h = n.get("h", 0) or 0
            tp = n.get("type", "?")
            txt = n.get("text", "")
            # 判定缺失类型
            if tp in ("Image", "Icon", "Shape", "Path", "svg", "img"):
                miss_type = "视觉组件"
            elif tp == "Text" and txt:
                miss_type = "文本"
            elif tp in ("div", "Frame", "Row", "Column", "Stack"):
                miss_type = "视觉容器" if n.get("backgroundColor") or n.get("borderRadius") else "布局容器(噪音)"
            else:
                miss_type = "其他"
            L.append(f"| {idx} | {_node_name(n)} | {w:.0f}×{h:.0f} | d{n.get('depth','?')}/{tp} | "
                     f"{n.get('seq','?')} | {n.get('parent_seq','?')} | {miss_type} |")
        L.append("")
    else:
        L.append("参考端无未匹配项。\n")
    if unh:
        sorted_unh = sorted(unh, key=lambda n: (n.get("w", 0) or 0) * (n.get("h", 0) or 0), reverse=True)
        L.append(f"实现端多余 {len(unh)} 个，按面积 Top3：\n")
        L.append("| # | 节点名 | 尺寸 | depth/type | locator |")
        L.append("|---|---|---|---|---|")
        for idx, n in enumerate(sorted_unh[:3], 1):
            w = n.get("w", 0) or 0
            h = n.get("h", 0) or 0
            L.append(f"| {idx} | {_node_name(n)} | {w:.0f}×{h:.0f} | "
                     f"d{n.get('depth','?')}/{n.get('type','?')} | {_locator(n)} |")
        L.append("")
    else:
        L.append("实现端无未匹配项。\n")

    # =========================================================
    # 三、结构概要
    # =========================================================
    s4, s5, s6 = dims["S4"], dims["S5"], dims["S6"]
    L.append("## 三、结构概要\n")
    L.append(f"S4: 深度相似度={s4.get('depth_sim',0):.3f} 父子保持率={s4.get('parent_pres',0):.3f} "
             f"分支因子: 参考={s4.get('fb',0):.1f}/实现={s4.get('hb',0):.1f}")
    fc, hc = s5.get("fc", {}), s5.get("hc", {})
    type_diffs = " ".join(f"{k}{'+' if (hc.get(k,0)-fc.get(k,0))>=0 else ''}{hc.get(k,0)-fc.get(k,0)}"
                          for k in sorted(set(list(fc.keys()) + list(hc.keys()))))
    L.append(f"S5: 类型差异: {type_diffs}")
    nf, nh = s6.get("nf", 0), s6.get("nh", 0)
    miss = nf - nh if nf else 0
    miss_rate = (miss / nf * 100) if nf else 0
    if miss_rate > 30:
        sev = "high"
    elif miss_rate > 10:
        sev = "medium"
    else:
        sev = "low"
    L.append(f"S6: 节点数: 参考={nf} 实现={nh} 缺失={miss}({miss_rate:.1f}%) 严重级别={sev}\n")

    path.write_text("\n".join(L), encoding="utf-8")
    return path
