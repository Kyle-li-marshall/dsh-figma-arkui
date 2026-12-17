---
name: react-to-arkui
description: 将 Figma 导出的静态 React/Tailwind 移动端 DOM 翻译为响应式可交互 ArkUI/ArkTS 页面或组件，保持像素级视觉、层级、覆盖关系和资源保真。
---

# React To ArkUI

以 Figma 导出的静态 React/Tailwind DOM 为视觉真源，翻译成可落地的响应式可交互 ArkUI/ArkTS 代码。输入通常不是业务 React，而是像 `FigmaNode*.jsx` 这样的单函数静态 JSX：没有 props/state，没有真实数据模型，靠 Tailwind 任意值表达 Figma bbox。转换时要从 DOM 中反推移动端布局结构，不要回退到原始 D2C 画布重做，也不要把最终 ArkUI 压成整页硬编码坐标。

## 输入

- 一个 Figma 导出的 React JSX 组件，通常是 `src/figma/components/FigmaNode*.jsx`
- 一张参考截图/预览图，通常是 `Preview.png`
- 一个现有 ArkUI 工程，或明确的 ArkUI 目标文件路径
- 一个可选的外部自定义组件知识库目录，通常是 ArkUI 工程内的 `.figma-to-arkui/custom-knowledge-base/`

如果用户要求"接入工程"，但工程路径不存在且也无法从工作区推断目标模块，先停下并报告缺失项。  
如果用户只是要代码转换，可以产出独立的 ArkUI 页面或组件文件，并明确说明尚未接线。

## React 源码画像

按下面特征理解输入，不要按常规手写 React 应用推断：

- 每个页面通常是一个 `function FigmaNode...() { return (...) }` 加 `export default`。
- 页面根节点是固定移动端画布，常见尺寸为 `390x844`、`375x812`、`393x852`、`390x812` 这类通常按 @2x 稿处理，坐标、尺寸、圆角和字号先除以 2。
- `flex`、`inline-flex` 多数是 Figma auto-layout 或导出器生成的局部分组，只能作为布局线索，不能直接等同于最终 ArkUI 语义。
- 图片和图标多来自 `.figma-to-code/cache/assets/...`，SVG 常以 `<img data-svg-wrapper ...>` 出现；部分图片通过 `style={{ backgroundImage: 'url(...)' }}` 表达裁剪。
- `data-selected`、`data-类型`、`data-深浅模式`、`data-尺寸` 等属性是 Figma variant 线索，可用于识别状态和组件候选，不要原样输出到 ArkUI。
- 列表、网格、tab、卡片常是重复 DOM 直接展开，不是数组渲染；转换时要从 bbox、尺寸、文本样式、资源路径和重复结构中归纳数据模型。
- `App.jsx`、`registry.jsx` 和 gallery 外壳只用于预览路由，不是目标 UI 的一部分。

## 工作流

按下面顺序执行，不要跳步。

1. **项目分析**
   - 读取运行时输入：
     - 先读取参考截图/预览图，确认真实可见 UI、画布边界、假状态栏和预览辅助元素
     - 再读取 Figma 导出的 React 组件文件，用源码 bbox 和资源路径验证预览图中的结构
     - ArkUI 工程或目标文件路径
   - 检查目标工程结构，优先寻找这些位置：
     - `AppScope/app.json5`
     - `entry/src/main/module.json5`
     - `entry/src/main/resources/base/profile/main_pages.json`
     - `entry/src/main/ets/pages/`
     - `entry/src/main/ets/components/`
   - 确定 ArkUI 工程根目录：
     - 如果输入是工程目录，使用该目录
     - 如果输入是目标文件路径，从目标文件向上查找包含 `AppScope/app.json5` 或 `entry/src/main/module.json5` 的目录
     - 如果无法确定工程根目录，使用当前执行的目录作为工程根目录。
   - 检查工程当前范式与约定：
     - `@Entry @Component` 还是 `@ComponentV2`
     - 页面路由与命名方式
     - 公共资源前缀、主题色、字号、圆角约定
     - 是否已有通用标题栏、卡片、标签、底栏组件
   - 查找自定义组件知识库目录，只检查目录和文件是否存在，不读取文件内容：
     - 用户明确提供的外部自定义组件知识库目录
     - ArkUI 工程内的 `.figma-to-arkui/custom-knowledge-base/`
     - skill 同目录下的 `references/custom-knowledge-base/`
   - 按上述优先级记录第一个包含 `matching.md` 和 `index.md` 的目录，作为后续自定义组件匹配和实现文档来源。
   - 如果没有找到自定义组件知识库目录，记录为未配置，后续跳过自定义组件匹配。

