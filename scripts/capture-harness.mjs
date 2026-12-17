#!/usr/bin/env node

import { spawnSync } from 'node:child_process';
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, extname, join, resolve } from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

const SCRIPT_PROJECT_ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));
let projectRoot = SCRIPT_PROJECT_ROOT;
const configPath = () => join(
  projectRoot,
  'entry',
  'src',
  'main',
  'resources',
  'rawfile',
  'capture.config.json'
);
const BUNDLE_NAME = 'com.example.myapplication';
const MODULE_NAME = 'entry';
const CAPTURE_ABILITY_NAME = 'CaptureAbility';
const USER_ID = 100;
const CAPTURE_TIMEOUT_MS = 90_000;
const REMOTE_IMAGE_FILE_NAME = 'capture.png';
const REMOTE_TREE_FILE_NAME = 'component-tree.json';
const REMOTE_RESULT_FILE_NAME = 'capture-result.json';
const hapOutputDir = () => join(projectRoot, 'entry', 'build', 'default', 'outputs', 'default');

// DevEco Studio 工具路径（支持环境变量覆盖）
const DEVECO_STUDIO_PATH = process.env.DEVECO_STUDIO_PATH ||
  (process.platform === 'win32'
    ? 'D:\\Program Files\\Huawei\\DevEco Studio'
    : '/Applications/DevEco-Studio.app/Contents');
const NODE_EXE = process.platform === 'win32'
  ? join(DEVECO_STUDIO_PATH, 'tools', 'node', 'node.exe')
  : join(DEVECO_STUDIO_PATH, 'tools', 'node', 'bin', 'node');
const HVIGORW_JS = join(DEVECO_STUDIO_PATH, 'tools', 'hvigor', 'bin', 'hvigorw.js');

function usage() {
  process.stdout.write(
    `用法：node capture-harness.mjs --project <dir> [--device <serial>] [--output-dir <dir>] [--skip-build]\n\n` +
    `截图参数：entry/src/main/resources/rawfile/capture.config.json\n` +
    `环境变量：\n` +
    `  HDC                hdc 路径（可选，自动探测）\n` +
    `  DEVECO_STUDIO_PATH DevEco Studio 安装路径（默认: D:\\Program Files\\Huawei\\DevEco Studio）\n` +
    `  DEVECO_SDK_HOME    SDK 路径（可选，默认从 DEVECO_STUDIO_PATH 推导）\n`
  );
}

function findHap() {
  const dir = hapOutputDir();
  if (!existsSync(dir)) {
    return '';
  }
  const haps = readdirSync(dir)
    .filter((name) => name.endsWith('.hap'))
    .map((name) => join(dir, name));
  if (haps.length === 0) {
    return '';
  }
  const signed = haps.filter((p) => /signed/i.test(p) && !/unsigned/i.test(p));
  const pool = signed.length > 0 ? signed : haps;
  pool.sort((a, b) => statSync(b).mtimeMs - statSync(a).mtimeMs);
  return pool[0];
}

function parseCliArgs(argv) {
  const result = { project: '', device: '', outputDir: '', skipBuild: false };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') {
      usage();
      process.exit(0);
    } else if (arg === '--project') {
      result.project = argv[++i] || '';
    } else if (arg === '--device') {
      result.device = argv[++i] || '';
    } else if (arg === '--output-dir') {
      result.outputDir = argv[++i] || '';
    } else if (arg === '--skip-build') {
      result.skipBuild = true;
    } else {
      throw new Error(`未知参数：${arg}`);
    }
  }
  if (!result.project) {
    throw new Error('缺少 --project <Myapplication 工程目录>');
  }
  projectRoot = resolve(result.project);
  return result;
}

