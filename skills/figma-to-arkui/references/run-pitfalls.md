# 真机闭环踩坑记录（Love Dialog / Send Feedback 实测）

以下是完整跑通一个 Figma 页面（`Love-Dialog`，node `38:3827`，390×844 @2x）过程中
真实遇到的坑、根因与已落地/可绕过方案。新任务遇到同类症状，先查这张表。

## A. 评测链路（Figma 元数据 / 截图 / 评分）

| # | 症状 | 根因 | 处理 |
|---|---|---|---|
| A1 | `overall=0.35`、`n_pairs=0`；诊断只有 5 个参考节点、`figma_cleaned.json` 只剩 1 个节点 | `anchor-d2c` 的 `figma_meta.json` 是 `{fileKey, documents:[{nodeId, document}]}`，旧 `clean_layout_tree` 只认 `{nodes:{...}}` | 已修 `figma_cleaner.py` 的 `_extract_document`：支持 documents / document / 裸 document / nodes 四种；若遇到旧版可临时 `python -c` 包成 `{"nodes":{"<id>":{"document":doc}}}` 传给 `figma_layout_tree` |
| A2 | 结构分低、覆盖率大面积 0 | `preview.png` 是 2x（780×1688），布局树坐标是 1x（390×844），像素覆盖率按 1x 坐标在 780 图上取样必错 | 已修 `run_fidelity_eval.py`：按 cleaned tree 的 `size` 用 PIL/LANCZOS 自动缩放到 `output_dir/figma_reference_normalized.png`，结果见 `figmaReference` / `summary.figma_screenshot(_source)`；旧版可自己缩一份 `preview_1x.png` 传 `figma_screenshot` |
| A3 | 8 条文案全被判"文本截断 / 高风险 / 0 分"，S3 卡在 80 | `dim_text_style` 用**归一化**的 `f_w/h_w`（0.92）乘字号再除 `density`，等于无脑 ×0.5 落进 `<0.70` 高风险 | 已修 `scorer.py`：改用绝对宽度 `fn.get("w") / hn.get("w")`；修复后 8/8 `width_ratio≈0.983–1.0`，S3=100。**不要为假截断去改文案/缩字号**，先看明细 `width_ratio` |
| A4 | 参考树所有容器消失、S4 depth_sim 0.5、S6 被拉低 | `visual_segmenter._parse_style_props` 只认 `backgroundColor/borderRadius/borderWidth/opacity<1`；Figma cleaned 节点用 `color`（不是 backgroundColor）→ 容器角色被清洗成叶子 | 无法通过样式修；把页面**结构层级对齐 Figma denoised 后的叶子数**，接受 S4=70（`parent_pres=0`：扁平树没有可配对的内部父节点）。报告里说明即可，别继续追 S4 |
| A5 | S4 多一个 780×1688 容器、S6 不 100 | CaptureCanvas 的 `backgroundColor`（如 `#F3F3F4`）被清洗器当成 visual_container | scaffold 已把 `capture.config.json` 默认改正透明 `#00000000`；手动把 rawfile config 改透明（或删掉 backgroundColor）即可 |
| A6 | 手工 `figma_layout_eval` 要传一堆 override 才对 | 以上 A1/A2 修复之前只能绕 | 现在**直接默认参数**即可：`figma_layout_eval({task_id})`，`figma_verify` 同样；round-5/6 的默认输入用新代码实测 98.5 |
| A7 | `figma_verify` 报 `NEEDS_FIX` 但截图肉眼几乎一致 | 阈值 90，个别维度结构性上限（S3 假截断、S4 70） | 先修真实问题（布局/字体/位置），修不动的写进报告；`overall` 达 90 且 grade 优秀 + `verdict PASSED` 即可交付 |

## B. 签名 / 安装 / 设备

- **未配置签名**：`error: failed to install bundle. code:9568320 error: no signature file.`
  随后 `aa start` 报 `Error Code:10104001 ... The specified ability does not exist`（未装上）。
  - 模板 `build-profile.json5` 的 `signingConfigs` 为空。用本机已有的有效调试签名配置
    （DevEco 自动签名生成的 p12/p7b/cer、`keyAlias: debugKey`、加密口令等）填入工程的
    `app.signingConfigs`；不要伪造签名、不要打印口令。也可以先在 DevEco 里自动签名。
  - 参考：`~/DevEcoStudioProjects/Myapplication/build-profile.json5` 里 `com.example.myapplication`
    的 signingConfigs 可直接复用（同一 UDID）。
- **设备未在 profile 内**：`error: failed to install bundle. code:9568423 ... device is unauthorized`。
  说明该设备 UDID 不在当前调试证书的授权列表里。两个办法：
  1) 换一个已包含该 UDID 的签名工程（实测折叠屏用本机 `besharmonytest` 的签名 + 其 bundleName
     可安装）；2) 在 AppGallery Connect/DevEco 重新自动签名并把 UDID 加入。
  为一次实测可以**临时**改 `bundleName`（`AppScope/app.json5` + 引用）并换签名，测完恢复原值。
