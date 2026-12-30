/** Shell configuration from the page URL. */

import type { ControlServerOptions } from '$lib/protocol/mock/control';
import type { ThemePref } from '$lib/theme/theme.svelte';

export const DEFAULT_ANALYSIS_URL = 'ws://127.0.0.1:8791/';
export const DEFAULT_CONTROL_URL = 'ws://127.0.0.1:8792/';
export const DEFAULT_SIMULATE_URL = 'ws://127.0.0.1:8793/';

export interface ShellConfig {
	/** `?mock=1`: in-process mock services with synthetic data. */
	mock: boolean;
	/** `?analysis=ws://host:port/` */
	analysisUrl: string;
	/** `?control=ws://host:port/` */
	controlUrl: string;
	/**
	 * False for `?control=none`: no control service runs beside this shell, as when `hertzforge`
	 * with no command opens it from the Python package. Acquire & Control and Simulate are left
	 * out and nothing connects to control.
	 */
	control: boolean;
	/** `?simulate=ws://host:port/`: the control service that runs simulations only. */
	simulateUrl: string;
	/**
	 * `?embed=simulate`: this page is the Simulate workspace's own frame. It shows the test
	 * screens alone, and its `control` is the simulations-only service.
	 */
	embed: boolean;
	/** `?project=<page>`: with `embed`, the page whose project this frame works on (`project.join`). */
	projectOf: string | null;
	/** `?theme=dark|light|system` forces a theme for this load (screenshots, tests). */
	theme: ThemePref | null;
	/**
	 * `?popout=1&page=<id>`: a window that shows one display page of the run, opened from the main
	 * window to place on another monitor. It observes the run with its own subscription.
	 */
	popout: boolean;
	/** `?runlog=1`: the log alone fills the window (`--run-log` on the desktop app). */
	runLog: boolean;
	/** `?runlog_file=<path>`: the log to open there. */
	runLogFile: string | null;
	page: string | null;
	/** `&test=` one of `mimo_random`, `shock`, `srs`, `sine`, `mixed`, `twr`, `explorer`, `recorder`, `mimo_shock`, `mimo_sine`, `mimo_mixed` or `mimo_twr`: the pop-out shows that run's page; otherwise Random's. */
	popoutTest: 'random' | 'mimo_random' | 'shock' | 'srs' | 'sine' | 'mixed' | 'twr' | 'explorer' | 'recorder' | 'mimo_shock' | 'mimo_sine' | 'mimo_mixed' | 'mimo_twr';
	/**
	 * How the mock control service behaves, from `mock_*` parameters: `mock_speed` (run seconds
	 * per second), `mock_ni=real|absent`, `mock_abort_at` (seconds after engaging at which a
	 * resonance grows to an envelope abort), `mock_feasibility=exceeds`, `mock_coherence`,
	 * `mock_record=unwritable|problem` (a Random run's record refused at arm, or failing as it runs),
	 * `mock_sim=<inputs>x<outputs>` (the simulator's channels, default 8x1), `mock_twr_trip=envelope|limit`
	 * (a MIMO TWR run's second rung trips), `mock_dt9837=card|emulator|both` (the DT9837A scan lists a
	 * physical card, the emulator, or both; default neither, as with no driver library).
	 */
	mockControl: ControlServerOptions;
	/** `mock_claim=<ms>`: how long the mock analysis service takes to say whether this page had a project open. */
	mockClaimMs?: number;
}

/** `mock_sim=24x8`: the mock simulator's inputs and outputs, each 1 to 64. */
function simChannels(value: string | null): { simInputs?: number; simOutputs?: number } {
	const m = /^(\d{1,2})x(\d{1,2})$/.exec(value ?? '');
	if (!m) return {};
	const [i, o] = [Number(m[1]), Number(m[2])];
	return i >= 1 && i <= 64 && o >= 1 && o <= 64 ? { simInputs: i, simOutputs: o } : {};
}

function num(value: string | null): number | undefined {
	if (value === null || value.trim() === '') return undefined;
	const n = Number(value);
	return Number.isFinite(n) ? n : undefined;
}

function wsUrl(value: string | null, fallback: string): string {
	if (!value) return fallback;
	try {
		const u = new URL(value);
		return u.protocol === 'ws:' || u.protocol === 'wss:' ? u.toString() : fallback;
	} catch {
		return fallback;
	}
}

export function readConfig(search: string): ShellConfig {
	const q = new URLSearchParams(search);
	const mock = q.get('mock');
	const theme = q.get('theme');
	return {
		mock: mock === '1' || mock === 'true',
		analysisUrl: wsUrl(q.get('analysis'), DEFAULT_ANALYSIS_URL),
		controlUrl: wsUrl(q.get('control'), DEFAULT_CONTROL_URL),
		control: q.get('control') !== 'none',
		simulateUrl: wsUrl(q.get('simulate'), DEFAULT_SIMULATE_URL),
		embed: q.get('embed') === 'simulate',
		projectOf: q.get('project'),
		theme: theme === 'dark' || theme === 'light' || theme === 'system' ? theme : null,
		popout: q.get('popout') === '1',
		runLog: q.get('runlog') === '1',
		runLogFile: q.get('runlog_file'),
		page: q.get('page') && /^[\w-]{1,64}$/.test(q.get('page') as string) ? q.get('page') : null,
		popoutTest: q.get('test') === 'mimo_random' ? 'mimo_random' : q.get('test') === 'shock' ? 'shock' : q.get('test') === 'srs' ? 'srs' : q.get('test') === 'sine' ? 'sine' : q.get('test') === 'mixed' ? 'mixed' : q.get('test') === 'twr' ? 'twr' : q.get('test') === 'explorer' ? 'explorer' : q.get('test') === 'recorder' ? 'recorder' : q.get('test') === 'mimo_shock' ? 'mimo_shock' : q.get('test') === 'mimo_sine' ? 'mimo_sine' : q.get('test') === 'mimo_mixed' ? 'mimo_mixed' : q.get('test') === 'mimo_twr' ? 'mimo_twr' : 'random',
		mockClaimMs: num(q.get('mock_claim')),
		mockControl: {
			speed: num(q.get('mock_speed')),
			niReal: q.get('mock_ni') === 'real' ? true : undefined,
			niInstalled: q.get('mock_ni') === 'absent' ? false : undefined,
			dt9837Card: q.get('mock_dt9837') === 'card' || q.get('mock_dt9837') === 'both' ? true : undefined,
			dt9837Emulator: q.get('mock_dt9837') === 'emulator' || q.get('mock_dt9837') === 'both' ? true : undefined,
			abortDemoAtS: num(q.get('mock_abort_at')),
			feasibilityExceeds: q.get('mock_feasibility') === 'exceeds' ? true : undefined,
			coherence: num(q.get('mock_coherence')),
			mimoTwrTrip: q.get('mock_twr_trip') === 'envelope' ? 'envelope' : q.get('mock_twr_trip') === 'limit' ? 'limit' : undefined,
			record: q.get('mock_record') === 'unwritable' ? 'unwritable' : q.get('mock_record') === 'problem' ? 'problem' : undefined,
			...simChannels(q.get('mock_sim'))
		}
	};
}
