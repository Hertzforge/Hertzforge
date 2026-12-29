// Scripted walkthrough of the shell, recorded to an H.264 MP4.
//
// Drives the running stack (scripts/dev.sh) through the browser HERTZFORGE_CHROME names, else the
// installed Chrome, captures every painted frame over the DevTools screencast, and lets ffmpeg lay
// the frames out on their real timestamps. Captions and a pointer are drawn into the page so they land in the frames.
//
//   node record.mjs [output.mp4] [--url http://127.0.0.1:5191/] [--examples <folder>]
//
// The example projects it opens (the plate random run, the frame-wing models and the RC plate) come from
// `python scripts/make_examples.py <folder>`; the folder defaults to out/examples.
// The test ids it drives are the shell's own (`data-testid`), so layout changes do not break it.

import { chromium } from 'playwright-core';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
const urlFlag = args.indexOf('--url');
const BASE = urlFlag >= 0 ? args[urlFlag + 1] : 'http://127.0.0.1:5191/';
const examplesFlag = args.indexOf('--examples');
const EXAMPLES = path.resolve(examplesFlag >= 0 ? args[examplesFlag + 1] : 'out/examples');
const OUT = path.resolve(args.find((a, i) => !a.startsWith('--') && args[i - 1] !== '--url' && args[i - 1] !== '--examples') ?? 'out/demo.mp4');
const FRAMES = path.resolve('out/frames');
const W = 1280, H = 720, SCALE = 1.5; // 1920 x 1080 frames

fs.rmSync(FRAMES, { recursive: true, force: true });
fs.mkdirSync(FRAMES, { recursive: true });
fs.mkdirSync(path.dirname(OUT), { recursive: true });

// the browser HERTZFORGE_CHROME names, else the installed Chrome
const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: true, args: ['--enable-gpu', '--ignore-gpu-blocklist'] });
const frames = [];
// A step that fails leaves no browser behind.
try {
const context = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: SCALE });
const page = await context.newPage();
const tid = (id) => page.locator(`[data-testid="${id}"]`).first();
const pause = (ms) => page.waitForTimeout(ms);

// ---- frame capture -------------------------------------------------------------------
const cdp = await context.newCDPSession(page);
cdp.on('Page.screencastFrame', async ({ data, metadata, sessionId }) => {
	const file = path.join(FRAMES, `${String(frames.length).padStart(6, '0')}.jpg`);
	fs.writeFileSync(file, Buffer.from(data, 'base64'));
	frames.push({ file, t: metadata.timestamp });
	await cdp.send('Page.screencastFrameAck', { sessionId }).catch(() => {});
});

// ---- overlay: captions, title cards and a visible pointer ----------------------------
const OVERLAY = `
(() => {
  if (window.__demo) return;
  const css = document.createElement('style');
  css.textContent = \`
    #demo-cap { position: fixed; left: 50%; bottom: 28px; transform: translateX(-50%);
      max-width: 860px; padding: 12px 20px; border-radius: 10px; z-index: 99998;
      background: rgba(12, 20, 36, 0.86); color: #F2F5FA; pointer-events: none;
      font: 500 17px/1.4 'Atkinson Hyperlegible Next', system-ui, sans-serif; text-align: center;
      box-shadow: 0 8px 28px rgba(0,0,0,.35); transition: opacity .35s ease; opacity: 0; }
    #demo-cap b { color: #F2B25C; font-weight: 700; }
    #demo-card { position: fixed; inset: 0; z-index: 99999; display: grid; place-items: center;
      background: #0E1626; color: #E8EDF5; transition: opacity .6s ease; opacity: 0; pointer-events: none;
      font-family: 'Atkinson Hyperlegible Next', system-ui, sans-serif; }
    #demo-card .in { text-align: center; display: grid; gap: 14px; }
    #demo-card h1 { margin: 0; font-size: 46px; font-weight: 700; letter-spacing: -0.01em; }
    #demo-card p { margin: 0; font-size: 20px; color: #AFC0D6; }
    #demo-card .rule { width: 120px; height: 3px; background: #E8A040; margin: 6px auto; }
    #demo-card small { font-size: 15px; color: #8496AE; }
    #demo-ptr { position: fixed; left: 0; top: 0; width: 22px; height: 22px; z-index: 100000;
      pointer-events: none; transform: translate(-100px, -100px); transition: transform .05s linear; }
  \`;
  document.head.appendChild(css);
  const cap = document.createElement('div'); cap.id = 'demo-cap'; document.body.appendChild(cap);
  const card = document.createElement('div'); card.id = 'demo-card'; document.body.appendChild(card);
  const ptr = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  ptr.id = 'demo-ptr'; ptr.setAttribute('viewBox', '0 0 22 22');
  ptr.innerHTML = '<path d="M3 2 L3 18 L7.5 13.8 L10.6 20.4 L13.4 19.1 L10.4 12.6 L16.5 12.6 Z" fill="#fff" stroke="#111" stroke-width="1.3" stroke-linejoin="round"/>';
  document.body.appendChild(ptr);
  addEventListener('mousemove', (e) => { ptr.style.transform = \`translate(\${e.clientX - 3}px, \${e.clientY - 2}px)\`; }, true);
  window.__demo = {
    caption(html) { cap.innerHTML = html || ''; cap.style.opacity = html ? '1' : '0'; },
    card(html) { if (html) card.innerHTML = '<div class="in">' + html + '</div>'; card.style.opacity = html ? '1' : '0'; },
  };
})();`;
const caption = (html) => page.evaluate((h) => window.__demo.caption(h), html);
const card = (html) => page.evaluate((h) => window.__demo.card(h), html);

