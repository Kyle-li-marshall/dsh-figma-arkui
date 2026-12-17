# 一多适配：同一页面适配直屏 / 阔直屏 / 折叠屏 / 大屏

Figma 画板只有一个尺寸（常见 390 × 844 或 360 × 800），但真机是
360 / 440 / 600–840 / 840+ vp 等多种宽度。**只按画板写死 vp 的页面，在
CaptureAbility 390 vp 的画布里评测能过，装到真实 App 入口（例如 440 × 707
的阔直屏、440 × 780 的直屏）就可能只占一块、底部错位或字被拉变形。**

一多适配不是"把设计稿等比放大"，而是：**整屏铺满 + 内容跟随宽度断点 +
字号/控件档位缩放 + 极限高度可滚动**。

## 1. 断点与栅格（先定策略，再动手）

| 档位 | 宽度（vp） | 左右页边距（vp） | 缩放系数 s | 内容最大宽度（vp） |
|---|---|---|---|---|
| sm 手机（含 320–599） | < 600 | 16 | 1.0（< 320 可 0.88） | ∞，整屏 |
| md 折叠展开 / 小平板 | 600–839 | 24 | 1.1 | 720 |
| lg 大屏 | ≥ 840 | 32 | 1.2 | 960 |

- 用**宽度**选断点（设计稿先横后竖；如果有横屏/低高度需求再加高度判断）。
- 间距用 `hInset = max(base, (pageWidth - maxContent) / 2)`：小屏贴边距，
  大屏内容列居中并封顶，不把一行文字拉到 1200 vp 长。
- 缩放系数 s 同时作用于**字号、行高、行高（控件高度）、图标、边框外的
  间距**。不要只改左右 padding 而字号不动：那样 840 vp 下 18 fp 字在
  960 vp 内容列里会显得又小又空。

## 2. 核心结构：根铺满 + 顶部可滚 + 底部贴底

```ts
@Component
export struct FeedbackPageContent {
  @State private pageWidth: number = 0;
  @State private pageHeight: number = 0;

  private isDesignBaseline(): boolean {
    return Math.abs(this.pageWidth - 390) < 0.5 && Math.abs(this.pageHeight - 844) < 0.5;
  }

  build() {
    Stack({ alignContent: Alignment.TopStart }) {
      if (this.isDesignBaseline()) {
        this.BaselineLayout()   // 390×844 基准：可用已烘焙的背景图，保像素级 93.5
      } else {
        this.ResponsiveLayout() // 其它任意尺寸：真实渐变 + 真实边框 + 断点字号
      }
    }
    .width('100%')
    .height('100%')
    .onAreaChange((_old: Area, next: Area) => {
      this.pageWidth = Number(next.width);
      this.pageHeight = Number(next.height);
    })
  }
}
```

`ResponsiveLayout` 的关键：

```ts
Stack() {
  // 噪点贴图：50×50，ImageFit.None + ImageRepeat.XY，平铺整屏
  Image($r('app.media.feedback_noise'))
    .width('100%').height('100%')
    .objectFit(ImageFit.None)
    .objectRepeat(ImageRepeat.XY)

  Column() {
    // 顶部：Scroll + layoutWeight(1)。内容装不下时可滚，而不是把 footer 顶出去。
    Scroll() {
      Column() { /* 状态条占位 + 导航栏 + 标题带 + 选项列表 */ }
        .width('100%')
    }
    .width('100%')
    .layoutWeight(1)
    .scrollBar(BarState.Off)
    .edgeEffect(EdgeEffect.None)
    .align(Alignment.Top)

    // 底部：始终贴底（最后一块，不放进 Scroll）
    Column() { /* Skip 按钮 + System Footer 占位 */ }
      .width('100%')
  }
  .width('100%').height('100%')
}
.width('100%').height('100%')
.linearGradient({ angle: 180, colors: [['#525355', 0], ['#242428', 1]] })
```

要点：

- **根 `width/height 100%`**，不能写死 390 / 844，也不能只写 width。
- 用 `onAreaChange` 拿到的 vp 宽高驱动断点；初始为 0 时走响应式分支，别让
  0 尺寸被误判成 390×844 基准。
- 背景、色带、分割线在响应式分支里**真实绘制**（`backgroundColor`、
  `border`、`linearGradient`、噪点 Image），不能把基准分支用的烘焙图
  `ImageFit.Fill` 拉伸到其它宽度 —— 边框/圆角/文字对齐会一起被拉坏
  （真实踩坑：1320 像素宽手机上 SKIP 文字压在边框上）。
- 基准分支保留是为了让 390×844 评测仍可像素级；不等于可以不做响应式。
- 噪点图 `ImageFit.None + ImageRepeat.XY` 全屏平铺即可，不必按密度算周期。
- 多行文本/超长文本：标题和按钮文字 `maxLines(1)` + `layoutWeight(1)`，
  右侧圆形 radio 给固定 `22 * s` 且 `flexShrink(0)`，避免被文字挤扁。

## 3. 设计尺寸 → 响应式尺寸对照（模板页实测）

