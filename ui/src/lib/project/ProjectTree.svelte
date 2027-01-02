<script lang="ts">
	/**
	 * The project tree: a folder for each test, with its setup, its channel table and its runs, then
	 * every other object in the section its kind is read in (`testTree.ts`): one row per object,
	 * each wearing its kind's icon, opening into what it holds. A run opens into its results, and
	 * says how it ended and where it ran in words. A geometry opens into its
	 * nodes, coordinate systems, element families with their element groups, solids and mated
	 * surfaces; a data object into a grid of its records, each cell wearing what that record
	 * measures; a shape set into its modes; a channel table into its channels. What is selected here
	 * is what the rest of the window works on: a click selects one row, Cmd (Ctrl elsewhere) adds or
	 * removes, Shift extends; a cell picks a record and stands for its object. A double-click opens the
	 * object where it is read; the row picked has a menu (a right click has it too) with Open, Rename
	 * and Delete, and the rest of the acts on a selection are offered beside the tree.
	 * A group of time histories and nothing else is listed under a row of its own (`folders.ts`),
	 * which opens and closes on them, picks them all with a click (Cmd or Shift adds them, so two
	 * groups are two sets) and names the group by a double-click; it wears no bracket.
	 */
	import { simulation } from '$lib/app/simulation.svelte';
	import { isMac } from '$lib/platform';
	import type { AppState, SubName } from '$lib/app/state.svelte';
	import type { ProjectChildren, ProjectObject, ProjectRun, ProjectTest, SolidRow } from '$lib/protocol/types';
	import { moduleOf, moduleTitle } from '$lib/app/projectTests.svelte';
	import type { Modifiers } from './selection';
	import { tick } from 'svelte';
	import { nameParts } from './names';
	import { holdsSaid, nameSaid } from './runNames';
	import { pieces, spans, ticks } from './brackets';
	import { alsoSaid, changedSince, leftSaid, placesOf, rowsShown, runKey, runSource, runTime, testKey, treeRows, type ObjectRow } from './testTree';
	import { treeOpen } from './treeOpen.svelte';
	import { draggedElements, movesInto } from './elementDrag';
	import { landsBefore, reordered } from './order';
	import { folderLabel, historyFolders, type Folder } from './folders';
	import Glyph from './Glyph.svelte';
	import Icon from '$lib/shell/Icon.svelte';
	import MenuItem from '$lib/acquire/screen/MenuItem.svelte';
	import Popover from '$lib/acquire/screen/Popover.svelte';
	import { counted } from './counts';
	import { ICON_WORDS, objectIcon, solidIcon } from './icons';
	import { gridColumn, gridRow, groupIsPicked, listsHeld, partIsPicked, type Listed } from './selection';
	import { mark, marked } from '$lib/viz/marks.svelte';
	import { markedBy, markedRun } from '$lib/viz/pick';
	import { baseName, canDragOut } from './files';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const p = $derived(app.project);
	const objects = $derived(new Map((p.summary?.objects ?? []).map((o) => [o.name, o])));
	/** Every row there is, and those in view: what stands in a closed test or run is not. */
	const all = $derived(treeRows(p.summary));
	const rows = $derived(rowsShown(all, treeOpen.isOpen));
	const at = $derived(placesOf(all));
	const inView = $derived(rows.filter((r): r is ObjectRow => r.row === 'object'));
	const rowOf = $derived(new Map(all.flatMap((r) => (r.row === 'object' ? [[r.name, r] as const] : []))));
	const order = $derived(inView.map((r) => r.name));
	/** The groups listed under a row of their own, by the member the row stands above and by each member. */
	const folders = $derived(historyFolders(p.summary?.objects ?? [], p.summary?.links, order).filter((f) => f.members.every((m) => at.get(m)?.place === at.get(f.members[0])?.place)));
	const folderAt = $derived(new Map(folders.map((f) => [f.members[0], f])));
	const folderOf = $derived(new Map(folders.flatMap((f) => f.members.map((m) => [m, f] as const))));
	/** The group rows closed, by their key; a group's row is open until it is closed. */
	let closedFolders = $state<Set<string>>(new Set());
	/** How the object `name` is flagged for a simulation, or null. */
	function simulated(name: string): { what: string; title: string; part: boolean } | null {
		const f = simulation.flags;
		if (f.plant?.source === name) {
			return f.plant.modes
				? { what: 'plant', part: true, title: `${f.plant.modes.length} of its modes are the structure a simulation runs on` }
				: { what: 'plant', part: false, title: 'The structure a simulation runs on, every mode' };
		}
		if (f.table === name) return { what: 'table', part: false, title: 'The channel table a simulation runs on: the structure is driven at its Drive rows, or at its force references when it has none' };
		if (f.specification === name) return { what: 'specification', part: false, title: 'The specification a simulation controls to' };
		return null;
	}

	function toggleFolder(f: Folder) {
		const next = new Set(closedFolders);
		if (next.has(f.key)) next.delete(f.key);
		else next.add(f.key);
		closedFolders = next;
	}
	/** The group row being named, by its key, and the text typed. */
	let namingFolder = $state<string | null>(null);
	let folderText = $state('');
	function startFolderName(f: Folder) {
		namingFolder = f.key;
		folderText = f.name;
	}
	async function commitFolderName(f: Folder) {
		// Enter, then the blur as the field goes, or Escape and then the blur: named once, or not at all
		if (namingFolder !== f.key) return;
		const text = folderText.trim();
		namingFolder = null;
		if (text !== f.name) await p.nameGroup(f.members[0], text);
	}
	function folderClick(e: MouseEvent, f: Folder) {
		if (namingFolder === f.key || justDragged) return;
		p.clickGroup(f.members, mods(e));
	}
	function folderKey(e: KeyboardEvent, f: Folder) {
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			p.clickGroup(f.members, { toggle: isMac ? e.metaKey : e.ctrlKey, extend: e.shiftKey });
		} else if (e.key === 'ArrowRight' && closedFolders.has(f.key)) toggleFolder(f);
		else if (e.key === 'ArrowLeft' && !closedFolders.has(f.key)) toggleFolder(f);
		else if (e.key === 'F2') startFolderName(f);
	}

	// what is picked from elsewhere (a run opened from its screen) is seen: the test and the run it stands in open
	let revealed = '';
	$effect(() => {
		const names = p.selection.objects;
		const key = names.join('\u0000');
		if (key === revealed) return;
		revealed = key;
		for (const name of names) treeOpen.reveal(rowOf.get(name)?.under ?? []);
	});

	/** The setup row of the test a setup screen is on: it is open there. */
	const openHere = $derived.by(() => {
		const screen = app.workspace === 'acquire' && app.config.control ? app.tests.screen : null;
		return screen && screen !== 'chooser' && screen !== 'configure' && screen !== 'calibrate' ? (app.projectTests.at(moduleOf(screen))?.id ?? null) : null;
	});

	/** The test being named on its row, and the text typed. */
	let namingTest = $state<string | null>(null);
	let testText = $state('');
	function startTestName(test: ProjectTest) {
		namingTest = test.id;
		testText = test.name;
	}
	async function commitTestName(test: ProjectTest) {
		if (namingTest !== test.id) return;
		namingTest = null;
		await app.projectTests.rename(test, testText);
	}
	/** A menu's item: what it does is done of the row the menu was for, and the menu goes with it. */
	function chosen(act: () => void) {
		act();
		testMenu = rowMenu = null;
	}
	let testMenu = $state<{ test: ProjectTest; from: HTMLElement } | null>(null);
	function testKeys(e: KeyboardEvent, test: ProjectTest) {
		const key = testKey(test.id);
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			p.pickTest(test.id);
		} else if (e.key === 'ArrowRight') treeOpen.set(key, true);
		else if (e.key === 'ArrowLeft') treeOpen.set(key, false);
		else if (e.key === 'F2') startTestName(test);
		else if (e.key === 'Delete' || e.key === 'Backspace') {
			e.preventDefault();
			void app.projectTests.remove(test);
		}
	}
	function testContext(e: MouseEvent, test: ProjectTest) {
		if (namingTest === test.id) return;
		e.preventDefault();
		p.pickTest(test.id);
		testMenu = { test, from: e.currentTarget as HTMLElement };
	}

	/** What a run's row stands over: its results, and what of it is still in its folder. */
	const holdsRows = $derived(new Set(all.flatMap((r) => r.under)));
	/** The run whose row this is, or null for every other object. */
	const runAt = (name: string): ProjectRun | null => {
		const row = rowOf.get(name);
		return row?.as === 'run' ? (row.run ?? null) : null;
	};
	const isOpen = (o: ProjectObject): boolean => (runAt(o.name) ? treeOpen.isOpen(runKey(o.name)) : p.expanded.has(o.name));
	const canOpen = (o: ProjectObject): boolean => (runAt(o.name) ? holdsRows.has(runKey(o.name)) : !!o.opens);
	function twist(o: ProjectObject) {
		if (runAt(o.name)) treeOpen.toggle(runKey(o.name));
		else p.toggleExpanded(o.name);
	}
	/** Rows called by their place in a test are not renamed: the test is, and an object of a section. */
	const renames = (name: string): boolean => !rowOf.get(name)?.as;
	/** Delete a run by its row and what stands under it goes too, for the row stands for the whole run. */
	function removePicked() {
		const picked = p.selection.objects;
		if (!Object.keys(p.selection.records).length && !p.selection.part) {
			const runs = new Set(picked.filter((name) => runAt(name)));
			const under = all.flatMap((r) => (r.row === 'object' && !r.as && r.run && runs.has(r.run.record) ? [r.name] : []));
			if (under.some((name) => !picked.includes(name))) p.pick([...new Set([...picked, ...under])]);
		}
		void p.removeSelected();
	}

	const ROLE_WORD = { reference: 'ref', response: 'resp', monitor: 'mon' } as const;

	function mods(e: MouseEvent) {
		return { toggle: isMac ? e.metaKey : e.ctrlKey, extend: e.shiftKey };
	}

	/** A list of sub-items as a grid one column wide, so Shift picks the run between two of them as it does a grid's block. */
	function column(indices: number[]): number[][] {
		return indices.map((i) => [i]);
	}

	function clickSub(name: string, kind: string, id: string | number, m: Modifiers = {}, ids: (string | number)[] = []) {
		p.clickPart(name, kind, id, m, ids);
		unmarkHeld(name, kind, id);
	}

	/** A row that stands for listed rows picked: what was marked among them goes, the row now standing for them all. */
	function unmarkHeld(name: string, kind: string, id?: string | number) {
		for (const list of listsHeld(kind, id)) if (marked(partLink(list, name)).length) mark(partLink(list, name), []);
	}

	/** The rows opened onto what they list (a geometry's nodes, its coordinate systems, a group's elements), each by its key. */
	let listsOpen = $state<string[]>([]);
	const listKey = (name: string, kind: string, id: string | number) => `${name}\u0000${kind}\u0000${id}`;
	const toggleList = (key: string) => (listsOpen = listsOpen.includes(key) ? listsOpen.filter((k) => k !== key) : [...listsOpen, key]);
	/** The link a list's marks are kept under, the service's `part_link`: the 3-D view and the node table mark with the same one. */
	const partLink = (kind: Listed, name: string) => `${kind}:${name}`;
	/** Where a Shift run starts in each list: the last row clicked there without Shift. */
	const anchors: Record<string, number> = {};

	/**
	 * A listed row clicked (a node, a coordinate system, an element): it is marked, in the 3-D
	 * view and for a node in the node table with it. Cmd (Ctrl) puts it in or takes it out, Shift
	 * marks the run from the last one clicked in that list. What holds it (the nodes, the systems,
	 * the element's group) is what is selected, unless it already is (its table may be open).
	 */
	function clickListed(name: string, kind: Listed, holder: { kind: string; id: string | number }, id: number, m: Modifiers, order: number[]) {
		if (!partPicked(name, holder.kind, holder.id)) p.clickPart(name, holder.kind, holder.id);
		const link = partLink(kind, name);
		const from = anchors[link];
		if (m.extend && from !== undefined) mark(link, markedRun(order, from, id));
		else {
			anchors[link] = id;
			// the row it stands at among them, which a long table scrolls to
			mark(link, markedBy(marked(link), id, !!m.toggle), m.toggle ? undefined : order.indexOf(id));
		}
	}

	function rowClick(e: MouseEvent, o: ProjectObject) {
		if (p.renaming === o.name || justDragged) return;
		p.clickObject(o.name, order, mods(e));
		unmarkHeld(o.name, 'object');
	}

	/** The row whose menu is open, and what it hangs from: its button, or the row a right click was on. */
	let rowMenu = $state<{ name: string; from: HTMLElement } | null>(null);
	/** A right click, or the keyboard's menu key: the row is picked, unless it is among those picked, and its menu opens. */
	function rowContext(e: MouseEvent, o: ProjectObject) {
		if (p.renaming === o.name) return;
		e.preventDefault();
		if (!p.selection.objects.includes(o.name)) p.clickObject(o.name, order);
		rowMenu = { name: o.name, from: e.currentTarget as HTMLElement };
	}

	function rowKey(e: KeyboardEvent, o: ProjectObject) {
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			p.clickObject(o.name, order, { toggle: isMac ? e.metaKey : e.ctrlKey, extend: e.shiftKey });
			unmarkHeld(o.name, 'object');
		} else if (e.key === 'ArrowRight' && canOpen(o) && !isOpen(o)) twist(o);
		else if (e.key === 'ArrowLeft' && canOpen(o) && isOpen(o)) twist(o);
		else if (e.key === 'F2') {
			if (renames(o.name)) startRename(o.name);
		}
		else if ((e.key === 'Delete' || e.key === 'Backspace') && p.selection.objects.length) {
			// Delete deletes: the journal keeps what went
			e.preventDefault();
			removePicked();
		}
	}

	/** Cmd-C copies the selected objects, Cmd-V pastes them as copies; typing in a field is left alone. */
	function treeKey(e: KeyboardEvent) {
		const target = e.target as HTMLElement | null;
		if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return;
		const cmd = isMac ? e.metaKey : e.ctrlKey;
		if (!cmd || e.altKey || e.shiftKey) return;
		if (e.key === 'c' || e.key === 'C') {
			if (p.copySelection()) e.preventDefault();
		} else if (e.key === 'v' || e.key === 'V') {
			// the paste lands in a hidden field, which gets the clipboard's text with it (a column of
			// DOFs from a spreadsheet); reading the clipboard from a key press is refused, or asked
			// about, by the webview. Without a paste to it soon, the paste goes ahead without text
			pasteDone = false;
			pasteCatch?.focus();
			setTimeout(() => {
				if (!pasteDone) catchPaste('');
			}, 250);
		}
	}

	let pasteCatch = $state<HTMLTextAreaElement | null>(null);
	let pasteDone = false;
	function catchPaste(text: string) {
		if (pasteDone) return;
		pasteDone = true;
		if (pasteCatch) pasteCatch.value = '';
		treeBox?.focus();
		void p.paste(text);
	}

	/**
	 * A row dragged with the pointer: past a few pixels it carries the selection it is in (or itself),
	 * the row under the pointer lights as the drop target, and letting go there moves the dragged
	 * objects into that object's group; letting go on the tree's empty part takes them out of theirs.
	 * The pointer, not HTML5 drag and drop, since the desktop window takes native drags for files.
	 */
	let dragging = $state<string[] | null>(null);
	let dropOn = $state<string | null>(null);
	let dropOut = $state(false);
	/** The row the bar sits above, where the dragged objects will land: null at the bottom, undefined when letting go moves nothing. */
	const place = $derived.by(() => {
		if (!dragging) return undefined;
		const links = p.summary?.links;
		const target = dropOn ?? (dropOut && (links ?? []).some((g) => g.members.some((m) => dragging?.includes(m))) ? null : undefined);
		// what a test calls its setup, its table or a run stays where it is: only its bracket changes
		if (target === undefined || rowOf.get(dragging[0])?.as) return undefined;
		const home = at.get(dragging[0])?.place;
		const near = (p.summary?.objects ?? []).filter((o) => at.get(o.name)?.place === home && !rowOf.get(o.name)?.as);
		const before = landsBefore(near, links, dragging, target);
		// the bottom of its own section, which is the tree's bottom for the last one alone
		return before === null && at.get(order.at(-1) ?? '')?.place !== home ? undefined : before;
	});
	/** A solid being dragged among its siblings (the drag in the tree): a subtraction cuts the rest
	 * from the first. */
	let solidDrag: { name: string; id: number; within: number | null; ids: number[]; y: number; moved: boolean } | null = null;
	let solidPlace = $state<{ name: string; within: number | null; before: number | null } | null>(null);
	let solidDragged = false;
	function solidDown(e: PointerEvent, name: string, id: number, within: number | null, ids: number[]) {
		if (e.button !== 0 || ids.length < 2) return;
		e.stopPropagation();
		solidDrag = { name, id, within, ids, y: e.clientY, moved: false };
		(e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
	}
	function solidMove(e: PointerEvent) {
		const drag = solidDrag;
		if (!drag) return;
		e.stopPropagation();
		if (!drag.moved && Math.abs(e.clientY - drag.y) < 6) return;
		drag.moved = true;
		const row = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>('[data-solid]');
		if (!row || row.dataset.solidOf !== `${drag.name}|${drag.within ?? ''}`) {
			solidPlace = null;
			return;
		}
		const over = Number(row.dataset.solid);
		const box = row.getBoundingClientRect();
		const after = e.clientY > box.top + box.height / 2;
		const next = drag.ids[drag.ids.indexOf(over) + 1] ?? null;
		solidPlace = { name: drag.name, within: drag.within, before: after ? next : over };
	}
	function solidUp(e: PointerEvent) {
		const drag = solidDrag;
		const place = solidPlace;
		solidDrag = null;
		solidPlace = null;
		if (!drag) return;
		e.stopPropagation();
		if (!drag.moved) return;
		solidDragged = true;
		setTimeout(() => (solidDragged = false), 0);
		if (!place) return;
		const order = reordered(drag.ids, drag.id, place.before);
		if (order.some((id, k) => id !== drag.ids[k])) void p.reorderSolids(drag.name, order, drag.within);
	}
	/**
	 * Elements dragged onto an element group: from an element's row, the elements marked (or that
	 * one) move into the group let go on, of the same geometry; the group lights while it is under
	 * the pointer.
	 */
	let elementDrag: { name: string; ids: number[]; x: number; y: number; moved: boolean } | null = null;
	let elementDrop = $state<string | null>(null);
	let elementDragged = false;
	function elementDown(e: PointerEvent, name: string, id: number) {
		if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
		e.stopPropagation();
		elementDrag = { name, ids: draggedElements(marked(partLink('elements', name)), id), x: e.clientX, y: e.clientY, moved: false };
		(e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
	}
	function elementMove(e: PointerEvent) {
		const drag = elementDrag;
		if (!drag) return;
		e.stopPropagation();
		if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 6) return;
		drag.moved = true;
		const row = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>('[data-group-of]');
		elementDrop = row && row.dataset.groupOf?.startsWith(`${drag.name}|`) ? row.dataset.groupOf : null;
	}
	function elementUp(e: PointerEvent) {
		const drag = elementDrag;
		const target = elementDrop;
		elementDrag = null;
		elementDrop = null;
		if (!drag) return;
		e.stopPropagation();
		if (!drag.moved) return;
		elementDragged = true;
		setTimeout(() => (elementDragged = false), 0);
		if (!target) return;
		const group = Number(target.slice(drag.name.length + 1));
		const kids = p.children[drag.name];
		const groups = kids?.kind === 'geometry' ? kids.families.flatMap((f) => f.groups) : [];
		if (movesInto(groups, drag.ids, group)) void p.moveElements(drag.name, drag.ids, group);
	}
	let dragFrom: { name: string; x: number; y: number; id: number } | null = null;
	let justDragged = false;
	function dragDown(e: PointerEvent, o: ProjectObject) {
		if (e.button !== 0 || p.renaming === o.name) return;
		dragFrom = { name: o.name, x: e.clientX, y: e.clientY, id: e.pointerId };
	}
	/** Objects dragged out of the window, while the button stays down: their files are being written. */
	let outHeld = false;
	/** Whether the pointer has reached the window's edge, where a drag in the tree becomes a drag out of it. */
	function atEdge(e: PointerEvent): boolean {
		return e.clientX <= 1 || e.clientY <= 1 || e.clientX >= innerWidth - 2 || e.clientY >= innerHeight - 2;
	}
	function dragMove(e: PointerEvent) {
		if (!dragFrom) return;
		if (!dragging) {
			if (Math.hypot(e.clientX - dragFrom.x, e.clientY - dragFrom.y) < 6) return;
			dragging = p.isSelected(dragFrom.name) ? [...p.selection.objects] : [dragFrom.name];
			(e.currentTarget as HTMLElement).setPointerCapture?.(dragFrom.id);
		}
		if (atEdge(e) && canDragOut()) {
			// out of the window: each object saved where it is let go (Brandon, 2026-11-11)
			const names = dragging;
			(e.currentTarget as HTMLElement).releasePointerCapture?.(dragFrom.id);
			dragging = null;
			dropOn = null;
			dropOut = false;
			dragFrom = null;
			outHeld = true;
			void p.dragOut({ names }, () => outHeld).finally(() => (outHeld = false));
			return;
		}
		const over = document.elementFromPoint(e.clientX, e.clientY);
		const row = over?.closest<HTMLElement>('[data-testid^="object-"]');
		// a group's row stands for the group: letting go on it moves the dragged objects into it
		const name = row?.dataset.testid?.slice('object-'.length) ?? over?.closest<HTMLElement>('[data-folder-of]')?.dataset.folderOf ?? null;
		dropOn = name && !dragging.includes(name) ? name : null;
		dropOut = !name && overBlank(e);
	}
	/** Whether the pointer is on the panel's blank space, from the tree's top down, where letting go takes the dragged objects out of their groups. */
	function overBlank(e: PointerEvent): boolean {
		if (!treeBox || e.clientY < treeBox.getBoundingClientRect().top) return false;
		return (treeBox.closest('aside') ?? treeBox).contains(document.elementFromPoint(e.clientX, e.clientY));
	}
	function dragUp(e: PointerEvent) {
		outHeld = false;
		const moving = dragging;
		const target = dropOn;
		const inside = overBlank(e);
		dragging = null;
		dropOn = null;
		dropOut = false;
		dragFrom = null;
		if (!moving) return;
		justDragged = true;
		setTimeout(() => (justDragged = false), 0);
		if (target) void p.moveInto(moving, target);
		else if (inside) void p.moveInto(moving, null);
	}

	/** A DOF label in a grid being typed over: the object and the row, and the text. */
	let dofEdit = $state<{ name: string; row: number } | null>(null);
	let dofText = $state('');
	function startDof(name: string, row: number, dof: string) {
		dofEdit = { name, row };
		dofText = dof;
	}
	async function commitDof(kids: Extract<ProjectChildren, { kind: 'grid' }>) {
		const edit = dofEdit;
		dofEdit = null;
		if (!edit) return;
		const was = kids.rows[edit.row];
		const next = dofText.trim();
		if (!was || !next || next === was.dof) return;
		await p.renameDof(edit.name, was.dof, next, was.quantity === 'unknown' ? '' : was.quantity);
	}

	let newName = $state('');
	function startRename(name: string) {
		p.renaming = name;
		// the field opens on the words the row shows; left as they are, the object keeps its name
		newName = nameSaid(name);
		p.renameError = null;
	}
	// a name typed over is applied when its field is left, by Enter or by a click elsewhere, as the
	// project's name and a DOF label are; Escape alone leaves it as it was. Each commit clears its
	// field's state first, so the blur that follows Enter or Escape finds nothing to apply
	async function commitRename() {
		const name = p.renaming;
		const to = newName.trim();
		if (name && refusedName === to && p.renameError) {
			// the field left with the name just refused still in it: the object keeps its own
			p.renaming = null;
			p.renameError = null;
			return;
		}
		p.renaming = null;
		if (!name || !to || to === name || to === nameSaid(name)) return;
		if (await p.rename(name, to)) {
			// the row is another once its object has another name
			await tick();
			backTo(treeBox?.querySelector<HTMLElement>(`[data-testid="object-${CSS.escape(to)}"]`));
			return;
		}
		// refused (the name is in use): the field again, with what was typed and why
		refusedName = to;
		p.renaming = name;
	}
	let refusedName = '';
	/** A photo's name typed over in its row (double-click, or F2 on the picked photo). */
	function startPartRename(name: string, index: number, current: string) {
		p.renamingPart = { name, index };
		newName = current;
	}
	async function commitPartRename(current: string) {
		const part = p.renamingPart;
		const to = newName.trim();
		p.renamingPart = null;
		if (part && to && to !== current) await p.renamePart(part.name, part.index, to);
	}
	// anything with a name of its own is named on its row: a double-click, or F2 on it (Brandon, 2026-11-17)
	let subDone: ((to: string) => Promise<unknown>) | null = null;
	function startSub(name: string, kind: SubName, id: number, current: string, done?: (to: string) => Promise<unknown>) {
		p.renamingSub = { name, kind, id };
		newName = current;
		subDone = done ?? ((to) => p.renameSub(name, kind as Exclude<SubName, 'channel'>, id, to));
	}
	async function commitSub(current: string) {
		const done = subDone;
		const to = newName.trim();
		const was = p.renamingSub;
		p.renamingSub = null;
		subDone = null;
		if (was && done && to && to !== current) await done(to);
	}
	const naming = (name: string, kind: SubName, id: number) => p.renamingSub?.name === name && p.renamingSub.kind === kind && p.renamingSub.id === id;
	/** F2 on a sub-item's row starts its name, as a double-click does. */
	function subKey(e: KeyboardEvent, start: () => void, enter: () => void) {
		if (e.key === 'Enter') enter();
		else if (e.key === 'F2') {
			e.stopPropagation();
			start();
		}
	}
	function focusAndSelect(node: HTMLInputElement) {
		const row = node.closest<HTMLElement>('[role="treeitem"]');
		node.focus();
		node.select();
		// the field goes with Enter or Escape: the row it was in takes the focus, and the keys go on from there
		node.addEventListener('keydown', (e) => {
			if (e.key === 'Enter' || e.key === 'Escape') void tick().then(() => backTo(row));
		});
	}
	/** The focus on a row where nothing else has taken it since. */
	function backTo(row: HTMLElement | null | undefined) {
		if (row?.isConnected && (!document.activeElement || document.activeElement === document.body)) row.focus();
	}

	/** The link brackets: each group's members as rows, and where those rows sit, measured after each render. */
	const painted = $derived(
		pieces(
			spans(p.summary?.links, [...rowOf.keys()], new Set(folders.map((f) => f.group)), new Map((p.summary?.objects ?? []).map((o) => [o.name, o.kind]))),
			at,
			new Set(order),
			new Set([...(p.summary?.tests ?? []).flatMap((t) => t.runs), ...(p.summary?.runs ?? [])].flatMap((r) => (r.run_folder ? [baseName(r.run_folder)] : [])))
		)
	);
	/** The striped brackets on Matched Modes rows, in the colors of both sets' groups. */
	const striped = $derived(ticks(p.summary?.links, p.summary?.objects ?? []));
	const groupAt = $derived(new Map(painted.filter((s) => s.lead).map((s) => [s.rows[0], s])));
	let treeBox = $state<HTMLDivElement | null>(null);
	const rowBoxes = new Map<string, HTMLDivElement>();
	let centers = $state<Record<string, number>>({});
	let treeHeight = $state(0);
	function rowBox(node: HTMLDivElement, name: string) {
		rowBoxes.set(name, node);
		return {
			update(next: string) {
				rowBoxes.delete(name);
				name = next;
				rowBoxes.set(name, node);
			},
			destroy() {
				rowBoxes.delete(name);
			}
		};
	}
	function measure() {
		if (!treeBox) return;
		const top = treeBox.getBoundingClientRect().top;
		const next: Record<string, number> = {};
		for (const [name, node] of rowBoxes) {
			const r = node.getBoundingClientRect();
			next[name] = r.top - top + r.height / 2;
		}
		centers = next;
		treeHeight = treeBox.scrollHeight;
	}
	$effect(() => {
		// rows move when objects, open rows or their children change
		void [p.summary, p.expanded, p.children, painted, striped, rows];
		void tick().then(measure);
	});
	$effect(() => {
		if (!treeBox) return;
		const watch = new ResizeObserver(() => measure());
		watch.observe(treeBox);
		return () => watch.disconnect();
	});
	const issueOf = (name: string) => p.summary?.objects.find((o) => o.name === name)?.issue;
	const bad = (name: string, index: number) => (issueOf(name)?.sub_items ?? []).includes(index);

	const picked = (name: string, index: number) => (p.selection.records[name] ?? []).includes(index);
	/** A grid header shows as picked when every record under it is. */
	const allPicked = (name: string, indices: number[]) => indices.length > 0 && indices.every((i) => picked(name, i));
	const partPicked = (name: string, kind: string, id: string | number) => partIsPicked(p.selection, name, kind, id);
	const held = (name: string): ProjectChildren | undefined => p.children[name];
	const roleWord = (role?: string) => (role ? ROLE_WORD[role as keyof typeof ROLE_WORD] : '');
</script>

<!-- what a row of a geometry lists, one a row: each is marked by a click, with its list's link -->
{#snippet entries(name: string, kind: Listed, holder: { kind: string; id: string | number }, ids: number[], label: (id: number, i: number) => string, glyph: string, depth: number, more: string, level: number)}
	{@const on = new Set(marked(partLink(kind, name)))}
	<div class="entries" role="group" data-testid="{kind}-{name}{holder.kind === 'group' ? `-${holder.id}` : ''}">
		{#each ids as id, i (id)}
			<div class="sub" class:picked={on.has(id)} style="--depth: {depth}" role="treeitem" aria-level={level + depth} aria-selected={on.has(id)} tabindex="-1" data-testid="{kind}-{name}-{id}"
				onpointerdown={kind === 'elements' ? (e) => elementDown(e, name, id) : undefined} onpointermove={kind === 'elements' ? elementMove : undefined} onpointerup={kind === 'elements' ? elementUp : undefined}
				onclick={(e) => !elementDragged && clickListed(name, kind, holder, id, mods(e), ids)} onkeydown={(e) => e.key === 'Enter' && clickListed(name, kind, holder, id, {}, ids)}>
				<Glyph name={glyph} of="child" parent="geometry" size={14} />
				<span class="label">{label(id, i)}</span>
			</div>
		{/each}
		{#if more}<p class="note" style="padding-left: {8 + 14 * depth}px">{more}</p>{/if}
	</div>
{/snippet}

<!-- the modes a solve did not reach, picked with the modes as the index after the last -->
{#snippet residualRow(name: string, index: number, range: number[][] | undefined, level: number)}
	<div class="sub" class:picked={picked(name, index)} role="treeitem" aria-level={level} aria-selected={picked(name, index)} tabindex="-1" data-testid="residual-{name}"
		title="The flexibility of the modes the solve did not reach, from the model. Picked with the modes, or with the object picked whole, it is included."
		onclick={(e) => p.clickRecord(name, index, mods(e), range)} onkeydown={(e) => e.key === 'Enter' && p.clickRecord(name, index)}>
		<Glyph name="mode" of="child" parent="shape_set" size={14} />
		<span class="label">Residual</span>
		<span class="dim desc">the modes not solved</span>
	</div>
{/snippet}

<!-- the menu of the one row picked -->
{#snippet dots(o: ProjectObject, said: string, on: boolean)}
	{#if on && p.selection.objects.length === 1}
		<button type="button" class="btn ghost icon sm dots" aria-haspopup="menu" aria-expanded={rowMenu?.name === o.name} aria-label="{said} menu" title="What can be done with it" data-testid="row-menu-{o.name}" onpointerdown={(e) => e.stopPropagation()} ondblclick={(e) => e.stopPropagation()} onkeydown={(e) => e.stopPropagation()} onclick={(e) => { e.stopPropagation(); rowMenu = rowMenu ? null : { name: o.name, from: e.currentTarget }; }}>
			<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><g fill="currentColor"><circle cx="3" cy="7" r="1.3" /><circle cx="7" cy="7" r="1.3" /><circle cx="11" cy="7" r="1.3" /></g></svg>
		</button>
	{/if}
{/snippet}

{#snippet subField(what: string, current: string)}
	<input
		class="field rename"
		aria-label="New name for {what}"
		data-testid="rename-sub-field"
		bind:value={newName}
		use:focusAndSelect
		onclick={(e) => e.stopPropagation()}
		ondblclick={(e) => e.stopPropagation()}
		onpointerdown={(e) => e.stopPropagation()}
		onkeydown={(e) => {
			e.stopPropagation();
			if (e.key === 'Enter') void commitSub(current);
			if (e.key === 'Escape') p.renamingSub = null;
		}}
		onblur={() => void commitSub(current)}
	/>
{/snippet}

{#snippet solidRows(name: string, solids: SolidRow[], depth: number, level: number, within: number | null = null)}
	{#each solids as solid (solid.id)}
		<div
			class="sub"
			class:picked={partPicked(name, 'solid', solid.id)}
			class:place-solid={solidPlace?.within === within && solidPlace.name === name && solidPlace.before === solid.id}
			class:place-solid-end={solidPlace?.within === within && solidPlace.name === name && solidPlace.before === null && solid === solids[solids.length - 1]}
			style="--depth: {depth}"
			role="treeitem"
			aria-level={level + depth}
			aria-selected={partPicked(name, 'solid', solid.id)}
			tabindex="-1"
			data-testid="solid-{name}-{solid.id}"
			data-solid-of="{name}|{within ?? ''}"
			data-solid={solid.id}
			onpointerdown={(e) => solidDown(e, name, solid.id, within, solids.map((x) => x.id))}
			onpointermove={solidMove}
			onpointerup={solidUp}
			onpointercancel={() => { solidDrag = null; solidPlace = null; }}
			onclick={(e) => { if (solidDragged) { e.stopPropagation(); return; } clickSub(name, 'solid', solid.id, mods(e), solids.map((x) => x.id)); }}
			ondblclick={() => startSub(name, 'solid', solid.id, solid.label)}
			onkeydown={(e) => subKey(e, () => startSub(name, 'solid', solid.id, solid.label), () => clickSub(name, 'solid', solid.id))}
		>
			<Glyph name={solidIcon(solid.kind)} of="child" parent="geometry" size={14} />
			{#if naming(name, 'solid', solid.id)}{@render subField(solid.label, solid.label)}{:else}<span class="label">{solid.label}</span>{/if}
		</div>
		{#if solid.children.length}{@render solidRows(name, solid.children, depth + 1, level, solid.id)}{/if}
	{/each}
{/snippet}

<!-- svelte-ignore a11y_no_noninteractive_element_interactions (the keys and the pointer act on the rows inside) -->
<div class="tree" class:bracketed={painted.length > 0 || striped.length > 0} class:dragging={!!dragging} class:place-end={place === null} role="tree" tabindex="-1" aria-label="Project objects" data-testid="project-tree" bind:this={treeBox} onkeydown={treeKey} onpointermove={dragMove} onpointerup={dragUp} onpointercancel={() => { dragging = null; dropOn = null; dragFrom = null; }}>
	<textarea class="paste-catch" tabindex="-1" aria-hidden="true" data-testid="paste-catch" bind:this={pasteCatch}
		onpaste={(e) => { e.preventDefault(); catchPaste(e.clipboardData?.getData('text/plain') ?? ''); }}
		onblur={() => { if (pasteCatch) pasteCatch.value = ''; }}></textarea>
	{#if painted.length || striped.length}
		<svg class="gutter" width="14" height={treeHeight} aria-hidden="true" data-testid="link-brackets">
			{#each painted as span (span.rows.join('\u0000'))}
				{@const ys = span.rows.map((r) => centers[r]).filter((y) => y !== undefined)}
				{#if ys.length}
					{@const x = 3 + 3 * span.column}
					{@const top = Math.min(...ys)}
					{@const bottom = Math.max(...ys)}
					<g stroke={span.color} stroke-width={span.bold ? 3 : 1.5} stroke-linecap="round" data-group={span.name || null}>
						<!-- one row of a group whose others stand elsewhere: a short stroke beside it -->
						<line x1={x} y1={ys.length > 1 ? top : top - 6} x2={x} y2={ys.length > 1 ? bottom : bottom + 6} />
						{#each ys as y, k (k)}<line x1={x} y1={y} x2={x + 4} y2={y} />{/each}
					</g>
				{/if}
			{/each}
			{#each striped as t (t.row)}
				{@const y = centers[t.row]}
				{#if y !== undefined}
					<!-- a short bracket on its one row, each color a dash in turn, so it reads as both groups' -->
					<g stroke-width="2" stroke-linecap="butt" data-matched={t.row}>
						{#each t.colors as color, k (k)}
							<line x1="3" y1={y - 7} x2="3" y2={y + 7} stroke={color} stroke-dasharray={t.colors.length > 1 ? '3.5 3.5' : undefined} stroke-dashoffset={k * 3.5} />
							<line x1="3" y1={y} x2="7" y2={y} stroke={color} stroke-dasharray={t.colors.length > 1 ? '2 2' : undefined} stroke-dashoffset={k * 2} />
						{/each}
					</g>
				{/if}
			{/each}
		</svg>
	{/if}
	{#each rows as r (r.key)}
	{#if r.row === 'section'}
		<div class="tree-section" role="treeitem" aria-level={1} aria-selected={false} tabindex="-1" data-testid="tree-section">{r.title}</div>
	{:else if r.row === 'test'}
		{@const test = r.test}
		{@const shut = !treeOpen.isOpen(r.key)}
		{@const on = p.testPicked === test.id}
		<div class="row test" class:on role="treeitem" aria-level={2} aria-selected={on} aria-expanded={!shut} tabindex="0" data-testid="test-{test.id}" title="{test.name}, {moduleTitle(test.module)}. Double-click to open its screen." onclick={() => namingTest !== test.id && p.pickTest(test.id)} ondblclick={() => namingTest !== test.id && app.openTestFromTree(test.id)} onkeydown={(e) => testKeys(e, test)} oncontextmenu={(e) => testContext(e, test)}>
			<button class="twist" class:open={!shut} aria-label={shut ? `Open ${test.name}` : `Close ${test.name}`} tabindex="-1" data-testid="expand-test-{test.id}" onclick={(e) => { e.stopPropagation(); treeOpen.toggle(r.key); }} ondblclick={(e) => e.stopPropagation()}>
				<svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3 1.5l4 3.5-4 3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
			</button>
			<Icon name="acquire" size={14} />
			{#if namingTest === test.id}
				<input class="field rename" aria-label="New name for {test.name}" data-testid="test-name-field" bind:value={testText} use:focusAndSelect onclick={(e) => e.stopPropagation()} ondblclick={(e) => e.stopPropagation()}
					onkeydown={(e) => {
						e.stopPropagation();
						if (e.key === 'Enter') void commitTestName(test);
						if (e.key === 'Escape') namingTest = null;
					}}
					onblur={() => void commitTestName(test)} />
			{:else}
				<span class="name">{test.name}</span>
				<span class="holds">{counted(`${test.runs.length} ${test.runs.length === 1 ? 'run' : 'runs'}`)}</span>
				{#if on}
					<button type="button" class="btn ghost icon sm dots" aria-haspopup="menu" aria-expanded={testMenu?.test.id === test.id} aria-label="{test.name} menu" title="Open, rename or remove" data-testid="test-menu-{test.id}" ondblclick={(e) => e.stopPropagation()} onkeydown={(e) => e.stopPropagation()} onclick={(e) => { e.stopPropagation(); testMenu = testMenu ? null : { test, from: e.currentTarget }; }}>
						<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><g fill="currentColor"><circle cx="3" cy="7" r="1.3" /><circle cx="7" cy="7" r="1.3" /><circle cx="11" cy="7" r="1.3" /></g></svg>
					</button>
				{/if}
			{/if}
		</div>
	{:else if r.row === 'also'}
		<div class="aside-row" style="--in: 1" role="treeitem" aria-level={3} aria-selected={false} tabindex="-1" data-testid="also-{r.key}" title={nameSaid(r.name)}>{r.label}: {alsoSaid(r)}</div>
	{:else if r.row === 'note'}
		<div class="aside-row" style="--in: 1" role="treeitem" aria-level={3} aria-selected={false} tabindex="-1">{r.text}</div>
	{:else if r.row === 'left'}
		<div class="left" style="--in: {r.depth}" role="treeitem" aria-level={r.depth + 2} aria-selected={false} tabindex="-1" data-testid={r.key}>
			<span class="left-name">{nameSaid(r.left.name)}, left in the run folder</span>
			<span class="left-size">{leftSaid(r.left)}</span>
			<button type="button" class="btn sm" data-testid="bring-in-{r.run.record}" aria-label="Bring In {nameSaid(r.left.name)} of {r.run.title || 'the run'}" title="Bring in every time history left in this run's folder" disabled={p.busy !== null || !app.analysis.isOpen} onclick={() => void app.projectTests.bringIn(r.run)}>Bring In</button>
		</div>
	{:else if objects.get(r.name)}
		{@const o = objects.get(r.name)!}
		{@const run = r.as === 'run' ? r.run : undefined}
		{@const opens = canOpen(o)}
		{@const said = r.label ?? nameSaid(o.name)}
		{@const open = isOpen(o)}
		{@const on = p.isSelected(o.name)}
		{@const active = o.name === p.summary?.active_geometry}
		{@const icon = objectIcon(o.kind, o.banded)}
		{@const folder = folderAt.get(o.name)}
		{@const inFolder = folderOf.get(o.name)}
		{@const group = groupAt.get(o.name)}
		<!-- the sections are the first level, a test or an object in one the second -->
		{@const level = r.depth + 2 + (inFolder ? 1 : 0)}
		{#if group}
			<p class="group-words" role="none" data-testid="group-words" title="Objects linked with one another, joined by the bracket: an act on one finds what it needs among the others. Drag a row out to unlink it.">{group.words}</p>
		{/if}
		{#if folder}
			{@const shut = closedFolders.has(folder.key)}
			{@const whole = groupIsPicked(p.selection, folder.members)}
			<div class="row folder" style="--in: {r.depth}" class:on={whole} class:drop={dropOn === folder.members[0]} role="treeitem" aria-level={r.depth + 2} aria-selected={whole} aria-expanded={!shut} aria-label="{folderLabel(folder)}, {folder.members.length} time histories" tabindex="0" data-testid="folder-{folder.key}" data-folder-of={folder.members[0]} title="{folder.members.length} time histories. Click to pick them all, Cmd-click another group to compare the two sets, double-click to name the group." onclick={(e) => folderClick(e, folder)} onkeydown={(e) => folderKey(e, folder)} ondblclick={() => startFolderName(folder)}>
				<button class="twist" class:open={!shut} aria-label={shut ? `Open ${folderLabel(folder)}` : `Close ${folderLabel(folder)}`} tabindex="-1" data-testid="expand-folder-{folder.key}" onclick={(e) => { e.stopPropagation(); toggleFolder(folder); }}>
					<svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3 1.5l4 3.5-4 3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
				</button>
				<Glyph name="history_group" />
				{#if namingFolder === folder.key}
					<input
						class="field mono rename"
						aria-label="New name for the group {folderLabel(folder)}"
						placeholder="No name"
						data-testid="folder-name-field"
						bind:value={folderText}
						use:focusAndSelect
						onclick={(e) => e.stopPropagation()}
						ondblclick={(e) => e.stopPropagation()}
						onkeydown={(e) => {
							e.stopPropagation();
							if (e.key === 'Enter') void commitFolderName(folder);
							if (e.key === 'Escape') namingFolder = null;
						}}
						onblur={() => void commitFolderName(folder)}
					/>
				{:else}
					<span class="name" class:unnamed={!folder.name}>{folderLabel(folder)}</span>
					<span class="holds">{folder.members.length} time histories</span>
				{/if}
			</div>
		{/if}
		{#if !(inFolder && closedFolders.has(inFolder.key))}
		<div class="row" class:run={!!run} style="--in: {r.depth}" class:in-folder={!!inFolder} class:on class:issue={!!o.issue} class:drop={dropOn === o.name} class:place={place === o.name} role="treeitem" aria-level={level} aria-selected={on} aria-expanded={opens ? open : undefined} tabindex="0" data-testid="object-{o.name}" title={o.issue?.message ?? (run ? [run.said, ...run.missing].join(' ') : o.name)} use:rowBox={o.name} onpointerdown={(e) => dragDown(e, o)} onclick={(e) => rowClick(e, o)} onkeydown={(e) => rowKey(e, o)} ondblclick={() => app.openFromTree(o.name)} oncontextmenu={(e) => rowContext(e, o)}>
			{#if opens}
				<button class="twist" class:open aria-label={open ? `Close ${said}` : `Open ${said}`} tabindex="-1" data-testid="expand-{o.name}" onclick={(e) => { e.stopPropagation(); twist(o); }} ondblclick={(e) => e.stopPropagation()}>
					<svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3 1.5l4 3.5-4 3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
				</button>
			{:else}
				<span class="twist blank"></span>
			{/if}
			{#if run || o.kind === 'test_setup'}<Icon name={run ? 'play' : 'tool'} size={11} />{:else}<Glyph name={icon} badge={o.units_defined === false} title={o.units_defined === false ? 'Units not declared' : ICON_WORDS[o.kind]} />{/if}
			{#if p.renaming === o.name}
				<input
					class="field mono rename"
					aria-label="New name for {nameSaid(o.name)}"
					data-testid="rename-field"
					bind:value={newName}
					use:focusAndSelect
					onclick={(e) => e.stopPropagation()}
					onkeydown={(e) => {
						e.stopPropagation();
						if (e.key === 'Enter') void commitRename();
						if (e.key === 'Escape') {
							p.renaming = null;
							p.renameError = null;
						}
					}}
					aria-invalid={!!p.renameError}
					aria-describedby={p.renameError ? 'rename-error' : undefined}
					onblur={() => void commitRename()}
				/>
			{:else if run}
				{@const when = runTime(run)}
				<span class="name">{r.label}</span>
				<span class="ran">
					<span class="end-tag {run.state}" data-testid="run-end-{o.name}">{run.label}</span>
					<span class="source">{runSource(run.source)}</span>
					{#if when}<span class="when" title="Started {when.full}">{when.short}</span>{/if}
				</span>
				{@render dots(o, said, on)}
			{:else}
				<!-- a long name takes a second line, cut in the middle so its end is always read; the row in focus shows it whole -->
				{@const shown = r.short ? nameSaid(r.short) : said}
				{@const long = nameParts(shown)}
				{#if long}<span class="name long"><span class="start">{long[0]}</span><span class="end">{long[1]}</span></span>{:else}<span class="name" class:called={!!r.label} title={r.label ? nameSaid(o.name) : undefined}>{shown}</span>{/if}
				{#if r.short}<span class="visually-hidden">{said.slice(shown.length)}</span>{/if}
				{#if active}<span class="mark" title="Data is drawn on this geometry when nothing else names one">active</span>{/if}
				{#if o.issue}<span class="mark tag" data-testid="issue-{o.name}" title={o.issue.message}>to check</span>{/if}
				{#if o.stale}<span class="mark stale" data-testid="stale-{o.name}" title={o.stale}>stale</span>{/if}
				{#if r.as === 'setup'}
					{@const since = r.test ? changedSince(r.test) : null}
					{#if since}<span class="mark" data-testid="setup-changed" title="The setup was changed after that run. Each run's record holds the setup it ran.">{since}</span>{/if}
					<span class="holds" data-testid={r.test?.id === openHere ? 'open-here' : undefined}>{r.test?.id === openHere ? 'open here' : ''}</span>
				{:else}
					<span class="holds" title={o.holds ? holdsSaid(o.holds) : undefined}>{o.holds ? counted(holdsSaid(o.holds)) : o.kind.replace(/_/g, ' ')}</span>
				{/if}
				{#if simulated(o.name)}{@const sim = simulated(o.name)!}<span class="sim" class:part={sim.part} data-testid="flag-{sim.what}" title={sim.title}><Icon name="simulate" size={13} /></span>{/if}
				{@render dots(o, said, on)}
			{/if}
		</div>
		{#if p.renaming === o.name && p.renameError}<p class="rename-error" id="rename-error" role="alert" data-testid="rename-error">Not renamed: {p.renameError}</p>{/if}
		{#if open && !run}
			{@const kids = held(o.name)}
			<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
			<div class="kids" style="--in: {r.depth}" class:in-folder={!!inFolder} role="group" data-testid="children-{o.name}" onkeydown={(e) => { if ((e.key === 'Delete' || e.key === 'Backspace') && p.selection.objects.length && !(e.target as HTMLElement).closest('input')) { e.preventDefault(); removePicked(); } }}>
				{#if !kids}
					<p class="note">Opening.</p>
				{:else if kids.kind === 'geometry'}
					{#each kids.parts as part (part.id)}
						{@const lists = !!part.ids?.length || !!part.rows?.length}
						{@const listed = lists && listsOpen.includes(listKey(o.name, 'part', part.id))}
						<div class="sub" class:picked={partPicked(o.name, 'part', part.id)} role="treeitem" aria-level={level + 1} aria-selected={partPicked(o.name, 'part', part.id)} aria-expanded={lists ? listed : undefined} tabindex="-1" data-testid="part-{o.name}-{part.id}" onclick={() => clickSub(o.name, 'part', part.id)} onkeydown={(e) => e.key === 'Enter' && clickSub(o.name, 'part', part.id)}>
							{#if lists}
								<button class="twist inner" class:open={listed} aria-label={listed ? `Close the ${part.label.toLowerCase()} of ${o.name}` : `List the ${part.label.toLowerCase()} of ${o.name}`} tabindex="-1" data-testid="expand-{part.id}-{o.name}" onclick={(e) => { e.stopPropagation(); toggleList(listKey(o.name, 'part', part.id)); }}>
									<svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3 1.5l4 3.5-4 3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
								</button>
							{/if}
							<Glyph name={part.id} of="child" parent="geometry" empty={!part.count} size={14} />
							<span class="label">{part.label} ({part.count})</span>
						</div>
						{#if listed && part.id === 'nodes' && part.ids}
							{@render entries(o.name, 'nodes', { kind: 'part', id: part.id }, part.ids, (id) => `Node ${id}`, 'nodes', 1, part.count > part.ids.length ? `${part.count - part.ids.length} more not listed: they are in the nodes' table (Edit).` : '', level + 1)}
						{:else if listed && part.rows}
							{@const rows = part.rows}
							{@render entries(o.name, 'systems', { kind: 'part', id: part.id }, part.ids ?? [], (_id, i) => rows[i], part.id, 1, '', level + 1)}
						{/if}
					{/each}
					{#each kids.families as family (family.id)}
						<div class="sub" class:picked={partPicked(o.name, 'family', family.id)} role="treeitem" aria-level={level + 1} aria-selected={partPicked(o.name, 'family', family.id)} tabindex="-1" data-testid="family-{o.name}-{family.id}" onclick={() => clickSub(o.name, 'family', family.id)} onkeydown={(e) => e.key === 'Enter' && clickSub(o.name, 'family', family.id)}>
							<Glyph name={family.id} of="child" parent="geometry" empty={!family.count} size={14} />
							<span class="label" class:dim={!family.count}>{family.label} ({family.count})</span>
						</div>
						{#each family.groups as group (group.id)}
							<div class="sub" class:picked={partPicked(o.name, 'group', group.id)} class:drop={elementDrop === `${o.name}|${group.id}`} style="--depth: 1" role="treeitem" aria-level={level + 2} aria-selected={partPicked(o.name, 'group', group.id)} tabindex="-1" data-testid="group-{o.name}-{group.id}" data-group-of="{o.name}|{group.id}" onclick={(e) => clickSub(o.name, 'group', group.id, mods(e), kids.families.flatMap((f) => f.groups.map((g) => g.id)))} ondblclick={() => startSub(o.name, 'group', group.id, group.label)} onkeydown={(e) => subKey(e, () => startSub(o.name, 'group', group.id, group.label), () => clickSub(o.name, 'group', group.id))}>
								{#if group.elements?.length}
									{@const shown = listsOpen.includes(listKey(o.name, 'group', group.id))}
									<button class="twist inner" class:open={shown} aria-label={shown ? `Close the elements of ${group.label}` : `List the elements of ${group.label}`} tabindex="-1" data-testid="expand-group-{o.name}-{group.id}" onclick={(e) => { e.stopPropagation(); toggleList(listKey(o.name, 'group', group.id)); }}>
										<svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3 1.5l4 3.5-4 3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
									</button>
								{/if}
								<Glyph name="groups" of="child" parent="geometry" size={14} />
								{#if naming(o.name, 'group', group.id)}{@render subField(group.label, group.label)}{:else}<span class="label">{group.label} ({group.count})</span>{/if}
							</div>
							{#if group.elements?.length && listsOpen.includes(listKey(o.name, 'group', group.id))}
								{@render entries(o.name, 'elements', { kind: 'group', id: group.id }, group.elements, (id) => `Element ${id}`, family.id, 2, group.count > group.elements.length ? `${group.count - group.elements.length} more not listed: they are in the group's table (Edit).` : '', level + 1)}
							{/if}
						{/each}
					{/each}
					<div class="sub" class:picked={partPicked(o.name, 'solids', 0)} role="treeitem" aria-level={level + 1} aria-selected={partPicked(o.name, 'solids', 0)} tabindex="-1" data-testid="solids-{o.name}" title="Shapes to build parts from, before they are meshed" onclick={() => clickSub(o.name, 'solids', 0)} onkeydown={(e) => e.key === 'Enter' && clickSub(o.name, 'solids', 0)}>
						<Glyph name="solid_block" of="child" parent="geometry" size={14} />
						<span class="label" class:dim={!kids.solids.length}>Solids ({kids.solids.length})</span>
					</div>
					{@render solidRows(o.name, kids.solids, 1, level + 1)}
					{#if kids.mates.length}
						<div class="sub" class:picked={partPicked(o.name, 'mates', 0)} role="treeitem" aria-level={level + 1} aria-selected={partPicked(o.name, 'mates', 0)} tabindex="-1" data-testid="mates-{o.name}" onclick={() => clickSub(o.name, 'mates', 0)} onkeydown={(e) => e.key === 'Enter' && clickSub(o.name, 'mates', 0)}>
							<Glyph name="mates" of="child" parent="geometry" size={14} />
							<span class="label">Mated Surfaces ({kids.mates.length})</span>
						</div>
						{#each kids.mates as mate (mate.id)}
							<div class="sub" class:picked={partPicked(o.name, 'mate', mate.id)} style="--depth: 1" role="treeitem" aria-level={level + 2} aria-selected={partPicked(o.name, 'mate', mate.id)} tabindex="-1" data-testid="mate-{o.name}-{mate.id}" onclick={() => clickSub(o.name, 'mate', mate.id)} ondblclick={() => startSub(o.name, 'mate', mate.id, mate.name)} onkeydown={(e) => subKey(e, () => startSub(o.name, 'mate', mate.id, mate.name), () => clickSub(o.name, 'mate', mate.id))}>
								<Glyph name="mates" of="child" parent="geometry" size={14} />
								{#if naming(o.name, 'mate', mate.id)}{@render subField(mate.name, mate.name)}{:else}<span class="label">{mate.label}</span>{/if}
							</div>
						{/each}
					{/if}
				{:else if kids.kind === 'grid'}
					{@const headed = kids.columns.some((c) => c)}
					{@const roles = kids.rows.some((r) => r.role)}
					<div class="gridbox">
						<table class="grid" data-testid="grid-{o.name}">
							{#if headed}
								<thead>
									<tr>
										<th></th>
										{#if roles}<th class="role"></th>{/if}
										{#each kids.columns as column, c (c)}
											{@const under = gridColumn(kids.cells, c)}
											<th class="col" class:picked={allPicked(o.name, under)} role="button" tabindex="-1" title="{column}. Click to pick every record against it." data-testid="col-{o.name}-{c}"
												onclick={(e) => { e.stopPropagation(); p.clickRecords(o.name, under, mods(e)); }}>{column}</th>
										{/each}
									</tr>
								</thead>
							{/if}
							<tbody>
								{#each kids.rows as row, r (r)}
									<tr>
										{#if dofEdit && dofEdit.name === o.name && dofEdit.row === r}
											<th class="dof editing">
												<input class="field mono dofedit" aria-label="New DOF for {row.dof}" data-testid="dof-field" bind:value={dofText} use:focusAndSelect
													onclick={(e) => e.stopPropagation()}
													onkeydown={(e) => { e.stopPropagation(); if (e.key === 'Enter') void commitDof(kids); if (e.key === 'Escape') dofEdit = null; }}
													onblur={() => void commitDof(kids)} />
											</th>
										{:else}
											{@const across = gridRow(kids.cells, r)}
											<th class="dof" class:picked={allPicked(o.name, across)} role="button" tabindex="-1" data-testid="row-{o.name}-{r}"
												title={(row.quantity ? `${row.dof}: ${row.quantity.replace(/_/g, ' ')}` : row.dof) + '. Click to pick every record in the row; double-click to rename the DOF.'}
												onclick={(e) => { e.stopPropagation(); p.clickRecords(o.name, across, mods(e)); }}
												ondblclick={(e) => { e.stopPropagation(); startDof(o.name, r, row.dof); }}>{row.label}</th>
										{/if}
										{#if roles}
											<td class="role" role="button" tabindex="-1" title="{row.role}: click to change" data-testid="role-{o.name}-{r}" onclick={(e) => { e.stopPropagation(); const index = kids.cells[r].find((i) => i >= 0); if (index !== undefined && row.role) void p.cycleRole(o.name, index, row.role); }} onkeydown={(e) => e.key === 'Enter' && e.stopPropagation()}>{roleWord(row.role)}</td>
										{/if}
										{#each kids.cells[r] as index, c (c)}
											{#if index < 0}
												<td class="hole" aria-hidden="true"></td>
											{:else}
												<td
													class="cell"
													class:picked={picked(o.name, index)}
													class:bad={bad(o.name, index)}
													role="button"
													tabindex="-1"
													aria-pressed={picked(o.name, index)}
													aria-label="{row.label}{headed ? ` against ${kids.columns[c]}` : ''}"
													data-testid="cell-{o.name}-{index}"
													onclick={(e) => { e.stopPropagation(); p.clickRecord(o.name, index, mods(e), kids.cells); }}
												>
													<Glyph name={kids.icons[index]} of="record" parent={icon} badge={kids.undefined.includes(index)} size={14} />
												</td>
											{/if}
										{/each}
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
					{#if kids.residual}
						{@render residualRow(o.name, kids.icons.length, undefined, level + 1)}
					{/if}
				{:else if kids.kind === 'modes'}
					{@const order = [...kids.modes.map((m) => m.index - 1), ...(kids.residual ? [kids.modes.length] : [])]}
					{#each kids.modes as mode (mode.index)}
						<div class="sub" class:picked={picked(o.name, mode.index - 1)} role="treeitem" aria-level={level + 1} aria-selected={picked(o.name, mode.index - 1)} tabindex="-1" data-testid="mode-{o.name}-{mode.index}" onclick={(e) => p.clickRecord(o.name, mode.index - 1, mods(e), column(order))} ondblclick={() => startSub(o.name, 'mode', mode.index, mode.description)} onkeydown={(e) => subKey(e, () => startSub(o.name, 'mode', mode.index, mode.description), () => p.clickRecord(o.name, mode.index - 1))}>
							<Glyph name="mode" of="child" parent="shape_set" size={14} />
							<span class="label mono">M{mode.index}</span>
							<span class="num">{mode.frequency.toPrecision(5)} Hz</span>
							<span class="num dim">{(mode.damping * 100).toFixed(2)} %</span>
							{#if naming(o.name, 'mode', mode.index)}{@render subField(`mode ${mode.index}`, mode.description)}{:else if mode.description}<span class="dim desc" title={mode.description}>{mode.description}</span>{/if}
							{#if simulation.flags.plant?.source === o.name && simulation.flags.plant.modes?.includes(mode.index - 1)}<span class="sim" data-testid="flag-mode-{mode.index}" title="A mode of the structure a simulation runs on"><Icon name="simulate" size={12} /></span>{/if}
						</div>
					{/each}
					{#if kids.residual}
						{@render residualRow(o.name, kids.modes.length, column(order), level + 1)}
					{/if}
				{:else if kids.kind === 'channels'}
					{#each kids.channels as channel, i (i)}
						<div class="sub" class:picked={picked(o.name, i)} role="treeitem" aria-level={level + 1} aria-selected={picked(o.name, i)} tabindex="-1" data-testid="channel-{o.name}-{i}" onclick={(e) => p.clickRecord(o.name, i, mods(e), column(kids.channels.map((_, k) => k)))} ondblclick={() => startSub(o.name, 'channel', i, channel.dof, (to) => p.renameDof(o.name, channel.dof, to, channel.quantity))} onkeydown={(e) => subKey(e, () => startSub(o.name, 'channel', i, channel.dof, (to) => p.renameDof(o.name, channel.dof, to, channel.quantity)), () => p.clickRecord(o.name, i))}>
							<Glyph name={channel.quantity} of="record" parent="channel_table" size={14} />
							{#if naming(o.name, 'channel', i)}{@render subField(`channel ${i + 1}`, channel.dof)}{:else}<span class="label mono">{channel.dof || `channel ${i + 1}`}</span>{/if}
						</div>
					{/each}
				{:else if kids.kind === 'photos'}
					{#each kids.photos as photo, i (i)}
						<div class="sub" class:picked={picked(o.name, i)} role="treeitem" aria-level={level + 1} aria-selected={picked(o.name, i)} tabindex="-1" data-testid="photo-{o.name}-{i}" onclick={(e) => p.clickRecord(o.name, i, mods(e), column(kids.photos.map((_, k) => k)))} ondblclick={() => startPartRename(o.name, i, photo)} onkeydown={(e) => { if (e.key === 'Enter') p.clickRecord(o.name, i); else if (e.key === 'F2') { e.stopPropagation(); startPartRename(o.name, i, photo); } }}>
							<Glyph name="photos" size={14} />
							{#if p.renamingPart?.name === o.name && p.renamingPart.index === i}
								<input
									class="field rename"
									aria-label="New name for the photo {photo}"
									data-testid="rename-photo-field"
									bind:value={newName}
									use:focusAndSelect
									onclick={(e) => e.stopPropagation()}
									ondblclick={(e) => e.stopPropagation()}
									onkeydown={(e) => {
										e.stopPropagation();
										if (e.key === 'Enter') void commitPartRename(photo);
										if (e.key === 'Escape') p.renamingPart = null;
									}}
									onblur={() => void commitPartRename(photo)}
								/>
							{:else}
								<span class="label">{photo}</span>
							{/if}
						</div>
					{/each}
				{:else if kids.kind === 'matches'}
					{#each kids.matches as match, i (i)}
						<div class="sub" class:picked={picked(o.name, i)} role="treeitem" aria-level={level + 1} aria-selected={picked(o.name, i)} tabindex="-1" data-testid="match-{o.name}-{i}" onclick={(e) => p.clickRecord(o.name, i, mods(e), column(kids.matches.map((_, k) => k)))} onkeydown={(e) => e.key === 'Enter' && p.clickRecord(o.name, i)}>
							<Glyph name="mode" of="child" parent="matched_modes" size={14} />
							<span class="label mono">M{match.first} to M{match.second}</span>
							<span class="num dim">MAC {match.mac.toFixed(3)}</span>
						</div>
					{/each}
				{:else if kids.kind === 'items'}
					{#each kids.items as item, i (i)}
						<div class="sub" class:picked={picked(o.name, i)} role="treeitem" aria-level={level + 1} aria-selected={picked(o.name, i)} tabindex="-1" data-testid="item-{o.name}-{i}" onclick={(e) => p.clickRecord(o.name, i, mods(e), column(kids.items.map((_, k) => k)))} onkeydown={(e) => e.key === 'Enter' && p.clickRecord(o.name, i)}>
							<Glyph name={icon} size={14} />
							<span class="label">{item.label}</span>
							{#if item.detail}<span class="dim desc" title={item.detail}>{item.detail}</span>{/if}
						</div>
					{/each}
				{:else}
					<p class="note">Nothing to open.</p>
				{/if}
			</div>
		{/if}
		{/if}
	{/if}
	{/each}
</div>

{#if rowMenu}
	{@const name = rowMenu.name}
	{@const many = p.selection.objects.length > 1}
	{@const run = runAt(name)}
	<Popover anchor={rowMenu.from} label="{rowOf.get(name)?.label ?? nameSaid(name)} menu" menu align="end" testid="row-menu" onclose={() => (rowMenu = null)}>
		<MenuItem label="Open" testid="row-open" onclick={() => chosen(() => app.openFromTree(name))} />
		{#if renames(name)}<MenuItem label="Rename" keys="F2" testid="row-rename" onclick={() => chosen(() => startRename(name))} />{/if}
		{#if run?.left.length}<MenuItem label="Bring In Time Histories" disabled={p.busy !== null} reason="The project is busy." testid="row-bring-in" onclick={() => chosen(() => void app.projectTests.bringIn(run))} />{/if}
		<MenuItem label={many ? `Delete ${p.selection.objects.length} Objects` : run ? 'Delete From Project' : 'Delete'} danger disabled={p.busy !== null} reason="The project is busy." testid="row-delete" onclick={() => chosen(removePicked)} />
	</Popover>
{/if}

{#if testMenu}
	{@const { test } = testMenu}
	<Popover anchor={testMenu.from} label="{test.name} menu" menu align="end" testid="test-menu" onclose={() => (testMenu = null)}>
		<MenuItem label={test.setup ? 'Open Setup' : 'Open Its Screen'} testid="test-open" onclick={() => chosen(() => app.openTestFromTree(test.id))} />
		<MenuItem label="Rename" keys="F2" disabled={p.busy !== null} reason="The project is busy." testid="test-rename" onclick={() => chosen(() => startTestName(test))} />
		<MenuItem label="Remove Test" danger disabled={app.projectTests.removeBlocked !== null} reason={app.projectTests.removeBlocked} testid="test-remove" onclick={() => chosen(() => void app.projectTests.remove(test))} />
	</Popover>
{/if}

<style>
	.tree-section {
		margin: var(--sp-3) 0 2px;
		color: var(--text-3);
		font-size: 10px;
		font-weight: var(--weight-medium);
		letter-spacing: 0.08em;
		text-transform: uppercase;
	}

	/* a run's end is said in words, and drawn apart by its edge and fill as well as its color */
	.row.run {
		flex-wrap: wrap;
	}

	.ran {
		display: inline-flex;
		flex-wrap: wrap;
		gap: 2px 6px;
		align-items: center;
		justify-content: flex-end;
		margin-left: auto;
		color: var(--text-3);
		font-size: 10px;
	}

	.end-tag {
		padding: 0 5px;
		color: var(--text-1);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm);
	}

	.end-tag.complete {
		border-color: var(--blue-line);
	}

	.end-tag.stopped,
	.end-tag.stopped_by_service,
	.end-tag.did_not_end,
	.end-tag.did_not_start {
		border: 1px dashed var(--amber-line);
	}

	.end-tag.aborted {
		color: var(--bg-1);
		font-weight: var(--weight-medium);
		background: var(--amber-2);
		border-color: var(--amber-2);
	}

	.aside-row,
	.left {
		margin: 0;
		padding: 2px 6px 2px calc(21px + 14px * var(--in, 0));
		color: var(--text-3);
	}

	.left {
		display: flex;
		flex-wrap: wrap;
		gap: 2px 6px;
		align-items: center;
	}

	.left-size {
		color: var(--text-2);
	}

	.left .btn {
		margin-left: auto;
	}

	.dots {
		flex: none;
		height: 18px;
		margin: -2px -3px -2px 0;
	}

	.tree {
		position: relative;
		margin-top: var(--sp-2);
		font-size: var(--text-xs);
		user-select: none;
	}

	/* room for the brackets down the left edge */
	.tree.bracketed {
		padding-left: 12px;
	}

	.gutter {
		position: absolute;
		top: 0;
		left: 0;
		pointer-events: none;
		overflow: visible;
	}

	.row.issue .name {
		color: var(--amber-2);
	}

	.grid td.cell.bad {
		box-shadow: inset 0 0 0 1px var(--amber-2);
	}

	.row {
		position: relative;
		display: flex;
		align-items: center;
		gap: 5px;
		padding: 3px 6px 3px calc(2px + 14px * var(--in, 0));
		border-radius: var(--radius-sm);
		cursor: default;
	}

	.row:hover {
		background: var(--bg-3);
	}

	.row.on {
		background: var(--blue-weak);
		box-shadow: inset 0 0 0 1px var(--blue-line);
	}

	.row.drop,
	.sub.drop {
		box-shadow: inset 0 0 0 1px var(--accent);
	}

	/* where the dragged objects will land */
	.sub[data-solid] {
		position: relative;
		touch-action: none;
	}
	.sub.place-solid::before,
	.sub.place-solid-end::after {
		content: '';
		position: absolute;
		right: 0;
		left: 0;
		height: 2px;
		border-radius: 1px;
		background: var(--accent);
		pointer-events: none;
	}
	.sub.place-solid::before {
		top: -1px;
	}
	.sub.place-solid-end::after {
		bottom: -1px;
	}

	.row.place::before,
	.tree.place-end::after {
		content: '';
		position: absolute;
		right: 0;
		height: 2px;
		border-radius: 1px;
		background: var(--accent);
		pointer-events: none;
	}
	.row.place::before {
		top: -1px;
		left: 0;
	}
	.tree.place-end::after {
		bottom: -3px;
		left: 12px;
	}

	.tree.dragging {
		cursor: grabbing;
		user-select: none;
	}

	.row:focus-visible,
	.sub:focus-visible {
		outline: 1px solid var(--accent);
		outline-offset: -1px;
	}

	.twist {
		display: inline-flex;
		/* a name cut short by the row's width would otherwise squeeze the arrow, and every icon
		   after it would sit left of the others */
		flex: none;
		align-items: center;
		justify-content: center;
		width: 14px;
		height: 14px;
		padding: 0;
		color: var(--text-4);
		background: none;
		border: none;
		border-radius: 2px;
		cursor: pointer;
		transition: transform var(--dur-fast) var(--ease);
	}

	.twist.open {
		transform: rotate(90deg);
	}

	.twist:hover {
		color: var(--text-1);
	}

	.twist.blank {
		cursor: default;
	}

	.name {
		display: -webkit-box;
		min-width: 0;
		overflow: hidden;
		overflow-wrap: anywhere;
		color: var(--text-1);
		line-height: 1.25;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
	}

	.name.long {
		display: block;
		flex: 1 1 0;
	}

	.name.long .start {
		display: block;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.name.long .end {
		display: block;
		white-space: pre;
	}

	.row:focus-visible .name.long .start,
	.row:focus-visible .name.long .end {
		display: inline;
		overflow: visible;
		white-space: normal;
	}

	.name.long ~ .holds {
		flex: none;
		max-width: 88px;
	}

	.row:focus-visible .name {
		-webkit-line-clamp: none;
		line-clamp: none;
	}

	.group-words {
		margin: 4px 0 1px;
		color: var(--text-3);
		font-size: 10px;
	}

	.rename-error {
		margin: 2px 6px 4px 20px;
		color: var(--text-1);
		font-size: var(--text-xs);
	}

	.holds {
		margin-left: auto;
		padding-left: 6px;
		color: var(--text-4);
		font-size: 10px;
		line-height: 1.25;
		text-align: right;
		/* a count cut short is another count: it takes a second line, and is never cut */
		white-space: normal;
		/* it gives way before the name does */
		flex: 0 999 auto;
		max-width: 50%;
	}

	.mark {
		font-size: 10px;
		color: var(--text-3);
	}

	/* flagged for a simulation: the Simulate icon at the row's right end */
	.sim {
		display: inline-flex;
		flex: none;
		margin-left: 6px;
		color: var(--accent, var(--text-1));
	}

	.sub .sim {
		margin-left: auto;
	}

	/* a shape set only some of whose modes are flagged */
	.sim.part {
		opacity: 0.45;
	}

	/* a tag, so its words are not read as the end of the name beside them */
	.mark.tag {
		flex: none;
		padding: 0 4px;
		white-space: nowrap;
		color: var(--text-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm);
	}

	.mark.stale {
		color: var(--status-warn);
	}

	/* where Cmd-V lands, so the paste brings the clipboard's text; off screen and never in the way */
	.paste-catch {
		position: fixed;
		left: -10000px;
		top: 0;
		width: 1px;
		height: 1px;
		opacity: 0;
		pointer-events: none;
	}

	.rename {
		flex: 1;
		min-width: 0;
		font-size: var(--text-xs);
	}

	/* a group's members sit under its row */
	.row.in-folder {
		padding-left: calc(16px + 14px * var(--in, 0));
	}

	.kids.in-folder {
		margin-left: calc(28px + 14px * var(--in, 0));
	}

	.row.folder .name.unnamed {
		color: var(--text-2);
		font-style: italic;
	}

	.kids {
		margin-left: calc(14px + 14px * var(--in, 0));
		padding-left: 8px;
		border-left: 1px solid var(--line-1);
	}

	.sub {
		display: flex;
		align-items: center;
		gap: 5px;
		padding: 2px 6px 2px calc(2px + 14px * var(--depth, 0));
		border-radius: var(--radius-sm);
		color: var(--text-2);
		cursor: default;
	}

	.sub:hover {
		background: var(--bg-3);
	}

	.sub.picked {
		background: var(--blue-weak);
		box-shadow: inset 0 0 0 1px var(--blue-line);
	}

	.twist.inner {
		margin-left: -2px;
	}

	/* what a row lists, one a row (nodes, coordinate systems, a group's elements): past its height the list scrolls rather than the tree */
	.entries {
		max-height: 260px;
		overflow-y: auto;
	}

	.label {
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.dim {
		color: var(--text-4);
	}

	.desc {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.num {
		font-variant-numeric: tabular-nums;
		white-space: nowrap;
	}

	.note {
		padding: 2px 6px;
		color: var(--text-4);
	}

	/* the record grid: rows by DOF, columns by reference or capture, a 14 px icon in every cell;
	   past its limits it scrolls rather than the tree */
	.gridbox {
		max-height: 320px;
		max-width: 460px;
		overflow: auto;
		margin: 2px 0 4px;
		border: 1px solid var(--line-1);
		border-radius: var(--radius-sm);
	}

	.grid {
		border-collapse: collapse;
		font-size: 10px;
	}

	.grid th,
	.grid td {
		padding: 0;
		text-align: center;
		vertical-align: middle;
		line-height: 1;
	}

	.grid thead th {
		position: sticky;
		top: 0;
		padding: 3px 4px;
		font-weight: var(--weight-medium);
		color: var(--text-3);
		background: var(--bg-1);
		white-space: nowrap;
	}

	.grid th.dof {
		position: sticky;
		left: 0;
		padding: 0 6px;
		font-family: var(--font-mono);
		font-weight: normal;
		color: var(--text-2);
		text-align: right;
		background: var(--bg-1);
		white-space: nowrap;
	}

	.grid td.role {
		padding: 0 4px;
		color: var(--text-4);
		cursor: pointer;
	}

	.grid td.role:hover {
		color: var(--text-1);
	}

	.grid th.dof.editing {
		padding: 0 2px;
	}

	.dofedit {
		width: 7ch;
		padding: 0 2px;
		font-size: 10px;
	}

	.grid td.cell {
		width: 22px;
		height: 20px;
		cursor: default;
	}

	.grid td.cell:hover {
		background: var(--bg-3);
	}

	.grid td.cell.picked {
		background: var(--blue-weak);
		box-shadow: inset 0 0 0 1px var(--blue-line);
	}

	/* a row or column header picks every record under it */
	.grid th.col,
	.grid th.dof:not(.editing) {
		cursor: pointer;
	}

	.grid th.col:hover,
	.grid th.dof:not(.editing):hover {
		color: var(--text-1);
		background: var(--bg-3);
	}

	.grid th.col.picked,
	.grid th.dof.picked {
		color: var(--text-1);
		background: var(--blue-weak);
	}

	.grid td.hole {
		width: 22px;
		height: 20px;
		background: repeating-linear-gradient(45deg, transparent 0 3px, var(--line-1) 3px 4px);
	}
</style>
