// The local proof of the built desktop app, run inside its window by the `e2e`
// build (desktop/src/e2e.rs): the shell driven through its test ids, as an operator
// drives it, and every step reported to the app's log.
//
//   1. Both services connected, as the window opened.
//   2. Two example projects (HERTZFORGE_E2E_FILES: the plate random run, then the
//      free plate model, from scripts/make_examples.py) dropped on Analysis as a
//      person drops them: the run's PSDs drawn from the tree, then the model's
//      modes listed under it (the bundled Python alone).
//   3. Acquire & Control: take control, the simulator chosen in Configure, a
//      channel table, a short bench profile and schedule, apply, arm, start,
//      proceed past the review hold, and the run completes.
//   4. A display page in a window of its own.
//   5. A second run starts, and while it drives the app is told to quit, the path
//      closing the window takes. The run must end with its controlled stop before
//      the app exits; that is checked from outside, from the control service's
//      own log and an observer connection (docs/desktop-app.md).
//
// Every run here is SIMULATED.
(async () => {
	const invoke = (cmd, args) => window.__TAURI_INTERNALS__.invoke(cmd, args);
	const say = (line) => invoke('e2e_log', { line: String(line) }).catch(() => {});
	const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
	const q = (sel, root = document) => root.querySelector(sel);
	const tid = (id, root = document) => q(`[data-testid="${id}"]`, root);
	const visible = (el) => !!el && el.getClientRects().length > 0;
	const text = (id) => (tid(id)?.textContent ?? '').replace(/\s+/g, ' ').trim();
	const stateOf = () => tid('run-state')?.getAttribute('data-state') ?? null;
	const outcomeOf = () => tid('run-state')?.getAttribute('data-outcome') ?? null;
	async function until(what, test, ms = 60000) {
		const t0 = Date.now();
		for (;;) {
			try {
				if (await test()) return;
			} catch {
				/* not yet */
			}
			if (Date.now() - t0 > ms) throw new Error(`timed out waiting for ${what}`);
			await sleep(150);
		}
	}
	function check(name, ok, detail = '') {
		say(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
		if (!ok) throw new Error(`check failed: ${name}`);
	}
	function setValue(el, value) {
		const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
		Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, String(value));
		el.dispatchEvent(new Event('input', { bubbles: true }));
		el.dispatchEvent(new Event('change', { bubbles: true }));
	}
	async function fill(selector, value) {
		await until(selector, () => visible(q(selector)), 15000);
		const el = q(selector);
		el.focus();
		setValue(el, value);
		el.blur();
		el.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
		await sleep(60);
	}
	async function click(id, ms = 30000) {
		await until(`${id} shown`, () => visible(tid(id)) && !tid(id).disabled, ms);
		tid(id).click();
		await sleep(80);
	}
	async function verb(id, ms = 30000) {
		await until(`${id} enabled`, () => visible(tid(id)) && tid(id).getAttribute('aria-disabled') === 'false', ms);
		tid(id).click();
		await sleep(80);
	}
	async function tab(id) {
		if (!visible(tid(`tab-${id}`))) await click('flow-setup');
		await click(`tab-${id}`);
	}

	try {
		say(`shell loaded at ${location.href}`);
		// 1. Both services.
		await until('both services connected', () =>
			tid('conn-analysis')?.getAttribute('data-status') === 'open' && tid('conn-control')?.getAttribute('data-status') === 'open');
		check('both services connected', true, `${new URLSearchParams(location.search).get('analysis')} and ${new URLSearchParams(location.search).get('control')}`);
		const remote = performance.getEntriesByType('resource').map((e) => e.name).filter((u) => !/^(tauri|http:\/\/(tauri|ipc)\.localhost|ipc|ws:\/\/127\.0\.0\.1|data|blob):/.test(u));
		check('nothing loaded from the network', remote.length === 0, remote.join(', '));

		// 2. Analysis, on the example projects and the bundled Python.
		const files = window.__HERTZFORGE_E2E_FILES__ ?? [];
		check('the two example files are named', files.length === 2, files.join(', '));
		const [runFile, modelFile] = files;
		const drop = (p) => window.__TAURI__.event.emitTo({ kind: 'Webview', label: 'main' }, 'tauri://drag-drop', { paths: [p], position: { x: 40, y: 40 } });
		await click('rail-signals');
		await drop(runFile);
		await until('the plate run in the tree', () => visible(tid('object-Time History PSDs')), 120000);
		await click('object-Time History PSDs');
		// the 3-D stage by default, the flat plot when the person chose it last
		const drawn = '[data-testid="selection-view"] :is([data-testid="view-waterfall"], [data-testid="view-spectrum"])';
		await until('the PSDs drawn', () => visible(tid('selection-view')) && visible(q(drawn)), 120000);
		check('Analysis: the plate random run opens and its PSDs are shown', true, text('selection-view').slice(0, 60));
		// a project dropped on a project with nothing changed in it opens in its place
		await drop(modelFile);
		await until('the plate model in the tree', () => visible(tid('object-Modes')), 120000);
		await click('expand-Modes');
		// modes 1 to 6 of the free plate are its rigid-body modes; 7 is the first elastic one
		await until('the modes of the plate', () => visible(tid('mode-Modes-7')), 120000);
		check('Analysis: the plate model opens and lists its modes', true, text('mode-Modes-7'));

		// 3. Acquire & Control: one Random run on the simulator, to completion.
		await click('rail-acquire');
		await until('the test-type chooser', () => visible(tid('test-type-chooser')));
		await click('test-type-random');
		await until('the run bar', () => tid('session-role'));
		await click('claim');
		await until('control', () => tid('session-role')?.getAttribute('data-role') === 'controller');
		// the station every test type runs on is chosen in Configure
		await click('configure-open');
		await click('station-sim');
		if (tid('station-use')) await click('station-use');
		await until('the simulator in use', () => /simulat/i.test(text('station-current')));
		check('station: the simulator', true, text('station-current'));
		await click('configure-back');
		await tab('station');
		await fill('#ch-0-sens', 1000);
		await fill('#ch-0-range', 5);
		await fill('#ch-1-range', 1);
		await until('the table check', () => !tid('table-apply').disabled);
		await click('table-apply');
		await until('the table applied', () => /applied \(revision \d+\)/.test(text('note')));
		await tab('test');
		await fill('[data-testid="setup-title"]', 'Desktop app proof');
		while (document.querySelectorAll('[data-testid^="bp-row-"]').length > 2) {
			const n = document.querySelectorAll('[data-testid^="bp-row-"]').length;
			q(`button[aria-label="Remove row ${n}"]`).click();
			await sleep(80);
		}
		await fill('#bp-0-f', 20);
		await fill('#bp-0-v', '2e-5');
		await click('bp-1-psd');
		await fill('#bp-1-f', 2000);
		await fill('#bp-1-v', '2e-5');
		await fill('#acq-fs', 12800);
		await fill('#acq-npts', '2048');
		await fill('#acq-navg', 8);
		await click('schedule-auto');
		await fill('#lv-0-dw', 4);
		await fill('#lv-1-dw', 4);
		await fill('#lv-full', 10);
		await tab('control');
		await fill('#ctl-drive_ceiling_vrms', 0.3);
		await fill('#ctl-pre-avg', 4);
		await fill('#ctl-pre-max', 0.2);
		await tab('test');
		await until('the service checked the setup', () => /Checked by the control service/.test(text('setup-check')), 20000);
		await verb('act-apply');
		await until('applied', () => tid('setup-status')?.getAttribute('data-status') === 'applied');
		await verb('act-arm');
		await until('armed', () => stateOf() === 'armed');
		// The run screens carry no station badge; Configure says which station the
		// armed run drives, and fails this check for anything but the simulator.
		await click('configure-open');
		await until('the station in use', () => visible(tid('station-current')));
		const station = text('station-current');
		check('armed on the simulator', /\bSimulator\b/.test(station) && !/NI-DAQmx/.test(station), station);
		await click('configure-back');
		await until('back on the armed run', () => stateOf() === 'armed' && visible(tid('proceed-to-run')));
		await click('proceed-to-run');
		await until('the Run step', () => visible(tid('run-view')));
		await verb('act-start');
		await until('the review hold', () => stateOf() === 'review', 120000);
		await click('review-proceed');
		await until('running', () => stateOf() === 'running');
		check('the run drives', true, text('run-level'));
		// 4. A display page in a window of its own, while the run goes.
		let opened = null;
		const open = window.open;
		window.open = (...a) => (opened = open.apply(window, a));
		if (tid('page-popout')) {
			tid('page-popout').click();
			const shown = () => !!(opened && opened.document && visible(tid('display-window', opened.document)));
			await until('the display window', shown, 30000).catch(() => {});
			// Reported, not required: the run goes on either way.
			say(`${shown() ? 'pass' : 'FAIL'}  a display page opens in a window of its own  (${opened ? opened.location.href : 'window.open gave nothing'})`);
			if (opened) opened.close();
		}
		window.open = open;
		await until('the run to complete', () => stateOf() === 'finished', 180000);
		check('Run 1 completes on the simulator', outcomeOf() === 'completed', `${outcomeOf()}: ${text('run-end')}`);

		// 5. A second run, and the app told to quit while it drives.
		await verb('act-reset');
		await until('a new run', () => stateOf() === 'configured');
		await verb('act-start');
		await until('the review hold', () => stateOf() === 'review', 120000);
		await click('review-proceed');
		await until('running at a level', () => stateOf() === 'running' && /dB/.test(text('run-level')), 60000);
		await sleep(4000);
		say(`quitting with run 2 ${stateOf()} at ${text('run-level')}`);
		const seen = [];
		const watch = setInterval(() => {
			const s = `${stateOf()} ${outcomeOf() || ''} ${text('run-level')}`.trim();
			if (seen[seen.length - 1] !== s) {
				seen.push(s);
				say(`window shows: ${s}`);
			}
		}, 100);
		await invoke('e2e_quit');
		await sleep(60000);
		clearInterval(watch);
		say('FAIL  the app was still open a minute after quitting');
	} catch (e) {
		say(`FAIL  ${e && e.message ? e.message : e}`);
	}
})();
