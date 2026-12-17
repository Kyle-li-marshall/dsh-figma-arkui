---
name: fidelity-eval
description: 执行 Figma/React 参考端与鸿蒙实现端的布局树六维度对比和像素级视觉对比，输出结构化客观数据和可视化报告。通过 run_fidelity_eval.py 脚本编排全流程，Agent 只需按 CLI 契约调用脚本并消费产物。
---

# 还原度评测管线

## 目的

调用 `scripts/run_fidelity_eval.py` 执行三路对比（去噪/原始/叶子）+ 六维度评分（S1-S6）+ 像素级视觉对比（SSIM/Edge/MAE/色差/高度差），输出结构化客观数据和可视化报告。

本 Skill 是确定性管线，不涉及 LLM 推理。Agent 接管时只需按 CLI 契约调用脚本，消费产物做语义解读。

## 输入

| 参数 | 必填 | 说明 |
|---|---|---|
| `--mode` | 是 | Figma 输入模式：`url`（从 figma-baseline 节点产物读取）或 `manual`（直接使用用户路径） |
| `--figma-screenshot` | manual 模式必填 | 参考端截图路径（.png/.jpg） |
| `--figma-layout-tree` | manual 模式必填 | 参考端布局树 JSON 路径 |
| `--harmony-screenshot` | 是 | 鸿蒙实现截图路径（.png/.jpg） |
| `--harmony-tree` | 是 | 鸿蒙 Inspector View Tree JSON 路径 |
| `--task-dir` | 是 | 任务目录绝对路径 |
| `--node-id` | 是 | 当前节点 ID（用于 url 模式定位上游产物） |
| `--output-dir` | 是 | 输出目录（相对于 task-dir） |
| `--reference-mode` | 否 | 参考端模式：`figma`（默认）或 `react`（React 截图替代 Figma） |
| `--figma-url` | 否 | Figma URL（url 模式参数，脚本内部不直接使用） |

## Skill 脚本

脚本路径：`.skills/figma-to-arkui/fidelity-eval/scripts/run_fidelity_eval.py`

自包含：脚本依赖同目录下 `services/fidelity/` 包（18 个模块），不依赖 `Platform/backend/`。唯一第三方依赖是 Pillow（PIL）和 numpy。

### 退出码

- `0`：成功
- `1`：输入文件不存在 / 文件类型校验失败（截图和布局树传反）

### 两种调用模式

**url 模式**（eval-ui-fidelity 场景）：

从 `figma-baseline` 节点产物目录读取截图和布局树：

```
nodes/figma-baseline/outputs/preview.png
nodes/figma-baseline/outputs/figma_layout_tree.json
```

**manual 模式**（d2c-figma-to-arkui 场景）：

直接使用 `--figma-screenshot` 和 `--figma-layout-tree` 指定的路径。

### 两种 reference 模式

| 模式 | 参考端布局树格式 | 清洗方式 |
|---|---|---|
| `figma`（默认） | Figma API 原始 JSON（/nodes 返回） | `figma_cleaner.clean_layout_tree()` 清洗为 position/size 扁平结构 |
| `react` | attributes/children 格式（与鸿蒙一致） | 直接使用，无需清洗 |

> **anchor-d2c 元数据与 2x 参考图（2026-12 已修）**：`figma` 模式的
> `figma_meta.json` 也可能是 `{fileKey, documents:[{nodeId, document}]}`（anchor-d2c 下载格式），
> `clean_layout_tree()` 已兼容 documents / document / nodes / 裸 document。参考截图若是 2x
> （780×1688）而布局树是 1x（390×844），管线会自动用 Pillow/LANCZOS 归一化到
> `<output-dir>/figma_reference_normalized.png`，并在 `metrics.figmaReference` /
> `summary.figma_screenshot(_source)` 记录；调用方不需要再传 override。
> 文本截断 `width_ratio` 现用绝对宽度 `w`（原先误用归一化宽度会恒 ×1/density 造成误报）。

## 工作流

脚本内部执行以下 10 步：

1. **解析输入参数**：校验文件存在性和类型（截图须为 .png/.jpg，布局树须为 .json）
2. **清洗参考端布局树**：figma 模式调用 `figma_cleaner.clean_layout_tree()`，react 模式直接复制
3. **精简鸿蒙 Inspector JSON**：调用 `inspector_simplifier.simplify_inspector()`，将 `$type/$attrs/$children` 转为 `attributes/children`
4. **执行三路对比**：调用 `comparator.process_pair()` 返回 `(denoised, raw, leaf)` 三个结果字典
   - 每路内部流程：视觉锚定压平 → 节点提取 → 坐标归一化 → 文本锚点对齐 → 图匹配 → 六维度评分
5. **像素级视觉对比**：调用 `visual_scorer.compare_images()`，计算 SSIM/Edge/MAE/色差/高度差，生成 diff 热力图和并排对比图
6. **写 metrics.json**：六维度详细数据 + 像素级视觉指标
7. **写 summary.json**：汇总评分（总分、评级、各维度分数、权重）
8. **写 3 份 HTML 子报告**：`write_html_report()` 分别生成 raw/denoised/leaf 报告
9. **写 MD 诊断报告**：`write_diagnostic_report()` 用 denoised 数据生成
10. **素材归档 + Tab 壳报告**：归档原始素材到 `assets/`，`build_tab_shell()` 生成 iframe 组合报告

## 产物契约