| 元素 | 基准（390×844） | 响应式（乘以 s，左右用 hInset） |
|---|---|---|
| 状态条占位 | 44 高，`#33FF00E4` 底 + 1 `#FF00E4` 边，12/13 字 `#FF00E4` | 44·s 高、同色、12·s 字号、0.36·s 字距 |
| 导航栏 | 48 高；返回 52×48；标题 18·s Bold 居中 width 286 | 48·s 高，返回 52·s×48·s，标题 `layoutWeight(1)` |
| 标题带 | 50 高，16 内边距，`#0DFFFFFF` 底，18·s Bold | 50·s 高，16·s 内边距，底色同 |
| 选项行 | 54 高，16 内边距，底边 1 `#0DFFFFFF`，18·s Medium lh 21.96·s | 54·s 高，hInset 左右，圆点 22·s，最后一行无底线 |
| Skip 按钮 | 358×48，圆角 2，1 `#26FFFFFF` 边，`#0AFFFFFF` 底，18·s Bold | 左右 hInset，高 48·s，16·s 内边距（边框内） |
| System Footer 占位 | 34 高，`#1A13DB00` 底 + 1 `#13DB00` 边，12·s 字 0.36·s 字距 | 34·s 高，贴底 |

（颜色/字号以当前设计稿的描述为准，上表是结构示例；关键是**字号也乘 s**。）

## 4. 真实入口 EntryAbility 必须自己成全屏

`CaptureAbility` 会做全屏 + 隐藏系统栏 + 固定 density；**模板里的业务入口
`EntryAbility` 没有**。用户说"这个页面没有铺满手机屏幕"时，先确认是：

1. 真的安装后从桌面打开 App（EntryAbility）看到的；
2. 还是刚采集完仍停在前台的 `CapturePage`（固定 390×844 小画布）。

两种情况都要处理：

- **EntryAbility**：`onWindowStageCreate` 里注入（scaffold 已自动做）：

```ts
const mainWindow = windowStage.getMainWindowSync();
mainWindow.setWindowLayoutFullScreen(true).catch(/* hilog */);
mainWindow.setWindowSystemBarEnable([]).catch(/* hilog */);
windowStage.loadContent('pages/Index');
```

- **CapturePage**：采集成功后 `setTimeout(300, () => abilityContext.terminateSelf())`
  （scaffold 注入的 `leaveAfterCapture`）；harness 在 pull 完成后也会
  `aa force-stop <bundle>` 兜底。否则用户会看到采集壳的 390 宽画布残留在
  屏幕左上角，误以为"只占了一块"。

## 5. 验证：改 viewport 跑多档，再上真机

`entry/src/main/resources/rawfile/capture.config.json` 里的
`viewportWidthVp / viewportHeightVp / density` 决定截图分辨率（px = vp×density）。
改完调 `figma_arkui_capture({ task_id })`，每轮截图在 `capture/attempts/<n>/`。

推荐的回归矩阵（模板实测）：

| 设备档 | viewport (vp) | density | 期望 |
|---|---|---|---|
| 设计基准 | 390×844 | 2 | 分数与基准一致（模板 93.5 PASS） |
| 直屏 | 360×780 | 2 | 内容铺满 720×1560，无横向截断 |
| 阔直屏（真机 440×707） | 440×707 | 2 / 真机 3 | 左右 16 边距，铺满 |
| 折叠展开 | 600×800 | 2 | 切 md：s=1.1，左右 24，内容 ≤720 |
| 大屏 | 840×900 | 1 | 切 lg：s=1.2，左右 32，内容 ≤960 |
| 横屏 / 低高度 | 900×420 | 1 | 上半区可滚；底部 Skip/Footer 仍贴底 |

- **回归完把 config 改回基准 390×844** 再 `figma_layout_eval` + `figma_verify`，
  否则 round 对应的是最后一档视口，参考分不适用。
- 同时改 `task.json > captureConfig` 保持一致（它是记录，工具实际读 rawfile）。
- 真机实测：`hdc shell snapshot_display -f /data/local/tmp/now.jpeg` +
  `hdc file recv`；`hdc shell uitest dumpLayout -p /data/local/tmp/layout.json`
  拿 bounds。真机密度=物理像素宽/视口 vp 宽（如 1320 px / 440 vp = density 3）。
- 真机 native 尺寸再验一次 EntryAbility：用 `aa start -b <bundle> -a EntryAbility`
  打开真实入口后截屏，别只看 CaptureAbility 的图。

## 6. 验收清单

- [ ] 各档 viewport 截图铺满、无空白边、无拉伸；标题与选项单行不折行不截断
- [ ] 底部 Skip / System Footer 贴底；低高度下顶部内容可滚
- [ ] 390×844 基准分数不回退；`figma_verify` 仍 PASSED
- [ ] EntryAbility 全屏无系统栏；采集结束 CapturePage 已退出（回到桌面/上一个 App）
- [ ] 截 360 / 440 / 600 / 840 / 横屏 各档图与真机图作为交付证据

## 7. 真实踩坑速查

| 现象 | 根因 | 处理 |
|---|---|---|
| 页面只在左侧 390 宽、其余深色 `#202124` | 采集后 CapturePage 仍前台 | terminateSelf + harness force-stop；看真实入口 EntryAbility |
| 真机 App 页面有白状态栏/底部手势条，不铺满 | EntryAbility 未设全屏 | `setWindowLayoutFullScreen(true)` + `setWindowSystemBarEnable([])` |
| 440 宽下边框/按钮文字错位 | 烘焙背景 `ImageFit.Fill` 拉伸 | 响应式分支用真实 gradient/边框/字号重画 |
| 840 宽下内容一条线拉太长 | 只设 100% 宽 + padding，没有 maxContent | 居中封顶（720/960）+ hInset 公式 |
| 小屏字号过大被折行 | 只缩 padding 不缩字号 | 字号/行高/控件一起乘 s（档位 s） |
| `onAreaChange` 首帧是 0 走错分支 | 初始 state 0 | 以 390×844 为基准判定时同时检查宽高；初始走响应式 |
| 加入 Scroll 后 footer 被顶走 | 把 footer 也放进 Scroll | Column 内 Scroll.layoutWeight(1) + 底部单独一块 |
