---
name: ui-reconstruction-score
description: 比较设计截图与代码实现截图，评估 UI 还原度，并识别最需关注的可操作视觉/布局问题。当要求对相似度打分、评判还原质量、对比成对 UI 截图或截图文件夹、生成还原报告，或描述原始设计/参考图与实现/候选图之间最明显差异时使用。
---

# UI 还原度评分

## 目的

使用此技能对比设计/参考 UI 截图与代码实现/候选截图。支持同一分析流程下的两种用户意图：

- **评分**：返回稳定的还原度/相似度分数。
- **问题**：返回最多两个最明显、可操作的 UI 问题，帮助定位代码修改。

不对顶部手机状态信息区域（如时间、信号、Wi-Fi、运营商、电池或系统指示器）进行评分或报告。该区域仅用于推断截图对齐/安全区域处理。

## 布局树客观数据消费指引

当上游 layout-eval 节点产出 metrics.json 和 diagnostic_report.md 时，按以下方式消费布局树客观数据。

> metrics.json 仅包含 `original_aligned` 单一模式，直接读 `modes.original_aligned`。diagnostic_report.md 与 metrics.json 数据源相同，但经过提炼且信噪比更高，优先从 diagnostic_report.md 获取不合格摘要和聚类，metrics.json 用于补充像素级指标和合格项完整数值。

### S1 位置与尺寸（最高优先级）

读取 `dims.S1.top` 列表（按偏差降序）。每条记录格式：
`(max_dev, fn, hn, method, dx, dy, dw, dh, iou, ok, is_text)`

消费规则：
- 只选 `ok=False` 的记录
- 优先选 `max_dev` 最大的 Top3 节点
- 从 `hn` 提取 locator：`seq={hn.seq}/parent={hn.parent_seq}/d{hn.depth}/{hn.type}`
- 从 `hn.width_vp` 或 `hn.w/density` 换算为 vp 值
- 文本节点(`is_text=True`)跳过 Δw，只报 Δx/Δy/Δh
- 如果多个不合格节点的 `hn.parent_seq` 相同，合并为一个问题（同源根因）

### S3 非文本样式（高优先级）

读取 `dims.S3.non_text_details`。diagnostic_report.md 的 2.3 节提供不合格项明细表（含参考值、鸿蒙值、ΔE、locator）和同源问题聚类表（含参考值、鸿蒙值、项数、占比、locator 列表）。

每条含：`fn, hn, iou, color{f_val,h_val,de,ok}, cornerRadius{...}, opacity{...}`

消费规则：
- 只选 `ok=False` 的子项
- 颜色：ΔE > 3.0 为不合格，优先选 ΔE 最大的
- 圆角：diff > 2.0 为不合格
- 透明度：diff > 0.05 为不合格
- 如果多个节点的样式差异模式相同（如多个 cornerRadius=999），合并为同源问题
- 同源聚类是最高价值因子：一个修复解决多个节点
- 优先从 diagnostic_report.md 同源聚类表获取聚类信息，在 issue 中输出 `cluster` 字段

### S3 文本样式（中优先级）

读取 `dims.S3.text_details`。diagnostic_report.md 的 2.4 节提供不合格项明细表（含参考值、鸿蒙值、差异、locator）和同源问题聚类表（含参考值、鸿蒙值、项数、占比、locator 列表）。

每条含：`fn, hn, iou, fontSize{f_val,h_val,diff,ok}, fontColor{...}, fontWeight{...}`

消费规则：
- 只选 `ok=False` 的子项
- 字号：diff > 1.0fp 为不合格
- 字色：ΔE > 3.0 为不合格
- 字重：数值差 > 100 为不合格
- 注意：不消费 truncation（截断风险）字段，截断问题由截图语义推理覆盖

### S4 结构层级（诊断用，不直接输出问题）

读取 `dims.S4.parent_pres`、`depth_sim`、`level_cos`。

消费规则：
- 如果 `parent_pres < 0.5`，在 issues 中标注"结构层级不一致，位置偏差可能源于此"
- S4 问题通常需要重构而非属性调整，severity 标为 low

### S5/S6 类型分布和节点数量

读取 `dims.S5.fc/hc` 和 `dims.S6.nf/nh`。

