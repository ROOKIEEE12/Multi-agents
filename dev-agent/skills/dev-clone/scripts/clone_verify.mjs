#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import { chromium } from 'playwright';
import pixelmatch from 'pixelmatch';
import { PNG } from 'pngjs';
import {
  assertPublicDnsResolution,
  installSafeNetworkGuard,
  validateTargetUrl,
} from './clone_security.mjs';
import {
  VIEWPORTS,
  captureSharedVisualState,
  hydrateByScrolling,
  visitScrollSteps,
} from './clone_dom_probe.mjs';

function parseArgs(argv) {
  const args = {
    refDir: null,
    cloneUrl: null,
    out: './clone-verify',
    maxMismatch: 0.02,
    timeout: 30000,
  };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--ref-dir' && argv[i + 1]) {
      args.refDir = argv[++i];
    } else if (a === '--clone-url' && argv[i + 1]) {
      args.cloneUrl = argv[++i];
    } else if (a === '--out' && argv[i + 1]) {
      args.out = argv[++i];
    } else if (a === '--max-mismatch' && argv[i + 1]) {
      args.maxMismatch = Math.min(1, Math.max(0, Number(argv[++i]) || 0.02));
    } else if (a === '--timeout' && argv[i + 1]) {
      args.timeout = Math.max(5000, Number(argv[++i]) || 30000);
    }
  }
  return args;
}

function cropRgba(pngObj, targetW, targetH) {
  if (pngObj.width === targetW && pngObj.height === targetH) {
    return pngObj.data;
  }
  const out = Buffer.alloc(targetW * targetH * 4);
  for (let y = 0; y < targetH; y++) {
    const srcStart = y * pngObj.width * 4;
    const dstStart = y * targetW * 4;
    pngObj.data.copy(out, dstStart, srcStart, srcStart + targetW * 4);
  }
  return out;
}

function comparePngFiles(refPath, clonePath, diffOutPath) {
  const img1 = PNG.sync.read(fs.readFileSync(refPath));
  const img2 = PNG.sync.read(fs.readFileSync(clonePath));

  const w = Math.min(img1.width, img2.width);
  const h = Math.min(img1.height, img2.height);
  const diff = new PNG({ width: w, height: h });

  const buf1 = cropRgba(img1, w, h);
  const buf2 = cropRgba(img2, w, h);

  const mismatchedPixels = pixelmatch(buf1, buf2, diff.data, w, h, {
    threshold: 0.1,
    includeAA: false,
  });

  fs.mkdirSync(path.dirname(diffOutPath), { recursive: true });
  fs.writeFileSync(diffOutPath, PNG.sync.write(diff));

  const totalPixels = Math.max(1, w * h);
  const sizeMismatch =
    img1.width !== img2.width || img1.height !== img2.height
      ? { ref: [img1.width, img1.height], clone: [img2.width, img2.height] }
      : null;

  return {
    width: w,
    height: h,
    mismatchedPixels,
    mismatchRatio: Number((mismatchedPixels / totalPixels).toFixed(5)),
    sizeMismatch,
    diffPath: diffOutPath,
  };
}

function diffSharedVisualStates(refState, cloneState) {
  const issues = [];
  if (!refState || !cloneState) return issues;

  if (cloneState.overflowX) {
    issues.push({
      type: 'HORIZONTAL_OVERFLOW',
      viewport: cloneState.label,
      scrollWidth: cloneState.scrollWidth,
      innerWidth: cloneState.innerWidth,
    });
  }

  if (cloneState.brokenImages && cloneState.brokenImages.length > 0) {
    issues.push({
      type: 'BROKEN_IMAGES',
      viewport: cloneState.label,
      count: cloneState.brokenImages.length,
      samples: cloneState.brokenImages.slice(0, 5),
    });
  }

  const unloadedFonts = (cloneState.fontStatuses || []).filter((f) => f.status !== 'loaded');
  if (unloadedFonts.length > 0) {
    issues.push({
      type: 'UNLOADED_FONTS',
      viewport: cloneState.label,
      fonts: unloadedFonts.slice(0, 8),
    });
  }

  // Match nodes by normalized text first, then tag+index fallback
  const cloneByText = new Map();
  for (const n of cloneState.nodes || []) {
    if (n.text) {
      const k = `${n.tag}::${n.text}`;
      if (!cloneByText.has(k)) cloneByText.set(k, n);
    }
  }

  const geometryDrifts = [];
  for (const rNode of (refState.nodes || []).slice(0, 80)) {
    if (!rNode.text) continue;
    const cNode = cloneByText.get(`${rNode.tag}::${rNode.text}`);
    if (!cNode) continue;

    const dx = Math.abs(rNode.rect.x - cNode.rect.x);
    const dy = Math.abs(rNode.rect.y - cNode.rect.y);
    const dw = Math.abs(rNode.rect.w - cNode.rect.w);
    const dh = Math.abs(rNode.rect.h - cNode.rect.h);
    const fontDiff = rNode.style.fontSize !== cNode.style.fontSize || rNode.style.fontWeight !== cNode.style.fontWeight;
    const colorDiff = rNode.style.color !== cNode.style.color;

    if (dx > 12 || dy > 16 || dw > 20 || dh > 20 || fontDiff || colorDiff) {
      geometryDrifts.push({
        key: rNode.key,
        text: rNode.text.slice(0, 40),
        deltaPx: { dx, dy, dw, dh },
        fontMismatch: fontDiff
          ? { ref: `${rNode.style.fontSize}/${rNode.style.fontWeight}`, clone: `${cNode.style.fontSize}/${cNode.style.fontWeight}` }
          : null,
        colorMismatch: colorDiff ? { ref: rNode.style.color, clone: cNode.style.color } : null,
      });
    }
  }

  if (geometryDrifts.length > 0) {
    issues.push({
      type: 'SHARED_VS_DRIFT',
      viewport: cloneState.label,
      count: geometryDrifts.length,
      samples: geometryDrifts.slice(0, 12),
    });
  }

  return issues;
}

