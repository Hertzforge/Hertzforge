/**
 * The project tree's selection: which objects, and within a data object which
 * records. A plain click selects only what was clicked, Cmd (Ctrl
 * elsewhere) adds or removes, Shift extends from the anchor through the rows between. Records
 * picked in an object's grid stand for that object: the object is selected with them, and
 * selecting the object's own row releases its picks, so a cell chosen minutes ago never turns a
 * later act on the object into one on that record.
 */

export interface Selection {
	/** The objects selected, in the order they were picked. */
	objects: string[];
	/** The records picked in each selected object's grid, by object; an object absent is whole. */
	records: Record<string, number[]>;
	/**
	 * A part of a geometry picked: a family, an element group, a solid, a mate, the nodes. Element
	 * groups picked together are `ids`, `id` being where a Shift range starts.
	 */
	part: { name: string; kind: string; id: string | number; ids?: (string | number)[] } | null;
	/** Where a Shift extension starts: the last row picked without Shift. */
	anchor: string | null;
}

export const EMPTY: Selection = { objects: [], records: {}, part: null, anchor: null };

export interface Modifiers {
	toggle?: boolean;
	extend?: boolean;
}

function without(selection: Selection, name: string): Selection {
	const records = { ...selection.records };
	delete records[name];
	return { ...selection, objects: selection.objects.filter((o) => o !== name), records };
}

/**
 * The part that stays picked when Cmd (Ctrl) adds or removes `name`: a geometry's element groups
 * stay picked with a shape set added beside them, and go when their geometry is taken out.
 */
function heldPart(selection: Selection, name: string): Selection['part'] {
	return selection.part && selection.part.name !== name ? selection.part : null;
}

/** An object's row clicked. `order` is every object's name as the tree lists them, for Shift. */
export function clickObject(selection: Selection, name: string, order: string[], mods: Modifiers = {}): Selection {
	if (mods.extend && selection.anchor && order.includes(selection.anchor)) {
		const a = order.indexOf(selection.anchor);
		const b = order.indexOf(name);
		// the rows from the anchor through the one clicked, in place of the last extension
		return { ...selection, objects: order.slice(Math.min(a, b), Math.max(a, b) + 1), part: null };
	}
	if (mods.toggle) {
		if (selection.objects.includes(name)) return { ...without(selection, name), part: heldPart(selection, name), anchor: name };
		return { ...selection, objects: [...selection.objects, name], part: heldPart(selection, name), anchor: name };
	}
	// the owner row means the whole object: its record picks go
	return { objects: [name], records: {}, part: null, anchor: name };
}

/**
 * A group's row clicked (`folders.ts`): its members stand for it. A plain click selects them all and
 * nothing else; Cmd (Ctrl) or Shift adds them to what is selected, or takes them out when they are
 * all selected already, so a second group's row picked with Cmd gives the two sets together.
 */
export function clickGroup(selection: Selection, members: string[], mods: Modifiers = {}): Selection {
	if (!members.length) return selection;
	if (mods.toggle || mods.extend) {
		if (members.every((m) => selection.objects.includes(m))) {
			let next = selection;
			for (const m of members) next = without(next, m);
			return { ...next, part: null, anchor: next.objects.at(-1) ?? null };
		}
		const objects = [...selection.objects, ...members.filter((m) => !selection.objects.includes(m))];
		const records = { ...selection.records };
		for (const m of members) delete records[m];
		return { objects, records, part: null, anchor: members[0] };
	}
	return { objects: [...members], records: {}, part: null, anchor: members[0] };
}

/** Whether every member of a group is selected, which is when its row shows as picked. */
export function groupIsPicked(selection: Selection, members: string[]): boolean {
	return members.length > 0 && members.every((m) => selection.objects.includes(m));
}

/** A cell of `name`'s grid clicked: record `index`. Shift extends the block from the anchor cell. */
export function clickRecord(
	selection: Selection,
	name: string,
	index: number,
	mods: Modifiers = {},
	block?: { from: number; to: number; grid: number[][] }
): Selection {
	const picked = selection.records[name] ?? [];
	let next: number[];
	if (mods.extend && block) next = Array.from(new Set([...picked, ...rectangle(block.grid, block.from, block.to)]));
	else if (mods.toggle) next = picked.includes(index) ? picked.filter((i) => i !== index) : [...picked, index];
	else next = [index];
	const objects = mods.toggle || mods.extend ? (selection.objects.includes(name) ? selection.objects : [...selection.objects, name]) : [name];
	const records = mods.toggle || mods.extend ? { ...selection.records, [name]: next } : { [name]: next };
	if (next.length === 0) delete records[name];
	return { objects, records, part: mods.toggle || mods.extend ? heldPart(selection, name) : null, anchor: name };
}

/**
 * A row or column header of `name`'s grid clicked: every record under it (`indices`, holes as
 * negative). A plain click picks those alone; Cmd (Ctrl) or Shift adds them to the records picked,
 * or takes them out when they are all picked already, as a group's row does for objects.
 */
export function clickRecords(selection: Selection, name: string, indices: number[], mods: Modifiers = {}): Selection {
	const wanted = indices.filter((i) => i >= 0);
	if (!wanted.length) return selection;
	const together = mods.toggle || mods.extend;
	const picked = selection.records[name] ?? [];
	let next: number[];
	if (!together) next = wanted;
	else if (wanted.every((i) => picked.includes(i))) next = picked.filter((i) => !wanted.includes(i));
	else next = [...picked, ...wanted.filter((i) => !picked.includes(i))];
	const objects = together ? (selection.objects.includes(name) ? selection.objects : [...selection.objects, name]) : [name];
	const records = together ? { ...selection.records, [name]: next } : { [name]: next };
	if (next.length === 0) delete records[name];
	return { objects, records, part: together ? heldPart(selection, name) : null, anchor: name };
}

