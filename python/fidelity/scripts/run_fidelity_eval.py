#!/usr/bin/env python3
"""还原度评测脚本 — fidelity-eval 节点的 command 入口。

根据 Figma 输入模式（url/manual）选择 Figma 侧数据来源：
  - url 模式：从 figma-baseline 节点产物目录读取截图和布局树
  - manual 模式：直接使用用户提供的截图和布局树路径

调用 services/fidelity 工具链执行三路对比 + 六维度评分 + HTML 报告生成。

产物（写入 --output-dir 指定目录）：
  - metrics.json              — 六维度详细对比数据 + 像素级视觉指标
  - summary.json              — 汇总评分
  - report.html               — Tab 壳（iframe 组合三份子报告 + 元素分析）
  - report_raw.html           — 原始树 HTML 报告
  - report_denoised.html      — 过滤树 HTML 报告
  - report_leaf.html          — 纯叶子 HTML 报告
  - visual_report.html        — 像素级视觉对比 HTML 报告
  - diagnostic_report.md      — MD 诊断报告
  - visual/                   — 可视化产物目录
  - assets/                   — 原始素材归档
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Windows 控制台中文输出乱码修复
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# 确保 services 包可导入（Skill 自包含，无需回溯到 Platform/backend）
SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SKILL_DIR))

from services.fidelity.comparator import process_pair, REFERENCE_MODE_FIGMA, REFERENCE_MODE_REACT
from services.fidelity.constants import DEFAULT_EVAL_MODE
from services.fidelity.figma_cleaner import clean_layout_tree
from services.fidelity.inspector_simplifier import simplify_inspector
from services.fidelity.report_html import write_html_report, build_tab_shell, write_visual_report
from services.fidelity.report_md import write_diagnostic_report
from services.fidelity.visual_scorer import compare_images


def _slim_node(n):
    """精简节点对象,只保留定位和关键字段,减小 metrics.json 体积。"""
    if not isinstance(n, dict):
        return n
    keep = {"seq", "id", "name", "type", "text", "x", "y", "w", "h",
            "nx", "ny", "nw", "nh", "ox", "oy", "ow", "oh",
            "depth", "parent_seq", "fontSize", "fontWeight", "fontColor",
            "backgroundColor", "opacity", "cornerRadius", "width_vp"}
    return {k: v for k, v in n.items() if k in keep}


def _slim_dim(dim):
    """精简维度数据中的节点对象,保留明细结构。"""
    result = {}
    for k, v in dim.items():
        if k == "top" and isinstance(v, list):
            result[k] = [
                (t[0], _slim_node(t[1]), _slim_node(t[2]), t[3],
                 t[4], t[5], t[6], t[7], t[8], t[9], t[10])
                for t in v
            ]
        elif k in ("non_text_details", "text_details") and isinstance(v, list):
            result[k] = [
                {**d, "fn": _slim_node(d.get("fn", {})), "hn": _slim_node(d.get("hn", {}))}
                for d in v
            ]
        elif k == "parent_details" and isinstance(v, list):
            result[k] = [
                {**d, "fn": _slim_node(d.get("fn", {})), "hn": _slim_node(d.get("hn", {})),
                 "fp": _slim_node(d.get("fp", {})) if d.get("fp") else None,
                 "hp": _slim_node(d.get("hp", {})) if d.get("hp") else None}
                for d in v
            ]
        else:
            result[k] = v
    return result


def _resolve_figma_inputs(args: argparse.Namespace, task_dir: Path) -> tuple[str, str]:
    """根据模式解析 Figma 截图和布局树路径。

    manual 参数优先：当 --figma-screenshot / --figma-layout-tree 非空时，
    无论 --mode 为何值都走 manual 分支，直接使用用户提供的路径。
    否则 url 模式：从 figma-baseline 节点产物目录读取。
    """
    if args.figma_screenshot and args.figma_layout_tree:
        figma_screenshot = args.figma_screenshot
        figma_layout_tree = args.figma_layout_tree
    elif args.mode == "url":
        baseline_dir = task_dir / "nodes" / "figma-baseline" / "outputs"
        figma_screenshot = str(baseline_dir / "preview.png")
        figma_layout_tree = str(baseline_dir / "figma_layout_tree.json")
    else:
        figma_screenshot = args.figma_screenshot
        figma_layout_tree = args.figma_layout_tree

    if not Path(figma_screenshot).exists():
        raise FileNotFoundError(f"Figma 截图不存在: {figma_screenshot}")
    if not Path(figma_layout_tree).exists():
        raise FileNotFoundError(f"Figma 布局树不存在: {figma_layout_tree}")

    return figma_screenshot, figma_layout_tree


def _normalize_reference_screenshot(figma_screenshot: str, cleaned_tree_path: str,
                                    output_dir: Path) -> tuple[str, dict]:
    """把 Figma 参考截图缩放到布局树坐标系（仅尺寸归一化，不改变画幅比例）。

    anchor-d2c 的 preview.png 往往是 @2x（如 780x1688），而 figma_meta.json 的
    节点坐标是设计坐标系（390x844）。两者混用时 annotate_visual_role 计算出的
    visual_coverage 会失真（容易把大多数节点误判为透明/非视觉节点）。
    这里在评测前把截图等比缩到清洗后布局树根节点的 size。
    """
    info = {"input": figma_screenshot, "normalized": None}
    try:
        from PIL import Image

        with open(cleaned_tree_path, "r", encoding="utf-8") as f:
            cleaned = json.load(f)
        size = cleaned.get("size") or {}
        tree_w, tree_h = size.get("width"), size.get("height")
        if not tree_w or not tree_h:
            return figma_screenshot, info
        tree_w, tree_h = int(round(float(tree_w))), int(round(float(tree_h)))
        with Image.open(figma_screenshot) as im:
            img_w, img_h = im.size
        info.update({"imageSize": [img_w, img_h], "treeSize": [tree_w, tree_h]})
        if tree_w <= 0 or tree_h <= 0:
            return figma_screenshot, info
        if img_w == tree_w and img_h == tree_h:
            return figma_screenshot, info

        ratio_x, ratio_y = img_w / tree_w, img_h / tree_h
        if abs(ratio_x - ratio_y) > 0.02 * max(ratio_x, ratio_y):
            info["warning"] = "参考截图与布局树宽高比不一致，跳过自动缩放"
            print(f"[fidelity-eval] 警告: {info['warning']} "
                  f"({img_w}x{img_h} vs {tree_w}x{tree_h})")
            return figma_screenshot, info

        out_path = output_dir / "figma_reference_normalized.png"
        with Image.open(figma_screenshot) as im:
            target_mode = "RGBA" if im.mode in ("P", "LA", "RGBA") else "RGB"
            converted = im.convert(target_mode)
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            converted.resize((tree_w, tree_h), resampling).save(out_path)
        info.update({"normalized": str(out_path), "scale": round(ratio_x, 4)})
        print(f"[fidelity-eval] Figma 参考截图 {img_w}x{img_h} 与布局树 "
              f"{tree_w}x{tree_h} 不一致，已等比缩放 → {out_path}")
        return str(out_path), info
    except Exception as exc:  # 缩放失败不应阻断评测
        info["warning"] = f"{type(exc).__name__}: {exc}"
        print(f"[fidelity-eval] 警告: 参考截图归一化失败，沿用原图: {exc}")
        return figma_screenshot, info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["url", "manual"],
                        help="Figma 输入模式")
    parser.add_argument("--figma-url", default="", help="Figma URL（url 模式参数，本脚本不直接使用）")
    parser.add_argument("--figma-screenshot", default="", help="Figma 截图路径（manual 模式）")
    parser.add_argument("--figma-layout-tree", default="", help="Figma 布局树路径（manual 模式）")
    parser.add_argument("--harmony-screenshot", required=True, help="鸿蒙渲染图路径")
    parser.add_argument("--harmony-tree", required=True, help="鸿蒙 Inspector View Tree JSON 路径")
    parser.add_argument("--task-dir", required=True, help="任务目录绝对路径")
    parser.add_argument("--node-id", required=True, help="当前节点 ID")
    parser.add_argument("--output-dir", required=True, help="输出目录（相对于 task_dir）")
    parser.add_argument("--reference-mode", default="figma", choices=["figma", "react"],
                        help="reference 端模式：figma（默认）或 react（React 截图替代 Figma）")
    args = parser.parse_args()

    task_dir = Path(args.task_dir).resolve()
    output_dir = (task_dir / args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    # 解析 Figma 侧输入
    figma_screenshot, figma_layout_tree = _resolve_figma_inputs(args, task_dir)
    figma_screenshot_source = figma_screenshot

    harmony_screenshot = args.harmony_screenshot
    harmony_tree = args.harmony_tree

    # 校验鸿蒙侧输入
    if not Path(harmony_screenshot).exists():
        print(f"错误: 鸿蒙截图不存在: {harmony_screenshot}", file=sys.stderr)
        return 1
    if not Path(harmony_tree).exists():
        print(f"错误: 鸿蒙 Inspector Tree 不存在: {harmony_tree}", file=sys.stderr)
        return 1

    # 文件类型校验：防止截图和布局树传反
    _IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}
    figma_scr_ext = Path(figma_screenshot).suffix.lower()
    figma_tree_ext = Path(figma_layout_tree).suffix.lower()
    harmony_scr_ext = Path(harmony_screenshot).suffix.lower()
    harmony_tree_ext = Path(harmony_tree).suffix.lower()

    if figma_scr_ext not in _IMAGE_EXTS:
        print(f"错误: Figma 截图应该是图片文件(.png/.jpg)，但传入的是: {figma_screenshot}", file=sys.stderr)
        return 1
    if figma_tree_ext not in {'.json', '.txt'}:
        print(f"错误: Figma 布局树应该是 JSON 文件(.json)，但传入的是: {figma_layout_tree}", file=sys.stderr)
        return 1
    if harmony_scr_ext not in _IMAGE_EXTS:
        print(f"错误: 鸿蒙截图应该是图片文件(.png/.jpg)，但传入的是: {harmony_screenshot}", file=sys.stderr)
        return 1
    if harmony_tree_ext not in {'.json', '.txt'}:
        print(f"错误: 鸿蒙 Inspector Tree 应该是 JSON 文件(.json)，但传入的是: {harmony_tree}", file=sys.stderr)
        return 1

    print(f"[fidelity-eval] 模式: {args.mode}")
    print(f"[fidelity-eval] Figma 截图: {figma_screenshot}")
    print(f"[fidelity-eval] Figma 布局树: {figma_layout_tree}")
    print(f"[fidelity-eval] 鸿蒙截图: {harmony_screenshot}")
    print(f"[fidelity-eval] 鸿蒙 Inspector: {harmony_tree}")
    print(f"[fidelity-eval] 输出目录: {output_dir}")

    # 清洗布局树
    # Figma 模式：原始 Figma API JSON → 带 position/size 的扁平结构
    # React 模式：布局树已是 attributes/children 格式（与鸿蒙一致），无需清洗精简
    reference_mode = REFERENCE_MODE_REACT if args.reference_mode == "react" else REFERENCE_MODE_FIGMA
    if reference_mode == REFERENCE_MODE_FIGMA:
        reference_json_path = clean_layout_tree(figma_layout_tree, save_dir=str(output_dir))
        print(f"[fidelity-eval] Figma 布局树清洗完成: {reference_json_path}")
        # anchor-d2c preview 可能是 @2x，与布局树设计坐标不一致 → 先归一化
        figma_screenshot, figma_reference_info = _normalize_reference_screenshot(
            figma_screenshot, reference_json_path, output_dir)
    else:
        # React 模式：布局树已是 attributes/children 格式，直接复制到输出目录
        import shutil as _sh
        reference_json_path = str(output_dir / "figma_layout_cleaned.json")
        _sh.copy2(figma_layout_tree, reference_json_path)
        print(f"[fidelity-eval] React 布局树直接使用: {reference_json_path}")
        figma_reference_info = {"input": figma_screenshot, "normalized": None}

    # 精简鸿蒙 Inspector JSON（$type/$attrs/$children → attributes/children）
    harmony_simplified_path = simplify_inspector(harmony_tree, str(output_dir / "harmony_simplified.json"))
    print(f"[fidelity-eval] 鸿蒙 Inspector 精简完成: {harmony_simplified_path}")

    # 执行三路对比（去噪 / 原始 / 叶子）
    # Figma 模式：denoised/leaf 用清洗后 JSON，raw 用原始 Figma API JSON
    # React 模式：cleaned/raw 复用同一份 JSON（格式与鸿蒙一致）
    denoised, raw, leaf = process_pair(
        figma_cleaned_json=reference_json_path,
        figma_raw_json=reference_json_path if reference_mode == REFERENCE_MODE_REACT else figma_layout_tree,
        harmony_cleaned_json=harmony_simplified_path,
        harmony_raw_json=harmony_simplified_path,
        figma_img=figma_screenshot,
        harmony_img=harmony_screenshot,
        out_dir=output_dir,
        pair_id="1",
        reference_mode=reference_mode,
    )

    # 元素分析报告（像素级视觉对比，生成 diff_heatmap/side_by_side 等产物）
    # compare_images 直接写入 visual/ 目录，不再嵌套 visual/visual/
    visual_out_dir = output_dir / "visual"
    visual_result = compare_images(
        ref_path=figma_screenshot,
        cand_path=harmony_screenshot,
        out_dir=visual_out_dir,
        pair_id=str(denoised["N"]),
    )
    visual_result["id"] = denoised["N"]
    write_visual_report(visual_result, output_dir)
    print(f"[fidelity-eval] visual report 写入: visual_report.html")

    # 写 metrics.json（六维度详细对比数据 + 像素级视觉指标合并）
    metrics = {
        "pair_id": denoised["N"],
        "figma_name": denoised.get("fname", ""),
        "harmony_name": denoised.get("hname", ""),
        "scale_x": denoised.get("scale_x", 1.0),
        "scale_y": denoised.get("scale_y", 1.0),
        "aspect_err": denoised.get("aspect_err", 0.0),
        "figmaReference": figma_reference_info,
        "align": {
            "dx": denoised.get("align_dx", 0.0),
            "dy": denoised.get("align_dy", 0.0),
            "n_anchor": denoised.get("n_anchor", 0),
            "residual": denoised.get("align_residual", 0.0),
            "failed": denoised.get("align_failed", False),
            "rounds": denoised.get("align_rounds", 0),
            "converged": denoised.get("align_converged", False),
        },
        "modes": {},
        # 像素级视觉指标（原 visual/metrics.json，合并到顶层）
        "visual": {
            k: v for k, v in visual_result.items()
            if k not in ("id", "artifacts")
        },
    }
    # 只写入默认模式（original_aligned），与 diagnostic_report.md 和 summary.json 保持一致
    modes_data = denoised.get("modes", {})
    default_mode_data = modes_data.get(DEFAULT_EVAL_MODE)
    if default_mode_data:
        metrics["modes"][DEFAULT_EVAL_MODE] = {
            "total": default_mode_data["total"],
            "grade": default_mode_data["grade"],
            "n_pairs": default_mode_data["n_pairs"],
            "dims": {
                k: _slim_dim(v) for k, v in default_mode_data["dims"].items()
            },
            "eval_keys": list(default_mode_data["eval_keys"]),
            "unf": [_slim_node(n) for n in default_mode_data.get("unf", [])],
            "unh": [_slim_node(n) for n in default_mode_data.get("unh", [])],
        }

    metrics_path = output_dir / "metrics.json"
    with metrics_path.open("w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)
    print(f"[fidelity-eval] metrics 写入: {metrics_path}")

    # 写 summary.json（汇总评分）
    summary = {
        "overall_score": round(denoised["total"], 2),
        "grade": denoised["grade"],
        "scale_x": denoised.get("scale_x", 1.0),
        "scale_y": denoised.get("scale_y", 1.0),
        "n_pairs": denoised.get("n_pairs", 0),
        "dims": {
            k: round(v["score"], 2)
            for k, v in denoised.get("dims", {}).items()
        },
        "weights": denoised.get("weights", {}),
        "figma_screenshot": figma_screenshot,
        "figma_screenshot_source": figma_screenshot_source,
        "harmony_screenshot": harmony_screenshot,
    }

    summary_path = output_dir / "summary.json"
    with summary_path.open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"[fidelity-eval] summary 写入: {summary_path}")

    # 写三个范围的 HTML 报告
    # write_html_report 内部生成 "report{suffix}.html"
    # build_tab_shell 通过 iframe 引用这三个文件名
    report_specs = [
        (raw, "_raw", "原始树"),
        (denoised, "_denoised", "过滤树"),
        (leaf, "_leaf", "纯叶子"),
    ]

    for result, suffix, label in report_specs:
        write_html_report(result, output_dir, suffix=suffix, figma_dir=output_dir, harmony_dir=output_dir)
        print(f"[fidelity-eval] HTML 报告写入: report{suffix}.html ({label})")

    # 一份 MD 诊断报告（默认用过滤树 denoised 范围）
    write_diagnostic_report(denoised, output_dir)
    print(f"[fidelity-eval] diagnostic report 写入: diagnostic_report.md")

    # 原始素材归档（无冗余复制）
    import shutil
    assets_dir = output_dir / "assets"
    figma_assets = assets_dir / "figma"
    harmony_assets = assets_dir / "harmony"
    figma_assets.mkdir(parents=True, exist_ok=True)
    harmony_assets.mkdir(parents=True, exist_ok=True)
    n = denoised['N']
    shutil.copy2(figma_screenshot, figma_assets / "raw.png")
    shutil.copy2(figma_layout_tree, figma_assets / "raw.json")
    shutil.copy2(reference_json_path, figma_assets / "cleaned.json")
    shutil.copy2(harmony_screenshot, harmony_assets / "raw.png")
    # 鸿蒙 raw 和 cleaned 是同一份 simplified 文件，但 build_tree_data 需要两个文件名
    shutil.copy2(harmony_simplified_path, harmony_assets / "raw.json")
    shutil.copy2(harmony_simplified_path, harmony_assets / "cleaned.json")
    print(f"[fidelity-eval] 素材归档写入: assets/")

    # Tab 壳报告（iframe 组合三份子报告 + 元素分析 + 视图树）
    build_tab_shell(
        denoised["N"], output_dir,
        figma_dir=figma_assets, harmony_dir=harmony_assets,
        page_label=denoised.get("fname", f"页面{denoised['N']}"),
    )
    print(f"[fidelity-eval] Tab 壳报告写入: report.html")
    print(f"[fidelity-eval] 完成")

    return 0


if __name__ == "__main__":
    sys.exit(main())
