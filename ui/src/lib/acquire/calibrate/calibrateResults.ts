/**
 * A calibration's results as graphs, a page to print and a table of values. The graphs draw each
 * point's error against the limits it was judged by, in a run's control plot colors: the error in
 * teal, red over the upper limit, blue under the lower one, yellow where the measurement's own
 * uncertainty reaches the limit. As found is hollow and dashed, as left filled and solid, so no
 * meaning rests on color alone.
 *
 * Presentation only: every number is the record's.
 */
import type { Measurement, Point } from '$lib/protocol/calibrate';
import { ZONE_ALPHA, ZONE_COLORS } from '$lib/viz/runLook';
import { VERDICT_WORDS, millivolts, pointRows, volts } from './calibrateWords';

/** A calibration record as its file holds it (docs/calibration-record.md). */
export interface CalibrationRecord {
	record_id: string;
	kind: 'calibration' | 'verification';
	date: string;
	written_at: string;
	operator: string;
	ambient_c: number | null;
	warm_up_min: number | null;
	procedure: { name: string; version: number; software: string };
	station: { backend: string; devices: { device_id: string; product: string; serial: string }[]; rate_hz?: number | null };
	references: { identity: string; model?: string; serial?: string; calibrated_on?: string | null; due_on?: string | null }[];
	acknowledgment?: { by: string; at: string } | null;
	decision_rule: { coverage_k: number; guard_band_below_tur: number };
	points: Point[];
	corrections: { channel: Point['channel']; range_v: number; correction: { gain: number; offset_v: number }; replaces?: { gain: number; offset_v: number } | null; rate_hz?: number | null }[];
	due_on: string | null;
	statements: string[];
}

export interface CalibrationRecordAnswer {
	record: CalibrationRecord;
	sha256: string;
	passed: boolean;
	simulated: boolean;
}

/** The colors a graph is drawn in: the theme's on screen, the light theme's on paper. */
export interface GraphColors {
	left: string;
	found: string;
	upper: string;
	lower: string;
	grid: string;
	axis: string;
	text: string;
	paper: string;
}

export const SCREEN: GraphColors = {
	left: 'var(--series-run-measured)',
	found: 'var(--series-reference)',
	upper: 'var(--series-abort)',
	lower: 'var(--series-abort-low)',
	grid: 'var(--plot-grid)',
	axis: 'var(--plot-axis)',
	text: 'var(--text-1)',
	paper: 'var(--bg-1)'
};

export const PAPER: GraphColors = {
	left: '#007a69',
	found: '#1f2a35',
	upper: '#d6453d',
	lower: '#3d7fd6',
	grid: '#e2e6ea',
	axis: '#66737f',
	text: '#1f2a35',
	paper: '#ffffff'
};

export interface GraphPoint {
	/** The level, volts. */
	x: number;
	/** The limits, millivolts. */
	lower: number;
	upper: number;
	/** The errors, millivolts. */
	found: number;
	left: number | null;
	/** The expanded uncertainty of the result that stands, millivolts. */
	uncertainty: number;
}

export interface GraphGroup {
	key: string;
	title: string;
	points: GraphPoint[];
}

/** One graph for each channel and range, of the points that have limits, in level order. */
export function graphGroups(points: Point[] | null | undefined): GraphGroup[] {
	const out = new Map<string, GraphGroup>();
	for (const p of points ?? []) {
		if (!p.tolerance) continue;
		const key = `${p.channel.device_id}/${p.channel.channel} ${p.range_v} ${p.quantity} ${p.hz ?? ''}`;
		const what = p.quantity === 'ac_voltage' ? `, ${p.hz ?? 1000} Hz` : '';
		const g = out.get(key) ?? { key, title: `${p.channel.channel.toUpperCase()}, ±${p.range_v} V Range${what}`, points: [] };
		const stands: Measurement = p.as_left ?? p.as_found;
		g.points.push({
			x: p.nominal,
			lower: p.tolerance.lower * 1000,
			upper: p.tolerance.upper * 1000,
			found: p.as_found.error * 1000,
			left: p.as_left ? p.as_left.error * 1000 : null,
			uncertainty: stands.expanded * 1000
		});
		out.set(key, g);
	}
	for (const g of out.values()) g.points.sort((a, b) => a.x - b.x);
	return [...out.values()];
}

