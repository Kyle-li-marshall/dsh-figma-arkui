# 评分格式

## 评分 JSON

```json
{
  "script_final_baseline_score": 0,
  "script_raw_baseline_score": 0,
  "script_scale_tolerant_baseline_score": 0,
  "overall": 0,
  "comparability": 1.0,
  "scores": {
    "state_match": 0,
    "region_alignment": 0,
    "fixed_component_layout": 0,
    "text_integrity": 0,
    "visual_style": 0,
    "media_fit": 0,
    "anchor_integrity": 0,
    "overlap_integrity": 0
  },
  "global_scale_assessment": {
    "has_uniform_scale_difference": false,
    "estimated_candidate_scale_vs_reference": 1.0,
    "scale_affects_usability_or_layout": false,
    "notes": ""
  },
  "evidence": {
    "script_report": "report/score.json",
    "notes": []
  }
}
```

所有评分字段为 0-100，`comparability` 除外，范围为 0-1。

`script_final_baseline_score` 应使用缩放容差后的脚本评分。`script_raw_baseline_score` 仅作为证据保留。不要仅因全局分辨率/缩放差异导致的原始分数下降而降低 `overall`。

## 问题 JSON

```json
{
  "issues": [
    {
      "area": "string",
      "problem": "string",
      "likely_code_area": "string",
      "severity": "low|medium|high|critical",
      "evidence": "optional string"
    }
  ]
}
```

约束：

- 仅输出零个、一个或两个问题。
- 不得输出超过两个问题。
- 不要强制输出两个问题。当没有差异明确可见、可在代码中定位且有实际意义时，返回 `[]`。
- 不要将手机状态栏/时间/电池/信号作为问题。
- 不要将纯全局缩放/分辨率差异作为问题，除非它导致具体的 UI 失败。
- `area` 必须命名一个 UI 区域，而非仅坐标描述。
- `problem` 必须以实现术语描述布局/视觉缺陷。
- `likely_code_area` 必须指向合理的代码约束、样式或组件。

## 组合 JSON

当用户同时要求评分和差异时：

```json
{
  "overall": 0,
  "comparability": 1.0,
  "scores": {},
  "issues": []
}
```

问题列表上限为两个。

> 当上游 layout-eval 节点提供布局树评测数据时，问题上限扩展为 6 个（截图来源 ≤2，布局树来源 ≤4），详见下方"融合评分 JSON"。

## 融合评分 JSON（含布局树评测数据）

当上游 layout-eval 节点提供布局树评测数据时，fidelity-score 节点输出融合评分：

