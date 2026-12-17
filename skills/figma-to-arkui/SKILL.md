---
name: figma-to-arkui
description: 把 Figma 设计稿转成可构建、可在真机运行的 ArkUI/ArkTS 页面，并用截图+组件树还原度评测闭环迭代到达标。
whenToUse: 用户给出 Figma 链接/设计稿并要求生成鸿蒙 ArkUI 页面、复刻设计稿、或要求对已生成页面做真机截图与还原度评测修复时。
---

# Figma → ArkUI 闭环

本技能描述 `figma-arkui` 预设中 9 个 `figma_*` 工具的标准用法。不要用裸命令绕过这套工具（尤其不要自己调用 hvigorw/hdc 截图）。

## 标准步骤

1. **抓取设计稿** — `figma_fetch({ figma_url })`
   - 必须带 `node-id` 的 Figma design/file 链接（链接里的 `-` 会被工具内部处理）。
   - 产物在 `<workspace_root>/.figma-arkui/<task_id>/figma/`：`tailwind.jsx`（结构/样式参考源码）、`preview.png`（2x 参考截图）、`figma_meta.json`（节点元数据）、`result.json`。
   - 返回里有 `task_id`、`jsxPath`、`previewPath`、`metadataPath`、`frame`（画板宽高）。后续所有工具都带同一个 `task_id`。
   - 没有令牌时会自动弹窗让用户粘贴 Figma 令牌并保存到本机凭据库（不会进对话/日志）。用户取消则本次失败，提示用户可重试或使用 `figma_configure action=set`。
   - 失败若提示令牌无效，调用 `figma_configure action=set` 更新令牌后重试。

2. **准备壳工程** — `figma_harmony_scaffold({ task_id })`
   - 克隆 Myapplication 模板到 `<task>/harmony/Myapplication`，并按 Figma 画板尺寸写入 `entry/src/main/resources/rawfile/capture.config.json`（`viewportWidthVp` / `viewportHeightVp` / `density=2`）。
   - 需要调整时传 `width_vp` / `height_vp` / `density` / `background_color`。
   - 采集画布背景默认 **透明 `#00000000`**（不是设计底色）：CaptureCanvas 的底色会被评测的视觉清洗器当成多余的容器，让 S4/S6 失真；设计底色请在页面里自己画。
   - scaffold 会幂等注入两项真机补丁并返回 `shellPatches`：EntryAbility 沉浸式全屏（`setWindowLayoutFullScreen(true)` + `setWindowSystemBarEnable([])`）；CapturePage 采集写盘后 `terminateSelf()`（避免固定画幅的采集壳残留前台被误认为"页面没铺满"）。模板结构变化时警告而不报错，需要按下方文档手动处理。

3. **阅读技能与源码**
   - 读 `skills/react-to-arkui/SKILL.md`（翻译为 ArkUI 的方法论）和 `figma/tailwind.jsx`；需要评分诊断解释时读 `skills/ui-reconstruction-score/SKILL.md`、`skills/fidelity-eval/SKILL.md`。
   - 用 `preview.png` 观察设计稿（图片可用 read_image / 直接查看路径）。
   - 设计稿是视觉真源，`tailwind.jsx` 是结构参考；优先用语义化 ArkUI 布局，不要机械堆绝对坐标。

4. **编写 ArkUI 并接入截图目标**
   - 在 `<task>/harmony/Myapplication/entry/src/main/ets/pages/` 下实现页面组件（ArkTS 静态语言规则见仓库内 harmony-arkts 技能：显式类型、接口、禁止 any/动态属性）。
   - 把生成的页面组件接入 `entry/src/main/ets/capture/CaptureTarget.ets`：把占位的 Column 替换为你的页面组件（例如 `import { GeneratedPage } from '../pages/GeneratedPage'` 后在 `build()` 中调用 `GeneratedPage()`）。
   - 组件需适配 `capture.config.json` 的画布尺寸（宽高 100%），不要依赖系统状态栏/安全区（CaptureAbility 已设置全屏、隐藏系统栏并固定方向）。
   - **一多适配（必做）**：页面要铺满整屏，并按宽度断点适配直屏 / 阔直屏 / 折叠屏 / 大屏：`<600vp`（边距16、s=1）、`600–839`（边距24、s=1.1、内容≤720）、`≥840`（边距32、s=1.2、内容≤960）；根宽高 100%、`onAreaChange` 取宽高、底部贴底且低高度时上半区可滚。完整策略、对照表与验收矩阵见 [`references/multi-device-adaptation.md`](references/multi-device-adaptation.md)。
   - **不要用烘焙底图拉伸适配**：保留 390×844 基准分支只为像素保真；其它尺寸必须用真实 `linearGradient` / `backgroundColor` / `border` / 字号重画（烘焙图 `ImageFit.Fill` 会拉坏边框与文字对齐）。
   - 可选：`figma_harmony_scaffold` 后检查 `entry/src/main/module.json5` 与签名配置是否允许真机安装（模板默认签名配置为空，首次真机构建若报签名错误，需要在 DevEco Studio 中配置自动签名或使用已有签名材料；不要伪造签名）。

5. **构建** — `figma_arkui_build({ task_id, mode: "debug", clean?: true })`
   - 内部 `devecocli build --product default --build-mode debug`，工作目录是壳工程，返回 `hapPath` 与 `logPath`。
   - 失败时读错误尾部，优先修第一条 ArkTS 编译错误，然后重新构建。