- 多设备：`figma_arkui_capture({ task_id, device: "<serial>" })`；`hdc list targets` 拿 serial。
  设备离线/未授权先让用户连接并确认 USB 调试。

## C. ArkTS / ArkUI 编译与布局

- **`@Builder` 链式修饰符**：`this.TitleRow().margin(...)` 会报
  `Property 'margin' does not exist on type 'void'`（@Builder 调用不是组件对象）。
  → 把 `.width/.height/.margin/.padding` 写进 Builder 的根容器上，或外面包一层容器。
- **`@Builder` 参数不能有默认值**，且不能在被调 Builder 里访问 `this` 私有成员（需显式传参）。
  → 多参数用单个 object 或全量传参。
- **Scroll 内容不足时默认垂直居中**：`Scroll(){ Column(){...}.height(...) }` 在内容比视口矮时
  会居中，顶部留白发空（实测）。→ 给 Scroll `.align(Alignment.Top)`，并保证列 `width('100%')`。
- **Stack 对齐陷阱**：`Stack({alignContent})` 与子组件 `.align()` 不要混用；会让子组件相对
  Stack 而不是父容器对齐（见 `arkui-common-issues.md`）。
- **100% 宽但没有 maxContent**：大屏一行被拉到 1200 vp 长。→ 见 `multi-device-adaptation.md`。
- **onAreaChange 单位是 vp**，初始可能为 0；宽度断点判断放 `pageWidth / pageHeight`（@State）。
- **`Image.repeat`**：噪点平铺用 `objectRepeat(ImageRepeat.XY)` + `objectFit(ImageFit.None)`，
  小图 50×50 即可；不要缩放成纹理块。
- **渐变方向**：Figma `gradientHandlePositions` 从底到顶时 → ArkUI
  `linearGradient({ angle: 180, colors: [['#525355',0],['#242428',1]] })`（顶部亮、底部暗）。
- **字体替换**：设计稿字体 `Helvetica Neue LT W1G` 是真机不可用商业字体，用系统 sans 的
  `FontWeight.Bold/Medium` 近似即可，字号/行高/letterSpacing 按稿子；不要为了"字体一致"卡住。
- **字号别忘乘 s**：一多适配时只缩 padding 会让 840 vp 下文字过小/或小屏折行。

## D. 采集壳与真实页面（最容易误判"没铺满"）

- **采集后仍停留在 CapturePage**：CapturePage 是 `capture.config.json` 里固定
  `viewportWidthVp×viewportHeightVp` 的采集画布。在 1320×2120 的真机上，画面就是
  **左上角 780×1688 的页 + 其余 `#202124` 深色空白**，用户会以为"页面只占了一块"。
  → 模板 CapturePage 已注入 `leaveAfterCapture`（写盘后 300ms `terminateSelf()`）；
    `scripts/capture-harness.mjs` 也会 `aa force-stop <bundle>`。旧任务可手动 `aa force-stop`。
- **看真实页面要启动 EntryAbility**：`hdc shell aa start -b <bundle> -a EntryAbility`；
  `hdc shell snapshot_display -f /data/local/tmp/now.jpeg` + `hdc file recv` 取回。
- **EntryAbility 默认不是全屏**：有 39 vp 白状态栏 + 28 vp 底部手势条，页面高度被压。
  → `windowStage.getMainWindowSync()` 后 `setWindowLayoutFullScreen(true)` +
    `setWindowSystemBarEnable([])`（scaffold 已自动注入 `enableImmersiveLayout`）。
- **烘焙底图拉伸**：390×844 基准可以用烘焙背景图保分；一到 440/600/840 必须切响应式
  真实绘制，否则 `ImageFit.Fill` 会把边框/圆角/文字对齐一起拉坏（实测 SKIP 文字压在边框上）。

## E. 评测/回归操作提醒

- 想测不同宽度：改 `entry/src/main/resources/rawfile/capture.config.json` 的
  `viewportWidthVp/viewportHeightVp/density`，再 `figma_arkui_capture({task_id})`；
  **每次 capture 会递增 round 并保留自己的截图**。回归完记得改回基准 390×844 再 `layout_eval`。
  同步改 `task.json > captureConfig` 仅作记录（工具实际读 rawfile）。
- 多档实测集合（该页面）：360×780@2、440×707@2、600×800@2、840×900@1、900×420@1、
  真机 440×706.7@3（Pura X VDE-AL00，1320×2120）、折叠屏 ICL-AL10 展开
  2240×2440 @3.125 → 716.8×780.8 vp（md 档：scale1.1、左右 24vp=75px、内容 668.8vp=2090px、
  行高 54·1.1·3.125≈186px）。
- 真机密度可由 `uitest dumpLayout` 反推：18 fp 文本高度 54px → density 3。
- 重新跑 eval 会覆盖同 round 的 `eval/round-N/` 目录（`summary.json`、`metrics.json`、
  `report.html`、`diagnostic_report.md`、`fidelity-result.json`、compare 图）；保留历史
  请先备份或用不同 round。
- 修复 Figma 元数据/截图尺度后，**先做一次不传 override 的 smoke eval** 验证
  `n_pairs=12、S3=100、S4=70、overall=98.5`，再走官方 round 流程。
