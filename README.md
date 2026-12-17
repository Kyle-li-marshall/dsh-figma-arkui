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