2. **分析和需求澄清**
   - 读取匹配规则，优先匹配自定义组件：
     - 如果项目分析阶段记录了自定义组件知识库，读取其 `matching.md`（如果内容不为空，则优先匹配）
     - [matching.md](references/arkui-knowledge-base/matching.md)（ArkUI 组件匹配规则）
   - 按匹配规则进行结构归纳和组件识别，自定义组件优先于原生组件
   - 解析 React 静态 DOM，抽取视觉 IR：
     - 根画布尺寸和缩放因子
     - 每个节点的 bbox：x、y、w、h
     - absolute、relative、flex、inline-flex、overflow、clip
     - 文字内容、字号、字重、颜色、透明度、行高、对齐
     - 背景色、渐变、圆角、边框、阴影、模糊
     - 图片/SVG 路径、backgroundImage、object-fit/crop
     - `data-*` 变体线索
   - 盘点静态 DOM 里的真实资源，避免后面被占位块替换：
     - 本地图片
     - 本地 SVG
     - 远程图片
     - 内联图标或角标
     - 高风险区域，如 hero 背景、头像叠层、底部操作区
   - 从静态 DOM 归纳结构：
     - 结构归纳同时结合截图、bbox 和 React DOM 层级；可见效果看截图，区域归属和拆分边界以 React 层级为准
     - 相近 y、连续 x 的重复块通常是 `Row`、`Grid`、tab 或横向入口
     - 相近 x、规律 y 递增的重复块通常是 `List` 或 `Column + ForEach`
     - 两列或多列等宽不等高卡片通常是 `WaterFlow`
     - 宽度接近视口、横向分页的大块通常是 `Swiper`
     - 单个 banner 图片或 `backgroundImage` 面板加独立 SVG 分页点/指示器，也通常是 `Swiper`，不要只因 DOM 没有多个 slide 就漏判
     - 多个并列分类文本、选中态、下划线或胶囊背景通常是 `Tabs`
     - 图片上角标、渐变、播放量、头像压边等局部覆盖保留为 item 内部 `Stack`
     - 视觉上完整的条带、卡片或文案块，如果本质是 `relative` 容器里的 `absolute` 子节点，且兄弟节点仍构成同规格重复单元，优先判定为完整重复区域内部覆盖层，不要将局部直接拆成独立 section
     - 若某一行与后续项仍属于同一规则重复集合，只是额外叠了一层条带或状态层，优先保留在同一个高阶组件中，不要单独拆区
   - 运行"组件候选识别"和"覆盖层归一化"：
     - 先按自定义组件匹配规则识别，命中则优先采用自定义组件
     - 再识别是否能使用 ArkUI 原生高阶组件：`WaterFlow`、`Swiper`、`Tabs`、`Grid`、`List`
     - 符合组件语义且能保持视觉一致时，优先使用对应组件，不要用 `Row`、`Column`、`Stack` 手工拼同类能力
     - 瀑布流/错列卡片优先考虑 `WaterFlow`
     - 横向分页轮播优先考虑 `Swiper`
     - 顶部或内容分类切换优先考虑 `Tabs`
     - 规则网格优先考虑 `Grid`
     - 重复纵向内容优先考虑 `List`
     - 真正的叠层改成 `Stack`
     - 普通流式内容改成 `Row`、`Column`、`Flex`
     - 简单重复片段可用 `ForEach`，但可滚动长列表优先落到 `List`
     - 如果只剩不规则装饰层、图标层或局部覆盖层依赖坐标，可以在局部 `Stack` 中保留位置
     - 如果主体内容还依赖整页任意坐标，先回到结构归纳，不要直接硬翻译
   - 需求澄清：
     - 在生成 ArkUI 代码前，逐个区域输出组件识别结果，请用户确认后再进入实现
     - 每个区域包含：位置、DOM 证据、采用组件（原生/自定义）、关键参数、组件状态、可选组件、降级原因
     - 大胆猜测静态元素的实际用途，将猜测结果作为可选组件列出供用户选择。设计稿是静态的，例如：封面图可能是视频缩略图、静态数字可能是实时数据、固定列表可能是分页加载、单张 banner 可能是 Swiper、静态文本可能是输入框
     - 如果没有识别到高阶组件，明确输出"未识别到可采用的高阶组件"，并说明后续基础布局策略
     - 输出后停下，等待用户确认或调整后再进入实现
     - 如果用户在任务开始时已声明不询问、直接执行或类似意图，跳过等待，输出结果后直接继续
     - 输出格式模板按以下顺序读取，使用第一个存在的文件：
       - `<ArkUI 工程根目录>/.figma-to-arkui/template/clarification-template.md`
       - `<当前工作目录>/.figma-to-arkui/template/clarification-template.md`
       - [references/clarification-template.md](references/clarification-template.md)

