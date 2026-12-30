/**
 * The brackets down the tree's left edge that join the objects of one object group: the Basis blue
 * and bold, each other group a color
 * of its own from the curve palette (never the Basis blue), neighboring groups interleaved on two
 * columns so they read apart, and a named group's name along its line. Brackets never nest: the
 * tree lists a group's members together (`order.ts`).
 */

import type { ProjectSummary } from '$lib/protocol/types';

/** The curve palette; the first is the Basis blue. */
export const CURVE_COLORS = ['#4c92d9', '#ff8c2b', '#3fb950', '#e5534b', '#a371f7', '#b07d62', '#e668c3', '#8b949e', '#d2c14e', '#39c5cf'];
export const BASIS_COLOR = CURVE_COLORS[0];

export interface Span {
	/** The members in the tree's order. */
	rows: string[];
	color: string;
	bold: boolean;
	name: string;
	/** What the group is, in words, over its first row: the bracket's color says it to nobody who cannot tell it from the next. */
	words: string;
	/** 0 or 1: which of the two gutter columns the bracket runs in; neighbors alternate. */
	column: number;
}

/** The kinds that are specifications, by the kind the summary gives. */
const SPECIFICATIONS: ReadonlySet<string> = new Set(['specification', 'shock_specification', 'transient_specification', 'sine_sweep_specification']);

/** Each group's color, in the order of `links`: a color per group, counted over every group so colors stay put. */
function groupColors(links: NonNullable<ProjectSummary['links']>): string[] {
	let others = 0;
	return links.map((group) => (group.role === 'Basis' ? BASIS_COLOR : CURVE_COLORS[1 + (others++ % (CURVE_COLORS.length - 1))]));
}

/**
 * A group in words: its name, that it is the Basis, or what it is linked with, and how many objects
 * it holds. A group with specifications in it says how many and is called by its service life, when
 * it holds one: a person looking for the specifications reads where they are.
 */
export function groupWords(name: string, basis: boolean, rows: string[], kinds: ReadonlyMap<string, string> = new Map()): string {
	const what = [basis ? 'Basis' : '', name].filter(Boolean).join(': ');
	// the shortest name says it best: what was made from an object carries its name and more
	const short = rows.reduce((a, b) => (b.length < a.length ? b : a));
	const specs = rows.filter((r) => SPECIFICATIONS.has(kinds.get(r) ?? '')).length;
	const lives = rows.filter((r) => kinds.get(r) === 'environment');
	if (!specs) return `${what || `Linked with ${short}`}, ${rows.length} objects`;
	const count = `${specs} ${specs === 1 ? 'specification' : 'specifications'}`;
	const others = rows.length - specs;
	return `${what || (lives.length === 1 ? `Service life ${lives[0]}` : `Linked with ${short}`)}: ${count}${others ? `, ${others} ${others === 1 ? 'other' : 'others'}` : ''}`;
}

/**
 * The spans to paint for `links`, given the tree's row `order`; groups with one row shown are left
 * out, and so are the groups in `rowed`, which the tree lists under a row of their own (`folders.ts`).
 * Colors are counted over every group, those included, so no other group's color moves.
 */
export function spans(links: ProjectSummary['links'] | undefined, order: string[], rowed: ReadonlySet<unknown> = new Set(), kinds: ReadonlyMap<string, string> = new Map()): Span[] {
	if (!links) return [];
	const colors = groupColors(links);
	const out: Span[] = [];
	for (const [k, group] of links.entries()) {
		if (rowed.has(group)) continue;
		const basis = group.role === 'Basis';
		const color = colors[k];
		const rows = order.filter((name) => group.members.includes(name));
		if (rows.length < 2) continue;
		out.push({ rows, color, bold: basis, name: group.name, words: groupWords(group.name, basis, rows, kinds), column: 0 });
	}
	out.sort((a, b) => order.indexOf(a.rows[0]) - order.indexOf(b.rows[0]));
	out.forEach((span, k) => (span.column = k % 2));
	return out;
}

/** A group's bracket within one of the tree's folders or sections. */
export interface Piece extends Span {
	/** The words are said once, at the first of a group's pieces in view. */
	lead: boolean;
}

/**
 * The spans cut where the tree puts a group's members in different places (`at`: each object's folder,
 * run or section), with the rows not in view left out: a bracket runs only down rows that stand
 * together, and the pieces of one group share its color. A group that lies in one test's folder and has
 * no name, or the name its run was recorded under (`runs`), has none, for the folder says as much.
 */
export function pieces(all: Span[], at: ReadonlyMap<string, { place: string; test: string | null }>, seen: ReadonlySet<string>, runs: ReadonlySet<string> = new Set()): Piece[] {
	const out: Piece[] = [];
	for (const span of all) {
		const tests = new Set(span.rows.map((r) => at.get(r)?.test ?? null));
		if (!span.bold && (!span.name || runs.has(span.name)) && tests.size === 1 && !tests.has(null)) continue;
		const places = new Map<string, string[]>();
		for (const row of span.rows) {
			if (!seen.has(row)) continue;
			const place = at.get(row)?.place ?? '';
			places.set(place, [...(places.get(place) ?? []), row]);
		}
		[...places.values()].forEach((rows, k) => out.push({ ...span, rows, lead: k === 0 }));
	}
	const order = [...seen];
	out.sort((a, b) => order.indexOf(a.rows[0]) - order.indexOf(b.rows[0]));
	out.forEach((piece, k) => (piece.column = k % 2));
	return out;
}

export interface Tick {
	/** The Matched Modes object's row. */
	row: string;
	/** Its sets' group colors, first set's first: one color is a solid tick, two a striped one. */
	colors: string[];
}

/**
 * A short bracket on each Matched Modes object's row, striped in the colors of the groups its two
 * shape sets are in, so the row reads as belonging to both (Brandon, 2026-11-14). One color when
 * both sets share a group or only one is grouped; none when neither is, or when the object is in a
 * group of its own (its group's bracket marks it).
 */
export function ticks(links: ProjectSummary['links'] | undefined, objects: ProjectSummary['objects']): Tick[] {
	if (!links) return [];
	const colors = groupColors(links);
	const colorOf = (name: string) => {
		const k = links.findIndex((g) => g.members.includes(name));
		return k < 0 ? null : colors[k];
	};
	const out: Tick[] = [];
	for (const o of objects) {
		if (!o.between || colorOf(o.name)) continue;
		const found = [...new Set(o.between.map(colorOf).filter((c): c is string => c !== null))];
		if (found.length) out.push({ row: o.name, colors: found });
	}
	return out;
}
