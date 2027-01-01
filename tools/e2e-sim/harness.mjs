// What the scripts of this folder share: a free port, a wait, and the screenshots.

import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';

/** A port nothing listens on, on this computer. */
export function freePort() {
	return new Promise((resolve, reject) => {
		const s = net.createServer();
		s.unref();
		s.on('error', reject);
		s.listen(0, '127.0.0.1', () => {
			const { port } = s.address();
			s.close(() => resolve(port));
		});
	});
}

/** Ask `test` every 200 ms until it answers true; past `ms` the wait fails, naming `what`. */
export async function waitFor(what, test, ms = 60_000) {
	const t0 = Date.now();
	for (;;) {
		try {
			if (await test()) return;
		} catch {
			/* not yet */
		}
		if (Date.now() - t0 > ms) throw new Error(`timed out waiting for ${what}`);
		await new Promise((r) => setTimeout(r, 200));
	}
}

/** A pane of the shell opened, where it stands folded: a setup's `summary` folds itself where the channel table needs the room. */
export async function openPane(page, id) {
	const strip = page.locator(`[data-testid="pane-open-${id}"]`);
	if (await strip.isVisible()) await strip.click();
	await page.locator(`[data-testid="pane-fold-${id}"]`).waitFor();
}

/** `shot(page, name)`, which writes `<dir>/<prefix>_<name>.png`, and `shots`, the files it wrote. */
export function screenshots(dir, prefix) {
	const shots = [];
	async function shot(page, name) {
		const file = path.join(dir, `${prefix}_${name}.png`);
		await page.evaluate(() => document.activeElement instanceof HTMLElement && document.activeElement.blur());
		await page.waitForTimeout(400);
		await page.screenshot({ path: file });
		const kb = Math.round(fs.statSync(file).size / 1024);
		shots.push({ file, kb });
		console.log(`      screenshot ${file} (${kb} kB)`);
	}
	return { shot, shots };
}

// The channel table shows its inputs and its outputs on two tabs (`id` names the strip: the channel
// table's own, or MIMO Random's "mimo-tab").
const SIDES = ['inputs', 'outputs'];

/** Show the tab the row's control with this test id is on. */
export async function showRow(page, testid, id = 'channel-tab') {
	const at = page.locator(`[data-testid="${testid}"]`);
	for (const side of [null, ...SIDES]) {
		if (side) await page.locator(`[data-testid="${id}-${side}"]`).click();
		if (await at.count()) return at;
	}
	throw new Error(`no channel row has ${testid}, on Inputs or Outputs`);
}

/** What `read` returns on each tab, one list after the other; the Inputs tab is left showing. */
export async function bothTabs(page, read, id = 'channel-tab') {
	const out = [];
	for (const side of ['outputs', 'inputs']) {
		await page.locator(`[data-testid="${id}-${side}"]`).click();
		out.unshift(await read(page));
	}
	return out.flat();
}