async function main() {
  const args = parseArgs(process.argv);
  if (!args.refDir || !args.cloneUrl) {
    console.error('Usage: node clone_verify.mjs --ref-dir <dir> --clone-url <http://localhost:PORT> --out <dir>');
    process.exit(1);
  }

  const urlCheck = validateTargetUrl(args.cloneUrl, { allowLocalTest: true });
  if (!urlCheck.ok) {
    console.error(JSON.stringify({ ok: false, error: urlCheck.reason }));
    process.exit(2);
  }
  await assertPublicDnsResolution(urlCheck.parsed, { allowLocalTest: true });

  const refDir = path.resolve(args.refDir);
  const outDir = path.resolve(args.out);
  const cloneShotsDir = path.join(outDir, 'clone_screenshots');
  const diffsDir = path.join(outDir, 'diffs');
  fs.mkdirSync(cloneShotsDir, { recursive: true });
  fs.mkdirSync(diffsDir, { recursive: true });

  const refSharedPath = path.join(refDir, 'shared-vs-target.json');
  const refShared = fs.existsSync(refSharedPath)
    ? JSON.parse(fs.readFileSync(refSharedPath, 'utf-8'))
    : null;
  const scrollSteps = refShared?.scrollSteps || [0, 25, 50, 75, 100];

  const browser = await chromium.launch({ headless: true });
  const consoleErrors = [];
  const comparisons = [];

  try {
    const context = await browser.newContext({ viewport: VIEWPORTS.desktop });
    await installSafeNetworkGuard(context, {
      allowLocalTest: true,
      timeoutMs: args.timeout,
    });
    const page = await context.newPage();
    page.setDefaultTimeout(args.timeout);

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => {
      consoleErrors.push(err?.message || String(err));
    });

    await page.goto(args.cloneUrl, { waitUntil: 'networkidle', timeout: args.timeout });
    await hydrateByScrolling(page);

    await visitScrollSteps(page, scrollSteps, async (pct) => {
      const refShot = path.join(refDir, 'screenshots', `desktop_scroll_${pct}.png`);
      if (!fs.existsSync(refShot)) return;
      const cloneShot = path.join(cloneShotsDir, `desktop_scroll_${pct}.png`);
      const diffShot = path.join(diffsDir, `diff_desktop_scroll_${pct}.png`);
      await page.screenshot({ path: cloneShot, fullPage: false });
      const cmp = comparePngFiles(refShot, cloneShot, diffShot);
      comparisons.push({ name: `desktop_scroll_${pct}`, ...cmp });
    });

    const cloneSharedDesktop = await captureSharedVisualState(page, 'desktop');

    // Mobile verification
    await page.setViewportSize(VIEWPORTS.mobile);
    await page.waitForTimeout(350);
    await hydrateByScrolling(page);
    const refMobileShot = path.join(refDir, 'screenshots', 'mobile_scroll_0.png');
    if (fs.existsSync(refMobileShot)) {
      const cloneMobileShot = path.join(cloneShotsDir, 'mobile_scroll_0.png');
      const diffMobileShot = path.join(diffsDir, 'diff_mobile_scroll_0.png');
      await page.screenshot({ path: cloneMobileShot, fullPage: false });
      const cmp = comparePngFiles(refMobileShot, cloneMobileShot, diffMobileShot);
      comparisons.push({ name: 'mobile_scroll_0', ...cmp });
    }
    const cloneSharedMobile = await captureSharedVisualState(page, 'mobile');

    const desktopIssues = diffSharedVisualStates(refShared?.viewports?.desktop, cloneSharedDesktop);
    const mobileIssues = diffSharedVisualStates(refShared?.viewports?.mobile, cloneSharedMobile);
    const allIssues = [...desktopIssues, ...mobileIssues];

    const maxObservedMismatch = comparisons.reduce((m, c) => Math.max(m, c.mismatchRatio), 0);
    const hasHardFailIssue = allIssues.some(
      (i) => i.type === 'HORIZONTAL_OVERFLOW' || i.type === 'BROKEN_IMAGES'
    );
    const passed =
      comparisons.length > 0 &&
      maxObservedMismatch <= args.maxMismatch &&
      !hasHardFailIssue &&
      consoleErrors.length === 0;

    const report = {
      ok: true,
      passed,
      maxMismatchThreshold: args.maxMismatch,
      maxObservedMismatch,
      consoleErrorCount: consoleErrors.length,
      consoleErrors: consoleErrors.slice(0, 20),
      comparisons,
      sharedVsIssues: allIssues,
    };

    fs.writeFileSync(path.join(outDir, 'verify-report.json'), JSON.stringify(report, null, 2));
    console.log(JSON.stringify(report, null, 2));
    process.exit(passed ? 0 : 4);
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  console.error(JSON.stringify({ ok: false, error: err?.message || String(err) }));
  process.exit(1);
});