| 文件 | 类型 | 内容 |
|---|---|---|
| `metrics.json` | json | 六维度详细对比数据（S1-S6）+ 像素级视觉指标 + 对齐信息 + 未匹配节点 |
| `summary.json` | json | 汇总评分：总分、评级、各维度分数、权重、截图路径 |
| `report.html` | html | Tab 壳：iframe 组合三份子报告 + 元素分析 + 视图树 |
| `report_raw.html` | html | 原始树 HTML 报告（全树含 noise） |
| `report_denoised.html` | html | 过滤树 HTML 报告（visual_leaf + visual_container） |
| `report_leaf.html` | html | 纯叶子 HTML 报告（仅 visual_leaf） |
| `visual_report.html` | html | 像素级视觉对比 HTML 报告 |
| `diagnostic_report.md` | md | MD 诊断报告：不合格明细 + 同源聚类 + 结构摘要 |
| `visual/` | dir | 可视化产物：diff 热力图、并排对比图、标注图 |
| `assets/` | dir | 原始素材归档：figma/raw.png + raw.json + cleaned.json, harmony/raw.png + raw.json + cleaned.json |

### metrics.json 关键字段

```json
{
  "pair_id": "1",
  "scale_x": 1.0,
  "scale_y": 1.0,
  "align": { "dx": 0, "dy": 0, "n_anchor": 0, "residual": 0, "failed": false },
  "modes": {
    "original_aligned": {
      "total": 85.5,
      "grade": "B",
      "dims": { "S1": {...}, "S2": {...}, "S3": {...}, "S4": {...}, "S5": {...}, "S6": {...} },
      "unf": [],
      "unh": []
    }
  },
  "visual": { "ssim": 0.9, "edge_ssim": 0.85, "mae": 12.3, "color_distance": 5.0, "height_delta": 0.02 }
}
```

### summary.json 关键字段

```json
{
  "overall_score": 85.5,
  "grade": "B",
  "scale_x": 1.0,
  "scale_y": 1.0,
  "n_pairs": 42,
  "dims": { "S1": 90, "S2": 85, "S3": 80, "S4": 88, "S5": 92, "S6": 78 },
  "weights": { "S1": 0.35, "S2": 0.25, "S3": 0.25, "S4": 0.05, "S5": 0.05, "S6": 0.05 }
}
```

## 底层模块依赖

`services/fidelity/` 下 18 个模块，全部用相对导入（`from .xxx import`），形成闭合包：

| 模块 | 职责 |
|---|---|
| `__init__.py` | 包导出 |
| `constants.py` | 全局常量：评分权重、容差阈值、类型分类、三种评测模式 |
| `utils.py` | 共享工具：颜色解析、文本归一化、数学计算、bounds 解析 |
| `figma_cleaner.py` | Figma API JSON 清洗为 position/size 扁平结构 |
| `harmony_parser.py` | 鸿蒙无障碍树清洗 |
| `inspector_simplifier.py` | 鸿蒙 Inspector JSON 精简（$type/$attrs → attributes） |
| `extractor.py` | 节点提取：JSON 树 → 统一扁平节点列表 |
| `normalizer.py` | 坐标归一化 + RANSAC 文本锚点对齐 |
| `matcher.py` | IoU 和 rect 辅助函数 |
| `graph_matcher.py` | 图匹配：候选对构造 + 贪心优化 |
| `visual_segmenter.py` | 像素覆盖度计算 + 节点角色分类 |
| `visual_cleaner.py` | 视觉锚定压平：给节点打 visual_role 标签 |
| `scorer.py` | 六维度评分模型（S1-S6） |
| `comparator.py` | 对比流程编排：compare() + process_pair() |
| `visual_scorer.py` | 像素级视觉评分：SSIM/Edge/MAE/色差/高度差 |
| `report_html.py` | HTML 报告生成 |
| `report_md.py` | Markdown 诊断报告生成 |
| `annotator.py` | 图片标注：在截图上绘制边界框 |

## 六维度评分说明

| 维度 | 权重 | 评估内容 |
|---|---|---|
| S1 位置与尺寸 | 35% | 节点坐标和尺寸偏差（Δx/Δy/Δw/Δh, IoU） |
| S2 文本内容 | 25% | 文本匹配：精确匹配、模糊匹配、缺失/多余文本 |
| S3 样式 | 25% | 非文本样式（颜色ΔE、圆角、透明度）+ 文本样式（字号、字色、字重） |
| S4 结构层级 | 5% | 深度相似度、父子保持率、分支因子 |
| S5 类型分布 | 5% | Figma 和鸿蒙的类型分布差异 |
| S6 节点数量 | 5% | 节点总数差异、缺失率 |

三种评测模式：`aligned`（校正模式）、`original_aligned`（诊断模式，默认）、`original_raw`（基线模式）。

## 约束

- 纯确定性管线，不涉及 LLM 推理
- 脚本依赖同目录下 `services/fidelity/` 包，不可脱离 Skill 目录运行
- 产物路径由 `--output-dir` 控制，所有文件写入该目录
- 上游产物路径由 `--task-dir` + `--node-id` 拼接，与脚本位置无关
- 像素级视觉对比忽略顶部手机状态栏区域

## 调用场景

| 场景 | 节点 | 模式 | reference-mode |
|---|---|---|---|
| eval-ui-fidelity | fidelity-eval | url | figma |
| d2c-figma-to-arkui | layout-eval | manual | react |
