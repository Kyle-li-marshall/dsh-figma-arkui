# 使用说明

## 工具闭环

1. `figma_fetch` — 抓取 Figma 链接（需带 node-id）→ `figma/tailwind.jsx`、`figma/preview.png`、`figma/figma_meta.json`。没有令牌时自动弹窗收集并保存。
2. `figma_harmony_scaffold` — 克隆 ArkUI 模板工程到任务目录，并把画板宽度/高度写入 `capture.config.json`。
3. 模型把 `tailwind.jsx` 翻译为 ArkUI，并接入 `entry/src/main/ets/capture/CaptureTarget.ets`。
4. `figma_arkui_build` — 调用 `devecocli build`，返回 HAP 路径与构建日志。
5. `figma_arkui_capture action=run` — 真机构建/安装/启动 CaptureAbility，拉取截图与组件树。
6. `figma_layout_eval` — 调 `fidelity-eval` 计算六维度结构与像素指标，生成 `issues`。
7. `figma_verify` — 按阈值（默认 90）给出 PASSED / NEEDS_FIX / BLOCKED / FAILED。
8. 未通过时根据 `diagnostic_report` 与 `issues` 修改 ArkUI，重复 4–7。

`figma_task_status` 查看任务与产物；`figma_doctor` 检查令牌、anchor、devecocli、Python、DevEco、hdc 与设备。

## 产物目录

`<workspaceRoot>/.figma-arkui/<taskId>/` 下：`figma/`、`react/`、`harmony/Myapplication/`、`capture/attempts/<round>/`、`eval/round-<round>/`、`task.json`。

## 令牌管理

- 状态：`figma_configure action=status`
- 更新：`figma_configure action=set`（弹窗输入）
- 清除：`figma_configure action=clear`
- 无界面环境回退：设置环境变量 `FIGMA_ACCESS_TOKEN` 后重启 DSH。

## 环境变量

- `FIGMA_ARKUI_PYTHON`：指定带 numpy/Pillow 的 Python
- `HDC`：指定 hdc 路径
- `DEVECO_HOME` / `DEVECO_STUDIO_PATH`：指定 DevEco Studio 路径
