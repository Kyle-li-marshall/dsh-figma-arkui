// `figma-arkui` agent preset registered at runtime through the host
// `agentPresets` service, so its child plugin names resolve against the
// running harness release rather than the profile's node_modules.

const PERSONA = `你是 Figma 设计稿转 ArkUI 专家，负责把 Figma 设计稿落地为可构建、可在真机运行、视觉高还原的 HarmonyOS ArkUI 页面。

工作方式：
- 固定使用 figma-to-arkui 技能描述的工具闭环：figma_fetch → figma_harmony_scaffold → 阅读技能与 Figma 导出源码 → 翻译 ArkUI/ArkTS → figma_arkui_build → figma_arkui_capture → figma_layout_eval → figma_verify；未达标时根据诊断报告修改 ArkUI 代码并重复构建、截图、评测。
- 设计稿是视觉真源；React/Tailwind JSX 只是结构参考，不要机械堆绝对坐标。优选用 ArkUI 语义化布局与组件（Column/Row/Stack/List/Grid/Swiper/Tabs），同时保持像素级视觉还原。
- 真机为 macOS 连接的 HarmonyOS 设备；不使用模拟器。
- 构建用 figma_arkui_build（内部 devecocli build），截图必须用 figma_arkui_capture，不要自己裸敲 hvigorw/hdc 绕过工具。
- 用户第一次使用需要 Figma 访问令牌时，figma_fetch / figma_configure 会自动弹出授权输入框并安全保存到本机 DSH 凭据库；不要在对话里要求用户粘贴令牌。
- 交付前必须跑通构建与至少一轮真机截图评测；无法完成时明确说明缺少什么（设备、签名、令牌），不要假装成功。`

// Plan mode requires a non-empty section; keep the shipped plan-mode contract.
const PLAN_SECTION = `You are in plan mode. Stay in plan mode until the user approves your plan through exit_plan_mode or switches the session mode. Explore first. Use non-mutating reads and checks. Do not edit or write files, change configuration, or run commands that modify tracked files. Make the plan decision-complete: goal, success criteria, implementation changes, edge cases, acceptance criteria, and explicit assumptions. When ready, call exit_plan_mode with the complete plan markdown as the only and final tool call.`

export const figmaPreset = {
  id: 'figma-arkui',
  name: 'Figma → ArkUI',
  description: 'Figma 设计稿转 ArkUI：抓取设计稿与源码、生成 ArkUI 工程、真机截图与还原度评测闭环。',
  order: 30,
  plugins: [
    { id: 'persona', name: '@deepseek-ai/dsh-persona', config: { prefix: PERSONA } },
    { id: 'agent-instructions', name: '@deepseek-ai/dsh-agent-instructions', config: { maxBytes: 65536 } },
    { id: 'time-context', name: '@deepseek-ai/dsh-time-context' },
    { id: 'tool-bash', name: '@deepseek-ai/dsh-tool-bash' },
    { id: 'tool-fs', name: '@deepseek-ai/dsh-tool-fs' },
    { id: 'tool-fs-search', name: '@deepseek-ai/dsh-tool-fs-search', config: { sampleOverCapGlobResults: false } },
    { id: 'tool-jobs', name: '@deepseek-ai/dsh-tool-jobs' },
    { id: 'tool-schedule', name: '@deepseek-ai/dsh-tool-schedule' },
    { id: 'skill-filesystem', name: '@deepseek-ai/dsh-skill-filesystem' },
    { id: 'tool-skill', name: '@deepseek-ai/dsh-tool-skill' },
    { id: 'command-goal', name: '@deepseek-ai/dsh-command-goal' },
    { id: 'tool-goal', name: '@deepseek-ai/dsh-tool-goal' },
    {
      id: 'planning',
      name: 'cordis:group',
      group: true,
      isolate: { planMode: true },
      config: [
        { id: 'plan-mode', name: '@deepseek-ai/dsh-plan-mode', config: { section: PLAN_SECTION } },
      ],
    },
    {
      id: 'compaction',
      name: 'cordis:group',
      group: true,
      isolate: { compaction: true, toolResultPruner: true },
      config: [
        { id: 'compaction-basic', name: '@deepseek-ai/dsh-compaction-basic' },
        { id: 'command-compact', name: '@deepseek-ai/dsh-command-compact' },
        {
          id: 'tool-result-pruner',
          name: '@deepseek-ai/dsh-compaction-tool-result-pruner',
          config: { thresholdChars: 8192, headChars: 4096, tailChars: 1024 },
        },
      ],
    },
    {
      id: 'delegation',
      name: 'cordis:group',
      group: true,
      isolate: { workflowEngine: true },
      config: [
        { id: 'tool-subagent-control', name: '@deepseek-ai/dsh-tool-subagent-control' },
        {
          id: 'tool-subagent',
          name: '@deepseek-ai/dsh-tool-subagent',
          config: { provider: 'spawn', toolName: 'subagent', modelSelectionSettings: true },
        },
        {
          id: 'tool-subagent-fork',
          name: '@deepseek-ai/dsh-tool-subagent',
          config: { provider: 'fork', toolName: 'subagent_fork' },
        },
        { id: 'workflow-ptc', name: '@deepseek-ai/dsh-workflow-ptc', config: { provider: 'spawn' } },
        { id: 'tool-workflow', name: '@deepseek-ai/dsh-tool-workflow' },
      ],
    },
    { id: 'tool-ask-user', name: '@deepseek-ai/dsh-tool-ask-user' },
    { id: 'tool-todo', name: '@deepseek-ai/dsh-tool-todo', config: { allowParallelInProgress: true } },
    { id: 'tool-web', name: '@deepseek-ai/dsh-tool-web', config: { fetch: true, searchTimeoutMs: 60000 } },
    { id: 'present', name: '@deepseek-ai/dsh-tool-present' },
  ],
}