消费规则：
- 过滤噪音后 Visual 类缺失 > 3，输出 1 个 issue："Image/Icon 渲染缺失"，severity=high
- 过滤噪音后节点总数差异 > 5，输出 1 个 issue："组件数量差异显著"，severity=high
  - 在 metrics 中输出 `missing_count` 和 `missing_rate`
  - S6 缺失率 > 30% 时，该 issue 优先级提升至 S1 同级

### 未匹配节点

读取 `unf`（参考端未匹配）和 `unh`（实现端未匹配）。

消费规则：
- 参考端未匹配意味着"设计稿有但实现遗漏"，实现端未匹配意味着"实现多余"
- 真实缺失判定（过滤后 unf 中选取）：
  - type 为 Image/Icon/Shape/Path 且有 bbox → 真实缺失视觉组件
  - type 为 Text 且 text 字段非空 → 真实缺失文本
  - type 为容器且有视觉样式属性（backgroundColor 非透明 / borderRadius > 0）→ 真实缺失视觉容器
- 按面积(h)降序选取 Top3 真实缺失节点，每个输出 issue 时必须包含 locator（seq/parent/type）和 metrics（归一化坐标）

### 不消费的数据

以下数据在 metrics.json 中存在，但不作为常规优质因子选取 issue：
- **S2 缺失/多余文本逐条清单**：不逐条单独输出，但当缺失静态文本数 >= 3 且 S2 得分 < 85 时，合并为 1 个 issue 输出（severity=high），`likely_code_area` 指向缺失文本所在区域容器
  - 静态文本判定：出现在参考端固定 UI 区域（标题/标签/按钮）且在实现端完全不存在
  - 排除动态内容（时间戳/用户名/计数器）
- **S3 文本样式中的 truncation（截断风险）**：截断是布局结果而非样式属性，应由截图语义推理判断，不从布局树数据选取

## 评分融合指引

当上游 layout-eval 节点提供布局树评分时，融合像素级和布局树级两种评分：

```
overall = pixel_score * 0.4 + layout_overall * 0.6
```

数据来源：
- pixel_score：取 layout_metrics.visual.final_baseline_score
- layout_overall：取 layout_summary.overall_score（S1-S6 六维度加权，不含像素分，两者独立无重复加权）

理由：
- 布局树评分权重更高，因问题可定位到具体鸿蒙组件（seq/parent/depth/type），修复可操作性更强
- 像素评分仍占 40%，因布局树无法感知颜色渐变、模糊、透明度叠加等视觉效果
- 当 `layout_score < 60` 时，`overall` 上限 70（结构缺陷严重时限制总分）
- 当 `|pixel_score - layout_overall| > 20` 时，在 issues 中标注"评分分歧：像素评分 X vs 布局评分 Y"

问题清单输出规则：
- issues 分两个梯队，用 `priority_tier` 字段标记：
  - **tier 1**（最多 6 个，截图来源 ≤2，布局树来源 ≤4）：Agent 深度分析的高优先级问题
  - **tier 2**（仅 severity >= medium）：从布局评测提取不合格项，severity=low 的噪音（小图标 <25px、状态栏文本、小容器 <40px）归入 `noise_summary` 统计字段而非 issues 数组；视觉等价问题（opacity 编码方式不同但视觉效果一致）标记为 `action: "skip"` 并移入 `style_equivalence_notes` 数组；已在 tier 1 出现的问题标记 `covered_by_tier1: true` 并引用 tier 1 的 issue id，不再重复
  - **两个梯队的数据结构完全一致**，都含 `fix_direction`/`suggested_file`/`suggested_component`/`fix_group`/`fix_order` 全部推理字段