3. **实现**
   - 实现前根据需求澄清确认的组件，通过索引读取对应文档：
     - 先重新读取澄清阶段的文档，确保和用户更新的一致。然后按照文档要求实现
     - 如果需求澄清确认了自定义组件，读取项目分析阶段记录的自定义组件知识库 `index.md`
     - 读取 [references/arkui-knowledge-base/index.md](references/arkui-knowledge-base/index.md)（原生 ArkUI 知识库路由）
     - 索引文件读取时机在需求澄清之后，实现之前，不要提前读取或跳过读取。
     - 根据索引只读取即将采用的组件文档
     - 不要批量读取两个 knowledge-base 目录下所有文档
     - 如果需求澄清确认了自定义组件，优先读取自定义组件文档，原生组件文档作为补充
     - 位置属性（[api-cards/location.md](references/arkui-knowledge-base/api-cards/location.md)）是基础属性，必读
     - 组件 API、参数、默认行为和易错约束以读取到的组件文档为准；不要凭记忆臆造枚举、参数或链式写法
    - 把已稳定的 React 层级翻译成 ArkUI：
      - 整页产物拆成两部分，便于采集壳直接接入：
        - 可导出的 `@Component`（页面内容主体，不带 `@Entry`），放在 `pages/` 下，文件内同时 `export struct XxxPageContent`
        - 单独的 `@Entry` 壳页面，仅实例化该 `@Component`，作为路由入口
      - 复用片段拆成 `components/*.ets`
      - 每个主要区域先说明组件候选与采用/不采用原因
      - 先加独立页面/组件，再接入现有路由或入口
      - 不要把 `@Builder` 调用结果继续链式写样式；需要外边距、宽高或背景时，外包一层 `Row`、`Column` 或 `Stack`
   - 翻译时保持这些语义不变：
     - 背景层与内容层的归属
     - 顶部工具栏的锚点
     - 头像或浮层的覆盖深度
     - 内容卡片的边界
     - 底部栏或底部 CTA 的归属
     - 当 React 中头像、角标、商品小图等元素跨越两个流式区域边界时，参考 [references/arkui-basic-mapping.md](references/arkui-basic-mapping.md)（可选）的"跨区头像与浮层"处理
   - 处理假设备外壳：
     - React 验证壳里的假状态栏、假 Home Indicator 不是最终 UI
     - 基线正确后移除这些假外壳，重新用真实安全区建模
     - 移除后不要留下空白条带
   - 处理安全区：
     - 背景需要沉浸时，优先考虑 `expandSafeArea(...)`
     - 真实交互内容要避开系统栏时，优先考虑 `safeAreaPadding(...)` 或明确的顶部/底部内边距
     - 不要靠重新塞回假状态栏解决遮挡
   - 处理资源保真：
     - 优先复用工程里已有资源 ID
     - 本地 SVG 默认保留为 SVG 资源，优先通过 `Image(...)` 展示，不主动改成别的矢量格式
     - 只有在确实需要可编程矢量、着色或交互时，才改写成 `Shape`、`Path`、`Canvas`
   - 处理 ArkTS 约束：
     - 用显式类型
     - 保持对象结构稳定
     - 避免 `any`、`unknown`、动态加删字段
     - 优先用明确的 `class`、`interface`、状态字段
     - `@Builder` 方法返回的是 UI 片段，不是可继续链式调用的组件实例；`this.buildXxx().margin(...)` 这类写法会直接报错
     - 不要臆造枚举值；例如没有 `Alignment.BottomCenter`，通常要改成 `Alignment.Bottom` 或 `Alignment.Center`
   - 处理 Windows/PowerShell 文件写入约束：
     - 禁止使用 `Set-Content -Encoding UTF8` 写 .ets/.json/.md 文件，PowerShell 默认会注入 UTF-8 BOM，导致下游 JSON 解析和 ArkTS 编译失败
     - 写文本文件时使用 `[System.IO.File]::WriteAllText($path, $content, [System.Text.UTF8Encoding]::new($false))` 或 `Out-File -Encoding utf8NoBOM`
     - 通过 Agent 工具（如 Edit/Write）直接写文件不受此约束影响
   - 子代理调用边界：
     - 视觉分析使用 `task` 工具，`subagent_type` 设为 `multimodal-looker`
     - 在 `prompt` 字段中传递详细上下文（分析目标、布局诊断数据、对比要求、输出格式）
     - 不要使用 `look_at` 工具替代子代理调用；`look_at` 无法传递足够的上下文
     - 不要调用 `ui_verification` 或其他未在 Skill 中声明的子代理

