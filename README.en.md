<p align="center"><img src="assets/icon-180.png" width="120" alt="dsh-figma-arkui icon"></p>

<h1 align="center">dsh-figma-arkui</h1>

<p align="center"><strong>Turn Figma designs into buildable, real-device ArkUI / ArkTS pages — and drive the coding agent to pixel fidelity with a deterministic screenshot + component-tree evaluation loop.</strong></p>

<p align="center"><a href="./README.md">简体中文</a> | <a href="#dsh-figma-arkui">English</a></p>

---

A plugin for [DeepSeek Harness (DSH)](https://github.com/deepseek-ai): **one agent preset (`figma-arkui`) + nine `figma_*` tools + four skills**.

> In one sentence: this is not a "Figma → ArkTS in one click" converter. It is a **real-device UI reconstruction pipeline** embedded in DSH.
>
> Pin down the Figma design's **image, structure, and source** → scaffold a HarmonyOS shell project → let the **agent write ArkTS** → compile to a HAP → render the page inside a **purpose-built capture shell** on a real device to take a screenshot and grab the Inspector component tree → run **structural + pixel-level scoring** against Figma → if the score is below the bar, feed the diagnostics back to the agent and iterate.

Deterministic programs handle **judgement** (capture, alignment, matching, scoring, thresholds); the agent handles **creation** (translating layout, writing pages, reading diagnostics and fixing code).

---

## Table of Contents

- [Architecture and Call Chain](#architecture-and-call-chain)
- [Setup and Quick Start](#setup-and-quick-start)
- [Figma Token on First Use](#figma-token-on-first-use)
- [How the Plugin Attaches to the DSH Runtime](#how-the-plugin-attaches-to-the-dsh-runtime)
- [Four Skills and Nine Tools](#four-skills-and-nine-tools)
- [Task Directory: the Data Bus of the Pipeline](#task-directory-the-data-bus-of-the-pipeline)
- [The Main Pipeline, Step by Step](#the-main-pipeline-step-by-step)
  - [1. `figma_fetch` — Pin Down the Figma Facts](#1-figma_fetch--pin-down-the-figma-facts)
  - [2. `figma_harmony_scaffold` — Generate the Capture Shell Project](#2-figma_harmony_scaffold--generate-the-capture-shell-project)
  - [3. The Agent Writes ArkTS Pages](#3-the-agent-writes-arkts-pages)
  - [4. `figma_arkui_build` — Compile](#4-figma_arkui_build--compile)
  - [5. `figma_arkui_capture` — Real-device Screenshot + Component Tree](#5-figma_arkui_capture--real-device-screenshot--component-tree)
  - [6. `figma_layout_eval` — Evaluation](#6-figma_layout_eval--evaluation)
  - [7. `figma_verify` — Threshold Verdict and Loop](#7-figma_verify--threshold-verdict-and-loop)
- [Evaluation Engine: `python/fidelity`](#evaluation-engine-pythonfidelity)
- [Why It Is Designed This Way (Key Trade-offs)](#why-it-is-designed-this-way-key-trade-offs)
- [Boundaries and Caveats](#boundaries-and-caveats)
- [Multi-Device Adaptation and Real-Device Pitfalls](#multi-device-adaptation-and-real-device-pitfalls)
- [Environment Variables and Further Reading](#environment-variables-and-further-reading)

---

## Architecture and Call Chain

```
                    ┌──────────── DSH Agent ────────────┐
                    │ preset: figma-arkui (system SOP)  │
                    │ + 4 skills (method knowledge)     │
                    │ + 9 figma_* tools (actions)       │
                    └───────────────┬───────────────────┘
                                    │ function call
                                    ▼
        ┌───────────── dsh-figma-arkui plugin (Host half) ─────────────┐
        │ index.mjs: apply(ctx) — registers tools / skills / preset   │
        └────┬───────────────┬────────────────┬─────────────────┬─────┘
             │               │                │                 │
             ▼               ▼                ▼                 ▼
   anchor-d2c-mcp     git + filesystem    devecocli build   node capture-harness.mjs
   (Figma fetch/shot) (shell project,     (HAP compile)      │
                       artifacts)                            ▼
                                                           hdc (real device)
                                                             │
                                                     CaptureAbility (ArkUI app)
                                                             │
                                        getComponentSnapshot + getFilteredInspectorTree
                                                             │
                                                    capture.png + component-tree.json
                                                             │
                                                             ▼
                    python/fidelity (clean → align → match → score → report)
                                                             │
                                                             ▼
                                          figma_verify → verdict + next-round guidance
```

Key observations:

1. **The plugin itself does not fetch images, compile, or take screenshots directly.** It is mainly an *orchestration layer + state machine + CLI wrapper*. The actual work is done by `anchor-d2c-mcp`, `devecocli`/`hvigorw`, `hdc`, the Python fidelity scripts, and `node capture-harness.mjs`.
2. **The agent is the "code generator" in the chain, but it is not the judge**: evaluation is fully scripted with no LLM involvement, so results are reproducible.
3. **All state lives in a per-task directory on disk**: `<workspace>/.figma-arkui/<taskId>/`. There is no hidden database and no server; a new session can pick up where the last one left off.
4. Progress is recorded in `task.json`'s `phase` field: `fetching → fetched → scaffolded → built → captured → evaluated → passed / needs_fix`.

---

## Setup and Quick Start

**Prerequisites (macOS + real device):**

- `anchor-d2c-mcp` (fetches Figma design source / reference screenshot / metadata)
- DevEco Studio (defaults to `/Applications/DevEco-Studio.app/Contents`, includes hdc)
- `devecocli` (build, install, launch)
- Python with numpy + Pillow (defaults to `./HarmonyAINativeSUITE/.venv/bin/python`, override with `FIGMA_ARKUI_PYTHON`)
- A connected HarmonyOS device (no emulator)

**Quick start:** enable this plugin bundle in DSH, start a new session with the `figma-arkui` preset, and send the agent a Figma link that contains a `node-id`. The agent follows the `figma-to-arkui` skill's SOP. A typical round is:

1. `figma_doctor` health check → `figma_fetch`
2. `figma_harmony_scaffold`
3. The agent writes ArkTS pages and wires the entry page into `CaptureTarget.ets`
4. `figma_arkui_build` → `figma_arkui_capture` → `figma_layout_eval` → `figma_verify`
5. If the verdict is `NEEDS_FIX`, read the diagnostics, fix the code, and repeat step 4. `figma_task_status` shows tasks and artifacts.

---

## Figma Token on First Use

If this machine has no `FIGMA_ACCESS_TOKEN` when `figma_fetch` (or `figma_configure action=set`) is first called, the plugin opens a `userQuestions` prompt where you paste a Figma Personal Access Token. It is saved directly into the DSH credential store (`credentials` service). The token never appears in the conversation or logs; tool results only say whether it is configured. It is passed to the `anchor-d2c-mcp` child process as an environment variable only.

- Show status: `figma_configure action=status`
- Update: `figma_configure action=set` (prompted via dialog)
- Clear: `figma_configure action=clear`
- Headless fallback: set `FIGMA_ACCESS_TOKEN` and restart DSH

---

## How the Plugin Attaches to the DSH Runtime

### 1. Bundle patch

`package.json` declares:

```json
"dsh": {
  "bundle": { "patch": "./cordis.patch.yml" }
}
```

`cordis.patch.yml` **inserts a plugin entry** into the DSH Cordis Loader configuration:

```yaml
- insert:
    - id: dsh-figma-arkui
      name: 'dsh-figma-arkui'
```

So installing the bundle causes DSH to mount the `dsh-figma-arkui` Host plugin. It brings its own skills, tools, and preset — no separate UI plugin is required.

### 2. `inject` and `apply(ctx)`

`index.mjs` exports:

- `inject = ['skills', 'tools', 'agentPresets']`
- `apply(ctx)`, which:
  - calls `ctx.skills.register(...)` for the four skills (each skill's `resourceBase` points at its directory; the model loads `SKILL.md` through the `skill` tool);
  - calls `ctx.tools.register(...)` for the nine tools; each `execute` assembles a command line, runs a child process, and parses the artifacts;
  - uses `ctx.inject(['agentPresets'], ...)` to get the Host `agentPresets` service and register `figmaPreset` (id `figma-arkui`, name "Figma → ArkUI").
- Everything is wrapped in `ctx.effect(() => ...)` returning a dispose function, so the plugin unregisters cleanly on unload.

### 3. What is inside the preset

`lib/preset.js` defines a complete agent recipe:

- An `@deepseek-ai/dsh-persona` whose system prompt hard-codes the **fixed loop**: `figma_fetch → figma_harmony_scaffold → read sources → write ArkUI → build → capture → layout_eval → verify`; if not passing, fix and run again;
- Standard plugins: `tool-bash`, `tool-fs`, `tool-fs-search`, `tool-jobs`, `tool-schedule`, `tool-skill`, `command-goal`/`tool-goal`, `compaction`, `subagent`, `tool-todo`, `tool-web`, `present`, etc.;
- A `plan-mode` group (plan mode is read-only);
- Hard requirements: the design is the visual source of truth while Tailwind JSX is structural reference only; use semantic layout instead of pixel-by-pixel absolute positioning; verify on a real device rather than only an emulator; never bypass the tools with raw `hvigorw`/`hdc`; do not deliver without a successful build and at least one evaluation round.

---

## Four Skills and Nine Tools

**Skills provide the method; tools perform deterministic actions.** Each round, the agent consults a skill for what to do next and calls a tool to make the environment act and return facts.

| Skill | Purpose |
|---|---|
| `figma-to-arkui` | The master SOP for Figma → ArkUI: fetch → shell project → wire the page → capture → evaluate/iterate; includes multi-device adaptation and real-device pitfall references |
| `react-to-arkui` | Rules for translating React/Tailwind DOM into ArkTS/ArkUI |
| `ui-reconstruction-score` | Six-dimension scoring standards, common problem diagnosis, fix order |
| `fidelity-eval` | Evaluation tool-chain parameters, modes, artifacts |

| Tool | Core action | Key artifacts |
|---|---|---|
| `figma_doctor` | Check token, anchor-d2c-mcp, devecocli, node, python(numpy/Pillow), hdc, DevEco path, online devices | `checks` + `readyToFetch / readyToBuild / readyToCapture` |
| `figma_configure` | `status / set / clear` for `FIGMA_ACCESS_TOKEN` in the credential store | prompts via `userQuestions` when missing; never logs/returns the token |
| `figma_fetch` | Parse the Figma URL; run `anchor-d2c-mcp convert` + `screenshot`; collect metadata | `tailwind.jsx`, `preview.png`, `figma_meta.json`, `frame{width,height}` |
| `figma_harmony_scaffold` | Clone the template project + apply shell patches + write `capture.config.json` | Complete ArkUI project, `CaptureTarget.ets` / `pagesDir` locations |
| `figma_arkui_build` | `devecocli build --product default --build-mode debug\|release` | signed `.hap` path, `build.log` |
| `figma_arkui_capture` | Run `capture-harness.mjs`: build → install HAP → start `CaptureAbility` → pull screenshot/tree | `attempts/<n>/{screenshot.png, tree.json, tree-fixed.json}` |
| `figma_layout_eval` | Run the Python evaluation, read `summary.json`, build `issues` | `eval/round-<n>/fidelity-result.json` + reports |
| `figma_verify` | Read `fidelity-result.json`, compare against threshold → `PASSED / NEEDS_FIX / BLOCKED / FAILED` | `verify.json`, `phase=passed/needs_fix` |
| `figma_task_status` | List tasks / inspect artifacts of one task | without a task id: summaries of `.figma-arkui/*/task.json` |

Most tool results include a `next` field that acts as a flow hint, so the agent knows where to go next.

---

## Task Directory: the Data Bus of the Pipeline

```
<workspace>/.figma-arkui/<taskId>/
├── task.json                        # phase / paths / rounds / latest artifacts
├── figma/
│   ├── tailwind.jsx                 # JSX source generated by anchor-d2c-mcp
│   ├── preview.png                  # Figma 2x preview screenshot
│   ├── figma_meta.json              # Figma node/layout-tree metadata
│   ├── result.json                  # fetch result
│   └── .figma-to-code/cache/...     # anchor-d2c-mcp's own cache
├── harmony/Myapplication/           # HarmonyOS shell project (Stage model)
│   ├── entry/src/main/ets/pages/...               # pages written by the agent
│   ├── entry/src/main/ets/capture/CaptureTarget.ets
│   ├── entry/src/main/resources/rawfile/capture.config.json
│   └── entry/build/default/outputs/default/*.hap
├── capture/attempts/<round>/
│   ├── screenshot.png               # real-device screenshot
│   ├── tree.json                    # raw Inspector tree
│   ├── tree-fixed.json              # tree with corrected root bounds
│   ├── capture.json / result.json
│   └── capture.log
├── capture/current.png
├── capture/current-tree.json
└── eval/round-<round>/
    ├── summary.json                 # overall score, grade, six dimension scores, weights
    ├── metrics.json                 # detailed data + visual metrics
    ├── report.html                  # tab shell embedding the reports + visual analysis
    ├── report_raw / _denoised / _leaf.html
    ├── diagnostic_report.md
    ├── visual/                      # heatmaps, side-by-side images, coverage images…
    ├── assets/                      # archived input assets
    ├── fidelity-result.json         # tool result + issues
    └── verify.json                  # threshold verdict
```

`taskId` defaults to `figma-${Date.now().toString(36)}` and can be supplied by the caller. Every tool shares state through `task.json`.

---

## The Main Pipeline, Step by Step

### 1. `figma_fetch` — Pin Down the Figma Facts

1. **URL parsing**: verify host `figma.com`; take the path segment after `design | file | draft` as `fileKey`; read `node-id` (or `nodeId`) from the query.
2. **Token**: `ensureToken()` first checks `credentials.resolve('FIGMA_ACCESS_TOKEN')`. If missing and prompting is allowed, `userQuestions.ask(...)` collects it and `credentials.set` stores it. The token is only passed to the anchor child process through the environment.
3. **Convert**: `anchor-d2c-mcp convert <url> --workspace-root .figma-arkui/<task>/figma --framework Tailwind --generation-mode jsx`; take the `code` path from the output, verify it stays inside the task directory, and copy it as `tailwind.jsx`.
4. **Screenshot**: `anchor-d2c-mcp screenshot <url> --workspace-root ... --scale 2`; find the PNG under `.figma-to-code/cache/screenshot` and copy it as `preview.png`.
5. **Metadata**: find the JSON under `.figma-to-code/cache/rest/nodes` and copy it as `figma_meta.json`.
6. **Frame size**: `extractFrameSize()` recursively looks up the node matching `nodeId` in the metadata to read `absoluteBoundingBox` (or `width/height`) → `frame`; fallback `390×844` with a warning.
7. Write `figma/result.json`, phase → `fetched`.

> The point: **Figma's actual visuals, structure, and text** are pinned locally once. Every later round compares local files only, independent of network and Figma availability.

### 2. `figma_harmony_scaffold` — Generate the Capture Shell Project

1. `git clone --depth 1 https://gitcode.com/OpenHarmonyToolkitsPlaza/Myapplication.git` into `harmony/Myapplication` (reused if present).
2. `applyShellPatches()` applies two idempotent patches:
   - `EntryAbility`: add `setWindowLayoutFullScreen(true)` + `setWindowSystemBarEnable([])` so the real app is immersive full-screen;
   - `CapturePage`: `terminateSelf()` after a successful capture so the fixed-size capture shell does not stay in the foreground; the harness also `aa force-stop`s as a safety net.
3. Write `entry/src/main/resources/rawfile/capture.config.json`:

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

`viewport` defaults to the Figma frame size; `density` defaults to 2 (physical pixels = vp × density); the background is **transparent** by default (the page paints its own background; a transparent backdrop prevents the capture shell from being mistaken for a visible node). Override with `width_vp` / `height_vp` / `density` / `background_color`.

4. Returns `projectPath`, `captureTargetPath`, `pagesDir`, `captureConfig`.

### 3. The Agent Writes ArkTS Pages

The agent creates pages under `entry/src/main/ets/pages/` and wires the outer page component into `CaptureTarget.ets`:

```ts
/**
 * Capture target: plugs the designed page into CaptureCanvas.
 */
import { FeedbackPageContent } from '../pages/FeedbackPage';

@Component
export struct CaptureTarget {
  build() {
    FeedbackPageContent()
  }
}
```

`CaptureCanvas` is the capture container:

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

The page does not run full-screen; it lives inside a **fixed-size `capture-root` canvas**. That id is the anchor for the screenshot, the tree, and the root-bounds fix.

This is the only place an LLM is creative: reading JSX, looking at the preview, mapping assets, choosing layouts, adding responsive breakpoints, wiring interactions. The skill provides the rules (semantic layout, avoid absolute positioning, etc.).

### 4. `figma_arkui_build` — Compile

`devecocli build --product default --build-mode <mode>` (`debug` or `release`); the log goes to `build.log`; a `.hap` is picked from `entry/build/default/outputs/default` (signed preferred, unsigned excluded, newest first).

### 5. `figma_arkui_capture` — Real-device Screenshot + Component Tree

The tool creates `capture/attempts/<round>/` and launches:

```
node scripts/capture-harness.mjs --project <project> --output-dir <attemptDir> [--device <id>] [--skip-build]
```

What the harness does:

1. Read `capture.config.json`; compute `expectedWidthPx / HeightPx` from viewport × density.
2. Locate `hdc` (env `HDC` → bundled with DevEco → PATH) and pick a device with `hdc list targets`.
3. Automatically **wake and unlock** the screen (`power-shell wakeup` / `power-shell timeout` / `uinput swipe`) so a sleeping device does not break the launch.
4. Unless `--skip-build`, re-run `devecocli build`; find the newest HAP.
5. `hdc -t <device> install -r <hap>` to overwrite-install.
6. `hdc shell aa start -b com.example.myapplication -a CaptureAbility` starts the **dedicated capture Ability** (not the real `EntryAbility`).

#### 5.1 On-device: `CaptureAbility` → `CapturePage` → `CaptureService`

- `CaptureAbility.onCreate`: `CaptureConfigLoader.load(this.context)` reads the config from rawfile.
- `onWindowStageCreate`: `windowStage.setCustomDensity(density, true)` forces the configured density, then full-screen, hidden system bars, and portrait/landscape orientation; `loadContent('pages/CapturePage', captureConfigLocalStorage, ...)`.
- `CapturePage.aboutToAppear`: wait `settleTimeMs` (default 300 ms) for the layout to settle → `CaptureService.capture(uiContext, context, config, 'capture-root')`.
- `CaptureService.capture`:
  - verify `uiContext.vp2px(1)` equals the configured density;
  - verify `capture-root` is attached;
  - `getComponentSnapshot().get('capture-root', { scale: 1, waitUntilRenderFinished: true })` → **PixelMap**;
  - verify actual width/height == `round(viewportWidthVp × density)` × `round(viewportHeightVp × density)`;
  - `getFilteredInspectorTreeById('capture-root', 0)` → component tree string;
  - `ImagePacker.packToData(pixelMap, { format: 'image/png', quality: 100 })` → PNG bytes;
  - write through `fileIo` into `context.filesDir/capture-output/`: `capture.png`, `component-tree.json`, then `capture-result.json` (`status`, `fileName`, `treeFileName`, `rootId`, `rootUniqueId`, `outputWidthPx/HeightPx`, `expectedWidthPx/HeightPx`, `density`, optional `errorMessage`);
- On success, `terminateSelf()`; on failure, the result is still written with `status: 'failed'`.

#### 5.2 On the PC: pull and validate

- The harness polls every 250 ms with `hdc shell` until `capture-result.json` exists (or timeout).
- Then it `cp`s the three files into the `/data/local/tmp/arkui-capture-shell-com.example.myapplication` staging directory and uses `hdc file recv` to pull them back (avoiding sandbox read-permission issues).
- Validation: `status === 'success'`, file-name protocol, `rootId / rootUniqueId` sanity, local PNG dimensions match the config/result, and the tree is valid JSON containing `rootId`.

Device-side directory: `/data/app/el2/100/base/com.example.myapplication/haps/entry/files/capture-output`.

#### 5.3 Root bounds fix (`tree-fixed.json`)

The Inspector root `width/height` are screen physical pixels (e.g. 1320×2856), while child `$rect` values are `capture-root` component coordinates (e.g. 786×1704). The harness overwrites the root width/height with the first child's `$rect` and saves `tree-fixed.json`, so the whole tree uses the component coordinate system and aligns with the screenshot. **Evaluation prefers `tree-fixed.json`.**

#### 5.4 Wrap-up

`aa force-stop` after capture. The attempt directory holds `screenshot.png`, `tree.json`, `tree-fixed.json`, `capture.json`; the tool copies them to `capture/current.png` etc. and records phase `captured`.

> Why not a system screenshot? It includes the status bar, navigation bar, and the real screen aspect ratio. We need a **pure component image at the same size and density as the Figma frame**. `setCustomDensity` + fixed-vp canvas + `getComponentSnapshot(capture-root)` removes device differences from rendering, making multi-device adaptation and pixel evaluation reproducible.

### 6. `figma_layout_eval` — Evaluation

The tool assembles:

```
python <PLUGIN_ROOT>/python/fidelity/scripts/run_fidelity_eval.py \
  --mode manual \
  --figma-screenshot <preview.png or user-supplied> \
  --figma-layout-tree <figma_meta.json> \
  --harmony-screenshot <attempt>/screenshot.png \
  --harmony-tree <attempt>/tree-fixed.json \
  --task-dir <task> \
  --node-id layout-eval \
  --output-dir eval/round-<round> \
  --reference-mode figma|react
```

The Python interpreter is resolved as `FIGMA_ARKUI_PYTHON` → `<ws>/HarmonyAINativeSUITE/.venv/bin/python` → same path in cwd → `python3`, and is pre-checked with `import numpy, PIL`.

Output goes to `eval/round-<round>/`. The tool reads `summary.json` and builds `issues`:

- any dimension `score < 90` → `dimension_below_90`;
- if `overall_score < threshold` (default 90) → `overall_below_threshold`;
- writes `fidelity-result.json` (`run_success: true, screenshot_success: true, overall, grade, dims, ...`) and updates `task.json`'s `latestEval` / phase `evaluated`.

### 7. `figma_verify` — Threshold Verdict and Loop

`python/evaluate_fidelity.py` reads `fidelity-result.json` and writes `verify.json`:

```
if run_success == false              → FAILED
else if screenshot_success == false   → BLOCKED
else if score >= threshold            → PASSED
else if issues is non-empty           → NEEDS_FIX
else                                  → BLOCKED
```

- `PASSED` → phase `passed`, ready to deliver.
- `NEEDS_FIX` → hand `next`, `diagnostic_report.md`, and `metrics.json` to the agent → it edits ArkTS → `figma_arkui_build` → `figma_arkui_capture` → `figma_layout_eval` → `figma_verify`, and around again.

This **real render → structural/pixel evidence → root-cause diagnostics → code change** loop is the real product of the plugin; code generation is only one part of it.

---

## Evaluation Engine: `python/fidelity`

```
Figma reference                        Harmony side
preview.png (@2x)                      screenshot.png
figma_meta.json (Figma API shape)      tree-fixed.json (ArkUI Inspector tree)
       │                                        │
       ▼                                        ▼
1. clean_layout_tree                   1. simplify_inspector
   Figma API JSON → flat layout tree       $type/$attrs/$children → attributes/children
   with position/size
2. Normalize the reference screenshot: LANCZOS-resize preview to the layout-tree root size
   (avoids coverage misjudgement from mixing @2x images and design coordinates)
       │
       ▼
3. Visual coverage annotation annotate_visual_role (uses the screenshot to decide whether a node has visible pixels)
       │
       ▼
4. Run three evaluation routes:
   ┌─ denoised (default)  visual flatten: visual_leaf + visual_container
   ├─ raw                 original full tree
   └─ leaf                visual_leaf only (content elements)
       │
       ▼
5. Extract nodes (Figma / Harmony) → normalized coords nx,ny,nw,nh
   keep pre-alignment coords ox,oy,ow,oh
       │
       ▼
6. Text-anchor alignment _do_multi_round_align: estimate a global translation, write back aligned coords
       │
       ▼
7. Graph matching match_graph: text similarity / spatial IoU≥0.5 → leaf pairs + container pairs + unmatched
       │
       ▼
8. Six dimension scores × weights → total / grade
9. Pixel-level visual score compare_images (independent metric)
10. Reports and artifacts: summary / metrics / report*.html / diagnostic_report.md / visual/ / assets/
```

### Three Evaluation Modes (same matching, different coordinates)

Defined in `python/fidelity/services/fidelity/constants.py`:

| Mode key | Name | Align | Matching | Scoring coordinates |
|---|---|---|---|---|
| `aligned` | Corrected mode | yes | aligned coords | `nx/ny/nw/nh` (after alignment) |
| `original_aligned` | **Diagnostic mode (default)** | yes | aligned coords | `ox/oy/ow/oh` (before alignment) |
| `original_raw` | Baseline mode | no | original coords | `ox/oy/ow/oh` (before alignment) |

Default is `original_aligned`. The design is subtle: **match with aligned positions (so pairs can be found), score with pre-alignment positions (so a global translation cannot be "laundered" by the alignment)**. `aligned` and `original_raw` serve as controls to tell "the whole page is shifted" from "the layout itself is wrong".

### Three Trees

- `denoised` (filtered tree): first annotate visual coverage using the screenshot; drop Figma's transparent/invisible structural nodes, keeping visible leaves + visible containers — best for "what a human actually sees".
- `raw` (original tree): no visual filtering, whole tree participates — useful for structural differences.
- `leaf` (content leaves only): keep leaf content elements, drop container hierarchy, set S4 weight to 0: `LEAF_WEIGHTS = S1 .30 / S2 .30 / S3 .30 / S4 0 / S5 .05 / S6 .05`.

### Six Scoring Dimensions

`WEIGHTS = {"S1": 0.35, "S2": 0.25, "S3": 0.25, "S4": 0.05, "S5": 0.05, "S6": 0.05}`

| Dimension | Name | Weight | How it is scored |
|---|---|---|---|
| S1 | Position & size | 0.35 | Per pair: position tolerance `POS_TOL=0.015`, size tolerance `SIZE_TOL=0.02` (normalized); text pairs skip Δw; score = passing ratio ×100; mean IoU reported |
| S2 | Text content | 0.25 | Across non-transparent text nodes: **exact matches / max(text count on both sides)** ×100; fuzzy matches (difflib ratio≥0.8) reported separately; missing / extra lists |
| S3 | Style | 0.25 | Non-text: background color CIE76 ΔE≤3, opacity diff≤0.05, radius, shadows, etc.; text: font size tolerance 1 fp, weight diff≤100, color, truncation risk; uses `density` to convert Harmony fp/px |
| S4 | Structure & hierarchy | 0.05 | 0.4×depth similarity + 0.3×cosine of level-count distributions + 0.3×parent preservation (whether a matched child's parents are also matched) |
| S5 | Type distribution | 0.05 | Both sides bucketed into Container / Text / Visual / Interactive / Other; cosine similarity of proportion vectors ×100 |
| S6 | Node count | 0.05 | `(1 - |nh-nf| / max(nf,nh)) × 100` |

Total = Σ(dimension score × weight). Grades: ≥90 Excellent, ≥80 Good, ≥70 Fair, <70 Needs work.

`process_pair()` produces `denoised / raw / leaf` in one go. Every detail (top deviations, text pairs, unmatched nodes, etc.) goes into metrics for diagnosis.

### Pixel-level Visual Scoring (independent of the six dimensions)

`visual_scorer.py` compares the two normalized images (downsampled to max width 320 for speed; the top 44 px status bar is ignored):

```
V_WEIGHTS = {ssim: 0.34, edge: 0.22, color: 0.16, mae: 0.16, height: 0.12}
```

- SSIM (grayscale structural similarity): `(ssim+1)*50`
- Edge SSIM: `(edge_ssim+1)*50`
- Average color distance: `100 - color_dist*1.1`
- MAE: `100 - mae*1.25`
- Height delta ratio: `100 - height_delta_ratio*180`

It also produces heatmaps, side-by-side images, per-band metrics (top app area / upper / middle / lower / bottom), and issue hints (low bottom SSIM, large average color distance, large height delta, etc.).

Note: **this score does not enter `overall_score`**. `overall_score` is the six-dimension structural score; visual scores and heatmaps are supporting diagnostic evidence for the agent to see "what looks wrong".

### Evaluation Artifacts

- `summary.json`: `overall_score / grade / dims / weights / scale_x, scale_y`
- `metrics.json`: dimension details + alignment info (`align.dx/dy/n_anchor/residual/failed/converged`) + visual metrics
- `report.html` (tab shell embedding `report_raw.html` / `report_denoised.html` / `report_leaf.html` / `visual_report.html`)
- `diagnostic_report.md`: text diagnostics based on the filtered tree
- `visual/`: coverage maps, anchor maps, before/after alignment comparisons, diff heatmaps, side-by-side images
- `assets/`: archived raw and cleaned JSON/PNG inputs

---

## Why It Is Designed This Way (Key Trade-offs)

1. **Capture-shell isolation**: a dedicated `CaptureAbility` + `CaptureCanvas(capture-root)` instead of a full-screen system screenshot.
   - The canvas size is fully controlled (any viewport, e.g. 390×844@2x, 840×800@1);
   - Screenshots are unaffected by status bar, navigation bar, wallpaper, or device differences;
   - `getComponentSnapshot` and the Inspector tree anchor on the same root id and share one coordinate system;
   - The real `EntryAbility` still runs full-screen; the capture Ability exits when done, so they do not interfere.
2. **Fixed density + fixed vp**: `setCustomDensity(density, true)` makes 1vp = density px predictable; otherwise device scaling breaks "pixel-level" fidelity. `CaptureService` explicitly checks `vp2px(1)` and the PNG size, failing loudly instead of silently.
3. **Root bounds fix**: the Inspector root width/height are **screen physical pixels**, not the component region. The harness overwrites them with the first child's `$rect` and stores `tree-fixed.json`; without this, evaluation's normalization would be misaligned everywhere.
4. **Normalize the Figma @2x screenshot to the layout-tree coordinate system**: `anchor-d2c-mcp`'s `preview.png` is often @2x (780×1688) while metadata uses design coordinates (390×844). Without normalization, visual coverage would mark most nodes transparent. If the aspect ratios differ by >2%, scaling is skipped with a warning.
5. **"Visual flattening" for the filtered tree**: Figma's GROUP/FRAME hierarchy is inherently different from ArkUI's component tree, so comparing full trees structurally is nearly meaningless. The denoised route keeps nodes visible in the screenshot, then graph-matches; this makes S1–S3 meaningful. Keeping raw and leaf routes prevents a single perspective from hiding problems.
6. **Text-anchor alignment**: Figma vs ArkUI text coordinates can have a systematic offset. Text nodes act as anchors to estimate a translation (residual median >0.05 marks alignment as failed), and an unaligned mode is provided as a control, so reports distinguish "global shift" from "wrong layout".
7. **The agent only does what it is good at**: pixel alignment, matching, tolerance decisions, scoring, building/installing/capturing are deterministic programs; the LLM reads designs, writes code, reads diagnostics, and changes code. Each round is comparable and reproducible.
8. **Operational robustness**:
   - All CLI subprocesses have timeouts and an AbortSignal; on timeout, SIGTERM then SIGKILL;
   - stdout/stderr keep only the tail so huge logs do not flood the context;
   - `taskId` regex validation and `requireAncestor` path checks prevent writing outside the task directory;
   - `hdc` is discovered via env, DevEco bundle, then PATH; the device is woken and unlocked before capture;
   - every tool returns a `next` hint — a "state machine + prompt" dual guidance.

---

## Boundaries and Caveats

- **Environment-heavy**: macOS + a connected HarmonyOS device; requires `anchor-d2c-mcp`, `devecocli`, DevEco Studio's bundled `hdc`, Node, and a Python with numpy/Pillow. `figma_doctor` checks all of it. Without a device, capture/eval fail (the harness can still list devices).
- **Figma token**: first `figma_fetch` or `figma_configure set` opens a dialog; it is saved in DSH credentials. Expired tokens (401/403) prompt an update via `figma_configure action=set`.
- **Assumptions about external CLI output**: `figma_fetch` relies on `anchor-d2c-mcp`'s JSON shape, cache dirs `cache/screenshot`, `cache/rest/nodes`; template paths and CaptureAbility/page paths are coupled to the Myapplication template. If the template changes, `applyShellPatches` exposes it through warnings.
- **Hard-coded bundle/Ability names**: `com.example.myapplication`, `entry`, `CaptureAbility`; the capture output path `…/haps/entry/files/capture-output` follows from them.
- **`react` reference mode** requires you to provide `<task>/react/preview.png` and `<task>/react/layout-tree.json` (or override on the command line); `figma_fetch` does not generate them. It is an alternative to compare against a React preview.
- **`overall` comes only from the six-dimension structural score.** Pixel visual scores and heatmaps are diagnostic. The default pass threshold of `figma_verify` is `threshold=90`, and issues flag every dimension <90.
- **Default `background_color` is a backdrop**; the page should draw its own background. If a page relies entirely on an external backdrop, transparency can affect visual coverage.
- **Patching the shell alone does not change the real `EntryAbility` page**: besides wiring `CaptureTarget`, to ship a page that users can actually navigate, follow the skill to wire the content into the real entry Ability page (the template's default entry page).

---

## Multi-Device Adaptation and Real-Device Pitfalls

The following was written back into the skill references (2026-12):

- [`skills/figma-to-arkui/references/multi-device-adaptation.md`](skills/figma-to-arkui/references/multi-device-adaptation.md): width breakpoints (<600 / 600–839 / ≥840vp), scaling with a max-width content column, `onAreaChange` responsive layout, EntryAbility immersive full-screen, CapturePage exit after capture, a multi-viewport regression matrix.
- [`skills/figma-to-arkui/references/run-pitfalls.md`](skills/figma-to-arkui/references/run-pitfalls.md): anchor-d2c metadata `documents[].document`, 2x preview vs 1x layout scale normalization, false text-truncation reports, S4/S6 structural score ceilings, CaptureCanvas transparent backdrop, signing errors 9568320/9568423, @Builder chained modifiers, and other real-world issues.
- `figma_harmony_scaffold` now defaults the capture canvas to transparent and idempotently injects EntryAbility full-screen and CapturePage auto-exit; `figma_layout_eval` works with the default Figma metadata inputs (no manual overrides needed).

---

## Environment Variables and Further Reading

| Environment variable | Purpose |
|---|---|
| `FIGMA_ARKUI_PYTHON` | Python interpreter with numpy/Pillow |
| `HDC` | Path to `hdc` |
| `DEVECO_HOME` / `DEVECO_STUDIO_PATH` | DevEco Studio path |
| `FIGMA_ACCESS_TOKEN` | Token fallback for headless environments |

- [docs/usage.md](docs/usage.md) — tool loop quick reference and token management (Chinese)
- [skills/figma-to-arkui/SKILL.md](skills/figma-to-arkui/SKILL.md) — master Figma → ArkUI SOP
- [skills/fidelity-eval/SKILL.md](skills/fidelity-eval/SKILL.md) — evaluation tool chain
- [skills/react-to-arkui/SKILL.md](skills/react-to-arkui/SKILL.md) — React/Tailwind → ArkUI rules
- [skills/ui-reconstruction-score/SKILL.md](skills/ui-reconstruction-score/SKILL.md) — reconstruction scoring standards

## License

MIT