- 两个梯队合并写入同一个 `issues` 数组，按 `priority_tier` 升序 + `severity` 降序排列
- 当 S6 过滤后真实缺失率 > 30% 时，tier 1 中至少 1 个必须是组件缺失
- 当 S2 静态文本缺失 >= 3 时，tier 1 中必须包含 1 个文本缺失 issue
- issue 只描述当前截图和布局树中测量到的客观偏差，不推测代码修复状态，不使用"已修复""待验证""已调整"等表述
- 布局树来源的问题（tier 1 和 tier 2）必须包含 `locator` 和 `metrics` 字段
- **locator 格式**：必须为结构化对象：
  {
    "file": "Index.ets",        // .ets 文件名（不含目录），有 debugLine 时从 debugLine 提取
    "line": 45,                 // 行号，有 debugLine 时从 debugLine 提取
    "column": 12,               // 列号，有 debugLine 时从 debugLine 提取
    "seq": 42,                  // 布局树节点 seq
    "parent_seq": 37,           // 父节点 seq
    "depth": 3,                 // 节点深度
    "node_type": "Row",         // 节点类型
    "match_type": "matched"     // matched / unmatched_ref / unmatched_impl
  }
  - file/line/column 来自 layout-eval 的 debugLine 字段，无 debugLine 时设为 null
  - seq/parent_seq/depth/node_type 来自 hn 节点
  - match_type：参考和实现端都有设为 "matched"；参考端有实现端无设为 "unmatched_ref"；实现端有参考端无设为 "unmatched_impl"
- 截图来源的问题必须尽量通过交叉定位（见工作流步骤 7.5）关联 `locator`，无法关联时 `locator` 设为 null 并省略 `metrics`
- 所有 issue（tier 1 和 tier 2）必须包含 `fix_direction`、`fix_group`、`fix_order` 字段
- `suggested_file` 和 `suggested_component` 尽量通过步骤 4 的源码验证填充，无法确定时设为 null
- 来源于同源聚类的问题应输出可选的 `cluster` 字段，保留聚类信息给下游修复节点
- severity 按偏差量级 + 像素证据双重判定，不按维度固定：
  - S1: Δx 或 Δy > 0.05(约20vp+) → high; > 0.02 → medium; < 0.02 且 visual SSIM>0.95 → low 或抑制
  - S3 颜色: ΔE > 10 → high; > 5 → medium; < 5 且 pixel_color_distance < 3 → low
  - S3 其他(圆角/透明度/字号/字重): diff 超阈值 → medium; 差异微小且视觉不可辨 → low 或抑制
  - S4: 结构层级 → low
  - S5/S6: 缺失率 > 30% → high; > 10% → medium; < 10% → low
  - 当像素证据(SSIM>0.95、color_distance<3)证明视觉等价时，布局偏差应降级或抑制
- 按修复优先级排序（tier 1 内部）：
  1. 组件缺失（S6 真实缺失 + S2 静态文本缺失）：组件不存在比属性偏差更严重，必须优先修复
  2. S1 位置偏差最大的节点
  3. S3 同源样式聚类（影响面大，一个修复解决多节点）
  4. S3 颜色/圆角差异最大的节点
  5. S3 字号/字色/字重差异最大的节点
  6. 截图语义问题
  7. S4 结构层级（low）