```json
{
  "run_success": true,
  "screenshot_success": true,
  "error": null,
  "overall": 80.5,
  "comparability": 0.93,
  "scores": {
    "state_match": 95,
    "region_alignment": 86,
    "fixed_component_layout": 82,
    "text_integrity": 88,
    "visual_style": 80,
    "media_fit": 76,
    "anchor_integrity": 90,
    "overlap_integrity": 96
  },
  "layout_score": 76.5,
  "layout_dims": {
    "S1": 82.3,
    "S2": 75.0,
    "S3": 70.5,
    "S4": 85.0,
    "S5": 90.0,
    "S6": 88.0
  },
  "layout_grade": "良好",
  "issues": [
    {
      "source": "layout",
      "dimension": "S1",
      "area": "底部导航区域",
      "problem": "底部导航容器位置偏差 Δy=15.0vp",
      "likely_code_area": "检查 BottomNavigation 的 bottom 定位和父容器高度",
      "locator": {"file": "Index.ets", "line": 45, "column": 12, "seq": 42, "parent_seq": 37, "depth": 3, "node_type": "Row", "match_type": "matched"},
      "metrics": {"dx_vp": 4.0, "dy_vp": 15.0, "dw_vp": 1.0, "dh_vp": 3.0, "iou": 0.72, "ref_box": [0.012, 0.92, 0.98, 0.08], "impl_box": [0.012, 0.875, 0.98, 0.08]},
      "fix_direction": "鸿蒙端底部导航偏上约15vp，需将 offset y 增大约15vp 或改用 alignRules(Alignment.Bottom)",
      "suggested_file": "entry/src/main/ets/pages/Index.ets",
      "suggested_component": "BottomNavigation",
      "fix_group": "A",
      "fix_order": 1,
      "severity": "high",
      "priority_tier": 1
    },
    {
      "source": "layout",
      "dimension": "S3",
      "area": "卡片背景",
      "problem": "背景颜色偏差 ΔE=12.5",
      "likely_code_area": "检查卡片组件的 backgroundColor 属性",
      "locator": {"file": "ProductCard.ets", "line": 23, "column": 8, "seq": 18, "parent_seq": 15, "depth": 2, "node_type": "Column", "match_type": "matched"},
      "metrics": {"delta_e": 12.5, "harmony_value": "#FF0000"},
      "fix_direction": "鸿蒙端背景色偏红，需将 backgroundColor 从 #FF0000 改为参考值 #E84026",
      "suggested_file": "entry/src/main/ets/components/ProductCard.ets",
      "suggested_component": "ProductCard",
      "fix_group": "A",
      "fix_order": 2,
      "depends_on_fix": "A-1",
      "severity": "medium",
      "priority_tier": 1
    },
    {
      "source": "screenshot",
      "area": "顶部搜索栏",
      "problem": "搜索输入框过窄，查询文字被裁切",
      "likely_code_area": "检查搜索输入框宽度和内边距",
      "locator": {"file": "Index.ets", "line": 18, "column": 5, "seq": 15, "parent_seq": 12, "depth": 2, "node_type": "TextInput", "match_type": "matched"},
      "metrics": {"text_overflow": true, "expected_width_ratio": 0.85, "actual_width_ratio": 0.65},
      "fix_direction": "搜索框宽度不足，需增大 width 或减少 padding，预期宽度占比从 0.65 提升至 0.85",
      "suggested_file": "entry/src/main/ets/pages/Index.ets",
      "suggested_component": "SearchBar",
      "fix_group": "B",
      "fix_order": 1,
      "severity": "medium",
      "priority_tier": 1
    },
    {
      "source": "layout",
      "dimension": "S1",
      "area": "商品列表第3项",
      "problem": "位置偏差 Δy=11.0vp",
      "locator": {"file": "ProductList.ets", "line": 67, "column": 15, "seq": 25, "parent_seq": 20, "depth": 3, "node_type": "Column", "match_type": "matched"},
      "metrics": {"dx_vp": 0.0, "dy_vp": 11.0, "dw_vp": 0.0, "dh_vp": 2.0, "iou": 0.78, "ref_box": [0.005, 0.40, 0.30, 0.08], "impl_box": [0.005, 0.355, 0.30, 0.075]},
      "fix_direction": "鸿蒙端偏上约11vp，需将 offset y 增大约11vp 或检查父容器 Column 的 justifyContent",
      "suggested_file": "entry/src/main/ets/components/ProductList.ets",
      "suggested_component": "ProductListItem",
      "fix_group": "C",
      "fix_order": 1,
      "severity": "medium",
      "priority_tier": 2
    },
    {
      "source": "layout",
      "dimension": "S2",
      "area": "缺失文本",
      "problem": "缺失文本「搜索」",
      "locator": {"file": "Index.ets", "line": 12, "column": 3, "seq": 5, "parent_seq": 3, "depth": 2, "node_type": "Text", "match_type": "matched"},
      "metrics": {"missing_text": "搜索"},
      "fix_direction": "参考端有「搜索」文本但实现端缺失，需在 seq=5 的父容器中补回 Text 组件",
      "suggested_file": "entry/src/main/ets/pages/Index.ets",
      "suggested_component": null,
      "fix_group": "D",
      "fix_order": 1,
      "severity": "high",
      "priority_tier": 2
    },
    {
      "source": "layout",
      "dimension": "S3",
      "area": "多处圆角",
      "problem": "4个节点圆角均为999（参考值12.0），同源根因",
      "locator": [
        {"file": "Index.ets", "line": 30, "column": 8, "seq": 5, "parent_seq": null, "depth": 2, "node_type": null, "match_type": "matched"},
        {"file": "Index.ets", "line": 35, "column": 8, "seq": 8, "parent_seq": null, "depth": 2, "node_type": null, "match_type": "matched"},
        {"file": "Index.ets", "line": 40, "column": 8, "seq": 12, "parent_seq": null, "depth": 2, "node_type": null, "match_type": "matched"},
        {"file": "Index.ets", "line": 45, "column": 8, "seq": 15, "parent_seq": null, "depth": 2, "node_type": null, "match_type": "matched"}
      ],
      "metrics": {"f_val": 12.0, "h_val": 999.0, "count": 4, "ratio": "4/12"},
      "cluster": {"id": "G1", "pattern": "cornerRadius=999", "total": 4, "ratio": "4/12"},
      "fix_direction": "4个节点圆角均设为999（应为12.0），需将 borderRadius 从 999 改为 12",
      "suggested_file": "entry/src/main/ets/pages/Index.ets",
      "suggested_component": null,
      "fix_group": "E",
      "fix_order": 1,
      "severity": "medium",
      "priority_tier": 2
    },
    {
      "source": "layout",
      "dimension": "S6",
      "area": "商品图片缺失",
      "problem": "参考端有 Image 组件但实现端未渲染",
      "locator": {"file": null, "line": null, "column": null, "seq": 7, "parent_seq": 5, "depth": 2, "node_type": "Image", "match_type": "unmatched_ref"},
      "metrics": {"w": 80, "h": 80, "miss_type": "视觉组件"},
      "fix_direction": "参考端有 Image 组件但实现端缺失，需在 seq=7 的父容器中补回 Image 组件",
      "suggested_file": "entry/src/main/ets/components/ProductList.ets",
      "suggested_component": "ProductListItem",
      "fix_group": "F",
      "fix_order": 1,
      "severity": "high",
      "priority_tier": 2
    }
  ]
}
```

