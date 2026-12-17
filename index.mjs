import { execFileSync, spawn } from 'node:child_process'
import {
  copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync,
  statSync, writeFileSync,
} from 'node:fs'
import { dirname, join, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { figmaPreset } from './lib/preset.js'

const PLUGIN_ROOT = dirname(fileURLToPath(import.meta.url))
const SOURCE = 'dsh-figma-arkui'
const TOKEN_REF = 'FIGMA_ACCESS_TOKEN'
const DEFAULT_DEVECO = '/Applications/DevEco-Studio.app/Contents'
const DEFAULT_HDC = join(DEFAULT_DEVECO, 'sdk/default/openharmony/toolchains/hdc')
const SHELL_REPO = 'https://gitcode.com/OpenHarmonyToolkitsPlaza/Myapplication.git'

export const inject = ['skills', 'tools', 'agentPresets']

const SKILLS = [
  {
    name: 'figma-to-arkui',
    dir: 'figma-to-arkui',
    description:
      '把 Figma 设计稿转成可构建、可在真机运行的 ArkUI/ArkTS 页面，做一多适配（直屏/阔直屏/折叠屏/大屏），并用截图+组件树还原度评测闭环迭代到达标。',
    whenToUse:
      '用户给出 Figma 链接/设计稿并要求生成鸿蒙 ArkUI 页面、复刻设计稿、做多宽度屏幕适配、或要求对已生成页面做真机截图与还原度评测修复时。',
  },
  {
    name: 'react-to-arkui',
    dir: 'react-to-arkui',
    description:
      '将 Figma 导出的静态 React/Tailwind DOM 翻译为响应式可交互 ArkUI/ArkTS 页面或组件，保持像素级视觉、层级、覆盖关系和资源保真。',
    whenToUse:
      '阅读 Figma 导出的 tailwind.jsx，做组件识别、结构归纳、资源映射与 ArkUI 实现时。',
  },
  {
    name: 'ui-reconstruction-score',
    dir: 'ui-reconstruction-score',
    description:
      '界面还原度评分标准与诊断方法：六维度评分、常见视觉问题定位与修复顺序。',
    whenToUse:
      '读取 figma_layout_eval 的评分指标 / diagnostic_report，决定下一轮优先修复哪些视觉问题时。',
  },
  {
    name: 'fidelity-eval',
    dir: 'fidelity-eval',
    description:
      '还原度评测工具链（三路对比 + 六维度评分 + 像素级视觉指标）的参数、模式与产物说明。',
    whenToUse:
      '需要理解 figma_layout_eval 的输入格式、figma/react 参考模式差异或解读 metrics.json/summary.json 时。',
  },
]

function stripFrontmatter(raw) {
  return raw.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, '')
}

function jsonText(args, value) {
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  return [{ type: 'text', text }]
}

function tool(name, description, parameters, handler, opts = {}) {
  return {
    name,
    description,
    parameters,
    output: {
      schema: { type: 'object', additionalProperties: true },
      render: (args, value) => jsonText(args, value),
    },
    execute: async (...args) => stripUndefined(await handler(...args)),
    ...opts,
  }
}

function stripUndefined(value) {
  if (Array.isArray(value)) return value.filter((v) => v !== undefined).map(stripUndefined)
  if (value && typeof value === 'object') {
    const out = {}
    for (const [key, v] of Object.entries(value)) {
      if (v !== undefined) out[key] = stripUndefined(v)
    }
    return out
  }
  return value
}

function tail(text, max = 2500) {
  const s = String(text || '')
  return s.length > max ? s.slice(-max) : s
}

function nowIso() {
  return new Date().toISOString()
}

function resolveWorkspace(args, exec, ctx) {
  if (args && typeof args.workspace_root === 'string' && args.workspace_root.trim()) {
    return resolve(args.workspace_root.trim())
  }
  try {
    const session = exec?.agent?.session
    let workingDirectory
    try { workingDirectory = ctx?.['workingDirectory'] } catch {}
    if (!workingDirectory && typeof ctx?.get === 'function') {
      try { workingDirectory = ctx.get('workingDirectory') } catch {}
    }
    if (session && workingDirectory && typeof workingDirectory.get === 'function') {
      const dir = workingDirectory.get(session)
      if (typeof dir === 'string' && dir) return dir
    }
  } catch {}
  return process.cwd()
}

function safeTaskId(taskId) {
  if (!taskId || typeof taskId !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$/.test(taskId)) {
    throw new Error('task_id 不合法：只能包含字母、数字、点、下划线和连字符，且以字母或数字开头。')
  }
  return taskId
}

function newTaskId() {
  return `figma-${Date.now().toString(36)}`
}

function taskPaths(workspaceRoot, taskId) {
  const dir = join(workspaceRoot, '.figma-arkui', taskId)
  const harmony = join(dir, 'harmony')
  const project = join(harmony, 'Myapplication')
  return {
    workspaceRoot,
    taskId,
    root: dir,
    figma: join(dir, 'figma'),
    react: join(dir, 'react'),
    harmony,
    project,
    capture: join(dir, 'capture'),
    attempts: join(dir, 'capture', 'attempts'),
    eval: join(dir, 'eval'),
    taskFile: join(dir, 'task.json'),
  }
}

function ensureTask(taskId, args, extra = {}, exec, ctx) {
  const workspaceRoot = resolveWorkspace(args, exec, ctx)
  const paths = taskPaths(workspaceRoot, safeTaskId(taskId))
  for (const d of [paths.root, paths.figma, paths.react, paths.harmony, paths.capture, paths.attempts, paths.eval]) {
    mkdirSync(d, { recursive: true })
  }
  let task = {}
  if (existsSync(paths.taskFile)) {
    try {
      task = JSON.parse(readFileSync(paths.taskFile, 'utf8'))
    } catch {
      task = {}
    }
  }
  task = {
    taskId,
    workspaceRoot,
    createdAt: task.createdAt || nowIso(),
    updatedAt: nowIso(),
    ...task,
    ...extra,
  }
  task.paths = {
    root: paths.root,
    figma: paths.figma,
    react: paths.react,
    harmony: paths.harmony,
    project: paths.project,
    capture: paths.capture,
    attempts: paths.attempts,
    eval: paths.eval,
  }
  writeFileSync(paths.taskFile, JSON.stringify(task, null, 2), 'utf8')
  return { paths, task }
}

function readTaskFile(paths) {
  if (!existsSync(paths.taskFile)) {
    throw new Error(`任务不存在：${paths.taskFile}（请先调用 figma_fetch 创建任务）`)
  }
  return JSON.parse(readFileSync(paths.taskFile, 'utf8'))
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, JSON.stringify(value, null, 2), 'utf8')
}

function findFiles(dir, predicate, maxDepth = 8) {
  const out = []
  if (!existsSync(dir)) return out
  const walk = (d, depth) => {
    if (depth < 0) return
    let entries
    try {
      entries = readdirSync(d, { withFileTypes: true })
    } catch {
      return
    }
    for (const e of entries) {
      const p = join(d, e.name)
      if (e.isDirectory()) walk(p, depth - 1)
      else if (e.isFile() && predicate(p)) out.push(p)
    }
  }
  walk(dir, maxDepth)
  out.sort((a, b) => statSync(b).mtimeMs - statSync(a).mtimeMs)
  return out
}

function parseLastJson(text) {
  const raw = String(text || '').trim()
  if (!raw) return undefined
  try {
    return JSON.parse(raw)
  } catch {}
  const lines = raw.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i]
    if (!line.startsWith('{') && !line.startsWith('[')) continue
    try {
      return JSON.parse(line)
    } catch {}
  }
  // Scan backwards for the last balanced top-level object.
  for (let end = raw.lastIndexOf('}'); end >= 0; end = raw.lastIndexOf('}', end - 1)) {
    let depth = 0
    let start = -1
    for (let i = end; i >= 0; i--) {
      if (raw[i] === '}') depth++
      else if (raw[i] === '{') {
        depth--
        if (depth === 0) {
          start = i
          break
        }
      }
    }
    if (start >= 0) {
      try {
        return JSON.parse(raw.slice(start, end + 1))
      } catch {}
    }
  }
  return undefined
}