function readCaptureConfig() {
  if (!existsSync(configPath())) {
    throw new Error(`截图配置不存在：${configPath()}`);
  }
  const config = JSON.parse(readFileSync(configPath(), 'utf8'));
  if (!Number.isFinite(config.viewportWidthVp) || config.viewportWidthVp <= 0) {
    throw new Error('viewportWidthVp 必须大于 0');
  }
  if (!Number.isFinite(config.viewportHeightVp) || config.viewportHeightVp <= 0) {
    throw new Error('viewportHeightVp 必须大于 0');
  }
  if (!Number.isFinite(config.density) || config.density <= 0) {
    throw new Error('density 必须大于 0');
  }
  if (typeof config.backgroundColor !== 'string' || config.backgroundColor.length === 0) {
    throw new Error('backgroundColor 必须是非空字符串');
  }
  if (!Number.isInteger(config.settleTimeMs) || config.settleTimeMs < 0) {
    throw new Error('settleTimeMs 必须是非负整数');
  }
  if (typeof config.output !== 'string' || config.output.length === 0) {
    throw new Error('output 必须是非空字符串');
  }
  if (typeof config.treeOutput !== 'string' || config.treeOutput.length === 0) {
    throw new Error('treeOutput 必须是非空字符串');
  }

  const rawWidthPx = config.viewportWidthVp * config.density;
  const rawHeightPx = config.viewportHeightVp * config.density;
  if (Math.abs(rawWidthPx - Math.round(rawWidthPx)) > 0.000001 ||
    Math.abs(rawHeightPx - Math.round(rawHeightPx)) > 0.000001) {
    throw new Error('vp 尺寸乘以 density 后必须得到整数像素');
  }

  const outputPath = resolve(projectRoot, config.output);
  if (extname(outputPath).toLowerCase() !== '.png') {
    throw new Error('output 必须指向 .png 文件');
  }
  const treeOutputPath = resolve(projectRoot, config.treeOutput);
  if (extname(treeOutputPath).toLowerCase() !== '.json') {
    throw new Error('treeOutput 必须指向 .json 文件');
  }
  if (treeOutputPath === outputPath) {
    throw new Error('output 和 treeOutput 不能指向同一文件');
  }

  return {
    ...config,
    expectedWidthPx: Math.round(rawWidthPx),
    expectedHeightPx: Math.round(rawHeightPx),
    outputPath,
    treeOutputPath
  };
}

function findHdc() {
  // 1. Explicit HDC env var (highest priority)
  if (process.env.HDC && existsSync(process.env.HDC)) {
    return process.env.HDC;
  }

  // 2. DevEco Studio SDK path (reuse DEVECO_STUDIO_PATH)
  const sdkCandidate = process.platform === 'win32'
    ? join(DEVECO_STUDIO_PATH, 'sdk', 'default', 'openharmony', 'toolchains', 'hdc.exe')
    : join(DEVECO_STUDIO_PATH, 'sdk', 'default', 'openharmony', 'toolchains', 'hdc');
  if (existsSync(sdkCandidate)) {
    return sdkCandidate;
  }

  // 3. PATH lookup via where/which
  const locator = process.platform === 'win32' ? 'where.exe' : 'which';
  const located = spawnSync(locator, ['hdc'], {
    encoding: 'utf8',
    stdio: 'pipe'
  });
  if (located.status === 0) {
    const firstMatch = located.stdout.split(/\r?\n/).find((line) => line.trim().length > 0);
    if (firstMatch) {
      return firstMatch.trim();
    }
  }
  throw new Error('找不到 hdc；请将 hdc 加入 PATH 或设置 HDC 环境变量');
}

function run(command, args, options = {}) {
  if (!options.quiet) {
    process.stdout.write(`> ${command} ${args.join(' ')}\n`);
  }
  // hdc paths may contain spaces (e.g. "D:\Program Files\..."), so default
  // to shell:false to avoid cmd.exe splitting on unquoted spaces. devecocli
  // is installed as a .cmd shim by npm and requires shell:true on Windows
  // (Node.js v24+ blocks .cmd execution under shell:false via CVE-2024-27980).
  const result = spawnSync(command, args, {
    cwd: projectRoot,
    encoding: 'utf8',
    stdio: options.capture ? 'pipe' : 'inherit',
    timeout: options.timeoutMs,
    shell: options.shell ?? false
  });
  if (result.error && !options.allowFailure) {
    throw new Error(`无法执行 ${command}：${result.error.message}`);
  }
  if (result.status !== 0 && !options.allowFailure) {
    const details = options.capture ? `\n${result.stdout ?? ''}${result.stderr ?? ''}` : '';
    throw new Error(`命令执行失败（${result.status}）：${command}${details}`);
  }
  return result;
}

function readPngSize(filePath) {
  const data = readFileSync(filePath);
  const pngSignature = '89504e470d0a1a0a';
  if (data.length < 24 || data.subarray(0, 8).toString('hex') !== pngSignature) {
    throw new Error(`不是有效 PNG：${filePath}`);
  }
  return {
    width: data.readUInt32BE(16),
    height: data.readUInt32BE(20)
  };
}

