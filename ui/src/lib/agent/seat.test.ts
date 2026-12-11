/**
 * The agent seat's gate: with the seat off, or not said, no agent control renders; with it on,
 * the gate's contents do. Every screen file that names the agent seat goes through the gate.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import AgentGate from './AgentGate.svelte';
import { SEAT_OFF, agentControlsShown, agentSeatOf } from './seat';

const CONTROL = '<button data-agent-control="">Hand off to the agent</button>';
const control = createRawSnippet(() => ({ render: () => CONTROL }));

function rendered(seat: unknown): string {
	return render(AgentGate, { props: { seat: seat as never, children: control } }).body;
}

describe('the agent seat gate', () => {
	it('shows nothing while the seat is off, or when the service does not say', () => {
		for (const seat of [SEAT_OFF, { enabled: false, ceiling: 3 }, null, undefined, agentSeatOf(undefined)]) {
			expect(agentControlsShown(seat as never)).toBe(false);
			expect(rendered(seat)).not.toContain('data-agent-control');
		}
	});

	it('shows its contents while the seat is on, at any ceiling', () => {
		for (const ceiling of [0, 1, 2, 3]) {
			const seat = { enabled: true, ceiling };
			expect(agentControlsShown(seat)).toBe(true);
			expect(rendered(seat)).toContain('data-agent-control');
		}
	});

	it('reads the service member, and anything malformed as off', () => {
		expect(agentSeatOf({ enabled: true, ceiling: 2 })).toEqual({ enabled: true, ceiling: 2 });
		expect(agentSeatOf({ enabled: false, ceiling: 2 })).toEqual(SEAT_OFF);
		for (const v of [null, 'on', true, {}, { enabled: 'true', ceiling: 2 }, { enabled: true }, { enabled: true, ceiling: 4 }, { enabled: true, ceiling: 1.5 }, { enabled: true, ceiling: -1 }]) {
			expect(agentSeatOf(v)).toEqual(SEAT_OFF);
			expect(rendered(agentSeatOf(v))).not.toContain('data-agent-control');
		}
	});
});

/** Every `.svelte` file under `dir`. */
function svelteFiles(dir: string): string[] {
	return readdirSync(dir).flatMap((name) => {
		const path = join(dir, name);
		if (statSync(path).isDirectory()) return svelteFiles(path);
		return name.endsWith('.svelte') ? [path] : [];
	});
}