function parseFigmaUrl(rawUrl) {
  let u
  try {
    u = new URL(rawUrl)
  } catch {
    throw new Error('figma_url 不是合法 URL，应形如 https://www.figma.com/design/<fileKey>/<name>?node-id=1-2')
  }
  if (!/(^|\.)figma\.com$/i.test(u.hostname)) {
    throw new Error('figma_url 必须指向 figma.com 设计稿。')
  }
  const segments = u.pathname.split('/').filter(Boolean)
  const idx = segments.findIndex((s) => s === 'design' || s === 'file' || s === 'draft')
  const fileKey = idx >= 0 ? segments[idx + 1] : ''
  const nodeRaw = u.searchParams.get('node-id') || u.searchParams.get('nodeId') || ''
  if (!fileKey) throw new Error('无法从链接解析 Figma fileKey。')
  if (!nodeRaw) {
    throw new Error('链接缺少 node-id 参数：请提供指向目标画板/节点的 Figma 链接（右键图层 Copy link to selection）。')
  }
  return { fileKey, nodeId: nodeRaw }
}

function findNodeBox(value, targetId, depth = 0) {
  if (!value || typeof value !== 'object' || depth > 14) return null
  if (Array.isArray(value)) {
    for (const item of value) {
      const hit = findNodeBox(item, targetId, depth + 1)
      if (hit) return hit
    }
    return null
  }
  if (typeof value.id === 'string' && value.id.replace(/-/g, ':') === targetId.replace(/-/g, ':')) {
    const box = value.absoluteBoundingBox
    if (box && Number.isFinite(box.width) && Number.isFinite(box.height) && box.width > 0 && box.height > 0) {
      return { width: box.width, height: box.height }
    }
    if (Number.isFinite(value.width) && Number.isFinite(value.height) && value.width > 0 && value.height > 0) {
      return { width: value.width, height: value.height }
    }
  }
  for (const key of Object.keys(value)) {
    const hit = findNodeBox(value[key], targetId, depth + 1)
    if (hit) return hit
  }
  return null
}

function extractFrameSize(metadataPath, nodeId) {
  try {
    const data = JSON.parse(readFileSync(metadataPath, 'utf8'))
    const hit = findNodeBox(data, nodeId)
    if (hit) return { width: Math.round(hit.width), height: Math.round(hit.height), source: 'matched-node' }
    const nodes = data?.nodes
    if (nodes && typeof nodes === 'object') {
      for (const key of Object.keys(nodes)) {
        const doc = nodes[key]?.document
        const box = doc?.absoluteBoundingBox
        if (box && Number.isFinite(box.width) && box.height) {
          return { width: Math.round(box.width), height: Math.round(box.height), source: 'first-node' }
        }
      }
    }
  } catch {}
  return null
}