function sleep(milliseconds) {
  return new Promise((resolvePromise) => setTimeout(resolvePromise, milliseconds));
}

function inspectorTreeContainsId(value, id) {
  if (Array.isArray(value)) {
    return value.some((item) => inspectorTreeContainsId(item, id));
  }
  if (value === null || typeof value !== 'object') {
    return false;
  }
  if (value.$attrs && typeof value.$attrs === 'object' && value.$attrs.id === id) {
    return true;
  }
  return Object.values(value).some((item) => inspectorTreeContainsId(item, id));
}

function unlockScreen(hdc, device) {
  /** Wake the device screen and swipe up to dismiss the lock.
   *
   * DevEco emulator cold-boots with the screen locked in developer mode.
   * Without this, CaptureAbility launch fails with error 10106102
   * ("device screen is locked, unlock screen failed") and the 90s
   * screenshot poll becomes a pure timeout waste.
   */
  // 1. Wake the screen
  run(hdc, ['-t', device, 'shell', 'power-shell', 'wakeup'], {
    allowFailure: true, quiet: true, capture: true, timeoutMs: 8_000
  });
  // 2. Override screen-off timeout to keep screen on during capture
  run(hdc, ['-t', device, 'shell', 'power-shell', 'timeout', '-o', '600000'], {
    allowFailure: true, quiet: true, capture: true, timeoutMs: 8_000
  });
  // 3. Swipe up to unlock (generic coordinates covering 1080-1440 wide phones)
  run(hdc, ['-t', device, 'shell', 'uinput', '-T', '-m', '540', '2400', '540', '400', '200'], {
    allowFailure: true, quiet: true, capture: true, timeoutMs: 8_000
  });
  // Brief settle for the unlock animation
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  return sleep(1500);
}


