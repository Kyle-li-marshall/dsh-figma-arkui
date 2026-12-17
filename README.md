# dsh-figma-arkui

Figma 设计稿 → ArkUI（HarmonyOS）的 DSH 插件：`figma-arkui` 预设 + 9 个 `figma_*` 工具 + 4 个技能。

## 前置环境（macOS + 真机）

- `anchor-d2c-mcp`（抓取 Figma 设计稿 / 参考截图 / 元数据）
- DevEco Studio（默认 `/Applications/DevEco-Studio.app/Contents`，含 hdc）
- `devecocli`（构建、安装、启动）
- Python（numpy + Pillow，默认找 `./HarmonyAINativeSUITE/.venv/bin/python`，可用 `FIGMA_ARKUI_PYTHON` 覆盖）
- 已连接的 HarmonyOS 真机（不使用模拟器）

## 首次使用令牌

首次调用 `figma_fetch`（或 `figma_configure action=set`）时若本机没有 `FIGMA_ACCESS_TOKEN`，插件会通过 `userQuestions` 弹窗让用户粘贴 Figma Personal Access Token，并直接保存到 DSH 凭据库（`credentials` 服务）。令牌不经过对话、不写入日志、返回值只展示是否已配置。

## 一多适配与真机踩坑（2026-12 回写）

- `skills/figma-to-arkui/references/multi-device-adaptation.md`：宽度断点（<600 / 600–839 / ≥840vp）、缩放与内容列封顶、`onAreaChange` 响应式布局、EntryAbility 沉浸式全屏、CapturePage 采集后退出、多档视口回归矩阵。
- `skills/figma-to-arkui/references/run-pitfalls.md`：anchor-d2c 元数据 `documents[].document`、2x 预览/1x 布局尺度归一化、文本截断误报、S4/S6 结构分上限、CaptureCanvas 透明底、签名错误 9568320/9568423、@Builder 链式修饰符等真实问题。
- `figma_harmony_scaffold` 现在默认把 capture canvas 设为透明，并幂等注入 EntryAbility 全屏与 CapturePage 结束后自动退出；`figma_layout_eval` 默认输入即可直接使用 Figma 元数据（不再需要手工 override）。
