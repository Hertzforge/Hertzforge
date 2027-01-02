// Every simulator script in this folder, one after another: what keeps them from going stale.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/run_all.mjs [--python <python with hertzforge>] [--shots <dir>]
//                                  [--only <name,name>] [--from <name>] [--list]
//
// Each script starts what it needs itself, and is given a new temporary data folder here as well, so
// nothing is read from or written to the user's own. The two that talk to a service already running
// are given one. Each script's whole output is kept in the shots folder as <name>.log; the summary at
// the end names what failed. Exit 0 when all passed. `--only` and `--from` pick from the names `--list` prints.
//
// `tools/tests/test_e2e_data_root.py` holds that every script of this folder is in SCRIPTS.

import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const args = process.argv.slice(2);
const flag = (name) => {
	const i = args.indexOf(name);
	return i >= 0 ? args[i + 1] : undefined;
};
const PYTHON = flag('--python') ?? (process.platform === 'win32' ? 'python' : 'python3');

const p = ['--python', PYTHON];
/** Name, script, its arguments, and whether it needs a service started for it. */
const SCRIPTS = [
	['mimo_mixed_protocol', 'mimo_mixed_protocol.mjs', [], true],
	['mimo_shock_protocol', 'mimo_shock_protocol.mjs', [], true],
	['mimo_sine_mock', 'mimo_sine_mock.mjs', []],
	['mimo_twr_mock', 'mimo_twr_mock.mjs', []],
	['landing_mock', 'landing_mock.mjs', []],
	['tests_mock', 'tests_mock.mjs', []],
	['panes_mock', 'panes_mock.mjs', p],
	['reach_mock', 'reach_mock.mjs', []],
	['switches', 'switches_sim.mjs', []],
	['random', 'random_sim.mjs', []],
	['sine', 'sine_sim.mjs', []],
	['mixed', 'mixed_sim.mjs', []],
	['shock', 'shock_sim.mjs', []],
	['srs', 'srs_sim.mjs', []],
	['twr', 'twr_sim.mjs', []],
	['mimo_random', 'mimo_sim.mjs', []],
	['mimo_model', 'mimo_model_sim.mjs', []],
	...['random', 'mixed', 'twr'].map((t) => [`stored_model_${t}`, 'stored_model_sim.mjs', ['--type', t]]),
	['mimo_views', 'mimo_views.mjs', []],
	['mimo_sine', 'mimo_sine_sim.mjs', p],
	['mimo_mixed', 'mimo_mixed_sim.mjs', p],
	['mimo_shock', 'mimo_shock_sim.mjs', []],
	['mimo_twr', 'mimo_twr_sim.mjs', p],
	['explorer', 'explorer_sim.mjs', []],
	['recorder', 'recorder_sim.mjs', []],
	['playback', 'playback_sim.mjs', p],
	['modal_test', 'modal_test_sim.mjs', p],
	['modal_test_abort_key', 'modal_test_sim.mjs', [...p, '--abort-key']],
	['mimo_shock_abort_key', 'mimo_shock_sim.mjs', ['--abort-key']],
	...['random', 'sine', 'shock', 'srs', 'twr', 'mixed', 'mimo_random', 'explorer', 'recorder']
		.map((m) => [`opens_${m}`, 'run_opens.mjs', ['--module', m, ...p]]),
	['tests', 'tests_sim.mjs', p],
	['series', 'series_sim.mjs', p],
	['article_model_page', 'article_model_page.mjs', p],
	['specify_component', 'specify_component.mjs', p],
	['model_finder', 'model_finder_sim.mjs', p]
];

if (args.includes('--list')) {
	for (const [name, script, extra] of SCRIPTS) console.log(name.padEnd(22), script, extra.join(' '));
	process.exit(0);
}

const only = flag('--only')?.split(',');
const from = flag('--from');
const unknown = [...(only ?? []), ...(from ? [from] : [])].filter((n) => !SCRIPTS.some(([name]) => name === n));
if (unknown.length) {
	console.error(`no such script: ${unknown.join(', ')} (see --list)`);
	process.exit(2);
}
const first = from ? SCRIPTS.findIndex(([name]) => name === from) : 0;
const chosen = SCRIPTS.slice(first).filter(([name]) => !only || only.includes(name));
const SHOTS = path.resolve(flag('--shots') ?? fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-shots-')));
fs.mkdirSync(SHOTS, { recursive: true });

const freePort = () => new Promise((resolve, reject) => {
	const s = net.createServer();
	s.on('error', reject);
	s.listen(0, '127.0.0.1', () => {
		const { port } = s.address();
		s.close(() => resolve(port));
	});
});

/** A control service for a script that starts none: its port, and how to stop it. */
async function serviceFor(env) {
	const target = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
	const exe = path.join(target, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
	execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
	const port = await freePort();
	const child = spawn(exe, ['--port', String(port)], { env, stdio: ['ignore', 'ignore', 'pipe'] });
	await new Promise((resolve, reject) => {
		child.on('exit', () => reject(new Error('the control service did not start')));
		child.stderr.on('data', (d) => { if (String(d).includes('listening on')) resolve(); });
	});
	return { port, stop: () => new Promise((resolve) => {
		child.on('exit', resolve);
		child.kill();
	}) };
}

const results = [];
for (const [name, script, extra, needsService] of chosen) {
	const data = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-data-'));
	const env = { ...process.env, HERTZFORGE_DATA_ROOT: data };
	const log = path.join(SHOTS, `${name}.log`);
	const started = Date.now();
	let ok = false;
	let service = null;
	try {
		if (needsService) service = await serviceFor(env);
		const own = needsService ? ['--port', String(service.port)] : ['--shots', SHOTS];
		const out = fs.openSync(log, 'w');
		ok = await new Promise((resolve) => {
			spawn(process.execPath, [path.join(HERE, script), ...extra, ...own], { cwd: ROOT, env, stdio: ['ignore', out, out] })
				.on('exit', (code) => resolve(code === 0));
		});
		fs.closeSync(out);
		// Some scripts end at 0 having printed a check that failed.
		if (/^\s*FAIL/m.test(fs.readFileSync(log, 'utf8'))) ok = false;
	} catch (err) {
		console.error(err);
	} finally {
		await service?.stop();
		// On Windows a program the script left behind can still hold a file: the folder stays, and the rest run.
		try {
			fs.rmSync(data, { recursive: true, force: true, maxRetries: 5 });
		} catch (err) {
			console.error(`not removed: ${data} (${err.code})`);
		}
	}
	results.push({ name, ok });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name.padEnd(22)} ${Math.round((Date.now() - started) / 1000)} s  ${log}`);
}
const bad = results.filter((r) => !r.ok).map((r) => r.name);
console.log(`\n${results.length - bad.length} of ${results.length} scripts passed${bad.length ? `; failed: ${bad.join(', ')}` : ''}`);
process.exit(bad.length ? 1 : 0);