6. **真机截图** — `figma_arkui_capture({ task_id, action: "run" })`
   - 先用 `action: "prepare"` 可检查配置与设备在线（可选）。
   - 内部构建并安装 HAP、启动 `CaptureAbility`，拉取截图与 Inspector 组件树到 `capture/attempts/<round>/`（`screenshot.png`、`tree.json`、`tree-fixed.json`）。每轮自动递增 round。
   - 多设备用 `device: "<serial>"` 指定；超时默认 600s。设备未连接先让用户连接并授权 USB 调试。
   - 失败时看 `capture.log` 与返回错误尾部；常见原因：设备未连接/未授权、签名失败、CaptureAbility 未启动、模板里的 CaptureTarget 仍是占位内容。
   - **采集完应用会退出**（CapturePage terminateSelf + harness force-stop，回到桌面）——这不是失败。要看真实 App 页面请另起 `EntryAbility`（`hdc shell aa start -b <bundle> -a EntryAbility`）并 `snapshot_display` 截屏；只有真实入口才能确认 EntryAbility 是否全屏铺满。
   - **多宽度回归**：改 rawfile `capture.config.json` 的 `viewportWidthVp/viewportHeightVp/density` 后再 capture，一档一轮（每轮保留自己的截图）；回归完改回 Figma 基准尺寸，再跑 eval/verify。推荐矩阵：360×780@2、440×707@2（真机 440×707@3）、600×800@2、840×900@1、900×420@1。
   - 签名/设备报错速查：`9568320 no signature file`（需有效调试签名）、`9568423 device is unauthorized`（UDID 不在 profile）见 [`references/run-pitfalls.md`](references/run-pitfalls.md)。

7. **还原度评测** — `figma_layout_eval({ task_id, round?, reference_mode: "figma" })`
   - 默认用 `figma/preview.png` 与 `figma/figma_meta.json` 作为参考；`reference_mode: "react"` 时默认读 `<task>/react/preview.png` 与 `<task>/react/layout-tree.json`（可用 `react_screenshot` / `react_layout_tree` 覆盖，或用 `figma_screenshot` / `figma_layout_tree` 覆盖）。
   - 返回 `overall`、`grade`、`dims`、`issues`、报告路径（`eval/round-<n>/summary.json`、`metrics.json`、`report.html`、`diagnostic_report*.md`）。
   - 读诊断报告与 `issues`，按 `ui-reconstruction-score` 的优先级修复：先布局与结构差异，再尺寸间距、颜色、圆角、字体、图片与覆盖关系。
   - 默认输入已能直接吃 anchor-d2c 的 `figma_meta.json`（`documents[].document`），并会自动把 2x `preview.png` 缩到布局树的 1x 尺度（`figmaReference` 有记录）；**正常不需要传任何 override**。若出现 `n_pairs=0`、`overall=0.35`、文本"截断"但截图单行、S4 永远 70 等现象，先读 [`references/run-pitfalls.md`](references/run-pitfalls.md) 的 A 节再决定是否是真问题。

8. **判定** — `figma_verify({ task_id, round?, threshold?: 90 })`
   - `PASSED`：达标，可停止并交付；
   - `NEEDS_FIX`：有 issues，按诊断继续修，回到步骤 4；
   - `BLOCKED`：缺截图/缺输入等等，先补齐；
   - `FAILED`：评测执行失败。
   - 修复后重新 `figma_arkui_build` → `figma_arkui_capture` → `figma_layout_eval` → `figma_verify`，直到 `PASSED` 或达到轮次上限（默认 4 轮）。

9. **交付** — 调用 `figma_task_status` 汇总：工程路径、最终 HAP、最终截图、评分与报告路径；说明仍存在的视觉差异与未达标原因（若有）。
   - 一多适配交付额外附：各档 viewport 截图（或拼图）与真机 EntryAbility 全屏截图；说明断点与缩放策略，以及基准 390×844 复测分数没有回退。

## 约束与提示

- 用户要求"首次使用提供 Figma 令牌"由工具自动弹窗处理；**不要在对话里直接要求用户粘贴令牌文本**，也不要读取/打印 `FIGMA_ACCESS_TOKEN` 的环境变量或凭据值。
- `figma_doctor` 可快速检查当前环境是否齐备（令牌是否已配置、anchor、devecocli、Python、DevEco、hdc、设备在线）。
- 工作区默认是 DSH 会话当前工作目录，任务全部落在 `<workspaceRoot>/.figma-arkui/<taskId>/`；不要写到任务目录外。
- 图片资源可从 Figma 导出后用 `figma-fetch`/手动下载放到 `entry/src/main/resources/base/media/`，并在 ArkTS 中用 `$r('app.media.xxx')` 引用；优先使用矢量/系统图标，避免未授权资源。
- 文本、颜色、字号尽量贴近设计稿；组件树评分与像素指标都很重要，不要只看截图主观判断。
- 本次真实运行踩到并已回写插件的坑（Figma 元数据格式 / 2x 预览尺度 / 截断误报 / CaptureCanvas 底色 / 签名 / @Builder 链式修饰符 / Scroll 顶部对齐 / 采集壳残留 / EntryAbility 非全屏）见 [`references/run-pitfalls.md`](references/run-pitfalls.md) 与 [`references/multi-device-adaptation.md`](references/multi-device-adaptation.md)。
