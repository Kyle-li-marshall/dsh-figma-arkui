<p align="center"><img src="assets/icon-180.png" width="120" alt="dsh-figma-arkui icon"></p>

<h1 align="center">dsh-figma-arkui</h1>

<p align="center"><strong>Figma 设计稿 → 可构建、可在真机运行的 ArkUI / ArkTS 页面，并用「截图 + 组件树」的确定性评测闭环驱动 Agent 迭代到达标。</strong></p>

<p align="center"><a href="#dsh-figma-arkui">简体中文</a> | <a href="./README.en.md">English</a></p>

---

这是给 [DeepSeek Harness（DSH）](https://github.com/deepseek-ai) 用的插件：**1 个 Agent 预设（`figma-arkui`）+ 9 个 `figma_*` 工具 + 4 个技能**。

> 一句话概括：它不是"Figma 一键生成 ArkTS"的纯转换器，而是嵌入 DSH 的**真机 UI 还原工程链路**。
>
> 先把 Figma 设计稿的**图像、结构、源码**固定下来 → 生成鸿蒙壳工程 → **Agent 写 ArkTS** → 编译成 HAP → 在真机上用**专门的采集壳组件**渲染截图 + 抓 Inspector 组件树 → 与 Figma 做**结构化 + 像素级评分** → 未达标就按诊断结果继续改。

它把"判断"交给确定性程序（采集、对齐、匹配、打分、阈值），把"创造"交给 Agent（翻译布局、写页面、看诊断改代码）。

---

## 目录

- [整体架构与调用链路](#整体架构与调用链路)
- [环境准备与快速开始](#环境准备与快速开始)
- [首次使用令牌](#首次使用令牌)
- [插件如何挂到 DSH 运行时](#插件如何挂到-dsh-运行时)
- [四个技能与九个工具](#四个技能与九个工具)
- [任务目录：整条链路的数据总线](#任务目录整条链路的数据总线)
- [主链路逐步拆解](#主链路逐步拆解)
  - [1. figma_fetch — 把 Figma 事实固定下来](#1-figma_fetch--把-figma-事实固定下来)
  - [2. figma_harmony_scaffold — 生成采集壳工程](#2-figma_harmony_scaffold--生成采集壳工程)
  - [3. Agent 写 ArkTS 页面](#3-agent-写-arkts-页面)
  - [4. figma_arkui_build — 编译](#4-figma_arkui_build--编译)
  - [5. figma_arkui_capture — 真机截图 + 组件树](#5-figma_arkui_capture--真机截图--组件树)
  - [6. figma_layout_eval — 评测](#6-figma_layout_eval--评测)
  - [7. figma_verify — 阈值判决与循环](#7-figma_verify--阈值判决与循环)
- [评测引擎：python/fidelity](#评测引擎pythonfidelity)
- [为什么这样设计（关键工程取舍）](#为什么这样设计关键工程取舍)
- [边界与注意事项](#边界与注意事项)
- [一多适配与真机踩坑](#一多适配与真机踩坑)
- [环境变量与相关文档](#环境变量与相关文档)

---

## 整体架构与调用链路

```
                    ┌──────────── DSH Agent ────────────┐
                    │ preset: figma-arkui (系统提示 SOP) │
                    │ + 4 个 skill（方法知识）           │
                    │ + 9 个 figma_* tool（执行动作）    │
                    └───────────────┬───────────────────┘
                                    │ function call
                                    ▼
        ┌──────────────── dsh-figma-arkui 插件（Host 半边）────────────────┐
        │ index.mjs: apply(ctx)，注册 tools / skills / agentPreset        │
        └────┬───────────────┬────────────────┬─────────────────┬─────────┘
             │               │                │                 │
             ▼               ▼                ▼                 ▼
   anchor-d2c-mcp     git + 文件系统      devecocli build     node capture-harness.mjs
   (Figma 抓取/截图)   (壳工程、产物)      (HAP 编译)           │
                                                               ▼
                                                             hdc（真机）
                                                               │
                                                       CaptureAbility（ArkUI 应用）
                                                               │
                                          getComponentSnapshot + getFilteredInspectorTree
                                                               │
                                                      capture.png + component-tree.json
                                                               │
                                                               ▼
                    python/fidelity 评测链（清洗→对齐→匹配→评分→报告）
                                                               │
                                                               ▼
                                            figma_verify → verdict + 下一轮建议
```

几个关键观察：

1. **插件本身不直接调图、不直接编译、不直接截图**，它主要是"编排层 + 状态机 + CLI 封装"。真正干活的是 `anchor-d2c-mcp`、`devecocli`/`hvigorw`、`hdc`、`python fidelity 脚本`、`node capture-harness.mjs`。
2. **Agent 是链路中的"代码生成器"**，但不是评审者：评测脚本全自动、无 LLM 参与，所以结果是可重复的。
3. **所有状态都保存到磁盘上的任务目录** `<workspace>/.figma-arkui/<taskId>/`，工具无隐藏数据库、无服务端；换一次会话也能接着干。
4. 插件通过 `task.json` 的 `phase` 记录进度：`fetching → fetched → scaffolded → built → captured → evaluated → passed / needs_fix`。

---

## 环境准备与快速开始

**前置环境（macOS + 真机）：**

- `anchor-d2c-mcp`（抓取 Figma 设计稿 / 参考截图 / 元数据）
- DevEco Studio（默认 `/Applications/DevEco-Studio.app/Contents`，含 hdc）
- `devecocli`（构建、安装、启动）
- Python（numpy + Pillow，默认找 `./HarmonyAINativeSUITE/.venv/bin/python`，可用 `FIGMA_ARKUI_PYTHON` 覆盖）
- 已连接的 HarmonyOS 真机（不使用模拟器）

**快速开始：** 在 DSH 中启用本插件（bundle），新会话选择 `figma-arkui` 预设，把带 `node-id` 的 Figma 链接发给 Agent 即可。Agent 会按 `figma-to-arkui` 技能的 SOP 驱动整条闭环；典型一轮是：

1. `figma_doctor` 体检 → `figma_fetch` 抓取设计稿
2. `figma_harmony_scaffold` 生成壳工程
3. Agent 写 ArkTS 页面，把页面接入 `CaptureTarget.ets`
4. `figma_arkui_build` → `figma_arkui_capture` → `figma_layout_eval` → `figma_verify`
5. 未通过（`NEEDS_FIX`）就按诊断报告改代码，重复 4；产物可用 `figma_task_status` 查看

---

## 首次使用令牌

首次调用 `figma_fetch`（或 `figma_configure action=set`）时若本机没有 `FIGMA_ACCESS_TOKEN`，插件会通过 `userQuestions` 弹窗让用户粘贴 Figma Personal Access Token，并直接保存到 DSH 凭据库（`credentials` 服务）。令牌不经过对话、不写入日志、返回值只展示是否已配置；它只作为环境变量传给 `anchor-d2c-mcp` 子进程。

- 查看：`figma_configure action=status`
- 更新：`figma_configure action=set`（弹窗输入）
- 清除：`figma_configure action=clear`
- 无界面环境回退：设置环境变量 `FIGMA_ACCESS_TOKEN` 后重启 DSH

---

## 插件如何挂到 DSH 运行时

### 1. Bundle patch

`package.json` 里声明：

```json
"dsh": {
  "bundle": { "patch": "./cordis.patch.yml" }
}
```

`cordis.patch.yml` 的作用是往 DSH 的 Cordis Loader 配置里 **insert 一个插件条目**：

```yaml
- insert:
    - id: dsh-figma-arkui
      name: 'dsh-figma-arkui'
```

也就是说：装了 bundle → DSH 把 `dsh-figma-arkui` 这个 Host 插件挂进运行时。该插件自带 skills / tools / preset，不需要另装一个 UI 插件。

### 2. 导出 `inject` 与 `apply(ctx)`

`index.mjs` 导出：

- `inject = ['skills', 'tools', 'agentPresets']`
- `apply(ctx)` 中：
  - `ctx.skills.register(...)` 注册 4 个 skill（每个 skill 的 `resourceBase` 指向其目录，模型通过 `skill` 工具加载 `SKILL.md`）；
  - `ctx.tools.register(...)` 注册 9 个工具，每个工具 `execute` 里是拼命令行、跑子进程、解析产物；
  - `ctx.inject(['agentPresets'], ...)` 拿到 Host 的 `agentPresets` 服务后注册 `figmaPreset`（id `figma-arkui`，名字 “Figma → ArkUI”）。
- 全部用 `ctx.effect(() => ...)` 返回 dispose 函数，插件卸载时干净反注册。

### 3. Preset 里装了什么

`lib/preset.js` 的 preset 是一套“完整 Agent 配方”：

- 一个 `@deepseek-ai/dsh-persona`：系统提示里直接写死了**固定闭环**：`figma_fetch → figma_harmony_scaffold → 读源 → 写 ArkUI → build → capture → layout_eval → verify`，未达标继续修、再跑；
- 一堆标准插件：`tool-bash`、`tool-fs`、`tool-fs-search`、`tool-jobs`、`tool-schedule`、`tool-skill`、`command-goal`/`tool-goal`、`compaction`、`subagent`、`tool-todo`、`tool-web`、`present` 等；
- 一个 `plan-mode` 分组，说明规划态只读；
- 约束性要求：设计稿是视觉真源，Tailwind JSX 只当结构参考；页面用语义化布局而不是逐像素绝对定位；必须在真机验证，不能只用模拟器；不允许绕过工具裸调 `hvigorw`/`hdc`；交付前必须有成功构建 + 至少一轮评测。

---

## 四个技能与九个工具

**技能（Skill）是“做事的方法论”，工具（Tool）是“可执行的确定性动作”。** Agent 在每一轮靠 skill 判断下一步，靠 tool 让环境执行并拿到事实。

| Skill | 作用 |
|---|---|
| `figma-to-arkui` | Figma → ArkUI 的总 SOP：抓取→壳工程→页面接线→采集→评测迭代；含一多适配与真机踩坑参考 |
| `react-to-arkui` | 把 React Tailwind DOM 翻译成 ArkTS/ArkUI 的规则 |
| `ui-reconstruction-score` | 六维度评分标准、常见问题定位、修复顺序 |
| `fidelity-eval` | 评测工具链参数、模式、产物说明 |

| 工具 | 核心动作 | 关键产出 |
|---|---|---|
| `figma_doctor` | 检查 token、anchor-d2c-mcp、devecocli、node、python(numpy/Pillow)、hdc、DevEco 路径、在线设备 | `checks` + `readyToFetch / readyToBuild / readyToCapture` |
| `figma_configure` | `status / set / clear` 管理凭据库里的 `FIGMA_ACCESS_TOKEN` | `set` 时若无 token → 通过 `userQuestions` 弹窗收，不落日志/返回值 |
| `figma_fetch` | 解析 Figma URL，调 `anchor-d2c-mcp convert` + `screenshot`，收 metadata | `tailwind.jsx`、`preview.png`、`figma_meta.json`、`frame{width,height}` |
| `figma_harmony_scaffold` | clone 模板工程 + 打壳补丁 + 写 `capture.config.json` | 完整 ArkUI 工程，`CaptureTarget.ets` / `pagesDir` 位置 |
| `figma_arkui_build` | `devecocli build --product default --build-mode debug\|release` | signed `.hap` 路径、`build.log` |
| `figma_arkui_capture` | 起 `capture-harness.mjs`：构建→装 HAP→启动 `CaptureAbility`→拉图/树 | `attempts/<n>/{screenshot.png, tree.json, tree-fixed.json}` |
| `figma_layout_eval` | 跑 Python 评测脚本，读 `summary.json`，生成 `issues` | `eval/round-<n>/fidelity-result.json` + 报告 |
| `figma_verify` | 读 `fidelity-result.json`，按 threshold 判 `PASSED / NEEDS_FIX / BLOCKED / FAILED` | `verify.json`，`phase=passed/needs_fix` |
| `figma_task_status` | 列任务 / 看某任务产物 | 无任务时列出 `.figma-arkui/*/task.json` 摘要 |

所有工具返回里常带一个 `next` 字段，相当于流程提示；Agent 读取 `next` 就能知道该往哪走。

---

## 任务目录：整条链路的数据总线

```
<workspace>/.figma-arkui/<taskId>/
├── task.json                        # phase / 路径 / 轮次 / 最新产物
├── figma/
│   ├── tailwind.jsx                 # anchor-d2c-mcp 生成的 JSX 源码
│   ├── preview.png                  # Figma 2x 预览截图
│   ├── figma_meta.json              # Figma 节点/布局树元数据
│   ├── result.json                  # fetch 结果
│   └── .figma-to-code/cache/...     # anchor-d2c-mcp 自己的缓存
├── harmony/Myapplication/           # 鸿蒙壳工程（Stage 模型）
│   ├── entry/src/main/ets/pages/...               # Agent 写的页面
│   ├── entry/src/main/ets/capture/CaptureTarget.ets
│   ├── entry/src/main/resources/rawfile/capture.config.json
│   └── entry/build/default/outputs/default/*.hap
├── capture/attempts/<round>/
│   ├── screenshot.png               # 真机截图
│   ├── tree.json                    # 原始 Inspector 树
│   ├── tree-fixed.json              # 修正根节点 bounds 后的树
│   ├── capture.json / result.json
│   └── capture.log
├── capture/current.png
├── capture/current-tree.json
└── eval/round-<round>/
    ├── summary.json                 # 总分、grade、六维分、权重
    ├── metrics.json                 # 明细数据 + 视觉指标
    ├── report.html                  # 三份报告 + 视觉分析的 Tab 壳
    ├── report_raw / _denoised / _leaf.html
    ├── diagnostic_report.md
    ├── visual/                      # 热力图、并排图、覆盖率图等
    ├── assets/                      # 输入归档素材
    ├── fidelity-result.json         # 工具结果 + issues
    └── verify.json                  # 阈值判决
```

`taskId` 默认 `figma-${Date.now().toString(36)}`，也可以由调用方指定；所有工具共用 `task.json` 传递状态。

---

## 主链路逐步拆解

### 1. `figma_fetch` — 把 Figma 事实固定下来

1. **URL 解析**：校验 host `figma.com`，从 path 取 `design | file | draft` 后面那段作 `fileKey`，从 query 取 `node-id`（或 `nodeId`）。
2. **Token**：`ensureToken()` 先看 `credentials.resolve('FIGMA_ACCESS_TOKEN')`；没有且允许 prompt 时调 `userQuestions.ask(...)` 弹窗输入，然后 `credentials.set`。token 只作为环境变量传给 anchor 子进程。
3. **转换**：`anchor-d2c-mcp convert <url> --workspace-root .figma-arkui/<task>/figma --framework Tailwind --generation-mode jsx`，取输出里的 `code` 路径，校验在任务目录内，复制为 `tailwind.jsx`。
4. **截图**：`anchor-d2c-mcp screenshot <url> --workspace-root ... --scale 2`，从 `.figma-to-code/cache/screenshot` 里找 PNG 复制为 `preview.png`。
5. **Metadata**：从 `.figma-to-code/cache/rest/nodes` 里找 JSON 复制为 `figma_meta.json`。
6. **画板尺寸**：`extractFrameSize()` 从 metadata 里递归找 nodeId 对应节点的 `absoluteBoundingBox`（或 `width/height`），得到 `frame`；找不到默认 `390×844` 并给 warning。
7. 写 `figma/result.json`，phase → `fetched`。

> 关键点：**Figma 的真实视觉、结构和文本**一次性存入本地，后续所有轮次都只比较本地文件，不再依赖网络和 Figma 的可用性。

### 2. `figma_harmony_scaffold` — 生成采集壳工程

1. `git clone --depth 1 https://gitcode.com/OpenHarmonyToolkitsPlaza/Myapplication.git` 到 `harmony/Myapplication`（已存在则复用）。
2. `applyShellPatches()` 幂等打两个补丁：
   - `EntryAbility`：加 `setWindowLayoutFullScreen(true)` + `setWindowSystemBarEnable([])`，让真实页面沉浸式全屏；
   - `CapturePage`：采集成功后 `terminateSelf()`，避免固定画幅的采集壳留在前台；harness 最后再 `aa force-stop` 兜底。
3. 写 `entry/src/main/resources/rawfile/capture.config.json`：

```json
{
  "viewportWidthVp": 390,
  "viewportHeightVp": 844,
  "density": 2,
  "backgroundColor": "#00000000",
  "settleTimeMs": 300,
  "output": "output/capture.png",
  "treeOutput": "output/component-tree.json"
}
```

`viewport` 默认等于 Figma 画板尺寸；`density` 默认 2（实际像素 = vp × density）；背景默认**透明**（正常页面里自己画背景，透明底能避免把采集壳误当可见节点）。用户可以用 `width_vp` / `height_vp` / `density` / `background_color` 覆盖。

4. 返回 `projectPath`、`captureTargetPath`、`pagesDir`、`captureConfig`。

### 3. Agent 写 ArkTS 页面

Agent 在 `entry/src/main/ets/pages/` 下创建页面，把最外层页面 `export struct XxxContent` 接入 `CaptureTarget.ets`：

```ts
/**
 * 截图目标：把设计稿页面接入 CaptureCanvas。
 */
import { FeedbackPageContent } from '../pages/FeedbackPage';

@Component
export struct CaptureTarget {
  build() {
    FeedbackPageContent()
  }
}
```

`CaptureCanvas` 就是采集容器：

```ts
Stack({ alignContent: Alignment.TopStart }) {
  CaptureTarget()
}
.width(this.viewportWidthVp)
.height(this.viewportHeightVp)
.backgroundColor(this.canvasColor)
.clip(true)
.id(CAPTURE_ROOT_ID)   // 'capture-root'
```

页面不是整屏跑，而是**装在固定尺寸的 `capture-root` 画布里**，这个 id 是后面截图、抓树、修根 bounds 的锚点。

这步是唯一由 LLM 参与创作的地方：读 JSX、看 preview、映射资源、选布局、做响应式断点、接交互。Skill 会给规范（语义布局、避免绝对定位等）。

### 4. `figma_arkui_build` — 编译

`devecocli build --product default --build-mode <mode>`（`debug` 或 `release`），日志落到 `build.log`，从 `entry/build/default/outputs/default` 里挑 `.hap`（优先 signed、排除 unsigned、按时间最新）。

### 5. `figma_arkui_capture` — 真机截图 + 组件树

工具生成 `capture/attempts/<round>/` 并启动：

```
node scripts/capture-harness.mjs --project <project> --output-dir <attemptDir> [--device <id>] [--skip-build]
```

harness 做的事：

1. 读 `capture.config.json`，由 viewport × density 得到 `expectedWidthPx / HeightPx`。
2. 定位 `hdc`（env `HDC` → DevEco 内置 → PATH），`hdc list targets` 选设备。
3. 自动**唤醒并解锁**屏幕（`power-shell wakeup` / `power-shell timeout` / `uinput swipe`），防止熄屏导致启动失败。
4. 如未 `--skip-build`，先 `devecocli build` 重新编译；找到最新 HAP。
5. `hdc -t <device> install -r <hap>` 覆盖安装。
6. `hdc shell aa start -b com.example.myapplication -a CaptureAbility` 启动**专门用于采集的 Ability**（不是真实 `EntryAbility`）。

#### 5.1 设备端：`CaptureAbility` → `CapturePage` → `CaptureService`

- `CaptureAbility.onCreate`：`CaptureConfigLoader.load(this.context)` 从 rawfile 读配置；
- `onWindowStageCreate`：`windowStage.setCustomDensity(density, true)` 强制固定 density，全屏、隐藏系统栏、设竖/横屏方向；`loadContent('pages/CapturePage', captureConfigLocalStorage, ...)`；
- `CapturePage.aboutToAppear`：等 `settleTimeMs`（默认 300ms）让布局稳定 → `CaptureService.capture(uiContext, context, config, 'capture-root')`；
- `CaptureService.capture`：
  - 校验 `uiContext.vp2px(1)` 是否等于配置的 density；
  - 校验 `capture-root` 已挂载；
  - `getComponentSnapshot().get('capture-root', { scale: 1, waitUntilRenderFinished: true })` 得到 **PixelMap**；
  - 校验实际宽高 == `round(viewportWidthVp × density)` × `round(viewportHeightVp × density)`；
  - `getFilteredInspectorTreeById('capture-root', 0)` 得到组件树字符串；
  - `ImagePacker.packToData(pixelMap, { format: 'image/png', quality: 100 })` 编码 PNG；
  - 通过 `fileIo` 写到 `context.filesDir/capture-output/`：`capture.png`、`component-tree.json`，再写 `capture-result.json`（`status`、`fileName`、`treeFileName`、`rootId`、`rootUniqueId`、`outputWidthPx/HeightPx`、`expectedWidthPx/HeightPx`、`density`、可选 `errorMessage`）；
- 成功时 `terminateSelf()`；失败也写 result 的 `failed` 状态。

#### 5.2 PC 端：拉取与校验

- harness 每 250ms `hdc shell` 探测 `capture-result.json` 是否出现，直到超时；
- 出现后把三个文件 `cp` 到 `/data/local/tmp/arkui-capture-shell-com.example.myapplication` 中转目录，再 `hdc file recv` 拉回本机（避免直接读 app sandbox 的权限问题）；
- 校验：result 的 `status === 'success'`、文件名协议、`rootId / rootUniqueId` 合法；本地 PNG 尺寸与配置/设备 result 一致；组件树是有效 JSON 且包含 `rootId`。

设备端目录：`/data/app/el2/100/base/com.example.myapplication/haps/entry/files/capture-output`。

#### 5.3 根节点 bounds 修正（`tree-fixed.json`）

Inspector 返回的 root `width/height` 是屏幕物理像素（例如 1320×2856），而子节点的 `$rect` 是 `capture-root` 的组件区域（例如 786×1704）。harness 用第一个子节点的 `$rect` 覆盖 root 宽高，另存为 `tree-fixed.json`，让全树统一到组件坐标系、与截图对齐。**eval 优先用 `tree-fixed.json`。**

#### 5.4 收尾

采集结束 `aa force-stop`。最终 attempt 目录里放 `screenshot.png`、`tree.json`、`tree-fixed.json`、`capture.json`；工具再复制到 `capture/current.png` 等并记 phase `captured`。

> 为什么不用系统截图？因为系统截图带状态栏、导航条、真实屏幕比例；而这里要的是**和 Figma 画板同尺寸、同密度的纯组件画面**。`setCustomDensity` + 固定 vp 画布 + `getComponentSnapshot(capture-root)` 把“设备差异”从渲染里拿掉，使多设备适配和像素级评测可复现。

### 6. `figma_layout_eval` — 评测

工具组装命令：

```
python <PLUGIN_ROOT>/python/fidelity/scripts/run_fidelity_eval.py \
  --mode manual \
  --figma-screenshot <preview.png 或用户提供> \
  --figma-layout-tree <figma_meta.json> \
  --harmony-screenshot <attempt>/screenshot.png \
  --harmony-tree <attempt>/tree-fixed.json \
  --task-dir <task> \
  --node-id layout-eval \
  --output-dir eval/round-<round> \
  --reference-mode figma|react
```

Python 解释器按 `FIGMA_ARKUI_PYTHON` → `<ws>/HarmonyAINativeSUITE/.venv/bin/python` → 同路径 cwd → `python3` 查找，并先校验 `import numpy, PIL`。

输出写到 `eval/round-<round>/`。工具读 `summary.json` 生成 `issues`：

- 每个维度 `score < 90` → `dimension_below_90`；
- 若 `overall_score < threshold`（默认 90）→ `overall_below_threshold`；
- 写 `fidelity-result.json`（字段 `run_success: true, screenshot_success: true, overall, grade, dims, ...`）并更新 `task.json` 的 `latestEval` / phase `evaluated`。

### 7. `figma_verify` — 阈值判决与循环

`python/evaluate_fidelity.py` 读 `fidelity-result.json`，写 `verify.json`：

```
if run_success == false              → FAILED
else if screenshot_success == false   → BLOCKED
else if score >= threshold            → PASSED
else if issues 非空                   → NEEDS_FIX
else                                  → BLOCKED
```

- `PASSED` → phase `passed`，可交付；
- `NEEDS_FIX` → 把 `next` 与 `diagnostic_report.md`、`metrics.json` 交给 Agent → Agent 改 ArkTS → 再 `figma_arkui_build` → `figma_arkui_capture` → `figma_layout_eval` → `figma_verify`，如此往复。

这个“**真实渲染 → 结构/像素证据 → 归因诊断 → 改代码**”的闭环，才是这个插件的主产品；代码生成只是其中一环。

---

## 评测引擎：`python/fidelity`

```
Figma 参考                             鸿蒙侧
preview.png (@2x)                      screenshot.png
figma_meta.json (Figma API 结构)        tree-fixed.json (ArkUI Inspector 树)
       │                                        │
       ▼                                        ▼
1. clean_layout_tree                   1. simplify_inspector
   Figma API JSON → 带 position/size       $type/$attrs/$children → attributes/children
   的扁平布局树
2. 参考截图归一化：把 preview 等比 LANCZOS 缩到布局树根尺寸
   （避免 @2x 截图与设计坐标混用导致覆盖率误判）
       │
       ▼
3. 视觉覆盖度标注 annotate_visual_role（结合截图判断节点是否有可见像素）
       │
       ▼
4. 三条评测路线分别跑：
   ┌─ denoised（默认） 视觉压平：visual_leaf + visual_container
   ├─ raw              原始全树
   └─ leaf             仅 visual_leaf（纯内容元素）
       │
       ▼
5. 提取节点（Figma 侧 / Harmony 侧）→ 归一化坐标 nx,ny,nw,nh
   保存对齐前坐标 ox,oy,ow,oh
       │
       ▼
6. 文本锚点对齐 _do_multi_round_align：估计整体平移回写对齐坐标
       │
       ▼
7. 图匹配 match_graph：文本相似 / 空间 IoU≥0.5 → leaf 对 + container 对 + 未匹配
       │
       ▼
8. 六维度评分 × 权重 → total / grade
9. 像素级视觉评分 compare_images（独立指标）
10. 报告与产物：summary / metrics / report*.html / diagnostic_report.md / visual/ / assets/
```

### 三套评测模式（同一套配对，不同坐标）

常量定义在 `python/fidelity/services/fidelity/constants.py`：

| 模式 key | 名称 | 对齐 | 配对 | 评分坐标 |
|---|---|---|---|---|
| `aligned` | 修正模式 | 是 | 用对齐后坐标匹配 | `nx/ny/nw/nh`（对齐后） |
| `original_aligned` | **诊断模式（默认）** | 是 | 用对齐后坐标匹配 | `ox/oy/ow/oh`（对齐前） |
| `original_raw` | 基准模式 | 否 | 用对齐前坐标匹配 | `ox/oy/ow/oh`（对齐前） |

默认取 `original_aligned`。这个设计很有意思：**用对齐后的位置去匹配（保证配得上），但用对齐前的位置去评分（避免整体偏移被翻译“洗白”）**。`aligned` 和 `original_raw` 用于对照，判断问题到底是“整体偏移”还是“布局本身不对”。

### 三棵“树”

- `denoised`（过滤树）：先根据截图做视觉覆盖率标注，剔除 Figma 里透明/不可见的结构节点，只留下可见叶子 + 可见容器——最适合评价“人眼看到的还原度”；
- `raw`（原始树）：不做视觉过滤，全树参与匹配——用于看结构差异；
- `leaf`（纯叶子）：只保留叶子内容元素，去掉容器层级，并把 S4 权重置 0：`LEAF_WEIGHTS = S1 .30 / S2 .30 / S3 .30 / S4 0 / S5 .05 / S6 .05`。

### 六个评分维度

`WEIGHTS = {"S1": 0.35, "S2": 0.25, "S3": 0.25, "S4": 0.05, "S5": 0.05, "S6": 0.05}`

| 维度 | 名称 | 权重 | 评法要点 |
|---|---|---|---|
| S1 | 位置与尺寸 | 0.35 | 每对节点：位置容差 `POS_TOL=0.015`、尺寸容差 `SIZE_TOL=0.02`（归一化坐标）；文本对跳过 Δw；通过者比例 ×100；另报 mean IoU |
| S2 | 文本内容 | 0.25 | 统计两端非零透明度文本节点，**精确匹配数 / max(两端文本数)** ×100；模糊匹配（difflib ratio≥0.8）单列报告；给 missing / extra 文本列表 |
| S3 | 样式 | 0.25 | 非文本：背景色 CIE76 ΔE≤3、透明度差≤0.05、圆角、阴影等；文本：字号容差 1 fp、字重差≤100、颜色、截断风险等；用 `density` 把 Harmony 的 fp/px 换算对齐 |
| S4 | 结构与层级 | 0.05 | 0.4×深度相似度 + 0.3×各层级节点数分布余弦 + 0.3×父子保持率（配对子节点的父节点是否也配对） |
| S5 | 类型分布 | 0.05 | 两端节点归成 Container / Text / Visual / Interactive / Other 五大类占比向量的余弦相似度 ×100 |
| S6 | 节点数量 | 0.05 | `(1 - |nh-nf| / max(nf,nh)) × 100` |

总分 = Σ(维度分 × 权重)。评级：≥90 优秀，≥80 良好，≥70 一般，<70 待改进。

`process_pair()` 一次同时产出 `denoised / raw / leaf` 三份结果。所有细节（top 偏差列表、文本对、未匹配节点等）都写进 metrics 供诊断。

### 像素级视觉评分（与六维分独立）

`visual_scorer.py` 对两张归一化图做对比（先降采样到最大宽度 320 加速；忽略顶部 44 像素状态栏）：

```
V_WEIGHTS = {ssim: 0.34, edge: 0.22, color: 0.16, mae: 0.16, height: 0.12}
```

- SSIM（灰度结构相似度）：`(ssim+1)*50`
- Edge SSIM（边缘）：`(edge_ssim+1)*50`
- 平均色差：`100 - color_dist*1.1`
- MAE：`100 - mae*1.25`
- 高度差比：`100 - height_delta_ratio*180`

同时生成热力图、并排图、分段（顶部应用区 / 上部 / 中部 / 下部 / 底部）指标和问题提示（如底部 SSIM 低、平均色差大、高度差大等）。

注意：**这个分数不会进入 `overall_score`**。`overall_score` 来自六维结构分；视觉评分和热力图是辅助诊断证据，供 Agent 判断“哪里看起来不对”。

### 评测产物

- `summary.json`：`overall_score / grade / dims / weights / scale_x, scale_y`
- `metrics.json`：维度明细 + 对齐信息（`align.dx/dy/n_anchor/residual/failed/converged`）+ visual 指标
- `report.html`（Tab 壳，内嵌 `report_raw.html` / `report_denoised.html` / `report_leaf.html` / `visual_report.html`）
- `diagnostic_report.md`：默认基于过滤树的文字诊断
- `visual/`：覆盖率图、锚点图、对齐前后对比、diff 热力图、并排图等
- `assets/`：归档原始与清洗后的 JSON/PNG

---

## 为什么这样设计（关键工程取舍）

1. **“采集壳”隔离**：用 `CaptureAbility` + `CaptureCanvas(capture-root)` 代替整屏系统截图。好处：
   - 画板尺寸完全可控（任意 viewport，如 390×844@2x、840×800@1）；
   - 截图不受状态栏、导航栏、壁纸的设备差异影响；
   - `getComponentSnapshot` 与 Inspector 树都以同一 root id 为锚，坐标系一致；
   - 真实 `EntryAbility` 仍正常全屏运行，采集 Ability 用完即退出，互不干扰。

2. **固定 density + 固定 vp**：`setCustomDensity(density, true)` 让 1vp = density px 可预测，否则不同设备缩放会让“像素级还原”失真。`CaptureService` 专门校验 `vp2px(1)` 和 PNG 尺寸，任何不一致直接失败而不是默默继续。

3. **修根节点 bounds**：Inspector 的 root 宽高是**屏幕物理像素**而非组件区域；harness 用第一个子节点 `$rect` 覆盖并保存 `tree-fixed.json`。少了这一步，评测里的归一化缩放会全面错位。

4. **Figma 2x 截图先等比缩到布局树坐标系**：`anchor-d2c-mcp` 返回的 `preview.png` 往往是 @2x（780×1688），而 metadata 是 390×844 的设计坐标。不归一化，视觉覆盖率判断会把大多数节点误判为透明。宽高比偏差 >2% 时跳过缩放并 warning。

5. **“视觉压平”过滤树**：Figma 的 GROUP/FRAME 层级和 ArkUI 的组件结构天然不同，直接用全树比结构几乎无意义。denoised 路用截图覆盖率保留可见节点，再用图匹配找对应，才能让 S1–S3 有意义。同时保留 raw / leaf 两路，避免单一视角掩盖问题。

6. **文本锚点对齐**：Figma 与 ArkUI 的文本坐标可能有系统性整体偏移，用文本节点做锚点估计平移（残差中位数 >0.05 判定失败），并额外提供不对齐模式做对照，这样报告能区分“整体错位”与“布局错误”。

7. **Agent 只做它擅长的事**：像素对齐、匹配、容差判断、评分、编译/安装/截图都是确定性程序；LLM 只负责读设计、写代码、看诊断改代码。这样每一轮的结果可比较、可复现。

8. **可靠性细节**：
   - 所有 CLI 子进程有 timeout、AbortSignal，超时先 SIGTERM 再 SIGKILL；
   - stdout/stderr 只保留尾部，防止大日志撑爆上下文；
   - `taskId` 正则校验、`requireAncestor` 路径校验，避免写出任务目录；
   - `hdc` 支持从 env、DevEco 内置、PATH 探测；采集前自动唤醒解锁设备；
   - 每个工具的返回值都有 `next` 指引，形成“状态机 + prompt”的双重引导。

---

## 边界与注意事项

- **强依赖环境**：macOS + 已连接的 HarmonyOS 真机；需要 `anchor-d2c-mcp`、`devecocli`、DevEco Studio 内置 `hdc`、Node、带 numpy/Pillow 的 Python。`figma_doctor` 就是用来一次性检查这些的。没有真机时到 capture/eval 阶段就会失败（harness 里也能列出设备）。
- **Figma token**：首次 `figma_fetch` 或 `figma_configure set` 会弹窗，会存进 DSH credentials；如失效（401/403）会提示更新 `figma_configure action=set`。
- **对外部 CLI 输出格式有假设**：`figma_fetch` 依赖 `anchor-d2c-mcp` 的 JSON 输出结构、缓存目录 `cache/screenshot`、`cache/rest/nodes`；模板路径、CaptureAbility/页面路径也跟 Myapplication 模板耦合——模板结构一变，`applyShellPatches` 会通过 warnings 暴露。
- **Bundle / Ability 名固定**：`com.example.myapplication`、`entry`、`CaptureAbility`；采集远程路径 `…/haps/entry/files/capture-output` 也是按这个写死的。
- **`react` 参考模式**需要自己准备 `<task>/react/preview.png` 与 `<task>/react/layout-tree.json`（或命令行覆盖），`figma_fetch` 不生成它们，这是给 React 预览当参考的备选路径。
- **`overall` 只来自六维结构评分**。像素视觉分和热力图是诊断信息，不要把它们误当成总分。`figma_verify` 的默认通过线是 `threshold=90`，且 issues 会标出任何 <90 的维度。
- **默认 `background_color` 是打底用的**，页面本身要画自己的背景；如果页面完全依赖外部背景色，透明底可能影响视觉覆盖率。
- **只改壳工程不会改变真实 `EntryAbility` 的页面**：手写页面完成后除了 `CaptureTarget` 接线外，若要交付用户还能正常运行，需要按 skill 把内容接到真实入口 Ability 的页面（项目模板里的默认入口页）。

---

## 一多适配与真机踩坑

以下内容已回写到技能参考（2026-12）：

- [`skills/figma-to-arkui/references/multi-device-adaptation.md`](skills/figma-to-arkui/references/multi-device-adaptation.md)：宽度断点（<600 / 600–839 / ≥840vp）、缩放与内容列封顶、`onAreaChange` 响应式布局、EntryAbility 沉浸式全屏、CapturePage 采集后退出、多档视口回归矩阵。
- [`skills/figma-to-arkui/references/run-pitfalls.md`](skills/figma-to-arkui/references/run-pitfalls.md)：anchor-d2c 元数据 `documents[].document`、2x 预览/1x 布局尺度归一化、文本截断误报、S4/S6 结构分上限、CaptureCanvas 透明底、签名错误 9568320/9568423、@Builder 链式修饰符等真实问题。
- `figma_harmony_scaffold` 现在默认把 capture canvas 设为透明，并幂等注入 EntryAbility 全屏与 CapturePage 结束后自动退出；`figma_layout_eval` 默认输入即可直接使用 Figma 元数据（不再需要手工 override）。

---

## 环境变量与相关文档

| 环境变量 | 作用 |
|---|---|
| `FIGMA_ARKUI_PYTHON` | 指定带 numpy/Pillow 的 Python 解释器 |
| `HDC` | 指定 `hdc` 路径 |
| `DEVECO_HOME` / `DEVECO_STUDIO_PATH` | 指定 DevEco Studio 路径 |
| `FIGMA_ACCESS_TOKEN` | 无界面环境下的令牌回退 |

- [docs/usage.md](docs/usage.md) — 工具闭环速查与令牌管理
- [skills/figma-to-arkui/SKILL.md](skills/figma-to-arkui/SKILL.md) — Figma → ArkUI 总 SOP
- [skills/fidelity-eval/SKILL.md](skills/fidelity-eval/SKILL.md) — 评测工具链说明
- [skills/react-to-arkui/SKILL.md](skills/react-to-arkui/SKILL.md) — React/Tailwind → ArkUI 规则
- [skills/ui-reconstruction-score/SKILL.md](skills/ui-reconstruction-score/SKILL.md) — 还原度评分标准

## License

MIT