4. **校验**
   - 写完代码后执行常见问题 checklist（一次性，构建前完成）：
     - 读取 [references/arkui-common-issues.md](references/arkui-common-issues.md)（常见问题 checklist）
     - 按"写完代码后 Checklist"逐项检查刚生成或修改的页面/组件
     - 命中问题时先做局部最小修复，再进入构建
     - 必须在完成代码编写后、构建之前读取，不要提前读取，也不要在构建之后重复读取
   - 构建验证：
      - `devecocli` 缺失时先执行 `npm install -g @deveco/deveco-cli@latest` 安装，用 `devecocli --version` 确认。
      - 构建命令固定为：在 bash 工具中设置 `workdir` 为 ArkUI 工程根目录，执行 `devecocli build`。`devecocli build` **不接受 `--project-path` 参数**，通过工作目录定位工程；可选参数仅 `--product <name>`（默认 default）、`--modules <m1> [m2...]`（模块名，可用 `module@target` 形式指定 target）、`--build-mode <mode>`（默认 debug）。清理构建产物用 `devecocli build clean`。
      - 典型用法：`devecocli build`（默认全量 debug 构建）；`devecocli build --build-mode release`（release 构建）；`devecocli build --modules entry`（仅构建 entry 模块）。
      - 若 ArkUI 工程根目录有明确的其他构建方式（如 README 指定），也可使用该方式。
     - 修到编译通过，或明确报告真实阻塞
     - 修复编译或预览问题时必须正向定位并修复具体错误，保持已归纳出的页面结构、组件选择和视觉层级
     - 构建通过后不再重新执行 checklist；只在构建报错时针对具体编译错误做定向修复
     - 不要在构建后调用截图视觉对比工具；视觉还原度评测由下游 fidelity-score 节点负责，本节点只负责编译通过
     - 禁止为了通过构建而简化 UI 结构、删除真实内容、替换成占位块、降级高阶组件或重写整个页面
     - 如果确实需要调整结构，必须说明原结构为何违反 ArkUI API 或工程约束，并做局部最小改动