async function pullCapture(config, hdc, remoteDirectory) {
  const remoteResult = `${remoteDirectory}/${REMOTE_RESULT_FILE_NAME}`;
  const remoteImage = `${remoteDirectory}/${REMOTE_IMAGE_FILE_NAME}`;
  const remoteTree = `${remoteDirectory}/${REMOTE_TREE_FILE_NAME}`;
  const remoteStageDirectory = `/data/local/tmp/arkui-capture-shell-${BUNDLE_NAME}`;
  const deadline = Date.now() + CAPTURE_TIMEOUT_MS;
  let resultReady = false;

  while (Date.now() < deadline) {
    const probe = run(hdc, [
      'shell',
      `if test -f ${remoteResult}; then echo CAPTURE_READY; fi`
    ], {
      allowFailure: true,
      capture: true,
      quiet: true,
      timeoutMs: 5_000
    });
    if (probe.status === 0 && probe.stdout.includes('CAPTURE_READY')) {
      resultReady = true;
      break;
    }
    await sleep(250);
  }
  if (!resultReady) {
    throw new Error(`等待截图超时（${CAPTURE_TIMEOUT_MS / 1000} 秒）`);
  }

  const transferDirectory = mkdtempSync(join(tmpdir(), 'arkui-capture-'));
  try {
    const localResult = join(transferDirectory, REMOTE_RESULT_FILE_NAME);
    run(hdc, ['shell', 'rm', '-rf', remoteStageDirectory], {
      allowFailure: true,
      quiet: true
    });
    run(hdc, ['shell', 'mkdir', '-p', remoteStageDirectory]);
    run(hdc, ['shell', 'cp', remoteResult, `${remoteStageDirectory}/${REMOTE_RESULT_FILE_NAME}`]);
    run(hdc, [
      'file',
      'recv',
      `${remoteStageDirectory}/${REMOTE_RESULT_FILE_NAME}`,
      localResult
    ]);

    const result = JSON.parse(readFileSync(localResult, 'utf8'));
    if (result.status !== 'success') {
      throw new Error(`截图失败：${result.errorMessage ?? '未知错误'}`);
    }
    if (result.fileName !== REMOTE_IMAGE_FILE_NAME ||
      result.treeFileName !== REMOTE_TREE_FILE_NAME) {
      throw new Error('设备返回的采集文件协议不匹配');
    }
    if (typeof result.rootId !== 'string' || result.rootId.length === 0 ||
      !Number.isInteger(result.rootUniqueId)) {
      throw new Error('设备返回的采集根节点信息无效');
    }

    run(hdc, ['shell', 'cp', remoteImage, `${remoteStageDirectory}/${REMOTE_IMAGE_FILE_NAME}`]);
    run(hdc, [
      'file',
      'recv',
      `${remoteStageDirectory}/${REMOTE_IMAGE_FILE_NAME}`,
      config.outputPath
    ]);
    run(hdc, ['shell', 'cp', remoteTree, `${remoteStageDirectory}/${REMOTE_TREE_FILE_NAME}`]);
    run(hdc, [
      'file',
      'recv',
      `${remoteStageDirectory}/${REMOTE_TREE_FILE_NAME}`,
      config.treeOutputPath
    ]);

    const size = readPngSize(config.outputPath);
    if (size.width !== config.expectedWidthPx || size.height !== config.expectedHeightPx) {
      process.stderr.write(
        `Warning: PNG 尺寸与配置不一致：` +
        `expected=${config.expectedWidthPx}x${config.expectedHeightPx}, ` +
        `actual=${size.width}x${size.height}\n`
      );
    }
    if (size.width !== result.outputWidthPx || size.height !== result.outputHeightPx) {
      process.stderr.write(
        `Warning: 设备结果与本地 PNG 尺寸不一致：` +
        `result=${result.outputWidthPx}x${result.outputHeightPx}, ` +
        `PNG=${size.width}x${size.height}\n`
      );
    }

    let inspectorTree;
    try {
      inspectorTree = JSON.parse(readFileSync(config.treeOutputPath, 'utf8'));
    } catch (error) {
      throw new Error(`组件树不是有效 JSON：${error.message}`);
    }
    if (!inspectorTreeContainsId(inspectorTree, result.rootId)) {
      throw new Error(`组件树不包含采集根节点：${result.rootId}`);
    }

    // 修正根节点 bounds：Inspector API 返回的 root width/height 是屏幕物理像素
    // （如 1320×2856），而子节点 $rect 是 capture-root 组件区域（如 [0,0][786,1704]）。
    // 用第一个子节点的 $rect 覆盖 root 的 width/height，另存为 fixed 版本，
    // 使全树统一为组件坐标系，与截图对齐。
    const fixedTree = JSON.parse(JSON.stringify(inspectorTree));
    const firstChild = (fixedTree.$children || [])[0];
    if (firstChild && firstChild.$rect) {
      const m = firstChild.$rect.match(/\[([\d.]+),\s*([\d.]+)\],\[([\d.]+),\s*([\d.]+)\]/);
      if (m) {
        fixedTree.width = m[3];
        fixedTree.height = m[4];
      }
    }
    const fixedPath = config.treeOutputPath.replace(/\.json$/, '-fixed.json');
    writeFileSync(fixedPath, JSON.stringify(fixedTree, null, 2), 'utf8');

    process.stdout.write(
      `✓ ${size.width}x${size.height}px，density=${config.density}，` +
      `root=${result.rootId}#${result.rootUniqueId}\n`
    );
    process.stdout.write(`截图：${config.outputPath}\n`);
    process.stdout.write(`组件树：${config.treeOutputPath}\n`);
    process.stdout.write(`修正布局树：${fixedPath}\n`);
  } finally {
    rmSync(transferDirectory, { recursive: true, force: true });
    run(hdc, ['shell', 'rm', '-rf', remoteStageDirectory], {
      allowFailure: true,
      quiet: true
    });
  }
}