字段说明：
- `layout_score`：布局树六维度总分（0-100）
- `layout_dims`：S1-S6 各维度得分
- `layout_grade`：评级（优秀/良好/一般/待改进）
- `issues[].source`：问题来源（`layout` 或 `screenshot`）
- `issues[].dimension`：布局树维度（S1/S3 等，仅 source=layout 时存在）
- `issues[].locator`：结构化对象，含 file/line/column/seq/parent_seq/depth/node_type/match_type 字段，使修复 Agent 可直接通过 locator.file 和 locator.line 定位源码行号
- `issues[].metrics`：客观偏差值。S1 类 issue 必须含 dx_vp/dy_vp/dw_vp/dh_vp（vp 换算值）和 ref_box/impl_box（归一化坐标 [ox,oy,ow,oh]），使修复 Agent 能直接用于 offset 调整和效果验证；source=screenshot 时含截图级指标如 text_overflow/width_ratio
- `issues[].priority_tier`：优先级梯队，1=精选（最多6个），2=全量提取。两个梯队数据结构完全一致
- `issues[].fix_direction`：修复方向描述（tier 1 和 tier 2 均必填），包含偏差方向、建议修改的属性和预期收敛值
- `issues[].suggested_file`：推断的源码文件路径（tier 1 和 tier 2 均尽量填充，基于步骤4读取的 .ets 源码验证，无法确定时设为 null）
- `issues[].suggested_component`：推断的 ArkUI 组件名（tier 1 和 tier 2 均尽量填充，无法确定时设为 null）
- `issues[].fix_group`：修复分组标识（tier 1 和 tier 2 均必填），同组 issue 一次修复可同时解决
- `issues[].fix_order`：组内修复顺序（tier 1 和 tier 2 均必填）
- `issues[].depends_on_fix`：依赖的先序修复（格式 "组-序"，如 "A-1"）
- `issues[].cluster`：可选，同源聚类信息（见 SKILL.md 评分融合指引）

约束：
- issues 分两个梯队（`priority_tier` 字段区分），两个梯队数据结构完全一致，都含 fix_direction/suggested_file/suggested_component/fix_group/fix_order
  - tier 1：最多 6 个（截图来源 ≤2，布局树来源 ≤4），精选高优先级问题
  - tier 2：不限数量，全量提取全部不合格项，同样做深度分析并填充推理字段
- 两个梯队合并写入同一个 issues 数组，按 priority_tier 升序 + severity 降序排列
- 布局树来源的问题必须包含 `locator` 和 `metrics` 字段
- `locator` 必须为结构化对象，含 file/line/column（从 debugLine 提取，无则 null）/seq/parent_seq/depth/node_type/match_type
- 截图来源的问题尽量通过交叉定位关联 `locator`，无法关联时 `locator` 为 `{"match_type": "unmatched_ref", ...}` 并省略 `metrics`
- 同源聚类在 tier 2 中合并为 1 条，带 `cluster` 字段
- 不从 S2 缺失文本和 S3 截断风险中选取 tier 1 issue（但 S2 缺失/多余文本全部放入 tier 2）
- overall = screenshot_overall * 0.4 + layout_overall * 0.6