export function escaped(s: string): string {
	return s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

/** Round steps that split `span` into about `n` parts. */
function step(span: number, n: number): number {
	const raw = span / n;
	const ten = 10 ** Math.floor(Math.log10(raw));
	return ([1, 2, 5, 10].find((m) => m * ten >= raw) ?? 10) * ten;
}

const W = 380;
const H = 220;
const BOX = { left: 52, right: 10, top: 26, bottom: 36 };

/** One channel and range as an SVG drawing. */
export function graphSvg(g: GraphGroup, c: GraphColors): string {
	const xs = g.points.map((p) => p.x);
	const pad = (Math.max(...xs) - Math.min(...xs)) * 0.06 || Math.abs(xs[0]) * 0.1 || 1;
	const [x0, x1] = [Math.min(...xs) - pad, Math.max(...xs) + pad];
	const top = 1.35 * Math.max(...g.points.flatMap((p) => [Math.abs(p.lower), Math.abs(p.upper), Math.abs(p.found), Math.abs(p.left ?? 0)]), 1e-6);
	const right = W - BOX.right;
	const floor = H - BOX.bottom;
	const X = (v: number) => (BOX.left + ((v - x0) / (x1 - x0)) * (right - BOX.left)).toFixed(1);
	const Y = (v: number) => (BOX.top + ((top - v) / (2 * top)) * (floor - BOX.top)).toFixed(1);
	// a limit is held level from the outermost points to the plot's edges
	const across = (f: (p: GraphPoint) => number): [number, number][] => [
		[x0, f(g.points[0])],
		...g.points.map((p): [number, number] => [p.x, f(p)]),
		[x1, f(g.points[g.points.length - 1])]
	];
	const line = (pts: [number, number][]) => pts.map(([x, y]) => `${X(x)},${Y(y)}`).join(' ');
	const zone = (a: [number, number][], b: [number, number][], color: string, alpha: number) => `<polygon points="${line(a)} ${line([...b].reverse())}" fill="${color}" fill-opacity="${alpha}"/>`;
	const upper = across((p) => p.upper);
	const lower = across((p) => p.lower);
	const near = (p: GraphPoint) => Math.min(p.uncertainty, (p.upper - p.lower) / 2);
	const parts = [
		zone(across(() => top), upper, ZONE_COLORS.over, ZONE_ALPHA.over),
		zone(lower, across(() => -top), ZONE_COLORS.under, ZONE_ALPHA.under),
		zone(upper, across((p) => p.upper - near(p)), ZONE_COLORS.warning, 2 * ZONE_ALPHA.warning),
		zone(across((p) => p.lower + near(p)), lower, ZONE_COLORS.warning, 2 * ZONE_ALPHA.warning)
	];
	const text = (x: number | string, y: number | string, words: string, more = '') => `<text x="${x}" y="${y}" fill="${c.axis}" font-size="10" ${more}>${escaped(words)}</text>`;
	const dy = step(2 * top, 5);
	const digits = Math.max(0, -Math.floor(Math.log10(dy) + 1e-9));
	for (let k = Math.ceil(-top / dy); k * dy <= top; k++) {
		const y = Y(k * dy);
		parts.push(`<line x1="${BOX.left}" x2="${right}" y1="${y}" y2="${y}" stroke="${k === 0 ? c.axis : c.grid}" stroke-width="1"/>`, text(BOX.left - 5, Number(y) + 3.5, (k * dy).toFixed(digits), 'text-anchor="end"'));
	}
	const dx = step(x1 - x0, 6);
	const xDigits = Math.max(0, -Math.floor(Math.log10(dx) + 1e-9));
	for (let k = Math.ceil(x0 / dx); k * dx <= x1; k++) parts.push(text(X(k * dx), floor + 13, (k * dx).toFixed(xDigits), 'text-anchor="middle"'));
	parts.push(
		`<polyline points="${line(upper)}" fill="none" stroke="${c.upper}" stroke-width="1.6" stroke-dasharray="2 3"/>`,
		`<polyline points="${line(lower)}" fill="none" stroke="${c.lower}" stroke-width="1.6" stroke-dasharray="2 3"/>`,
		`<polyline points="${line(g.points.map((p) => [p.x, p.found]))}" fill="none" stroke="${c.found}" stroke-width="1.2" stroke-dasharray="5 4"/>`
	);
	const left = g.points.filter((p) => p.left !== null);
	if (left.length) parts.push(`<polyline points="${line(left.map((p) => [p.x, p.left as number]))}" fill="none" stroke="${c.left}" stroke-width="2"/>`);
	for (const p of g.points) parts.push(`<circle cx="${X(p.x)}" cy="${Y(p.found)}" r="4.5" fill="${c.paper}" stroke="${c.found}" stroke-width="1.4"/>`);
	for (const p of left) parts.push(`<circle cx="${X(p.x)}" cy="${Y(p.left as number)}" r="3" fill="${c.left}"/>`);
	parts.push(
		`<rect x="${BOX.left}" y="${BOX.top}" width="${right - BOX.left}" height="${floor - BOX.top}" fill="none" stroke="${c.axis}" stroke-width="1"/>`,
		`<text x="${BOX.left}" y="16" fill="${c.text}" font-size="12" font-weight="600">${escaped(g.title)}</text>`,
		text((BOX.left + right) / 2, H - 6, 'Level (V)', 'text-anchor="middle"'),
		text(0, 0, 'Error (mV)', `text-anchor="middle" transform="translate(11 ${(BOX.top + floor) / 2}) rotate(-90)"`)
	);
	return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${escaped(`${g.title}: error against the limits`)}" font-family="inherit">${parts.join('')}</svg>`;
}

/** What the graphs' lines and zones are, for the legend beside them. */
export const LEGEND: { mark: 'found' | 'left' | 'upper' | 'lower' | 'near'; words: string }[] = [
	{ mark: 'found', words: 'As Found: hollow, dashed line' },
	{ mark: 'left', words: 'As Left: filled, solid line' },
	{ mark: 'upper', words: 'Upper limit: dotted, over it shaded red' },
	{ mark: 'lower', words: 'Lower limit: dotted, under it shaded blue' },
	{ mark: 'near', words: 'Yellow: within the measurement\u2019s uncertainty of a limit' }
];

export function legendSvg(mark: (typeof LEGEND)[number]['mark'], c: GraphColors): string {
	const inner = {
		found: `<line x1="0" x2="26" y1="6" y2="6" stroke="${c.found}" stroke-width="1.2" stroke-dasharray="5 4"/><circle cx="13" cy="6" r="4.2" fill="${c.paper}" stroke="${c.found}" stroke-width="1.4"/>`,
		left: `<line x1="0" x2="26" y1="6" y2="6" stroke="${c.left}" stroke-width="2"/><circle cx="13" cy="6" r="3" fill="${c.left}"/>`,
		upper: `<rect width="26" height="6" fill="${ZONE_COLORS.over}" fill-opacity="${ZONE_ALPHA.over}"/><line x1="0" x2="26" y1="6" y2="6" stroke="${c.upper}" stroke-width="1.6" stroke-dasharray="2 3"/>`,
		lower: `<rect y="6" width="26" height="6" fill="${ZONE_COLORS.under}" fill-opacity="${ZONE_ALPHA.under}"/><line x1="0" x2="26" y1="6" y2="6" stroke="${c.lower}" stroke-width="1.6" stroke-dasharray="2 3"/>`,
		near: `<rect y="1" width="26" height="10" fill="${ZONE_COLORS.warning}" fill-opacity="${2 * ZONE_ALPHA.warning}"/>`
	}[mark];
	return `<svg xmlns="http://www.w3.org/2000/svg" width="26" height="12" viewBox="0 0 26 12" aria-hidden="true">${inner}</svg>`;
}

/** A reference's own calibration on the day of this one. */
export function referenceStanding(r: CalibrationRecord['references'][number], date: string): string {
	if (!r.due_on) return 'No due date given';
	return r.due_on < date ? `Past due on ${date}` : 'In date';
}

/** The record's statements. One that claims traceability is not repeated bare where a reference was past its own due date. */
export function statementsOf(r: CalibrationRecord): string[] {
	const late = r.references.some((x) => x.due_on && x.due_on < r.date);
	return r.statements.map((s) => (late && /^traceable/i.test(s) ? 'The reference instrument was past its own due date, so this record does not show traceability.' : s));
}

function table(head: string[], rows: string[][]): string {
	return `<table><thead><tr>${head.map((h) => `<th>${escaped(h)}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((d) => `<td>${escaped(d)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
}

const PRINT_NOW = '<script>addEventListener("load", () => setTimeout(() => print(), 300));</script>';

/** A record as a page of its own: to print, or to keep. `print` asks for the print dialog itself. */
export function recordPage(a: CalibrationRecordAnswer, print = false): string {
	const r = a.record;
	const kind = r.kind === 'calibration' ? 'Calibration' : 'Verification';
	const rows = pointRows(r.points, r.kind === 'calibration' ? 'calibrate' : 'verify');
	const facts: [string, string][] = [
		['Record', r.record_id],
		['Result', a.passed ? 'Passed' : 'Did not pass'],
		['Date', r.date],
		['Due', r.due_on ?? 'None given'],
		['Device', r.station.devices.map((d) => `${d.product}, serial ${d.serial}`).join('; ')],
		['Sample Rate', r.station.rate_hz ? `${r.station.rate_hz} Hz` : 'Not recorded'],
		['Operator', r.operator],
		['Ambient', r.ambient_c === null ? 'Not recorded' : `${r.ambient_c} °C`],
		['Warm-Up', r.warm_up_min === null ? 'Not recorded' : `${r.warm_up_min} min`],
		['Procedure', `${r.procedure.name}, version ${r.procedure.version} (${r.procedure.software})`]
	];
	const sources = [...new Set(r.points.flatMap((p) => (p.tolerance?.source ? [p.tolerance.source.replace(/, dc_voltage.*$|, ac_voltage.*$/, '')] : [])))];
	const body = [
		`<h1>${kind} Record</h1>`,
		a.simulated ? '<p class="note">Made on the simulator. It says nothing about any hardware.</p>' : '',
		`<dl>${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${escaped(v)}</dd></div>`).join('')}</dl>`,
		'<h2>Reference Instruments</h2>',
		table(['Instrument', 'Serial', 'Calibrated', 'Due', 'Standing'], r.references.map((x) => [x.model ?? x.identity, x.serial ?? '-', x.calibrated_on ?? '-', x.due_on ?? '-', referenceStanding(x, r.date)])),
		'<h2>Results Against the Limits</h2>',
		`<ul class="legend">${LEGEND.map((l) => `<li>${legendSvg(l.mark, PAPER)} ${escaped(l.words)}</li>`).join('')}</ul>`,
		`<div class="graphs">${graphGroups(r.points).map((g) => `<figure>${graphSvg(g, PAPER)}</figure>`).join('')}</div>`,
		'<h2>Points</h2>',
		table(
			['Channel', 'Range', 'Quantity', 'Level', 'Limits', 'As Found', 'Result', 'As Left', 'Result', 'Uncertainty'],
			rows.map((x, i) => [r.points[i].channel.channel.toUpperCase(), `±${r.points[i].range_v} V`, x.quantity, x.nominal, x.tolerance, x.asFound.error, x.asFound.words, x.asLeft?.error ?? '-', x.asLeft?.words ?? '-', `±${millivolts((r.points[i].as_left ?? r.points[i].as_found).expanded).replace('+', '')}`])
		),
		r.corrections.length ? '<h2>Corrections</h2>' : '',
		r.corrections.length ? table(['Channel', 'Range', 'Gain', 'Offset', 'Previous Gain', 'Previous Offset'], r.corrections.map((x) => [x.channel.channel.toUpperCase(), `±${x.range_v} V`, x.correction.gain.toFixed(6), volts(x.correction.offset_v), x.replaces ? x.replaces.gain.toFixed(6) : '-', x.replaces ? volts(x.replaces.offset_v) : '-'])) : '',
		'<h2>Basis</h2>',
		`<ul>${[`Uncertainties are expanded with a coverage factor of ${r.decision_rule.coverage_k}. Where the limits are less than ${r.decision_rule.guard_band_below_tur} times the uncertainty, a pass must clear the limit by it.`, ...sources, ...statementsOf(r)].map((s) => `<li>${escaped(s)}</li>`).join('')}</ul>`,
		`<p class="small">Record file SHA-256 ${escaped(a.sha256)}</p>`,
		'<div class="sign"><span>Reviewed By</span><span>Date</span></div>'
	];
	return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${escaped(`${kind} Record ${r.record_id}`)}</title><style>
@page { margin: 14mm; }
body { font: 11px/1.45 system-ui, "Segoe UI", Helvetica, Arial, sans-serif; color: #1f2a35; background: #fff; max-width: 190mm; margin: 0 auto; padding: 12px; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
h1 { font-size: 20px; margin: 0 0 8px; } h2 { font-size: 14px; margin: 16px 0 6px; break-after: avoid; }
dl { display: grid; grid-template-columns: 1fr 1fr; gap: 2px 18px; margin: 0; } dl div { display: flex; gap: 8px; } dt { min-width: 84px; font-weight: 600; } dd { margin: 0; }
table { width: 100%; border-collapse: collapse; } th, td { text-align: left; padding: 2px 5px; border-bottom: 1px solid #d5dbe1; white-space: nowrap; font-variant-numeric: tabular-nums; } th { border-bottom-color: #66737f; } tr { break-inside: avoid; } thead { display: table-header-group; }
.legend { list-style: none; display: flex; flex-wrap: wrap; gap: 2px 16px; margin: 0 0 6px; padding: 0; } .legend svg { vertical-align: middle; }
.graphs { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; } figure { margin: 0; break-inside: avoid; } figure svg { width: 100%; height: auto; }
.small { font-size: 9px; overflow-wrap: anywhere; } .note { font-weight: 600; }
.sign { display: grid; grid-template-columns: 2fr 1fr; gap: 24px; margin-top: 34px; break-inside: avoid; } .sign span { border-top: 1px solid #1f2a35; padding-top: 3px; }
</style>${print ? PRINT_NOW : ''}</head><body>${body.join('\n')}</body></html>`;
}

const cell = (v: string | number | null | undefined) => {
	const s = v === null || v === undefined ? '' : String(v);
	return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

/** The points as comma-separated values, full precision, volts, with the record's facts above them. */
export function recordCsv(a: CalibrationRecordAnswer): string {
	const r = a.record;
	const facts: (string | number | null | undefined)[][] = [
		['Record', r.record_id],
		['Kind', r.kind],
		['Passed', a.passed ? 'yes' : 'no'],
		['Date', r.date],
		['Due', r.due_on],
		['Operator', r.operator],
		...r.station.devices.map((d) => ['Device', d.product, d.serial]),
		['Sample rate (Hz)', r.station.rate_hz],
		...r.references.map((x) => ['Reference', x.model ?? x.identity, x.serial, 'calibrated', x.calibrated_on, 'due', x.due_on]),
		['Record file SHA-256', a.sha256]
	];
	if (a.simulated) facts.unshift(['Made on the simulator']);
	const said = (m: Measurement | null | undefined) => (m ? [m.reference, m.station, m.error, m.expanded, VERDICT_WORDS[m.verdict].words] : ['', '', '', '', '']);
	const measured = (w: string) => ['reference (V)', 'station (V)', 'error (V)', 'uncertainty (V)', 'result'].map((h) => `${w} ${h}`);
	const head = ['Channel', 'Range (V)', 'Quantity', 'Frequency (Hz)', 'Level (V)', 'Lower limit (V)', 'Upper limit (V)', ...measured('As found'), ...measured('As left')];
	const rows = r.points.map((p) => [`${p.channel.device_id}/${p.channel.channel}`, p.range_v, p.quantity === 'ac_voltage' ? 'AC rms' : 'DC', p.hz, p.nominal, p.tolerance?.lower, p.tolerance?.upper, ...said(p.as_found), ...said(p.as_left)]);
	return [...facts, [], head, ...rows].map((row) => row.map(cell).join(',')).join('\r\n') + '\r\n';
}
