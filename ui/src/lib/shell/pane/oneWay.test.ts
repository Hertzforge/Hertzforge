/**
 * One way to hide, size and bring back, held over every component's source: `docs/shell-layout.md`
 * says what each kind of thing does, and what this can see. A file that needs to differ goes in the
 * lists here with its reason, and a listed file that no longer needs it fails too.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import RowArrow from './RowArrow.svelte';

const LIB = 'src/lib';
const SHARED = 'shell/pane/';
const files = readdirSync(LIB, { recursive: true, encoding: 'utf8' })
	.map((f) => f.replaceAll('\\', '/'))
	.filter((f) => /\.(svelte|ts)$/.test(f) && !/\.test\.ts$/.test(f))
	.map((file) => ({ file, text: readFileSync(join(LIB, file), 'utf8').replace(/<!--[\s\S]*?-->/g, '').replace(/^\s*(?:\/\*\*?|\*|\/\/).*$/gm, '') }));
const components = files.filter((f) => f.file.endsWith('.svelte'));

/** Side columns that are not the shared pane, and why. */
const COLUMNS: Record<string, string> = {
	'acquire/screen/Dock.svelte': 'The run controls: it docks on any side, holds Stop and Abort, and is the pattern the shared pane was taken from.',
	'acquire/modal_test/ModalMeasure.svelte': 'Fixed on both sides: the reading and the acceptance of each average are the measurement, and are never out of sight.',
	'acquire/series/SeriesScreen.svelte': 'Fixed: the side of the board holds the signature and the stop.',
	'workspaces/Report.svelte': 'What stands in the Report pane, one part under another.',
	'acquire/mimotwr/MimoTwrScreen.svelte': 'What stands in the Summary pane, one card under another.',
	'acquire/modal_test/ModalTestScreen.svelte': 'What stands in the Summary pane, one card under another.',
	'acquire/modelfinder/ModelFinderScreen.svelte': 'What stands in the Summary pane, and above the sections, one card under another.'
};

/** Files with an edge or a handle that is dragged, and why it is not the shared pane's. */
const DRAGGED: Record<string, string> = {
	'acquire/screen/Dock.svelte': 'The edge of the run controls.',
	'workspaces/Analyze.svelte': 'The lines between the results that share the work.',
	'viz/SpectrumPane.svelte': 'Bands, limits and markers drawn in a plot.',
	'acquire/screen/Panel.svelte': 'The corner of a card laid on the page.'
};

/**
 * Everything the browser keeps under a name, by what it is. A key that is in none of these fails:
 * what a pane or a card is folded or sized to is the shared record's and is never added here.
 */