/** A screen file's text without its comments: a word in a comment neither names the seat nor gates it. */
function code(text: string): string {
	return text
		.replace(/<!--[\s\S]*?-->/g, ' ')
		.replace(/\/\*[\s\S]*?\*\//g, ' ')
		.replace(/(^|[^:'"`])\/\/.*$/gm, '$1');
}

// A screen that names the agent seat (its store value, its session member, one of its
// verbs, or the feed the agent screens read and act through, imported or used) shows its agent
// controls only through the gate: the component as a tag, or the function called. Names are
// matched whatever their case; the gate is the component's own name, as Svelte matches it.
const NAMES_THE_SEAT = /agentSeat|agent_seat|seat\.(hand_off|take_back|request|approve|decline|why|answer|setup_ready)|AgentSeatFeed|\.agent\.(seat|holder|requests|pending|activity|setting|setupReady|handOff|takeBack|approve|decline|why|markSetupReady)\b|from\s+['"][^'"]*agent\/(feed|context)(\.svelte)?(\.ts)?['"]|from\s+['"]\.\/(feed|context)(\.svelte)?(\.ts)?['"]/i;
const GATED = /<AgentGate[\s>/]|\bagentControlsShown\s*\(/;

/** The agent screens' components: every `.svelte` file of this folder but the gate itself. */
const AGENT_DIR = __dirname;
const AGENT_ELEMENTS = readdirSync(AGENT_DIR)
	.filter((f) => f.endsWith('.svelte') && f !== 'AgentGate.svelte')
	.map((f) => f.slice(0, -'.svelte'.length));

/** A component file's markup: no script, style or comments. */
function markup(text: string): string {
	return code(text)
		.replace(/<script[\s\S]*?<\/script>/gi, ' ')
		.replace(/<style[\s\S]*?<\/style>/gi, ' ');
}

/** The markup outside every `<AgentGate>...</AgentGate>`. */
function outsideGate(m: string): string {
	let out = '';
	let depth = 0;
	let at = 0;
	for (const t of m.matchAll(/<AgentGate\b(?:[^>{]|\{[^}]*\})*?(\/)?>|<\/AgentGate\s*>/g)) {
		if (depth === 0) out += m.slice(at, t.index);
		if (t[0].startsWith('</')) depth = Math.max(0, depth - 1);
		else if (!t[1]) depth++;
		at = t.index + t[0].length;
	}
	return out + (depth === 0 ? m.slice(at) : '');
}

/** Whether a screen file names the agent seat without going through the gate. */
function ungated(text: string): boolean {
	const c = code(text);
	return NAMES_THE_SEAT.test(c) && !GATED.test(c);
}

/** The agent elements a file renders outside the gate, by name, whatever their case. */
function elementsOutsideGate(text: string, names = AGENT_ELEMENTS): string[] {
	const outside = outsideGate(markup(text));
	return names.filter((n) => new RegExp(`<${n}\\b`, 'i').test(outside));
}

/** Whether an agent component's markup is wholly inside its gate (an `{#if}` around the gate, and a page's head, allowed). */
function whollyGated(text: string): boolean {
	const rest = outsideGate(markup(text))
		.replace(/<svelte:head>[\s\S]*?<\/svelte:head>/g, ' ')
		.replace(/\{#if\s[^}]*\}|\{\/if\}/g, ' ');
	return /<AgentGate\b/.test(markup(text)) && rest.trim() === '';
}

describe('the screens and the agent seat', () => {
	const src = join(__dirname, '..', '..');
	const fixtures = join(__dirname, 'fixtures');
	const fixture = (name: string) => readFileSync(join(fixtures, name), 'utf8');

	it('flags a screen that names the seat and mentions the gate only in a comment or an import', () => {
		for (const name of ['ungated_comment.svelte.txt', 'ungated_import.svelte.txt', 'ungated_feed.svelte.txt', 'ungated_context.svelte.txt']) {
			expect(ungated(fixture(name)), name).toBe(true);
		}
	});

	it('passes a screen that uses the gate, as a tag or as a call', () => {
		for (const name of ['gated_tag.svelte.txt', 'gated_call.svelte.txt']) {
			expect(ungated(fixture(name)), name).toBe(false);
		}
	});

	it('flags an agent element rendered beside the gate rather than in it, whatever its case', () => {
		expect(elementsOutsideGate(fixture('ungated_element.svelte.txt'), ['ApprovalPrompt', 'TakeBack'])).toEqual(['ApprovalPrompt', 'TakeBack']);
		expect(elementsOutsideGate(fixture('gated_element.svelte.txt'), ['ApprovalPrompt', 'TakeBack'])).toEqual([]);
	});

	it('flags an agent component with markup outside its own gate', () => {
		expect(whollyGated(fixture('ungated_component.svelte.txt'))).toBe(false);
		expect(whollyGated(fixture('gated_component.svelte.txt'))).toBe(true);
	});

	it('every agent component renders only inside the gate', () => {
		expect(AGENT_ELEMENTS).toEqual(expect.arrayContaining(['AgentAccess', 'ApprovalPrompt', 'TechnicianView', 'SeatControls', 'ActivityPane', 'HandOffDialog', 'SeatChip', 'TakeBack']));
		const flagged = AGENT_ELEMENTS.filter((n) => !whollyGated(readFileSync(join(AGENT_DIR, `${n}.svelte`), 'utf8')));
		expect(flagged).toEqual([]);
	});

	it('every screen that names the agent seat, or renders an agent element, goes through the gate', () => {
		const files = svelteFiles(src).filter((f) => !f.endsWith(join('agent', 'AgentGate.svelte')));
		expect(files.length).toBeGreaterThan(20);
		expect(files).toContain(join(src, 'routes', 'technician', '+page.svelte'));
		const flagged = files.filter((f) => ungated(readFileSync(f, 'utf8'))).map((f) => relative(src, f));
		expect(flagged).toEqual([]);
		const outside = files.flatMap((f) => elementsOutsideGate(readFileSync(f, 'utf8')).map((n) => `${relative(src, f)}: ${n}`));
		expect(outside).toEqual([]);
	});
});