async function main() {
  const cli = parseCliArgs(process.argv.slice(2));

  const config = readCaptureConfig();
  const hdc = findHdc();
  const remoteDirectory =
    `/data/app/el2/${USER_ID}/base/${BUNDLE_NAME}/haps/${MODULE_NAME}/files/capture-output`;

  process.stdout.write(
    `截图配置：${config.viewportWidthVp}x${config.viewportHeightVp}vp，` +
    `density=${config.density}，输出=${config.expectedWidthPx}x${config.expectedHeightPx}px\n`
  );

  mkdirSync(dirname(config.outputPath), { recursive: true });
  mkdirSync(dirname(config.treeOutputPath), { recursive: true });
  rmSync(config.outputPath, { force: true });
  rmSync(config.treeOutputPath, { force: true });
  run(hdc, ['shell', 'rm', '-rf', remoteDirectory], {
    allowFailure: true,
    quiet: true
  });

  // Auto-detect online device and unlock screen before launching the ability.
  // DevEco emulator cold-boots with screen locked; CaptureAbility launch
  // fails with 10106102 if the screen is locked.
  const targetList = run(hdc, ['list', 'targets'], {
    allowFailure: true, capture: true, quiet: true, timeoutMs: 5_000
  });
  const targetLines = (targetList.stdout || '').split(/\r?\n/).map((l) => l.trim()).filter((l) => l && l !== '[Empty]');
  const device = cli.device || targetLines[0] || '';
  if (device) {
    process.stdout.write(`Selected device: ${device}\n`);
    await unlockScreen(hdc, device);
  } else {
    throw new Error('未检测到在线设备，请连接设备后再试');
  }

  // 1. 通过 devecocli 构建（沿用工程的签名配置）；或显式跳过使用现有产物。
  if (!cli.skipBuild) {
    process.stdout.write('构建 HAP（devecocli build）...\n');
    const buildArgs = ['build', '--product', 'default', '--build-mode', 'debug'];
    process.stdout.write(`> devecocli ${buildArgs.join(' ')}\n`);
    const buildResult = spawnSync('devecocli', buildArgs, {
      cwd: projectRoot,
      encoding: 'utf8',
      shell: false,
      env: { ...process.env },
      timeout: 10 * 60 * 1000
    });
    if (buildResult.stdout) {
      process.stdout.write(buildResult.stdout);
    }
    if (buildResult.stderr) {
      process.stderr.write(buildResult.stderr);
    }
    if (buildResult.error) {
      throw new Error(`构建失败：${buildResult.error.message}`);
    }
    if (buildResult.status !== 0) {
      throw new Error(`构建失败（exit ${buildResult.status}）`);
    }
  }
  const hapPath = findHap();
  if (!hapPath) {
    throw new Error(`构建产物不存在：${hapOutputDir()} 下没有 .hap 文件`);
  }

  // 2. 安装 HAP 到设备（-r 覆盖安装，避免已安装时失败）
  process.stdout.write(`安装 HAP 到设备 ${device}：${hapPath}\n`);
  run(hdc, ['-t', device, 'install', '-r', hapPath]);

  // 3. 启动 CaptureAbility
  process.stdout.write(`启动 ${CAPTURE_ABILITY_NAME}...\n`);
  run(hdc, ['-t', device, 'shell', 'aa', 'start',
    '-b', BUNDLE_NAME,
    '-a', CAPTURE_ABILITY_NAME
  ]);

  await pullCapture(config, hdc, remoteDirectory);

  // 4. 采集结束后退出应用。CapturePage 是固定画幅的采集壳，若残留在前台，
  // 用户看到的是“390 宽的小画布”而不是铺满屏幕的真实页面。
  // （模板 CapturePage 已会在采集成功后 terminateSelf；这里再兜底 force-stop。）
  run(hdc, ['-t', device, 'shell', 'aa', 'force-stop', BUNDLE_NAME], {
    allowFailure: true,
    quiet: true
  });
  process.stdout.write('采集完成，已退出应用；要查看真实页面请启动 EntryAbility。\n');

  if (cli.outputDir) {
    const outDir = resolve(cli.outputDir);
    mkdirSync(outDir, { recursive: true });
    const fixedTreePath = config.treeOutputPath.replace(/\.json$/, '-fixed.json');
    copyFileSync(config.outputPath, join(outDir, 'screenshot.png'));
    copyFileSync(config.treeOutputPath, join(outDir, 'tree.json'));
    if (existsSync(fixedTreePath)) {
      copyFileSync(fixedTreePath, join(outDir, 'tree-fixed.json'));
    }
    const summary = {
      screenshot: join(outDir, 'screenshot.png'),
      tree: join(outDir, 'tree.json'),
      treeFixed: existsSync(join(outDir, 'tree-fixed.json')) ? join(outDir, 'tree-fixed.json') : null,
      widthPx: config.expectedWidthPx,
      heightPx: config.expectedHeightPx,
      viewportWidthVp: config.viewportWidthVp,
      viewportHeightVp: config.viewportHeightVp,
      density: config.density,
      device
    };
    writeFileSync(join(outDir, 'capture.json'), JSON.stringify(summary, null, 2), 'utf8');
  }
  process.exit(0);
}

main().catch((error) => {
  process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
  process.exit(1);
});