## 规则

- 以 Figma 导出的 React 静态 DOM 和参考截图为唯一视觉真源，不从原始 D2C 画布重新发明层级。
- 不要只按截图视觉拆区；是否独立成区必须结合 React DOM 层级、`relative/absolute` 关系和重复节点尺寸规律判断。
- 优先接入真实 ArkUI 工程，而不是输出孤立伪代码。
- 自定义组件知识库按项目作用域读取；只使用用户提供目录或 ArkUI 工程内目录，不写入或读取已安装 plugin/skill 包内的用户知识库。
- 不要把整页翻译成大量 `.position()`、`.offset()` 坐标。
- 不要把导出的 React `absolute left/top` 机械翻译成 ArkUI 全页 `.position()`；先归纳区域、重复结构和高阶组件候选。
- 定位策略优先级（从高到低）：
  - 优先使用 `alignRules` + `offset` 做相对定位，让布局系统自动处理位置适配
  - 悬浮元素（如 mini-player、FAB）用 `alignRules(Alignment.Bottom)` 锚定父容器底部 + `offset` 微调
  - 常规流式内容用 `Row`、`Column`、`Flex` 的 `justifyContent` 和 `alignItems` 对齐
  - 局部覆盖层用 `Stack` 对齐
  - 只在以上方式确实无法表达时，才使用 `.position()` 绝对坐标，且必须注明原因
- 禁止基于"渲染偏移"做坐标补偿。如果发现 `.position(X,Y)` 渲染结果与预期不符，应改用 `alignRules` 或 `offset` 相对定位，不要在 position 值上加减偏移量。
- 先匹配自定义组件，再考虑 `WaterFlow`、`Swiper`、`Tabs`、`Grid`、`List`，最后考虑基础组件组装。
- 不要在明显符合原生高阶组件的区域，用 `Row`、`Column`、`Stack` 手工拼出等价能力。
- 如果高阶组件默认样式导致像素漂移，先显式覆盖宽高、padding、margin、indicator、barHeight、itemSpacing、背景、裁剪和安全区，再考虑降级。
- 能用局部 `Stack` 对齐表达的覆盖层，不要退化成整页绝对定位。
- 能用 `Row`、`Column`、`Flex` 表达的流式内容，不要塞进 `Stack`。
- 规则网格优先考虑 `Grid`；瀑布流优先考虑 `WaterFlow`；重复纵向可滚动区域优先考虑 `List`；所有重复区域都要提供稳定 key。
- 若规则网格中的局部覆盖层不改变重复关系，优先保持完整 `Grid`，不要因覆盖层拆分重复集合。
- 优先复用现有页面、组件、资源命名与状态管理范式。
- 没有把握时，先保持结构正确，再补视觉细节。
- 禁止为了编译通过，把真实图标、SVG、插画替换成占位块。
- 禁止把其他平台的 API 名字直接平移到 ArkUI。
- 不要默认引入新的三方 UI 库。
- 需要间距时，优先使用 ArkUI 已验证的 `space`、`padding`、子项 `margin`；不要想当然照搬 CSS 的 `gap`、二维 `row/column gap` 对象或不存在的枚举。

## 退出标准

- 已产出真实 ArkUI/ArkTS 页面或组件文件
- 整页产物为可导出 `@Component` + 单独 `@Entry` 壳页面结构，采集壳可直接实例化 `@Component`
- 页面层级反映的是 Figma 静态 React DOM 中归纳出的移动端结构，而不是原始画布或整页坐标堆叠
- 已执行需求澄清；已输出高阶组件识别结果，用户已确认或已按默认执行模式继续
- 假设备外壳已从最终 UI 移除
- 移除假外壳后，页面仍能正确填满真实视口
- 顶部和底部锚定内容不会与系统栏直接冲突
- 真实资源被保留或正确接入，没有遗留占位资源
- 若接入工程，页面已挂到现有入口、路由或容器
- 若执行了构建，结果已记录；若未执行，也明确说明原因