// Glide the mouse to an element's centre (or an offset in it) so the pointer is seen moving.
async function glide(locator, fx = 0.5, fy = 0.5, steps = 18) {
	const box = await locator.boundingBox();
	if (!box) throw new Error('No box for target');
	await page.mouse.move(box.x + box.width * fx, box.y + box.height * fy, { steps });
}
async function click(id, settle = 400, modifiers = []) {
	const el = tid(id);
	await el.scrollIntoViewIfNeeded();
	await glide(el);
	await el.click({ modifiers });
	await pause(settle);
}
// Open an example project by its path, through the panel's path field (the desktop app's file dialog).
async function openProject(name) {
	await click('project-open', 300);
	await tid('project-path').fill(path.join(EXAMPLES, name));
	await page.keyboard.press('Enter');
	await page.waitForFunction(() => !document.querySelector('[data-testid="project-busy"]') && document.querySelector('[data-testid="project-tree"]'), null, { timeout: 60000 });
	await pause(600);
}

// ---- the walkthrough -----------------------------------------------------------------
await page.goto(`${BASE}?theme=dark#signals`, { waitUntil: 'networkidle' });
await page.waitForFunction(() => /Connected/.test(document.querySelector('[data-testid="conn-analysis"]')?.textContent ?? '')
	&& /Connected/.test(document.querySelector('[data-testid="conn-control"]')?.textContent ?? ''), null, { timeout: 20000 });
// The question of who is at the station would stay across the top of every frame.
if (await tid('station-unnamed').isVisible()) await tid('station-unnamed').click();
await page.evaluate(OVERLAY);
await card(`<h1>Hertzforge</h1><div class="rule"></div>
  <p>One structural dynamics suite: test control, analysis, modal and simulation</p>
  <small>First working prototype &middot; October 2026</small>`);
await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 90, maxWidth: W * SCALE, maxHeight: H * SCALE, everyNthFrame: 1 });
await pause(3800);
await card('');
await pause(700);

// Shell overview
await caption('<b>Five workspaces, one shell.</b> Control, simulation, every analysis, specifications, and the report.');
for (const ws of ['acquire', 'simulate', 'signals', 'specify', 'report']) {
	await glide(tid(`rail-${ws}`), 0.5, 0.5, 8);
	await pause(260);
}
await pause(400);

// Command palette
await caption('<b>Command palette.</b> Every tool and action, found by name.');
await click('palette-trigger', 500);
await page.keyboard.type('psd', { delay: 140 });
await pause(1600);
await page.keyboard.press('Escape');
await pause(400);

// Analysis
await click('rail-signals', 500);
await caption('<b>Analysis.</b> Hertzforge computes every number from a controller run file. The shell only draws.');
await openProject('plate-random-run.hforge');
await click('object-Time History PSDs', 900);
await click('read-flat', 300);
await page.waitForSelector('[data-testid="view-spectrum"]', { timeout: 30000 });
await pause(1400);
const plot = page.locator('[data-testid="view-spectrum"] .u-over').first();
const pb = await plot.boundingBox();
if (pb) {
	await page.mouse.move(pb.x + pb.width * 0.15, pb.y + pb.height * 0.5, { steps: 10 });
	await page.mouse.move(pb.x + pb.width * 0.85, pb.y + pb.height * 0.45, { steps: 90 });
	await page.mouse.move(pb.x + pb.width * 0.45, pb.y + pb.height * 0.55, { steps: 45 });
}
await pause(600);
// Zoom into a narrow band so the bins are visible, then reset the zoom.
await caption('<b>Drawn the way it is computed.</b> Each spectral line is flat across its own bin, one df wide.');
const psdPlot = plot;
await psdPlot.evaluate((el) => el.scrollIntoView({ block: 'center' }));
await pause(500);
const zb = await psdPlot.boundingBox();
if (zb) {
	await page.mouse.move(zb.x + zb.width * 0.60, zb.y + zb.height * 0.5, { steps: 14 });
	await page.mouse.down();
	await page.mouse.move(zb.x + zb.width * 0.665, zb.y + zb.height * 0.5, { steps: 24 });
	await page.mouse.up();
	await pause(900);
	await page.mouse.move(zb.x + zb.width * 0.25, zb.y + zb.height * 0.45, { steps: 20 });
	await page.mouse.move(zb.x + zb.width * 0.75, zb.y + zb.height * 0.45, { steps: 60 });
	await pause(1200);
	await page.mouse.dblclick(zb.x + zb.width * 0.5, zb.y + zb.height * 0.5);
	await pause(700);
}
await caption('<b>The specification beside it.</b> Select both and the run is judged against its own limits.');
await click('object-Specification', 900, ['ControlOrMeta']);
await pause(2600);