const STORED: Record<string, string[]> = {
	'How result cards, result panes and groups of a list stand in the work: no pane of the frame.': ['hertzforge.foldedTables', 'hertzforge.paneSizes', 'hertzforge.actions.open'],
	'Whether the Run Log is out; its fold and width are the pane\'s.': ['hertzforge.runlog.shown'],
	'The layout of a run screen, its dock with it, by test type and setup.': ['hertzforge.screen.v2:*:*', 'hertzforge.screen.v2:*:*last', 'hertzforge.screen.page:*', 'hertzforge.display.v1:*:*', 'hertzforge.display.v1:*:*last', 'hertzforge.display.mimo.page'],
	'What a person prefers.': ['hertzforge.units', 'hertzforge.show.prefs', 'hertzforge.setupHelp', 'hertzforge.defaultLevels', 'hertzforge.specify.shown', 'hertzforge.agents.shown', 'hertzforge.updates.onLaunch', 'hertzforge.channelColumns', 'hertzforge.channelsFrom', 'hertzforge.plot.scales', 'hertzforge.shape3d.dofLabels', 'hertzforge.shape3d.nodeNumbers', 'sds.theme'],
	'Who and what was here last.': ['hertzforge.station.person', 'hertzforge.runlog.initials', 'hertzforge.projects.recent', 'hertzforge.page_session', 'hertzforge.page_session_left', 'hertzforge.lastAppliedTable', 'hertzforge.lastHardware', 'hertzforge.acquire.lease', 'hertzforge.acquire.models.recent.v1', 'hertzforge.acquire.series.path.v1'],
	'The tests of a project: which one each test type is on, the setups saved in it, the runs and setups that wait for their project, and where the last runs went.': ['hertzforge.tests.places.v1', 'hertzforge.tests.saved.v1', 'hertzforge.runs.waiting.v1', 'hertzforge.setups.waiting.v1', 'hertzforge.runs.went.v2'],
	'What a person typed, by test type.': [
		'hertzforge.acquire.setup.v1', 'hertzforge.acquire.setup.base.v1', 'hertzforge.acquire.setup.held-table.v1', 'hertzforge.acquire.seedControls.v1', 'hertzforge.acquire.seedTable.v1',
		'hertzforge.acquire.typedNumbers.v1', 'hertzforge.acquire.*.setup.origin.v1', 'hertzforge.acquire.series.plan.v1', 'hertzforge.acquire.calibrate.setup.v1', 'hertzforge.acquire.calibrate.sensor.setup.v1',
		'hertzforge.acquire.random.model.v1', 'hertzforge.acquire.mimo.model.v1', 'hertzforge.acquire.mixed.model.v1', 'hertzforge.acquire.twr.model.v1', 'hertzforge.acquire.mimo_twr.references.v1',
		...['explorer', 'mimo', 'mimo_mixed', 'mimo_shock', 'mimo_sine', 'mimo_twr', 'mixed', 'modal_test', 'model_finder', 'playback', 'recorder', 'shock', 'sine', 'srs', 'twr'].flatMap((t) => [`hertzforge.acquire.${t}.setup.v1`, `hertzforge.acquire.${t}.held.v1`])
	]
};

/** Names of the same form that the browser's storage does not hold. */
const NOT_STORED: Record<string, string> = {
	'hertzforge.acquire': 'The database of reference files.',
	'hertzforge.page.': 'The lock an open page holds, by which another sees that it is open.',
	'hertzforge.list.*': 'The lock a window has as it writes a list that all of them share.'
};

/** Files with a button of one bare word, and why. */
const BARE: Record<string, string> = {
	'acquire/mimo/PairTable.svelte': 'Show picks which pair the preview draws, one of a column of them; it hides nothing.'
};

/** Files that draw a fold button of their own, and why. */
const FOLDERS: Record<string, string> = {
	'acquire/screen/Dock.svelte': 'The run controls and their cards.',
	'shell/Rail.svelte': 'The package menu folds to its icons, not to a strip.'
};

/** Files with a button whose pressed state is named for what it shows, and why it is a setting. */
const PRESSED: Record<string, string> = {
	'viz/Shape3DPane.svelte': 'Node numbers, drawn in the view or not.'
};

/** Files with a button that says Hide, and why it is no fold. */
const HIDES: Record<string, string> = {
	'acquire/RandomScreen.svelte': 'Explanations under every heading: a preference.',
	'acquire/pulse/PulseScreen.svelte': 'Explanations under every heading: a preference.',
	'acquire/plots/PlotOptions.svelte': 'A trace of a plot, drawn or not.',
	'viz/SpectrumPane.svelte': 'The legend inside a plot.'
};

interface Button {
	file: string;
	/** Everything between `<button` and `</button>`. */
	source: string;
	/** Its opening tag. */
	tag: string;
	/** The words a person can read on it or hear of it, each branch of a condition by itself. */
	words: string[];
}