- 合并规则（按优先级，两个梯队均适用）：
  1. 同源聚类优先：相同差异模式(如多个 fontColor=#FF171727)的节点合并为一个，输出 `cluster` 字段
  2. parent_seq 辅助：同源聚类未覆盖时，相同 parent_seq 的不合格节点合并为一个（同源根因）
- 修复分组规则（tier 1 和 tier 2 均适用）：
  - 同一区域或同一根因的 issue 归入同一 `fix_group`（如 "A"、"B"）
  - 同组内按修复顺序输出 `fix_order`（从 1 开始）
  - 如果一个 issue 的修复依赖另一个 issue 先完成，输出 `depends_on_fix`（格式 "组-序"，如 "A-1"）
  - 同组 issue 修复 Agent 应一次性处理，避免重复打开同一文件

`cluster` 字段格式（可选，仅当 issue 来源于同源聚类时输出）：

```json
{
  "cluster": {
    "id": "G1",
    "pattern": "fontColor=#FF171727",
    "total": 4,
    "ratio": "4/4"
  }
}
```

## 工作流程

1. 读取布局树评测客观数据。打开 `${inputs.layout_summary}` 和 `${inputs.layout_metrics}`：
   - layout_summary：S1-S6 六维度总分和评级
   - layout_metrics.modes.original_aligned.dims（仅此单一模式）：
     - S1.top：不合格节点的 Δx/Δy/Δw/Δh 和 IoU（降序排列）
     - S3.non_text_details：非文本样式不合格明细（颜色ΔE、圆角差、透明度差）
     - S3.text_details：文本样式不合格明细（字号差、字色差、字重差）
     - S4.parent_details：父子保持率明细
     - S5.fc/S5.hc：类型分布计数
     - S6.nf/S6.nh：节点数量
   - layout_metrics.visual：像素级指标（SSIM、Edge SSIM、MAE、色差、高度差）
   - layout_metrics.align：对齐信息（dx/dy、锚点数、残差、是否失败）
   - layout_metrics.modes.original_aligned.unf/unh：未匹配节点清单
   - 读取 `${inputs.layout_diagnostic}` 获取优质因子摘要：
     - S1 不合格明细（含参考坐标、实现坐标、Δx/Δy/Δw/Δh、IoU、locator，按偏差降序）
     - S2 文本内容差异（含精确/模糊匹配统计、缺失/多余文本列表、模糊匹配对照表）
     - S3 非文本样式明细（含参考值、鸿蒙值、ΔE、locator）+ 同源问题聚类表（含参考值、鸿蒙值、项数、占比、locator 列表）
     - S3 文本样式明细（含参考值、鸿蒙值、差异、locator）+ 同源问题聚类表（含参考值、鸿蒙值、项数、占比、locator 列表）

2. 判断输入是一对图片还是两个目录的成对截图。对于目录，按文件名主干（扩展名之前）配对图片。
3. 先直接审视图片。在查看数值分数之前，判断页面类型、主要区域，以及实现是全局缩放、全局偏移还是真正有缺陷。
4. 如果存在实现端源代码文件（如 ArkUI 工程目录中的 .ets 文件），读取关键区域的源代码，验证布局树中测量到的偏差是否与代码实现一致。例如：S1 报告 position 偏差时，读取代码中的 position/alignRules/offset 值确认实际写法；S6 报告组件缺失时，读取代码确认该组件确实不存在。不修改任何源代码文件。
5. 从 `layout_metrics.visual` 字段获取像素级评分数据（final_baseline_score、ssim、edge_ssim、mean_abs_error、average_color_distance、band_metrics、issue_hints）。如需查看热力图等可视化产物，打开 layout-eval 节点的 `outputs/visual/` 目录下的 diff_heatmap.png、side_by_side.jpg 等文件。

6. 像素评分数据仅作为辅助证据。不要让低 SSIM、热力图强度或脚本提示覆盖模型可见的 UI 相似度。
7. 在评判前将 UI 划分为语义区域。这是强制要求；不要仅作为整体图像评估：
   - 忽略的状态栏/系统区域
   - 应用头部/导航
   - 固定标签栏/搜索/操作
   - 主内容流
   - 列表/网格/卡片/媒体区域
   - 遮罩层、对话框、底部弹出面板
   - 底部导航或底部锚定面板
7.5. 截图问题交叉定位。对步骤 7 划分的每个语义区域，关联到布局树节点，使截图来源的 issue 也能输出 `locator` 和 `metrics`：
   - 从 `layout_metrics.modes.original_aligned` 的 `leaf_pairs` 和 `container_pairs` 中提取所有配对节点的 `hn` 字段
   - 每个 `hn` 含归一化坐标 `ox/oy/ow/oh`（值域 [0,1]，对应截图上的位置比例）
   - 对每个语义区域，用其截图上的位置范围与 `hn` 的 `(ox, oy, ow, oh)` 做交集，找到面积重叠最大的节点
   - 将该节点的信息构建为结构化 `locator` 对象（含 seq/parent_seq/depth/node_type），若有 debugLine 则补充 file/line/column，match_type 设为 "matched"。将该节点的偏差数据放入 `metrics`
   - 如果该区域有多个配对节点，取与语义区域面积重叠最大的那个
   - 如果该区域没有配对节点（布局树提取失败或该区域未被匹配），`locator` 设为 `{"match_type": "unmatched_ref", "file": null, "line": null, "column": null, "seq": null, "parent_seq": null, "depth": null, "node_type": null}`，`metrics` 中标注 `"locator_reason": "布局树中无对应配对节点"`
   - 此步骤确保截图来源的 issue 也具备代码可定位性，与布局树来源的 issue 保持一致的修复信息结构
8. 对每个语义区域，在允许小幅均匀缩放容差后进行比较。如果候选图整体一致地大 3-8% 或小 3-8%，但保持了锚点、层级、间距关系和可读性，则视为高相似度，不作为问题报告。仅在缩放导致布局破坏、文字裁切、可见项目数量显著变化或违反锚点时才报告。
9. 判断页面状态和可比性。不同的模态状态、路由、滚动位置或数据状态会降低可比性，但不要将布局约束失败误认为仅仅是可比性低。例如，底部面板出现位置过高是锚点问题，而非仅仅是滚动状态差异。
10. 根据用户请求选择输出模式：
   - 如果用户要求评分/相似度/还原质量，返回评分模式。
   - 如果用户问有什么不同、哪里需要修复或有什么问题，返回问题模式。
   - 如果用户要求完整评估，返回评分加最多两个问题。
11. 当上游 layout-eval 节点提供布局树评测数据时，额外执行全量不合格项提取（见评分融合指引 tier 2 规则）：
   - 从 metrics.json 的 `modes.original_aligned` 提取各维度全部不合格项，每条转为一个 issue（`priority_tier: 2`）
   - tier 2 的每条 issue 与 tier 1 数据结构完全一致，必须做深度分析并填充推理字段（fix_direction/suggested_file/suggested_component/fix_group/fix_order）
   - S1：`dims.S1.top` 中 `ok=False` 的全部记录。每条 issue 的 problem 用 vp 值描述偏差方向（如"位置偏差 Δy=15.0vp"），从 diagnostic_report.md 的 S1 表格提取已换算的 vp 值；metrics 中 dx_vp/dy_vp/dw_vp/dh_vp 为 vp 换算值，ref_box 为参考端归一化坐标 [ox,oy,ow,oh]，impl_box 为实现端归一化坐标，从 metrics.json 的 S1.top 记录中的 fn 和 hn 提取；fix_direction 推理偏差方向和修复方式，必须包含因果链验证：偏差方向 → 根因假设 → 假设验证，如果修改该属性后其他受影响节点的偏差方向矛盾（如部分节点偏上、部分偏下），说明根因不在该属性，需重新归因；suggested_file/suggested_component 通过步骤 4 读源码验证
   - S2：`missing_nodes` 和 `extra_nodes` 全部，fix_direction 指出需要补回或删除的文本
   - S3 非文本：`non_text_details` 中 `ok=False` 的全部子项，同源聚类合并为 1 条带 `cluster` 字段，fix_direction 指出需要修改的属性和目标值
   - S3 文本：`text_details` 中 `ok=False` 的全部子项，同源聚类合并为 1 条带 `cluster` 字段，fix_direction 指出需要修改的属性和目标值
   - S4：汇总为 1 条，fix_direction 标注结构问题
   - S5/S6：各汇总为 1 条，fix_direction 标注缺失类型
   - 未匹配节点：`unf` 和 `unh` 按面积降序全部转为 issue，fix_direction 指出需要补回或删除的组件
   - 所有 tier 2 的 issue 的 `locator` 必须为结构化对象，`file`/`line`/`column` 从 `debugLine` 提取（如有），格式同 SKILL.md locator 格式定义
   - tier 2 与 tier 1 合并写入同一个 issues 数组

## 输出模式

### 评分模式

返回紧凑评分及各维度分数。使用 0-100 分制，100 表示忽略顶部状态信息后的截图级还原。

```json
{
  "overall": 84.2,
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
  }
}
```

### 问题模式

返回零个、一个或两个问题。优先返回一个强问题而非两个弱问题，当没有明确可操作的问题时返回空列表。不包含状态栏/时间/电池差异。将每个问题描述为可在代码中定位的 UI 问题，而非模糊的视觉不匹配。

使用以下结构：

```json
{
  "issues": [
    {
      "area": "底部连接面板",
      "problem": "信息面板未锚定在底部，而是位于屏幕中间，下方可见背景内容。",
      "likely_code_area": "检查底部弹出面板容器的底部定位、父视口高度、安全区域处理和层级顺序。",
      "severity": "high",
      "fix_direction": "面板底边距屏幕底部约15vp间隙，需改用 alignRules(Alignment.Bottom) 或增大 offset y 约屏幕高度的2%",
      "suggested_file": null,
      "suggested_component": null,
      "fix_group": "A",
      "fix_order": 1
    }
  ]
}
```

在自然语言回复中，保持相同字段，但用用户使用的语言表述。

## 问题筛选规则

仅在问题通过以下所有关卡时才输出：

- 问题在正常截图查看尺寸下可见。
- 问题影响布局、可读性、层级、锚定、层级行为、媒体适配或有意义的视觉状态。
- 问题可能在代码中可操作。
- 问题不能仅由全局一致的缩放/分辨率差异解释。

如果没有问题通过这些关卡，返回 `{"issues": []}`。不要仅仅因为两张截图不是像素级一致就填充列表。

按以下优先顺序选择最明显的剩余问题：

1. 页面状态错误或缺失/多余的固定 UI，改变了屏幕含义。
2. 底部/顶部/中心锚点失败，包括底部弹出面板或面板未贴合预期边缘。
3. 遮罩/层级失败，包括遮罩未覆盖预期区域、内容被裁切或内容出现在应覆盖它的层级之上。
4. 大区域整体偏移，如列表/网格/卡片区域整体上移或下移。
5. 文字完整性问题，包括截断、非预期换行、对齐错误、字号错误或标签宽度导致布局破坏。
6. 媒体适配问题，包括图片未居中、裁切错误、宽高比错误或网格图片拉伸变形。
7. 视觉样式问题，包括亮度、颜色、透明度、模糊或渐变差异。

当两个差异可见度相近时，优先选择更可能直接映射到代码的问题：锚定、父容器高度、内边距/外边距、弹性对齐、z-index/层级、文字换行、图片 `object-fit`、宽高比或透明度。

当整体屏幕视觉等价时，抑制小问题。被抑制的问题示例包括微小图标位置偏移、JPEG 压缩导致的轻微颜色差异、轻微的全局缩放差异以及不影响布局或可读性的个别文字抗锯齿差异。

## 问题措辞

以工程师能够定位相关代码的方式描述问题。

好的示例：

- "底部弹出面板未锚定在底部；其底边远离视口底部。"
- "网格内容起始位置过低，导致第一行未被设计中的顶部遮罩覆盖。"
- "搜索输入框过窄或内边距过大，导致查询文字被裁切。"
- "主媒体图片在其容器内向右偏移；检查图片居中或 `object-fit`。"

避免：

- "这个区域不一样。"
- "实现与设计不匹配。"
- "颜色不对"而未指明区域和可能原因。
- 任何关于时间、电池、信号或其他手机状态信息的问题。

## 评分指引

以模型可见的区域推理作为主要判断依据。使用脚本的 `final_baseline_score`、`scale_tolerant_baseline_score`、热力图和条带指标作为辅助证据。`deterministic_baseline_score` 仅作为原始证据。当原始像素指标较低但屏幕是相同 UI 且仅有全局缩放/分辨率差异时，在最终评分中忽略该差异，除非它导致具体的布局失败，如裁切、重叠、锚点错误或可见项目数量显著不同。

对于移动应用截图，推荐的默认权重为：

```text
overall =
  state_match * 0.10 +
  region_alignment * 0.18 +
  fixed_component_layout * 0.20 +
  text_integrity * 0.12 +
  visual_style * 0.12 +
  media_fit * 0.08 +
  anchor_integrity * 0.12 +
  overlap_integrity * 0.08
```

在加权评分后应用扣分：

- 关键固定元素缺失或多余：-8 至 -18
- 模态/页面状态错误：-10 至 -25，并降低 `comparability`
- 底部/顶部锚点失败：-6 至 -15
- 文字被裁切、重叠或不可读：-5 至 -12
- 主要区域整体偏移：-4 至 -12
- 媒体裁切/宽高比明显错误：-3 至 -8
- 纯颜色/透明度差异：-2 至 -7，除非遮挡内容

## 参考

- 阅读 `references/analysis_workflow.md` 了解详细的模型/脚本协作和区域推理。
- 阅读 `references/scoring_schema.md` 了解输出机器可读评分或问题 JSON 时的格式。
- 阅读 `references/vlm_prompt.md` 了解请求视觉模型生成结构化 UI 区域/元素/掩码时的提示词。