function runCmd(cmd, args, opts = {}) {
  return new Promise((resolvePromise) => {
    const child = spawn(cmd, args, {
      cwd: opts.cwd,
      env: { ...process.env, ...(opts.env || {}) },
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    let stdout = ''
    let stderr = ''
    let timedOut = false
    let settled = false
    const limit = opts.maxBuffer ?? 2 * 1024 * 1024
    const append = (target, data) => {
      const s = String(data)
      if (target === 'out') stdout = (stdout + s).slice(-limit)
      else stderr = (stderr + s).slice(-limit)
    }
    child.stdout.on('data', (d) => append('out', d))
    child.stderr.on('data', (d) => append('err', d))
    const killChild = () => {
      try {
        child.kill('SIGTERM')
      } catch {}
      setTimeout(() => {
        try {
          child.kill('SIGKILL')
        } catch {}
      }, 3000).unref?.()
    }
    const timer = setTimeout(() => {
      timedOut = true
      killChild()
    }, opts.timeoutMs ?? 120000)
    const onAbort = () => {
      timedOut = false
      killChild()
    }
    if (opts.signal) {
      if (opts.signal.aborted) onAbort()
      else opts.signal.addEventListener('abort', onAbort, { once: true })
    }
    const finish = (result) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      opts.signal?.removeEventListener?.('abort', onAbort)
      resolvePromise(result)
    }
    child.on('error', (error) => {
      finish({ ok: false, code: -1, timedOut, stdout, stderr: `${stderr}\n${error.message}`.trim() })
    })
    child.on('close', (code) => {
      finish({ ok: !timedOut && code === 0, code, timedOut, stdout, stderr })
    })
  })
}

function requireAncestor(parent, child) {
  const p = resolve(parent)
  const c = resolve(child)
  if (c !== p && !c.startsWith(p + sep)) {
    throw new Error(`路径越界：${child} 不在 ${parent} 内`)
  }
  return c
}

function resolvePython(workspaceRoot) {
  const candidates = []
  if (process.env.FIGMA_ARKUI_PYTHON) candidates.push(process.env.FIGMA_ARKUI_PYTHON)
  if (workspaceRoot) candidates.push(join(workspaceRoot, 'HarmonyAINativeSUITE', '.venv', 'bin', 'python'))
  candidates.push(join(process.cwd(), 'HarmonyAINativeSUITE', '.venv', 'bin', 'python'))
  candidates.push('python3')
  for (const candidate of candidates) {
    try {
      execFileSync(candidate, ['-c', 'import numpy, PIL'], { timeout: 8000, stdio: 'ignore' })
      return candidate
    } catch {}
  }
  throw new Error(
    '找不到带 numpy 与 Pillow 的 Python 解释器。请安装依赖，或设置环境变量 FIGMA_ARKUI_PYTHON 指向可用解释器。',
  )
}

function credentialsOf(ctx) {
  const creds = ctx.get('credentials')
  if (!creds || typeof creds.resolve !== 'function' || typeof creds.set !== 'function') {
    throw new Error('当前 DSH 环境未提供 credentials 服务，无法安全保存 Figma 令牌；请设置环境变量 FIGMA_ACCESS_TOKEN 后重启 DSH。')
  }
  return creds
}

async function tokenStatus(ctx) {
  try {
    const creds = ctx.get('credentials')
    if (!creds || typeof creds.describe !== 'function') {
      return { configured: Boolean(process.env.FIGMA_ACCESS_TOKEN), source: process.env.FIGMA_ACCESS_TOKEN ? 'env' : 'unavailable', writable: false }
    }
    const d = await creds.describe(TOKEN_REF)
    return {
      configured: Boolean(d?.configured),
      source: d?.source ?? (process.env.FIGMA_ACCESS_TOKEN ? 'env' : undefined),
      writable: Boolean(d?.writable),
    }
  } catch (error) {
    return { configured: false, writable: false, error: error instanceof Error ? error.message : String(error) }
  }
}

async function ensureToken(ctx, exec, prompt = true) {
  const creds = credentialsOf(ctx)
  const current = await creds.resolve(TOKEN_REF)
  if (current && typeof current.value === 'string' && current.value.trim()) {
    return current.value
  }
  const fallbackMsg =
    'FIGMA_ACCESS_TOKEN 尚未配置。可调用 figma_configure action=set 输入令牌，或设置环境变量 FIGMA_ACCESS_TOKEN 后重启 DSH。'
  if (!prompt) throw new Error(fallbackMsg)
  const userQuestions = ctx.get('userQuestions')
  if (!userQuestions || typeof userQuestions.ask !== 'function') {
    throw new Error(`${fallbackMsg}（当前环境无法弹出输入框）`)
  }
  if (!exec?.agent) {
    throw new Error(`${fallbackMsg}（只有会话主代理可以弹窗收集令牌）`)
  }
  let answer
  try {
    answer = await userQuestions.ask({
      agent: exec.agent,
      signal: exec.signal,
      questions: [
        {
          id: 'figma_access_token',
          header: 'Figma 访问令牌',
          question:
            '首次使用需要 Figma Personal Access Token。请粘贴令牌后确认，我会把它直接保存到本机 DSH 凭据库（不会写入对话记录，也不会回显）。',
          detail:
            '在 Figma → Settings → Security → Personal access tokens 生成，需具备读取文件与节点的权限（file_content:read）。选择“稍后设置”或跳过则本次操作取消。',
          options: [
            { label: '稍后设置', description: '本次不保存令牌，figma_fetch 等需要令牌的操作将失败。' },
          ],
        },
      ],
    })
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    throw new Error(`无法弹出令牌输入（${message}）。${fallbackMsg}`)
  }
  const picked = answer?.answers?.find((a) => a?.id === 'figma_access_token')
  const token = typeof picked?.custom === 'string' ? picked.custom.trim() : ''
  if (!token) {
    throw new Error('未提供 Figma 访问令牌，已取消本次操作。再次需要时会重新询问，也可用 figma_configure action=set 设置。')
  }
  if (/\s/.test(token)) {
    throw new Error('Figma 访问令牌格式无效：不应包含空格、换行等空白字符。')
  }
  await creds.set(TOKEN_REF, token)
  const verified = await creds.describe(TOKEN_REF)
  if (!verified?.configured) {
    throw new Error('Figma 访问令牌保存失败：凭据服务未确认已配置。')
  }
  return token
}

function authHint(text) {
  return /401|403|unauthorized|forbidden|invalid token|invalid_token|access token|authentication/i.test(String(text || ''))
    ? ' 令牌可能无效或已过期，可调用 figma_configure action=set 更新令牌后重试。'
    : ''
}

function doctorHdc() {
  if (process.env.HDC && existsSync(process.env.HDC)) return process.env.HDC
  if (existsSync(DEFAULT_HDC)) return DEFAULT_HDC
  try {
    const out = execFileSync('which', ['hdc'], { encoding: 'utf8', timeout: 4000 }).trim()
    if (out) return out
  } catch {}
  return ''
}

async function listDevices(ctx) {
  const r = await runCmd('devecocli', ['device', 'list', '--format', 'json'], { timeoutMs: 20000 })
  if (!r.ok) return { ok: false, devices: [], error: tail(r.stderr || r.stdout, 600) }
  try {
    const lines = r.stdout.split(/\r?\n/).map((line) => line.trim())
      .filter((line) => line && !/^New version\b/i.test(line))
    let data
    for (const line of lines) {
      try { data = JSON.parse(line); break } catch {}
    }
    if (data === undefined) throw new Error('no json line')
    const devices = Array.isArray(data) ? data : (Array.isArray(data?.devices) ? data.devices : [])
    return { ok: true, devices }
  } catch {
    return { ok: false, devices: [], error: `无法解析 devecocli device list 输出：${tail(r.stdout, 300)}` }
  }
}

function latestAttemptDir(paths) {
  if (!existsSync(paths.attempts)) return { round: 0, dir: '' }
  const dirs = readdirSync(paths.attempts, { withFileTypes: true })
    .filter((e) => e.isDirectory() && /^\d+$/.test(e.name))
    .map((e) => ({ round: Number(e.name), dir: join(paths.attempts, e.name) }))
    .sort((a, b) => b.round - a.round)
  return dirs[0] || { round: 0, dir: '' }
}

function latestEvalDir(paths) {
  if (!existsSync(paths.eval)) return ''
  const dirs = readdirSync(paths.eval, { withFileTypes: true })
    .filter((e) => e.isDirectory() && /^round-\d+$/.test(e.name))
    .map((e) => e.name)
    .sort((a, b) => Number(b.slice(6)) - Number(a.slice(6)))
  return dirs[0] ? join(paths.eval, dirs[0]) : ''
}

function pickAttempt(paths, round) {
  if (round !== undefined && round !== null) {
    const dir = join(paths.attempts, String(round))
    if (!existsSync(dir)) throw new Error(`截图轮次不存在：${dir}`)
    return { round: Number(round), dir }
  }
  const latest = latestAttemptDir(paths)
  if (!latest.dir) throw new Error('还没有真机截图，请先调用 figma_arkui_capture。')
  return latest
}

async function figmaFetch(args, exec, ctx) {
  const figmaUrl = String(args?.figma_url || '').trim()
  if (!figmaUrl) throw new Error('figma_url 必填。')
  const { fileKey, nodeId } = parseFigmaUrl(figmaUrl)
  const taskId = args?.task_id ? safeTaskId(String(args.task_id)) : newTaskId()
  const { paths, task } = ensureTask(taskId, args, {
    figmaUrl,
    figmaFileKey: fileKey,
    figmaNodeId: nodeId,
    phase: 'fetching',
  }, exec, ctx)
  const token = await ensureToken(ctx, exec, true)
  const env = { FIGMA_ACCESS_TOKEN: token }
  const warnings = []

  const convert = await runCmd(
    'anchor-d2c-mcp',
    ['convert', figmaUrl, '--workspace-root', paths.figma, '--framework', 'Tailwind', '--generation-mode', 'jsx'],
    { cwd: paths.figma, env, timeoutMs: 240000, signal: exec.signal },
  )
  if (!convert.ok) {
    writeJson(join(paths.figma, 'fetch-error.json'), {
      step: 'convert', code: convert.code, timedOut: convert.timedOut,
      stdout: tail(convert.stdout, 4000), stderr: tail(convert.stderr, 4000),
    })
    throw new Error(
      `anchor-d2c-mcp convert 失败（${convert.timedOut ? '超时' : `exit ${convert.code}`}）：${tail(convert.stderr || convert.stdout, 1800)}${authHint(convert.stderr + convert.stdout)}`,
    )
  }
  const parsed = parseLastJson(convert.stdout)
  const codeRel = parsed?.code || parsed?.data?.code
  if (!codeRel || typeof codeRel !== 'string') {
    writeJson(join(paths.figma, 'fetch-error.json'), { step: 'convert', stdout: tail(convert.stdout, 4000), stderr: tail(convert.stderr, 4000) })
    throw new Error(`anchor-d2c-mcp convert 未返回代码路径 code：${tail(convert.stdout, 1200)}`)
  }
  const jsxSrc = requireAncestor(paths.figma, resolve(paths.figma, codeRel))
  if (!existsSync(jsxSrc)) throw new Error(`anchor-d2c-mcp 返回的 JSX 不存在：${jsxSrc}`)
  const jsxDest = join(paths.figma, 'tailwind.jsx')
  if (resolve(jsxSrc) !== resolve(jsxDest)) copyFileSync(jsxSrc, jsxDest)
  if (Array.isArray(parsed.warnings)) warnings.push(...parsed.warnings.map(String))

  const shot = await runCmd(
    'anchor-d2c-mcp',
    ['screenshot', figmaUrl, '--workspace-root', paths.figma, '--scale', '2'],
    { cwd: paths.figma, env, timeoutMs: 180000, signal: exec.signal },
  )
  let previewPath = ''
  if (!shot.ok) {
    writeJson(join(paths.figma, 'screenshot-error.json'), {
      code: shot.code, timedOut: shot.timedOut, stdout: tail(shot.stdout, 3000), stderr: tail(shot.stderr, 3000),
    })
    warnings.push('anchor-d2c-mcp screenshot 失败，未生成 Figma 参考预览图。')
  } else {
    const cacheRoot = join(paths.figma, '.figma-to-code', 'cache', 'screenshot')
    let pngs = findFiles(cacheRoot, (p) => p.toLowerCase().endsWith('.png'))
    if (pngs.length === 0) pngs = findFiles(join(paths.figma, '.figma-to-code', 'cache'), (p) => p.toLowerCase().endsWith('.png'))
    if (pngs.length > 0) {
      previewPath = join(paths.figma, 'preview.png')
      copyFileSync(pngs[0], previewPath)
    } else {
      warnings.push('截图命令成功，但未找到生成的 PNG 文件。')
    }
  }

  let metadataPath = ''
  const restRoot = join(paths.figma, '.figma-to-code', 'cache', 'rest', 'nodes')
  const metaCandidates = findFiles(restRoot, (p) => p.toLowerCase().endsWith('.json'), 6)
  if (metaCandidates.length > 0) {
    metadataPath = join(paths.figma, 'figma_meta.json')
    copyFileSync(metaCandidates[0], metadataPath)
  } else {
    warnings.push('未找到 Figma REST 缓存元数据（figma_meta.json）；无法自动获取画板尺寸，将在 scaffold 时使用默认/显式尺寸。')
  }
  const frame = (metadataPath && extractFrameSize(metadataPath, nodeId)) || { width: 390, height: 844, source: 'default' }

  const result = {
    taskId,
    taskDir: paths.root,
    figmaUrl,
    fileKey,
    nodeId,
    jsxPath: jsxDest,
    previewPath: previewPath || null,
    metadataPath: metadataPath || null,
    frame,
    warnings,
    cacheDir: join(paths.figma, '.figma-to-code'),
    next: '调用 figma_harmony_scaffold（带 task_id）创建 ArkUI 壳工程，并加载 figma-to-arkui 技能开始实现。',
  }
  writeJson(join(paths.figma, 'result.json'), result)
  ensureTask(taskId, args, {
    figmaUrl,
    figmaFileKey: fileKey,
    figmaNodeId: nodeId,
    jsxPath: jsxDest,
    previewPath: previewPath || null,
    metadataPath: metadataPath || null,
    frame,
    warnings,
    phase: 'fetched',
  }, exec, ctx)
  return result
}

const SHELL_IMMERSIVE_METHOD = [
  '  private enableImmersiveLayout(windowStage: window.WindowStage): void {',
  '    try {',
  '      const mainWindow: window.Window = windowStage.getMainWindowSync();',
  '      mainWindow.setWindowLayoutFullScreen(true).catch((error: Error) => {',
  "        hilog.error(DOMAIN, TAG, 'setWindowLayoutFullScreen failed: %{public}s',",
  '          JSON.stringify(error));',
  '      });',
  '      mainWindow.setWindowSystemBarEnable([]).catch((error: Error) => {',
  "        hilog.error(DOMAIN, TAG, 'setWindowSystemBarEnable failed: %{public}s',",
  '          JSON.stringify(error));',
  '      });',
  '    } catch (error) {',
  "      hilog.error(DOMAIN, TAG, 'Failed to enable immersive layout: %{public}s',",
  '        (error as Error).message);',
  '    }',
  '  }',
  '',
].join('\n')

const SHELL_CAPTURE_CLOSE_METHOD = [
  '  private leaveAfterCapture(context: common.Context): void {',
  '    setTimeout(() => {',
  '      const abilityContext: common.UIAbilityContext = context as common.UIAbilityContext;',
  '      abilityContext.terminateSelf().catch((error: Error) => {',
  "        hilog.error(DOMAIN, TAG, 'Failed to close capture ability: %{public}s',",
  '          error.message);',
  '      });',
  '    }, 300);',
  '  }',
].join('\n')

/**
 * 给克隆出来的 Myapplication 模板打两个真机运行补丁（幂等，找不到锚点只给 warning 不抛错）：
 *  - EntryAbility: 真实页面默认被系统栏挤出 → 注入沉浸式全屏布局；
 *  - CapturePage: 采集结束后 CapturePage 仍留在前台（固定尺寸画布会被误当成成品页）→ terminateSelf。
 */
function applyShellPatches(projectDir) {
  const result = {
    entryAbilityImmersive: 'skipped',
    captureAutoClose: 'skipped',
    warnings: [],
  }
  const entryPath = join(projectDir, 'entry/src/main/ets/entryability/EntryAbility.ets')
  if (existsSync(entryPath)) {
    let src = readFileSync(entryPath, 'utf8')
    if (src.includes('setWindowLayoutFullScreen')) {
      result.entryAbilityImmersive = 'already'
    } else {
      const classMarker = 'export default class EntryAbility extends UIAbility {'
      const createMarker = '  onWindowStageCreate(windowStage: window.WindowStage): void {'
      if (src.includes(classMarker) && src.includes(createMarker)) {
        src = src.replace(classMarker, `${classMarker}\n${SHELL_IMMERSIVE_METHOD}`)
        src = src.replace(createMarker, `${createMarker}\n    this.enableImmersiveLayout(windowStage);`)
        writeFileSync(entryPath, src, 'utf8')
        result.entryAbilityImmersive = 'patched'
      } else {
        result.warnings.push('EntryAbility.ets 模板结构已变化：未注入沉浸式全屏，请按 figma-to-arkui 的一多适配文档手动处理')
      }
    }
  } else {
    result.warnings.push('EntryAbility.ets 不存在：跳过沉浸式全屏注入')
  }

  const capturePath = join(projectDir, 'entry/src/main/ets/pages/CapturePage.ets')
  if (existsSync(capturePath)) {
    let src = readFileSync(capturePath, 'utf8')
    if (src.includes('leaveAfterCapture')) {
      result.captureAutoClose = 'already'
    } else {
      const hookRe = /(hilog\.info\(DOMAIN, TAG, 'Capture completed:[^\n]*\n\s*result\.outputWidthPx, result\.outputHeightPx\);\n)/
      const bodyMarker = '\n  aboutToAppear(): void {'
      if (hookRe.test(src) && src.includes(bodyMarker)) {
        src = src.replace(hookRe, '$1      this.leaveAfterCapture(context);\n')
        src = src.replace(bodyMarker, `\n${SHELL_CAPTURE_CLOSE_METHOD}\n${bodyMarker}`)
        writeFileSync(capturePath, src, 'utf8')
        result.captureAutoClose = 'patched'
      } else {
        result.warnings.push('CapturePage.ets 模板结构已变化：未注入采集后自动退出，请在真实页面验证前先确认 CapturePage 已结束')
      }
    }
  } else {
    result.warnings.push('CapturePage.ets 不存在：跳过采集后自动退出注入')
  }

  return result
}

async function figmaScaffold(args, exec, ctx) {
  const taskId = safeTaskId(String(args?.task_id || ''))
  const { paths, task } = ensureTask(taskId, args, {}, exec, ctx)
  if (existsSync(join(paths.project, 'AppScope')) && existsSync(join(paths.project, 'entry'))) {
    // Reuse existing shell project.
  } else {
    const clone = await runCmd(
      'git',
      ['clone', '--depth', '1', SHELL_REPO, paths.project],
      { cwd: paths.harmony, timeoutMs: 240000, signal: exec.signal },
    )
    if (!clone.ok) {
      throw new Error(`克隆 Myapplication 壳工程失败：${tail(clone.stderr || clone.stdout, 1500)}`)
    }
  }
  // 一多 / 真机运行补丁：成功后每次 scaffold 都幂等检查，缺失时自动补上
  const shellPatches = applyShellPatches(paths.project)
  const configPath = join(paths.project, 'entry/src/main/resources/rawfile/capture.config.json')
  if (!existsSync(configPath)) throw new Error(`壳工程缺少 capture.config.json：${configPath}`)
  const config = JSON.parse(readFileSync(configPath, 'utf8'))
  const frame = task.frame || { width: 390, height: 844 }
  config.viewportWidthVp = Number(args?.width_vp) > 0 ? Math.round(Number(args.width_vp)) : Math.round(frame.width)
  config.viewportHeightVp = Number(args?.height_vp) > 0 ? Math.round(Number(args.height_vp)) : Math.round(frame.height)
  config.density = Number(args?.density) > 0 ? Number(args.density) : 2
  if (typeof args?.background_color === 'string' && args.background_color.trim()) {
    config.backgroundColor = args.background_color.trim()
  } else {
    // 采集画布是运行壳，不是设计内容：默认透明，避免被视觉清洗器当成额外的
    // visual_container（会让层级/结构分失真）。设计底色应由页面自己画出来。
    config.backgroundColor = '#00000000'
  }
  config.settleTimeMs = Number.isInteger(config.settleTimeMs) ? config.settleTimeMs : 300
  config.output = config.output || 'output/capture.png'
  config.treeOutput = config.treeOutput || 'output/component-tree.json'
  writeFileSync(configPath, JSON.stringify(config, null, 2), 'utf8')
  const result = {
    taskId,
    projectPath: paths.project,
    captureConfigPath: configPath,
    captureConfig: config,
    shellPatches,
    captureTargetPath: join(paths.project, 'entry/src/main/ets/capture/CaptureTarget.ets'),
    pagesDir: join(paths.project, 'entry/src/main/ets/pages'),
    next: '阅读 figma-to-arkui 技能（含一多适配）：先看 tailwind.jsx 与 preview.png，再把生成的 ArkUI 页面接入 CaptureTarget.ets，随后 figma_arkui_build。页面用 100% 宽高铺满，并按宽度断点适配 360/440/600/840vp 等设备。',
  }
  writeJson(join(paths.root, 'scaffold.json'), result)
  ensureTask(taskId, args, {
    projectPath: paths.project,
    captureConfig: config,
    phase: 'scaffolded',
  }, exec, ctx)
  return result
}

async function figmaBuild(args, exec, ctx) {
  const taskId = safeTaskId(String(args?.task_id || ''))
  const { paths } = ensureTask(taskId, args, {}, exec, ctx)
  if (!existsSync(paths.project)) throw new Error('尚未创建壳工程，请先调用 figma_harmony_scaffold。')
  const mode = args?.mode === 'release' ? 'release' : 'debug'
  const logParts = []
  if (args?.clean) {
    const clean = await runCmd('devecocli', ['build', 'clean'], { cwd: paths.project, timeoutMs: 120000, signal: exec.signal })
    logParts.push(`$ devecocli build clean\n${clean.stdout}\n${clean.stderr}`)
    if (!clean.ok) {
      writeFileSync(join(paths.root, 'build.log'), logParts.join('\n'), 'utf8')
      throw new Error(`devecocli build clean 失败：${tail(clean.stderr || clean.stdout, 1500)}`)
    }
  }
  const build = await runCmd(
    'devecocli',
    ['build', '--product', 'default', '--build-mode', mode],
    { cwd: paths.project, timeoutMs: 600000, signal: exec.signal },
  )
  logParts.push(`$ devecocli build --product default --build-mode ${mode}\n${build.stdout}\n${build.stderr}`)
  const logPath = join(paths.root, 'build.log')
  writeFileSync(logPath, logParts.join('\n'), 'utf8')
  if (!build.ok) {
    writeJson(join(paths.root, 'build.json'), {
      ok: false, mode, code: build.code, timedOut: build.timedOut, logPath,
      stdout: tail(build.stdout, 4000), stderr: tail(build.stderr, 4000), at: nowIso(),
    })
    throw new Error(`devecocli build 失败（${build.timedOut ? '超时' : `exit ${build.code}`}），详见 ${logPath}：\n${tail(build.stderr || build.stdout, 2500)}`)
  }
  const hapDir = join(paths.project, 'entry/build/default/outputs/default')
  const haps = existsSync(hapDir) ? readdirSync(hapDir).filter((f) => f.endsWith('.hap')).map((f) => join(hapDir, f)) : []
  const signed = haps.filter((p) => /signed/i.test(p) && !/unsigned/i.test(p))
  const picks = signed.length > 0 ? signed : haps
  picks.sort((a, b) => statSync(b).mtimeMs - statSync(a).mtimeMs)
  const result = {
    ok: true, taskId, mode, hapPath: picks[0] || null, haps,
    logPath, ...(picks[0] ? {} : { warning: '构建成功但未在默认输出目录找到 .hap 文件。' }),
  }
  writeJson(join(paths.root, 'build.json'), result)
  ensureTask(taskId, args, { phase: 'built', latestHap: result.hapPath }, exec, ctx)
  return result
}

async function figmaCapture(args, exec, ctx) {
  const taskId = safeTaskId(String(args?.task_id || ''))
  const { paths } = ensureTask(taskId, args, {}, exec, ctx)
  const action = args?.action === 'prepare' ? 'prepare' : 'run'
  if (!existsSync(paths.project)) throw new Error('尚未创建壳工程，请先调用 figma_harmony_scaffold。')
  if (action === 'prepare') {
    const configPath = join(paths.project, 'entry/src/main/resources/rawfile/capture.config.json')
    const config = existsSync(configPath) ? JSON.parse(readFileSync(configPath, 'utf8')) : null
    const devices = await listDevices(ctx)
    return {
      taskId, action: 'prepare', projectPath: paths.project, captureConfig: config,
      deviceOnline: devices.devices.length > 0, devices: devices.devices,
      hdcPath: doctorHdc() || null,
      scriptPath: join(PLUGIN_ROOT, 'scripts/capture-harness.mjs'),
      hint: '确保 CaptureTarget.ets 已接入业务组件、工程签名配置可用于真机安装，然后调用 action=run。',
    }
  }
  const round = latestAttemptDir(paths).round + 1
  const attemptDir = join(paths.attempts, String(round))
  mkdirSync(attemptDir, { recursive: true })
  const script = join(PLUGIN_ROOT, 'scripts/capture-harness.mjs')
  const cliArgs = ['--project', paths.project, '--output-dir', attemptDir]
  if (args?.device && typeof args.device === 'string') cliArgs.push('--device', args.device.trim())
  if (args?.skip_build === true) cliArgs.push('--skip-build')
  const env = { ...process.env }
  const hdc = doctorHdc()
  if (hdc && !env.HDC) env.HDC = hdc
  const timeoutMs = Number(args?.timeout_ms) > 0 ? Number(args.timeout_ms) : 600000
  const run = await runCmd(process.execPath, [script, ...cliArgs], {
    cwd: paths.project, env, timeoutMs, signal: exec.signal, maxBuffer: 4 * 1024 * 1024,
  })
  writeFileSync(join(attemptDir, 'capture.log'), `$ node capture-harness.mjs ${cliArgs.join(' ')}\n${run.stdout}\n${run.stderr}`, 'utf8')
  if (!run.ok) {
    writeJson(join(attemptDir, 'capture-error.json'), { code: run.code, timedOut: run.timedOut, stdout: tail(run.stdout, 4000), stderr: tail(run.stderr, 4000) })
    throw new Error(`真机截图失败（${run.timedOut ? '超时' : `exit ${run.code}`}）：${tail(run.stderr || run.stdout, 2200)}\n日志：${join(attemptDir, 'capture.log')}`)
  }
  const shotPath = join(attemptDir, 'screenshot.png')
  const treePath = join(attemptDir, 'tree.json')
  const treeFixedPath = join(attemptDir, 'tree-fixed.json')
  if (!existsSync(shotPath) || !existsSync(treePath)) {
    throw new Error(`截图脚本结束但产物不完整：${attemptDir} 中缺少 screenshot.png 或 tree.json`)
  }
  const summaryPath = join(attemptDir, 'capture.json')
  const summary = existsSync(summaryPath) ? JSON.parse(readFileSync(summaryPath, 'utf8')) : {}
  const result = {
    taskId, round, attemptDir,
    screenshot: shotPath, tree: treePath,
    treeFixed: existsSync(treeFixedPath) ? treeFixedPath : null,
    ...summary,
    logPath: join(attemptDir, 'capture.log'),
    hint: '采集结束后应用已自动退出（设备回桌面）。要验证真实页面（App 正常入口）请启动 EntryAbility；多宽度回归请改 rawfile/capture.config.json 的 viewport 后再 capture。',
  }
  writeJson(join(attemptDir, 'result.json'), result)
  copyFileSync(shotPath, join(paths.capture, 'current.png'))
  copyFileSync(existsSync(treeFixedPath) ? treeFixedPath : treePath, join(paths.capture, 'current-tree.json'))
  ensureTask(taskId, args, { phase: 'captured', latestCaptureRound: round, latestScreenshot: shotPath }, exec, ctx)
  return result
}

async function figmaLayoutEval(args, exec, ctx) {
  const taskId = safeTaskId(String(args?.task_id || ''))
  const { paths, task } = ensureTask(taskId, args, {}, exec, ctx)
  const attempt = pickAttempt(paths, args?.round)
  const shot = join(attempt.dir, 'screenshot.png')
  const treeFixed = join(attempt.dir, 'tree-fixed.json')
  const tree = existsSync(treeFixed) ? treeFixed : join(attempt.dir, 'tree.json')
  if (!existsSync(shot) || !existsSync(tree)) throw new Error(`第 ${attempt.round} 轮截图产物缺失。`)
  const referenceMode = args?.reference_mode === 'react' ? 'react' : 'figma'
  let refShot, refTree
  if (referenceMode === 'react') {
    refShot = args?.react_screenshot ? resolve(String(args.react_screenshot)) : join(paths.react, 'preview.png')
    refTree = args?.react_layout_tree ? resolve(String(args.react_layout_tree)) : join(paths.react, 'layout-tree.json')
  } else {
    refShot = args?.figma_screenshot ? resolve(String(args.figma_screenshot)) : (task.previewPath || join(paths.figma, 'preview.png'))
    refTree = args?.figma_layout_tree ? resolve(String(args.figma_layout_tree)) : (task.metadataPath || join(paths.figma, 'figma_meta.json'))
  }
  if (!existsSync(refShot)) throw new Error(`参考截图不存在：${refShot}`)
  if (!existsSync(refTree)) throw new Error(`参考布局树不存在：${refTree}`)

  const outName = `round-${attempt.round}`
  const outDir = join(paths.eval, outName)
  mkdirSync(outDir, { recursive: true })
  const python = resolvePython(paths.workspaceRoot)
  const script = join(PLUGIN_ROOT, 'python/fidelity/scripts/run_fidelity_eval.py')
  const cliArgs = [
    script,
    '--mode', 'manual',
    '--figma-screenshot', refShot,
    '--figma-layout-tree', refTree,
    '--harmony-screenshot', shot,
    '--harmony-tree', tree,
    '--task-dir', paths.root,
    '--node-id', 'layout-eval',
    '--output-dir', `eval/${outName}`,
    '--reference-mode', referenceMode,
  ]
  const run = await runCmd(python, cliArgs, { cwd: PLUGIN_ROOT, timeoutMs: 300000, signal: exec.signal, maxBuffer: 4 * 1024 * 1024 })
  writeFileSync(join(outDir, 'run.log'), `$ ${python} ${cliArgs.join(' ')}\n${run.stdout}\n${run.stderr}`, 'utf8')
  if (!run.ok) {
    throw new Error(`还原度评测失败（${run.timedOut ? '超时' : `exit ${run.code}`}）：${tail(run.stderr || run.stdout, 2200)}\n日志：${join(outDir, 'run.log')}`)
  }
  const summaryPath = join(outDir, 'summary.json')
  if (!existsSync(summaryPath)) throw new Error(`评测结束但缺少 summary.json：${outDir}`)
  const summary = JSON.parse(readFileSync(summaryPath, 'utf8'))
  const threshold = Number(args?.threshold) > 0 ? Number(args.threshold) : 90
  const issues = []
  for (const [key, score] of Object.entries(summary.dims || {})) {
    if (typeof score === 'number' && score < 90) {
      issues.push({ type: 'dimension_below_90', dimension: key, score })
    }
  }
  if (issues.length === 0 && Number(summary.overall_score) < threshold) {
    issues.push({ type: 'overall_below_threshold', score: summary.overall_score, threshold })
  }
  const fidelity = {
    run_success: true,
    screenshot_success: true,
    overall: summary.overall_score,
    grade: summary.grade,
    dims: summary.dims,
    scale_x: summary.scale_x,
    scale_y: summary.scale_y,
    n_pairs: summary.n_pairs,
    issues,
    summaryPath,
    metricsPath: join(outDir, 'metrics.json'),
    reportPath: join(outDir, 'report.html'),
    diagnosticPath: join(outDir, 'diagnostic_report.md'),
    round: attempt.round,
    reference_mode: referenceMode,
    harmony_screenshot: shot,
    harmony_tree: tree,
  }
  const fidelityPath = join(outDir, 'fidelity-result.json')
  writeJson(fidelityPath, fidelity)
  ensureTask(taskId, args, {
    phase: 'evaluated',
    latestEvalRound: attempt.round,
    latestEval: { dir: outDir, summaryPath, fidelityPath, reportPath: fidelity.reportPath, overall: fidelity.overall, grade: fidelity.grade, dims: fidelity.dims },
  }, exec, ctx)
  return {
    taskId, round: attempt.round, overall: fidelity.overall, grade: fidelity.grade, dims: fidelity.dims,
    scale_x: fidelity.scale_x, scale_y: fidelity.scale_y, n_pairs: fidelity.n_pairs,
    issues, summaryPath, metricsPath: fidelity.metricsPath,
    diagnosticPath: fidelity.diagnosticPath, reportPath: fidelity.reportPath,
    next: '调用 figma_verify 得到 verdict；NEEDS_FIX 时阅读 diagnostic_report.md / metrics.json 修改 ArkUI 代码后重新 build → capture → layout_eval。',
  }
}

async function figmaVerify(args, exec, ctx) {
  const taskId = safeTaskId(String(args?.task_id || ''))
  const { paths } = ensureTask(taskId, args, {}, exec, ctx)
  let evalDir = ''
  if (args?.round !== undefined && args?.round !== null) {
    evalDir = join(paths.eval, `round-${Number(args.round)}`)
  } else {
    evalDir = latestEvalDir(paths)
  }
  if (!evalDir || !existsSync(evalDir)) throw new Error('还没有评测结果，请先调用 figma_layout_eval。')
  const fidelityPath = join(evalDir, 'fidelity-result.json')
  if (!existsSync(fidelityPath)) throw new Error(`评测结果缺失：${fidelityPath}`)
  const threshold = Number(args?.threshold) > 0 ? Number(args.threshold) : 90
  const outPath = join(evalDir, 'verify.json')
  const python = resolvePython(paths.workspaceRoot)
  const script = join(PLUGIN_ROOT, 'python/evaluate_fidelity.py')
  const run = await runCmd(
    python,
    [script, '--input', fidelityPath, '--output', outPath, '--threshold', String(threshold), '--score-field', 'overall'],
    { cwd: PLUGIN_ROOT, timeoutMs: 60000, signal: exec.signal },
  )
  if (!run.ok) throw new Error(`figma_verify 失败：${tail(run.stderr || run.stdout, 1500)}`)
  const verdict = JSON.parse(readFileSync(outPath, 'utf8'))
  const result = {
    taskId, round: Number(evalDir.split('-').pop()), threshold, verdict: verdict.verdict,
    score: verdict.score, verdictPath: outPath,
    fidelityPath, reportPath: join(evalDir, 'report.html'),
    next: verdict.verdict === 'PASSED'
      ? '已达标，可交付。'
      : '未达标：请阅读 diagnostic_report.md 与 metrics.json 定位视觉差异，修改 ArkUI 代码后重新 figma_arkui_build → figma_arkui_capture → figma_layout_eval → figma_verify。',
  }
  writeJson(join(evalDir, 'verify-result.json'), { ...verdict, threshold, taskId, round: result.round, at: nowIso() })
  ensureTask(taskId, args, { phase: verdict.verdict === 'PASSED' ? 'passed' : 'needs_fix', latestVerify: result }, exec, ctx)
  return result
}

async function figmaTaskStatus(args, exec, ctx) {
  const workspaceRoot = resolveWorkspace(args, exec, ctx)
  if (!args?.task_id) {
    const base = join(workspaceRoot, '.figma-arkui')
    const tasks = []
    if (existsSync(base)) {
      for (const e of readdirSync(base, { withFileTypes: true })) {
        if (!e.isDirectory()) continue
        const f = join(base, e.name, 'task.json')
        if (!existsSync(f)) continue
        try {
          const t = JSON.parse(readFileSync(f, 'utf8'))
          tasks.push({ taskId: t.taskId || e.name, phase: t.phase, figmaUrl: t.figmaUrl, updatedAt: t.updatedAt })
        } catch {}
      }
    }
    tasks.sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')))
    return { workspaceRoot, taskDirRoot: base, tasks }
  }
  const taskId = safeTaskId(String(args.task_id))
  const paths = taskPaths(workspaceRoot, taskId)
  if (!existsSync(paths.taskFile)) throw new Error(`任务不存在：${paths.taskFile}`)
  const task = readTaskFile(paths)
  const attempt = latestAttemptDir(paths)
  const evalDir = latestEvalDir(paths)
  return {
    taskId, task,
    artifacts: {
      hasPreview: existsSync(join(paths.figma, 'preview.png')),
      hasJsx: existsSync(join(paths.figma, 'tailwind.jsx')),
      hasProject: existsSync(paths.project),
      captureRound: attempt.round || 0,
      latestEval: evalDir ? {
        dir: evalDir,
        hasSummary: existsSync(join(evalDir, 'summary.json')),
        hasVerify: existsSync(join(evalDir, 'verify.json')),
      } : null,
    },
  }
}

async function figmaConfigure(args, exec, ctx) {
  const action = args?.action === 'set' || args?.action === 'clear' ? args.action : 'status'
  const creds = credentialsOf(ctx)
  if (action === 'clear') {
    if (typeof creds.unset !== 'function') throw new Error('当前凭据服务不支持清除令牌。')
    await creds.unset(TOKEN_REF)
    return { action: 'clear', token: await tokenStatus(ctx) }
  }
  if (action === 'status') {
    return { action: 'status', token: await tokenStatus(ctx), credentialRef: TOKEN_REF }
  }
  // Ask for a fresh token. If there is none yet, reuse the standard ensure flow.
  const existing = await creds.resolve(TOKEN_REF)
  if (!existing?.value) {
    await ensureToken(ctx, exec, true)
    return { action: 'set', saved: true, token: await tokenStatus(ctx), credentialRef: TOKEN_REF }
  }
  const userQuestions = ctx.get('userQuestions')
  if (!userQuestions || typeof userQuestions.ask !== 'function' || !exec?.agent) {
    throw new Error('当前环境无法弹出输入框；请设置环境变量 FIGMA_ACCESS_TOKEN 后重启 DSH。')
  }
  let answer
  try {
    answer = await userQuestions.ask({
      agent: exec.agent,
      signal: exec.signal,
      questions: [
        {
          id: 'figma_access_token',
          header: '更新 Figma 访问令牌',
          question: '请粘贴新的 Figma Personal Access Token（会直接保存到本机 DSH 凭据库，不会写入对话记录或回显）。',
          detail: '选择“取消”或跳过则保留当前令牌。',
          options: [{ label: '取消', description: '保留当前已保存的令牌。' }],
        },
      ],
    })
  } catch (error) {
    throw new Error(`无法弹出令牌输入：${error instanceof Error ? error.message : String(error)}`)
  }
  const picked = answer?.answers?.find((a) => a?.id === 'figma_access_token')
  const token = typeof picked?.custom === 'string' ? picked.custom.trim() : ''
  if (!token) {
    return { action: 'set', saved: false, token: await tokenStatus(ctx), credentialRef: TOKEN_REF }
  }
  if (/\s/.test(token)) throw new Error('Figma 访问令牌格式无效：不应包含空白字符。')
  await creds.set(TOKEN_REF, token)
  return { action: 'set', saved: true, token: await tokenStatus(ctx), credentialRef: TOKEN_REF }
}

async function figmaDoctor(args, exec, ctx) {
  const workspaceRoot = resolveWorkspace(args, exec, ctx)
  const token = await tokenStatus(ctx)
  const checks = {}
  const anchor = await runCmd('anchor-d2c-mcp', ['--version'], { timeoutMs: 15000 })
  checks.anchor = { available: anchor.ok, version: anchor.ok ? tail((anchor.stdout || anchor.stderr).trim(), 80) : null, error: anchor.ok ? undefined : tail(anchor.stderr || anchor.stdout, 300) }
  const dev = await runCmd('devecocli', ['--version'], { timeoutMs: 15000 })
  checks.devecocli = { available: dev.ok, output: tail((dev.stdout || dev.stderr).trim(), 120) }
  checks.node = { available: true, version: process.version }
  try {
    const python = resolvePython(workspaceRoot)
    checks.python = { available: true, executable: python }
  } catch (error) {
    checks.python = { available: false, error: error instanceof Error ? error.message : String(error) }
  }
  const hdc = doctorHdc()
  checks.hdc = { available: Boolean(hdc), path: hdc || null }
  checks.deveco = { available: existsSync(join(process.env.DEVECO_HOME || DEFAULT_DEVECO)), path: process.env.DEVECO_HOME || DEFAULT_DEVECO }
  const devices = await listDevices(ctx)
  checks.device = { online: devices.devices.length > 0, count: devices.devices.length, devices: devices.devices, ...(devices.ok ? {} : { error: devices.error }) }
  return {
    credentialRef: TOKEN_REF,
    token: { configured: token.configured, source: token.source, writable: token.writable },
    checks,
    workspaceRoot,
    readyToFetch: Boolean(token.configured && checks.anchor.available),
    readyToBuild: Boolean(checks.devecocli.available && checks.deveco.available),
    readyToCapture: Boolean(checks.devecocli.available && checks.python.available && checks.device.online),
    note: token.configured ? '令牌已配置（值不展示）。' : '令牌未配置：首次 figma_fetch 或 figma_configure action=set 会弹出输入框让用户提供。',
  }
}

function registerSkills(ctx) {
  for (const skill of SKILLS) {
    const dir = join(PLUGIN_ROOT, 'skills', skill.dir)
    const file = join(dir, 'SKILL.md')
    if (!existsSync(file)) continue
    const raw = readFileSync(file, 'utf8')
    ctx.effect(() => ctx.skills.register({
      name: skill.name,
      description: skill.description,
      whenToUse: skill.whenToUse,
      content: stripFrontmatter(raw),
      source: SOURCE,
      invocation: { modelInvocable: true, userInvocable: true },
      resourceBase: { kind: 'directory', path: dir },
    }))
  }
}

export function apply(ctx) {
  registerSkills(ctx)

  const tokenProp = {
    type: 'object',
    properties: {
      action: { type: 'string', enum: ['status', 'set', 'clear'], description: 'status 查看状态；set 弹窗让用户输入/更新令牌；clear 清除令牌' },
    },
    additionalProperties: false,
  }
  const withTask = {
    type: 'object',
    properties: { task_id: { type: 'string', description: '任务 ID（figma_fetch 返回）' }, workspace_root: { type: 'string', description: '工作区根目录，默认当前工作目录' } },
    required: ['task_id'],
    additionalProperties: false,
  }

  const tools = [
    tool(
      'figma_doctor',
      '检查 Figma→ArkUI 插件运行环境：Figma 令牌是否已配置（不展示值）、anchor-d2c-mcp、devecocli、Node、Python(numpy/Pillow)、DevEco/hdc 与在线真机设备。首次使用或工具失败时先调用它。',
      {
        type: 'object',
        properties: { workspace_root: { type: 'string' } },
        additionalProperties: false,
      },
      async (args, exec) => figmaDoctor(args || {}, exec, ctx),
    ),
    tool(
      'figma_configure',
      '管理本机 DSH 凭据库中的 Figma 访问令牌（FIGMA_ACCESS_TOKEN）。action=set 会通过界面提问让用户粘贴令牌并安全保存，令牌不会进入对话、日志或返回值；action=status 查看是否已配置；action=clear 清除。',
      tokenProp,
      async (args, exec) => figmaConfigure(args || {}, exec, ctx),
    ),
    tool(
      'figma_fetch',
      '抓取 Figma 设计稿：调用 anchor-d2c-mcp 下载 Tailwind/JSX 源码、2x 参考截图与节点元数据到 <cwd>/.figma-arkui/<taskId>/figma。若 FIGMA_ACCESS_TOKEN 未配置，会自动弹窗请用户首次提供并保存到本机凭据库。返回 task_id、jsxPath、previewPath、metadataPath 与画板尺寸。',
      {
        type: 'object',
        properties: {
          figma_url: { type: 'string', description: '带 node-id 的 Figma 设计稿链接（design/file 链接）' },
          task_id: { type: 'string', description: '可选：复用/指定任务 ID；省略则自动生成' },
          workspace_root: { type: 'string', description: '工作区根目录，默认当前工作目录' },
        },
        required: ['figma_url'],
        additionalProperties: false,
      },
      async (args, exec) => figmaFetch(args || {}, exec, ctx),
      { timeoutMs: 300000 },
    ),
    tool(
      'figma_harmony_scaffold',
      '准备 ArkUI 壳工程：克隆 Myapplication 模板到 <task>/harmony/Myapplication，并按 Figma 画板尺寸写入 capture.config.json（viewportWidthVp/HeightVp=画板宽高，density 默认 2，画布背景默认透明）。同时幂等注入真机运行补丁：EntryAbility 沉浸式全屏、CapturePage 采集后自动退出。可重复调用（已存在则复用并更新配置）。',
      {
        type: 'object',
        properties: {
          task_id: { type: 'string' },
          workspace_root: { type: 'string' },
          density: { type: 'number', description: '采集窗口 UI density，默认 2' },
          width_vp: { type: 'number', description: '覆盖画布宽度 vp（默认取 Figma 画板宽度）' },
          height_vp: { type: 'number', description: '覆盖画布高度 vp（默认取 Figma 画板高度）' },
          background_color: { type: 'string', description: '覆盖采集画布底色（默认 #00000000 透明；设计底色应由页面自己绘制）' },
        },
        required: ['task_id'],
        additionalProperties: false,
      },
      async (args, exec) => figmaScaffold(args || {}, exec, ctx),
      { timeoutMs: 300000 },
    ),
    tool(
      'figma_arkui_build',
      '在壳工程中执行 devecocli build（debug/release），返回 HAP 路径与构建日志。构建失败时返回编译输出尾部。',
      {
        type: 'object',
        properties: {
          task_id: { type: 'string' },
          workspace_root: { type: 'string' },
          mode: { type: 'string', enum: ['debug', 'release'], description: '默认 debug' },
          clean: { type: 'boolean', description: '构建前清理，默认 false' },
        },
        required: ['task_id'],
        additionalProperties: false,
      },
      async (args, exec) => figmaBuild(args || {}, exec, ctx),
      { timeoutMs: 650000 },
    ),
    tool(
      'figma_arkui_capture',
      '在真机上采集 ArkUI 页面：通过 CaptureAbility 按 capture.config.json 渲染 CaptureTarget 组件，拉取组件截图与 Inspector 组件树到 <task>/capture/attempts/<round>/（screenshot.png、tree.json、tree-fixed.json）。action=prepare 只检查配置与设备在线；action=run（默认）执行截图（内部构建 + 安装 + 启动 + 采集）。',
      {
        type: 'object',
        properties: {
          task_id: { type: 'string' },
          workspace_root: { type: 'string' },
          action: { type: 'string', enum: ['prepare', 'run'], description: '默认 run' },
          device: { type: 'string', description: '可选：hdc 设备 serial；省略用 devecocli/hdc 当前设备' },
          skip_build: { type: 'boolean', description: '跳过构建直接使用现有 HAP' },
          timeout_ms: { type: 'number', description: '采集超时，默认 600000' },
        },
        required: ['task_id'],
        additionalProperties: false,
      },
      async (args, exec) => figmaCapture(args || {}, exec, ctx),
      { timeoutMs: 660000 },
    ),
    tool(
      'figma_layout_eval',
      '对指定/最新一轮真机截图运行还原度评测（六维度结构评分 + 像素级视觉指标 + HTML/Markdown 诊断报告），默认用 Figma 2x 预览图与节点元数据作为参考（reference_mode=figma）；也可用 reference_mode=react 指向 React 预览截图与布局树。输出 round、overall、grade、dims、issues 与报告路径。',
      {
        type: 'object',
        properties: {
          task_id: { type: 'string' },
          workspace_root: { type: 'string' },
          round: { type: 'integer', description: '截图轮次；默认最新' },
          reference_mode: { type: 'string', enum: ['figma', 'react'], description: '默认 figma' },
          figma_screenshot: { type: 'string', description: '可选：覆盖 Figma 参考截图路径' },
          figma_layout_tree: { type: 'string', description: '可选：覆盖 Figma 布局树路径' },
          react_screenshot: { type: 'string', description: 'react 模式参考截图，默认 <task>/react/preview.png' },
          react_layout_tree: { type: 'string', description: 'react 模式参考布局树，默认 <task>/react/layout-tree.json' },
          threshold: { type: 'number', description: '生成 issues 的阈值，默认 90' },
        },
        required: ['task_id'],
        additionalProperties: false,
      },
      async (args, exec) => figmaLayoutEval(args || {}, exec, ctx),
      { timeoutMs: 320000 },
    ),
    tool(
      'figma_verify',
      '按阈值判定最新（或指定轮次）还原度评测结果：PASSED / NEEDS_FIX / BLOCKED / FAILED，并写入 verify.json。',
      {
        type: 'object',
        properties: {
          task_id: { type: 'string' },
          workspace_root: { type: 'string' },
          round: { type: 'integer' },
          threshold: { type: 'number', description: '通过阈值，默认 90' },
        },
        required: ['task_id'],
        additionalProperties: false,
      },
      async (args, exec) => figmaVerify(args || {}, exec, ctx),
      { timeoutMs: 70000 },
    ),
    tool(
      'figma_task_status',
      '查看任务状态：省略 task_id 列出工作区 .figma-arkui 下所有任务；带 task_id 返回 task.json 与产物存在性（预览、JSX、壳工程、截图轮次、最新评测/verify）。',
      {
        type: 'object',
        properties: {
          task_id: { type: 'string' },
          workspace_root: { type: 'string' },
        },
        additionalProperties: false,
      },
      async (args, exec) => figmaTaskStatus(args || {}, exec, ctx),
    ),
  ]

  for (const item of tools) {
    ctx.effect(() => ctx.tools.register(item))
  }

  // Register the preset through the host service so child plugin names resolve
  // against the running harness release instead of the profile node_modules.
  ctx.inject(['agentPresets'], (presetCtx) => {
    let dispose
    let disposed = false
    const warn = (error) => {
      const message = error instanceof Error ? error.message : String(error)
      presetCtx.logger?.warn?.(`figma-arkui preset: ${message}`)
    }
    try {
      presetCtx.effect(() => () => {
        disposed = true
        const unregister = dispose
        dispose = undefined
        unregister?.()
      })
      presetCtx.agentPresets.register(figmaPreset).then((unregister) => {
        if (disposed) unregister()
        else dispose = unregister
      }).catch(warn)
    } catch (error) {
      warn(error)
    }
  })
}
