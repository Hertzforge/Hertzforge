/**
 * One way to hide, size and bring back, held over every component's source: `docs/shell-layout.md`
 * says what each kind of thing does. A file that needs to differ goes in the lists here with its
 * reason, and a listed file that no longer needs it fails too.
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
	'acquire/series/SeriesScreen.svelte': 'Fixed: the side of the board holds the signature and the stop.'
};

/** Stored keys that say what is folded, sized or shown and are not a pane's, and why. */
const STORED: Record<string, string> = {
	'hertzforge.foldedTables': 'Result cards folded in the work, by the name of the result.',
	'hertzforge.paneSizes': 'How result panes share the work between them.',
	'hertzforge.actions.open': 'Groups of a list, opened and closed like the folders of a tree.',
	'hertzforge.runlog.shown': 'The Run Log is brought out and put away from the top bar; its fold and width are the pane\'s.',
	'hertzforge.specify.shown': 'Which steps Specify lists, not a fold.'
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

export function buttonsOf(file: string, text: string): Button[] {
	const out: Button[] = [];
	for (let at = text.indexOf('<button'); at >= 0; at = text.indexOf('<button', at + 1)) {
		const open = tagEnd(text, at);
		const shut = text.indexOf('</button>', open);
		const [tag, body] = [text.slice(at, open + 1), text.slice(open + 1, shut)];
		// an expression holds no tag, so a drawing or an element can go before the words are read
		const words = readings(body.replace(/<svg[\s\S]*?<\/svg>|<\/?\w(?:[^>{]|\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})*>/g, ' '));
		for (const [, , quoted, code] of tag.matchAll(/\b(aria-label|title)=(?:"([^"]*)"|\{((?:[^{}]|\{[^{}]*\})*)\})/g)) words.push(...readings(quoted ?? `{${code}}`));
		out.push({ file, source: text.slice(at, shut), tag, words: words.filter(Boolean) });
	}
	return out;
}

const buttons = components.flatMap((c) => buttonsOf(c.file, c.text));
const where = (found: Button[]) => found.map((b) => `${b.file}: ${b.words.join(' | ')}`);

const X = /name="close"|M3 3l6 6M9 3l-6 6/;
const ARROW = /<Arrow|name="chevron"/;
const FOLDS = /^(?:Fold|Open) |^(?:Fold|Unfold|Collapse|Expand)$/;
const DISCARDS = /^(?:Dismiss|Discard|Delete|Remove|Clear)\b|^Close$/;

describe('a side column', () => {
	it('is the shared pane, or is listed here with why it is not', () => {
		const own = components.filter((c) => !c.file.startsWith(SHARED) && /<aside\b/.test(c.text)).map((c) => c.file);
		expect(own.filter((f) => !COLUMNS[f]), 'draws its own column: use Pane.svelte').toEqual([]);
		for (const file of Object.keys(COLUMNS)) expect(components.find((c) => c.file === file)?.text, `${file} is listed and has no side column`).toMatch(/<aside\b|class="side"/);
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
		const keys = files
			.filter((f) => !f.file.startsWith(SHARED))
			.flatMap((f) => [...f.text.matchAll(/['"`]((?:hertzforge|sds)\.[\w.]*(?:fold|collaps|pane|dock|rail|tree|width|size|shown|hidden|open)[\w.]*)['"`]/gi)].map((m) => ({ file: f.file, key: m[1] })));
		expect(keys.filter((k) => !STORED[k.key]).map((k) => `${k.file}: ${k.key}`), 'stores its own fold or size: use panes.svelte.ts').toEqual([]);
		for (const key of Object.keys(STORED)) expect(keys.map((k) => k.key), `${key} is listed and not stored`).toContain(key);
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
		const other = /\b(?:Put Away|Bring Back|Minimize|Maximize|Collapse|Unfold)\b/i;
		expect(where(buttons.filter((b) => b.words.some((w) => other.test(w))))).toEqual([]);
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