/** The records in row `r` of a grid, holes left out. */
export function gridRow(grid: number[][], r: number): number[] {
	return (grid[r] ?? []).filter((i) => i >= 0);
}

/** The records in column `c` of a grid, holes left out. */
export function gridColumn(grid: number[][], c: number): number[] {
	return grid.map((row) => row[c]).filter((i) => i !== undefined && i >= 0);
}

/** The records in the rectangle of `grid` cells spanned by two record indices; holes left out. */
export function rectangle(grid: number[][], from: number, to: number): number[] {
	const at = (index: number) => {
		for (let r = 0; r < grid.length; r++) {
			const c = grid[r].indexOf(index);
			if (c >= 0) return { r, c };
		}
		return null;
	};
	const a = at(from);
	const b = at(to);
	if (!a || !b) return [to];
	const out: number[] = [];
	for (let r = Math.min(a.r, b.r); r <= Math.max(a.r, b.r); r++)
		for (let c = Math.min(a.c, b.c); c <= Math.max(a.c, b.c); c++) if (grid[r][c] >= 0) out.push(grid[r][c]);
	return out;
}

/**
 * A part of a geometry clicked: the geometry is selected, with the part named. Element groups take
 * the modifiers as objects do, within one geometry: Cmd (Ctrl) adds or takes one away, Shift picks
 * the run from the last one picked plainly. `order` is the geometry's groups as the tree lists them.
 * With Cmd or Shift the other objects selected stay, with their picks: element groups go with a
 * shape set picked beside them.
 */
/** The parts of a geometry picked together with Cmd (Ctrl) or Shift: element groups, and solids. */
const TOGETHER = new Set(['group', 'solid']);

export function clickPart(
	selection: Selection,
	name: string,
	kind: string,
	id: string | number,
	mods: Modifiers = {},
	order: (string | number)[] = []
): Selection {
	const was = selection.part;
	const together = mods.toggle || mods.extend;
	const others = together ? selection.objects.filter((o) => o !== name) : [];
	const objects = [name, ...others];
	const records: Record<string, number[]> = {};
	for (const other of others) if (selection.records[other]) records[other] = selection.records[other];
	if (TOGETHER.has(kind) && was?.kind === kind && was.name === name && (mods.toggle || mods.extend)) {
		const held = was.ids ?? [was.id];
		let ids: (string | number)[];
		if (mods.extend) {
			const a = order.indexOf(was.id);
			const b = order.indexOf(id);
			ids = a < 0 || b < 0 ? [...held, id] : order.slice(Math.min(a, b), Math.max(a, b) + 1);
		} else ids = held.includes(id) ? held.filter((g) => g !== id) : [...held, id];
		if (!ids.length) return { objects, records, part: null, anchor: name };
		const anchor = ids.includes(was.id) ? was.id : ids[0];
		return { objects, records, part: { name, kind, id: anchor, ...(ids.length > 1 ? { ids } : {}) }, anchor: name };
	}
	return { objects, records, part: { name, kind, id }, anchor: name };
}

/** Whether a part is picked: the one part, or one of the element groups or solids picked together. */
export function partIsPicked(selection: Selection, name: string, kind: string, id: string | number): boolean {
	const part = selection.part;
	return !!part && part.name === name && part.kind === kind && (part.ids ? part.ids.includes(id) : part.id === id);
}

/** The picked part as the service reads it: `{kind, id}`, and `ids` for groups or solids picked together. */
export function partForService(selection: Selection): { kind: string; id: string | number; ids?: (string | number)[] } | null {
	const part = selection.part;
	if (!part) return null;
	return part.ids ? { kind: part.kind, id: part.id, ids: part.ids } : { kind: part.kind, id: part.id };
}

/** The project's objects changed: anything selected that is gone leaves the selection. */
export function pruned(selection: Selection, names: string[]): Selection {
	const objects = selection.objects.filter((o) => names.includes(o));
	if (objects.length === selection.objects.length && (!selection.part || names.includes(selection.part.name))) return selection;
	const records: Record<string, number[]> = {};
	for (const name of objects) if (selection.records[name]) records[name] = selection.records[name];
	return {
		objects,
		records,
		part: selection.part && names.includes(selection.part.name) ? selection.part : null,
		anchor: selection.anchor && names.includes(selection.anchor) ? selection.anchor : null
	};
}

/** An object renamed: the selection follows it. */
export function renamed(selection: Selection, from: string, to: string): Selection {
	if (!selection.objects.includes(from) && selection.anchor !== from) return selection;
	const records: Record<string, number[]> = {};
	for (const [name, picks] of Object.entries(selection.records)) records[name === from ? to : name] = picks;
	return {
		objects: selection.objects.map((o) => (o === from ? to : o)),
		records,
		part: selection.part?.name === from ? { ...selection.part, name: to } : selection.part,
		anchor: selection.anchor === from ? to : selection.anchor
	};
}

/** What a geometry lists one a row under its parts, each marked apart (`viz/marks.svelte.ts`). */
export type Listed = 'nodes' | 'systems' | 'elements';

/**
 * The lists a tree row stands for whole: an object's row every list it holds, the Nodes row its
 * nodes, the coordinate systems row its systems, a family's or a group's row its elements. When
 * such a row is picked, what was marked among them is no longer picked apart from it.
 */
export function listsHeld(kind: string, id?: string | number): Listed[] {
	if (kind === 'object') return ['nodes', 'systems', 'elements'];
	if (kind === 'part' && id === 'nodes') return ['nodes'];
	if (kind === 'part' && id === 'coordinate_systems') return ['systems'];
	if (kind === 'family' || kind === 'group') return ['elements'];
	return [];
}