// Modal, in the same Analysis workspace: the mode rows are listed once the shape set is opened, and the
// modes move once the geometry they are drawn on is picked with them
await caption('<b>Modal.</b> A 74,000-triangle FE model solved by Hertzforge, animated live in the shell.');
await openProject('frame-wing.hforge');
const MODES = 'Thick Wing on Frame Modes';
await click(`object-${MODES}`, 300);
await click(`expand-${MODES}`, 300);
await tid(`mode-${MODES}-7`).waitFor({ timeout: 60000 });
await click(`mode-${MODES}-7`, 300);
for (const n of [8, 10]) await click(`mode-${MODES}-${n}`, 300, ['ControlOrMeta']);
await click('object-Thick Wing on Frame', 300, ['ControlOrMeta']);
await tid('shape3d-canvas').waitFor({ timeout: 60000 });
await pause(2600);
const canvas = tid('shape3d-canvas');
const cb = await canvas.boundingBox();
if (cb) {
	await page.mouse.move(cb.x + cb.width * 0.55, cb.y + cb.height * 0.5, { steps: 12 });
	await page.mouse.down();
	await page.mouse.move(cb.x + cb.width * 0.30, cb.y + cb.height * 0.42, { steps: 60 });
	await page.mouse.up();
}
await pause(1200);
await caption('<b>Step through modes,</b> switch to wireframe, show the undeformed shape.');
await click('shape3d-next', 1700);
await click('shape3d-next', 1700);
await click('shape3d-wireframe', 1500);
await click('shape3d-ghost', 1500);
await click('shape3d-surface', 1200);

// Theme
// The toggle steps dark, light, system: two more clicks from light come back to dark
// (headless Chrome reports a light system theme).
await caption('<b>Light and dark</b> from one set of design tokens.');
await click('theme-toggle', 2600);
await click('theme-toggle', 200);
await click('theme-toggle', 1200);

// Simulate: the RC plate's modes and channel table flagged, so the test screens run on a structure
// made of those modes
await openProject('rc-plate.hforge');
await click('rail-simulate', 600);
await caption('<b>Simulate.</b> The test screens of Acquire &amp; Control, on a structure made from a project\'s own modes.');
await click('object-RC Plate Modes @ Test DOFs', 500);
await click('object-RC Plate Channels', 900, ['ControlOrMeta']);
await click('sim-flag', 300);
await tid('sim-applied').waitFor({ timeout: 60000 });
await pause(1800);
const bench = page.frameLocator('[data-testid="simulate-frame"]');
const choice = bench.locator('[data-testid="test-type-mimo_random"]');
await choice.scrollIntoViewIfNeeded();
await glide(choice);
await choice.click();
await caption('MIMO Random opens on that structure and its channel table. <b>Simulated runs are labeled SIM.</b>');
const sign = bench.locator('[data-testid="screen-station"][data-station="sim"]').first();
await sign.waitFor({ timeout: 30000 });
await pause(1800);
await glide(sign, 0.5, 0.5, 16);
await pause(5000);
await caption('');

// Closing card
await card(`<h1>Built on Two Proven Cores</h1><div class="rule"></div>
  <p>Analysis: the Python core &middot; Control: the controller's Rust engine</p>
  <p>Acquire &amp; Control, Simulate, Analysis and Report in one shell</p>`);
await pause(4200);
await cdp.send('Page.stopScreencast');
} finally {
	await browser.close();
}

// ---- assemble on real timestamps -----------------------------------------------------
if (frames.length < 2) throw new Error('No frames captured');
const list = [];
for (let i = 0; i < frames.length; i++) {
	const dur = i + 1 < frames.length ? Math.max(frames[i + 1].t - frames[i].t, 0.001) : 0.5;
	list.push(`file '${frames[i].file}'`, `duration ${dur.toFixed(4)}`);
}
list.push(`file '${frames[frames.length - 1].file}'`);
const listFile = path.join(FRAMES, 'list.txt');
fs.writeFileSync(listFile, list.join('\n') + '\n');
execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', listFile,
	'-vf', 'fps=30,scale=1920:1080:flags=lanczos,format=yuv420p', '-c:v', 'libx264', '-preset', 'slow',
	'-crf', '18', '-movflags', '+faststart', OUT], { stdio: 'inherit' });
const seconds = frames[frames.length - 1].t - frames[0].t;
console.log(`wrote ${OUT}: ${frames.length} frames over ${seconds.toFixed(1)} s`);