/** Where an opening tag ends: at the first `>` outside braces and quotes. */
function tagEnd(text: string, from: number): number {
	let depth = 0;
	let quote = '';
	for (let i = from; i < text.length; i++) {
		const c = text[i];
		if (quote && depth === 0) quote = c === quote ? '' : quote;
		else if (c === '{') depth++;
		else if (c === '}') depth--;
		else if (depth === 0 && (c === '"' || c === "'")) quote = c;
		else if (depth === 0 && c === '>') return i;
		if (quote && c === '{') depth++;
	}
	return text.length;
}

/** A template's words as they can be read: each quoted branch of an expression in its place, and `…` for what only the running page knows. */
function readings(template: string): string[] {
	const at = template.indexOf('{');
	if (at < 0) return [template.replace(/\s+/g, ' ').trim()];
	let depth = 0;
	let end = at;
	for (; end < template.length; end++) {
		if (template[end] === '{') depth++;
		else if (template[end] === '}' && --depth === 0) break;
	}
	const code = template.slice(at + 1, end);
	const branches = /^[#:/@]/.test(code) ? [' '] : [...code.matchAll(/'([^']*)'|`([^`]*)`/g)].map((m) => m[1] ?? m[2].replace(/\$\{/g, '{'));
	return (branches.length ? branches : ['…']).flatMap((b) => readings(template.slice(0, at) + b + template.slice(end + 1)));
}

/** Every `<button>`, and every other element that says it is one. */
export function buttonsOf(file: string, text: string): Button[] {
	const out: Button[] = [];
	for (const { index: at, 1: name } of text.matchAll(/<([a-z][\w-]*)\b/g)) {
		const open = tagEnd(text, at);
		const tag = text.slice(at, open + 1);
		if (name !== 'button' && !/\brole=["']button["']/.test(tag)) continue;
		// its own closing tag, past any of the same name inside it
		let shut = open;
		for (let depth = tag.endsWith('/>') ? 0 : 1; depth > 0; ) {
			const next = new RegExp(`<(/?)${name}\\b`, 'g');
			next.lastIndex = shut + 1;
			const found = next.exec(text);
			if (!found) break;
			depth += found[1] ? -1 : 1;
			shut = found.index;
		}
		const body = text.slice(open + 1, Math.max(shut, open + 1));
		// an expression holds no tag, so a drawing or an element can go before the words are read
		const words = readings(body.replace(/<svg[\s\S]*?<\/svg>|<\/?\w(?:[^>{]|\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})*>/g, ' '));
		for (const [, , quoted, code] of tag.matchAll(/\b(aria-label|title)=(?:"([^"]*)"|\{((?:[^{}]|\{[^{}]*\})*)\})/g)) words.push(...readings(quoted ?? `{${code}}`));
		out.push({ file, source: text.slice(at, Math.max(shut, open + 1)), tag, words: words.filter(Boolean) });
	}
	return out;
}

/** What a component draws at a side by its own hand: an `aside`, a landmark that stands for one, or a block that calls itself a side, a sidebar or a drawer. */
const COLUMN = /<aside\b|\brole=["']complementary["']|<(?:div|section|nav|article|main|ul|form)\b[^>]*\bclass="(?:[^"]*[\s-])?(?:side|side-?(?:bar|pane|panel|column|col)|drawer|flyout|(?:left|right)-?(?:bar|pane|panel|column|col))(?=[\s"])/i;

/** What a component sizes by a drag: the browser's own corner handle on anything but a box of text, or a sizing cursor, in its style or its code. */
const HANDLE = /\b(?:[a-z]{1,4})-resize\b/;
const CORNER = /(?:^|[\s;{"'])resize:\s*(?:horizontal|both|inline|block)\b/;
const CORNER_DOWN = /(?:^|[\s;{"'])resize:\s*vertical\b/;
const corner = (text: string) => CORNER.test(text) || (CORNER_DOWN.test(text) && !/<textarea\b/.test(text));

/** The names a file stores under, `*` for each part only the running page knows; `?` for one that cannot be read here. */
export function keysOf(text: string): string[] {
	const plain = (literal: string) => literal.replace(/\$\{(?:[^{}]|\{[^{}]*\})*\}/g, '*');
	const literal = /'([^'\n]*)'|"([^"\n]*)"|`((?:[^`$]|\$(?!\{)|\$\{(?:[^{}]|\{[^{}]*\})*\})*)`/;
	const value = (m: RegExpExecArray | null) => (m ? plain(m[1] ?? m[2] ?? m[3]) : null);
	const out = new Set<string>();
	// a name of the shell's form, wherever it stands
	for (const m of text.matchAll(new RegExp(literal, 'g'))) if (/^(?:hertzforge|sds)[.:]/.test(value(m as RegExpExecArray)!)) out.add(value(m as RegExpExecArray)!);
	// and whatever is written to a storage, by whatever name
	const stored = [...text.matchAll(/\.setItem\(\s*([^,]+),/g)].map((m) => m[1].trim());
	for (const m of text.matchAll(/\b(?:local|session)Storage(?:\.(?!(?:getItem|setItem|removeItem|clear|key|length)\b)(\w+)|\[\s*([^\]]+)\])/g)) stored.push(m[1] ? `'${m[1]}'` : m[2].trim());
	for (const name of stored) {
		const said = value(new RegExp(`^(?:${literal.source})$`).exec(name)) ?? (/^\w+$/.test(name) ? value(new RegExp(`\\b(?:const|let|readonly)\\s+${name}\\b[^=\\n]*=\\s*(?:${literal.source})`).exec(text)) : null);
		out.add(said ?? `? ${name}`);
	}
	return [...out];
}

const buttons = components.flatMap((c) => buttonsOf(c.file, c.text));
const where = (found: Button[]) => found.map((b) => `${b.file}: ${b.words.join(' | ')}`);

const X = /name="close"|M3 3l6 6M9 3l-6 6/;
const ARROW = /<Arrow|name="chevron"/;
const FOLDS = /^(?:Fold|Open) |^(?:Fold|Unfold|Collapse|Expand)$/;
const OTHER_WORDS = /\b(?:Put Away|Bring Back|Minimize|Maximize|Collapse|Unfold|Toggle)\b/i;
const HIDE = /^Hide\b/i;
const DISCARDS = /^(?:Dismiss|Discard|Delete|Remove|Clear)\b|^Close$/;

/** The files outside the shared folder that `has` is true of. */
const outside = (has: (text: string) => boolean, of = files) => of.filter((f) => !f.file.startsWith(SHARED) && has(f.text)).map((f) => f.file);

describe('a side column', () => {
	it('is the shared pane, or is listed here with why it is not', () => {
		expect(outside((t) => COLUMN.test(t), components).sort(), 'draws its own column: use Pane.svelte').toEqual(Object.keys(COLUMNS).sort());
	});

	it('is sized by the shared pane\'s edge, or is listed here with why it is not', () => {
		expect(outside(corner), 'the browser\'s own handle sizes it: use Pane.svelte').toEqual([]);
		expect(outside((t) => HANDLE.test(t)).sort(), 'draws an edge of its own: use Pane.svelte').toEqual(Object.keys(DRAGGED).sort());
	});

	it('sizes from the keyboard too, and says its size, wherever an edge can be dragged', () => {
		const edges = files.filter((f) => /cursor:\s*(?:col|row)-resize/.test(f.text));
		expect(edges.length).toBeGreaterThan(1);
		for (const { file, text } of edges) {
			expect(text, `${file}: arrow keys`).toMatch(/use:edge|Arrow(?:Left|Up)/);
			const separators = [...text.matchAll(/<div\b/g)].map((m) => text.slice(m.index, tagEnd(text, m.index) + 1)).filter((tag) => tag.includes('role="separator"'));
			expect(separators.length, `${file}: a separator`).toBeGreaterThan(0);
			for (const tag of separators) {
				expect(tag, `${file}: its size for a screen reader`).toContain('aria-valuenow');
				expect(tag, `${file}: a stop of the Tab key`).toContain('tabindex="0"');
			}
		}
	});

	it('keeps its state in the one record, and never for the browser tab alone', () => {
		const listed = Object.values(STORED).flat();
		const keys = files.filter((f) => !f.file.startsWith(SHARED)).flatMap((f) => keysOf(f.text).map((key) => ({ file: f.file, key })));
		// a store's own helper that is given the name: the names it is given are read where they are written
		const handed = new Set(['? key', '? name(key)']);
		expect(keys.filter((k) => !listed.includes(k.key) && !NOT_STORED[k.key] && !handed.has(k.key)).map((k) => `${k.file}: ${k.key}`), 'stored under a name that is not listed here: a fold or a size goes in panes.svelte.ts').toEqual([]);
		const there = new Set(keys.map((k) => k.key));
		expect([...listed, ...Object.keys(NOT_STORED)].filter((key) => !there.has(key)), 'listed and not there').toEqual([]);
		const state = files.find((f) => f.file === `${SHARED}panes.svelte.ts`)!.text;
		expect(state.match(/session\??\.setItem/)).toBeNull();
	});
});

describe('the words and marks of a button that hides, opens or puts away', () => {
	it('reads the buttons of every component', () => {
		expect(buttons.length).toBeGreaterThan(400);
		const [one] = buttonsOf('x', `<button class="a" onclick={() => (a > 1 ? b() : c())} title="Fold {x}">{open ? 'Hide' : 'Show'}</button>`);
		expect(one.words).toEqual(['Hide', 'Show', 'Fold …']);
	});

	it('is Fold and Open, and never another pair', () => {
		expect(where(buttons.filter((b) => b.words.some((w) => OTHER_WORDS.test(w))))).toEqual([]);
	});

	it('says Hide only where it is no fold, as listed here', () => {
		const own = new Set(buttons.filter((b) => b.words.some((w) => HIDE.test(w))).map((b) => b.file));
		expect([...own].sort(), 'hides something by a button of its own: use Pane.svelte, FoldCard.svelte or Section.svelte').toEqual(Object.keys(HIDES).sort());
	});

	it('is the shared pane\'s or the shared card\'s, or is listed here with why it is not', () => {
		const own = new Set(buttons.filter((b) => !b.file.startsWith(SHARED) && b.words.some((w) => /^Fold\b/.test(w))).map((b) => b.file));
		expect([...own].sort(), 'draws its own fold button: use Pane.svelte or FoldCard.svelte').toEqual(Object.keys(FOLDERS).sort());
	});

	it('names what it acts on, and is not one bare word', () => {
		// an accessible name of its own does not excuse the bare word a person reads
		const bare = /^(?:Hide|Show|Fold|More|Less)$/;
		expect(where(buttons.filter((b) => b.words.some((w) => bare.test(w)) && !BARE[b.file]))).toEqual([]);
	});

	it('is an arrow where it folds and an X where it discards, and never the other way round', () => {
		expect(where(buttons.filter((b) => X.test(b.source) && b.words.some((w) => FOLDS.test(w)))), 'an X never folds').toEqual([]);
		expect(where(buttons.filter((b) => ARROW.test(b.source) && b.words.some((w) => DISCARDS.test(w)))), 'an arrow never discards').toEqual([]);
	});

	it('says whether what it shows is open: never by a pressed state, which says a setting is on', () => {
		const shows = buttons.filter((b) => /aria-pressed=\{[^}]*(?:Shown|Open|Expanded|\.shown|\.open|\.expanded)\}/.test(b.tag));
		expect(where(shows.filter((b) => !HIDES[b.file] && !PRESSED[b.file]))).toEqual([]);
	});

	it('says whether what it folds is open', () => {
		const folds = buttons.filter((b) => ARROW.test(b.source) && b.words.some((w) => FOLDS.test(w) || /^(?:Fold|Open|Close)\b/.test(w)));
		expect(folds.length).toBeGreaterThan(3);
		expect(where(folds.filter((b) => !/aria-expanded/.test(b.tag)))).toEqual([]);
	});

	it('opens and closes a row by its number', () => {
		const said = (open: boolean) => /aria-label="([^"]*)"/.exec(render(RowArrow, { props: { open, row: 3, holds: 'its limits', onclick: () => {} } }).body)?.[1];
		expect([said(false), said(true)]).toEqual(['Open Row 3: its limits', 'Close Row 3: its limits']);
	});

	it('gives the focus to the button that undoes it', () => {
		for (const file of [`${SHARED}Pane.svelte`, 'acquire/screen/Dock.svelte']) expect(components.find((c) => c.file === file)!.text, file).toMatch(/\.focus\(/);
	});
});

/** Components a person could plausibly write, each a way round the shared pane. */
describe('what this test sees of a component that goes its own way', () => {
	const words = (text: string) => buttonsOf('x', text).flatMap((b) => b.words);

	it('sees a column that calls itself a sidebar, by whatever element', () => {
		for (const own of ['<section class="sidebar">', '<div class="filters side-panel">', '<nav class="left-bar" >', '<div role="complementary">', '<aside>', '<div class="drawer open">']) expect(own).toMatch(COLUMN);
		for (const not of ['<section class="outside">', '<div class="beside">', '<p class="side">', '<div class="sides">', '<section class="panel">']) expect(not).not.toMatch(COLUMN);
	});

	it('sees a size given by the browser\'s handle, or by an edge of its own', () => {
		expect(corner('.filters { resize: horizontal; }')).toBe(true);
		expect(corner('<div style="resize: both">')).toBe(true);
		expect(corner('.filters { resize: vertical; }')).toBe(true);
		expect(corner('<textarea></textarea> textarea { resize: vertical; }')).toBe(false);
		for (const own of ['cursor: ew-resize;', "node.style.cursor = 'col-resize'", '<div style="cursor: w-resize">']) expect(own).toMatch(HANDLE);
	});

	it('sees Hide and its like on a button, or on anything that says it is one', () => {
		expect(words("<button onclick={flip}>{open ? 'Hide Filters' : 'Show Filters'}</button>").some((w) => HIDE.test(w))).toBe(true);
		expect(words('{#if open}<button>Hide the panel</button>{:else}<button>Show the panel</button>{/if}').some((w) => HIDE.test(w))).toBe(true);
		expect(words('<div class="a" role="button" tabindex="0"><div>Fold</div><div>it</div></div>')).toEqual(['Fold it']);
		expect(words('<span role="button" aria-label="Hide the list"></span>').some((w) => HIDE.test(w))).toBe(true);
		expect(words('<button title="Toggle sidebar"><svg><path d="M0 0" /></svg></button>').some((w) => OTHER_WORDS.test(w))).toBe(true);
	});

	it('sees every name something is stored under, whatever it is called and however it is written', () => {
		expect(keysOf("localStorage.setItem('filters-open', '1')")).toEqual(['filters-open']);
		expect(keysOf("const K = 'my.sidebar'; sessionStorage.setItem(K, x)")).toEqual(['my.sidebar']);
		expect(keysOf("localStorage.filtersOpen = '1'")).toEqual(['filtersOpen']);
		expect(keysOf("sessionStorage['w'] = w")).toEqual(['w']);
		expect(keysOf('localStorage.setItem(`filters:${id}`, w)')).toEqual(['filters:*']);
		expect(keysOf('localStorage.setItem(where(id), w)')).toEqual(['? where(id)']);
		expect(keysOf("put('hertzforge.filters.open', '1')"), 'given to a helper').toEqual(['hertzforge.filters.open']);
	});
});
