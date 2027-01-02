/**
 * Every pane of the window: its name, the edge it folds to, its sizes, and whether it is folded.
 *
 * A pane is added to `PANES` and drawn with `Pane.svelte`; `docs/shell-layout.md` says how. What a
 * person folds or sizes is kept in one stored record, the same for every workspace and for the
 * Simulate frame. A screen that needs the room folds a pane for as long as it is on show (`tuck`),
 * and a window with no room for the panes beside its package folds them until there is (`givesWay`):
 * neither is stored, so the pane goes back to how the person had it.
 */
import { SvelteSet } from 'svelte/reactivity';

export type PaneSide = 'left' | 'right' | 'bottom';

export interface PaneSpec {
	/** The pane's name, in its header, on its strip and in the names of its buttons. */
	title: string;
	/** The edge it folds to. */
	side: PaneSide;
	/** Its width, or height at the bottom, in CSS pixels until a person sizes it. */
	size: number;
	/** The same as a CSS length, for a pane that is narrower in a narrow window until a person sizes it. */
	fluid?: string;
	min: number;
	max: number;
	/** Folded until a person opens it. */
	folded?: true;
}

export const PANES = {
	project: { title: 'Project', side: 'left', size: 280, fluid: 'min(280px, 20vw)', min: 200, max: 640 },
	/** The package menu, which folds to its icons and not to a strip (`Rail.svelte`). */
	menu: { title: 'Menu', side: 'left', size: 84, min: 84, max: 84 },
	actions: { title: 'Actions', side: 'left', size: 320, fluid: 'clamp(200px, 28cqw, 320px)', min: 160, max: 900 },
	environment: { title: 'Environment', side: 'left', size: 280, fluid: 'clamp(220px, 20cqw, 316px)', min: 200, max: 560 },
	derivation: { title: 'Derivation', side: 'left', size: 360, fluid: 'clamp(264px, 27cqw, 480px)', min: 240, max: 720 },
	report: { title: 'Report', side: 'left', size: 316, fluid: 'clamp(240px, 30cqw, 316px)', min: 220, max: 640 },
	simulation: { title: 'Simulation', side: 'left', size: 300, fluid: 'clamp(220px, 26cqw, 300px)', min: 220, max: 560 },
	summary: { title: 'Summary', side: 'right', size: 300, min: 240, max: 560 },
	geometry: { title: 'Readings', side: 'right', size: 300, min: 220, max: 560 },
	agent: { title: 'Agent Activity', side: 'right', size: 320, min: 260, max: 640 },
	runlog: { title: 'Run Log', side: 'right', size: 560, fluid: 'clamp(380px, 34vw, 560px)', min: 380, max: 1400 },
	console: { title: 'Console', side: 'bottom', size: 208, min: 96, max: 600, folded: true }
} as const satisfies Record<string, PaneSpec>;

export type PaneId = keyof typeof PANES;

/**
 * The least room a package keeps beside the window's panes, in CSS pixels. It holds Stop and Abort of
 * every run screen at any width of its controls (`tools/e2e-sim/reach_mock.mjs` measures it). The
 * panes are drawn narrower first, each down to its own least, and then fold themselves.
 */
export const WORK_LEAST = 430;
/** The same downwards: what the console leaves of a package. */
export const WORK_LEAST_HIGH = 260;
/** A pane folded to its strip, and the package menu folded to its icons. */
export const STRIP = 30;
export const MENU_ICONS = 46;

/** The panes beside a package, in the order they fold themselves where the window has no room. */
export const GIVES_WAY = ['project', 'agent', 'runlog'] as const satisfies PaneId[];

/**
 * Which of the `open` panes fold themselves so that what is left of `room` is not under
 * `WORK_LEAST`. `shut` panes keep their strips. The one a person opened or sized `last` goes last:
 * a pane asked for is shown, and another gives way to it.
 */
export function givesWay(room: number, open: readonly PaneId[], shut: number, last: PaneId | null): PaneId[] {
	const order = GIVES_WAY.filter((id) => open.includes(id)).sort((a, b) => Number(a === last) - Number(b === last));
	const gone: PaneId[] = [];
	const need = () => WORK_LEAST + shut * STRIP + order.reduce((sum, id) => sum + (gone.includes(id) ? STRIP : PANES[id].min), 0);
	for (const id of order) if (need() > room) gone.push(id);
	return gone;
}

/** Where every pane's state is stored. The Simulate frame shares it with its window (`ownStorage`). */
export const PANES_KEY = 'hertzforge.panes';

/** What is stored of one pane: only what a person changed. */
export interface Kept {
	folded?: boolean;
	size?: number;
}
type Record_ = Partial<Record<PaneId, Kept>>;

const clamp = (id: PaneId, size: number) => Math.round(Math.min(PANES[id].max, Math.max(PANES[id].min, size)));

function storage(kind: 'localStorage' | 'sessionStorage'): Storage | null {
	try {
		return typeof document === 'undefined' ? null : (globalThis[kind] ?? null);
	} catch {
		return null;
	}
}

function parsed(text: string | null | undefined): Record<string, unknown> | null {
	try {
		const held = JSON.parse(text ?? 'null');
		return held && typeof held === 'object' && !Array.isArray(held) ? held : null;
	} catch {
		return null;
	}
}

/** The stored record, with anything that is not a pane's left out. */
function read(store: Storage | null): Record_ | null {
	let held: Record<string, unknown> | null;
	try {
		held = parsed(store?.getItem(PANES_KEY));
	} catch {
		return null;
	}
	if (!held) return null;
	const out: Record_ = {};
	for (const id of Object.keys(PANES) as PaneId[]) {
		const one = held[id] as Kept | undefined;
		if (!one || typeof one !== 'object') continue;
		out[id] = {
			...(typeof one.folded === 'boolean' ? { folded: one.folded } : {}),
			...(typeof one.size === 'number' && Number.isFinite(one.size) ? { size: clamp(id, one.size) } : {})
		};
	}
	return out;
}

/** The names the panes were stored under before they had one record. */
const OLD = {
	project: 'hertzforge.projectTree',
	simulation: 'hertzforge.simulateTree',
	actions: 'hertzforge.actionTable',
	runlog: 'hertzforge.runlog.width',
	console: 'hertzforge.console.shown',
	menu: 'hertzforge.rail.collapsed'
} as const;

/** What a person had under the old names, taken over once and the old names let go. */
function takeOver(local: Storage | null, session: Storage | null): Record_ {
	const out: Record_ = {};
	try {
		for (const id of ['project', 'simulation', 'actions'] as const) {
			const old = parsed(local?.getItem(OLD[id]));
			if (old?.away === true) out[id] = { folded: true };
			if (id === 'actions' && typeof old?.width === 'number' && old.width !== PANES.actions.size) out[id] = { ...out[id], size: clamp(id, old.width) };
		}
		const log = Number(local?.getItem(OLD.runlog));
		if (log) out.runlog = { size: clamp('runlog', log) };
		if (local?.getItem(OLD.console) === '1') out.console = { folded: false };
		if (session?.getItem(OLD.menu) === '1') out.menu = { folded: true };
		for (const [id, key] of Object.entries(OLD)) (id === 'menu' ? session : local)?.removeItem(key);
		if (Object.keys(out).length) local?.setItem(PANES_KEY, JSON.stringify(out));
	} catch {
		// storage refused: the panes stand at their defaults
	}
	return out;
}

/** Why a pane is folded for now, and whether the person opened it there all the same. */
interface Tucked {
	whys: string[];
	opened: boolean;
}

export class PanesState {
	private kept = $state.raw<Record_>({});
	private tucked = $state.raw<Partial<Record<PaneId, Tucked>>>({});
	/** The panes on show, folded or not, for the command palette. */
	readonly drawn = new SvelteSet<PaneId>();
	/** The width there is for the panes of `GIVES_WAY` and the package between them; the shell measures it. */
	get room(): number {
		return this.across;
	}
	set room(px: number) {
		this.across = px;
		// one that found its room since is not said to want it when it gives way again
		if (this.asked && !this.squeezed.includes(this.asked)) this.asked = null;
	}
	private across = $state(Infinity);
	/** What a pane can still grow by before the package beside it is at its least, set by whoever lays the two out. */
	readonly spare: Partial<Record<PaneId, () => number>> = {};
	/** The pane a person opened or sized last. */
	private last = $state<PaneId | null>(null);
	private readonly squeezed = $derived.by(() => {
		const beside = GIVES_WAY.filter((id) => this.drawn.has(id));
		const open = beside.filter((id) => !this.shut(id));
		return givesWay(this.across, open, beside.length - open.length, this.last);
	});

	/** A pane a person asked for that found no room at all, and how many CSS pixels are missing; set to null to put it away. */
	private asked = $state<PaneId | null>(null);
	get noRoom(): { id: PaneId; short: number } | null {
		const id = this.asked;
		if (!id || !this.squeezed.includes(id)) return null;
		const strips = GIVES_WAY.filter((each) => each !== id && this.drawn.has(each)).length;
		return { id, short: Math.ceil(WORK_LEAST + strips * STRIP + PANES[id].min - this.room) };
	}
	set noRoom(_: null) {
		this.asked = null;
	}

	constructor(
		private readonly local: Storage | null = storage('localStorage'),
		session: Storage | null = storage('sessionStorage'),
		windows: Pick<Window, 'addEventListener'> | null = typeof window === 'undefined' ? null : window
	) {
		this.kept = read(local) ?? takeOver(local, session);
		// another window, or the Simulate frame, folded or sized a pane: this one follows
		windows?.addEventListener('storage', (e) => {
			if (e.key === PANES_KEY || e.key === null) this.kept = read(this.local) ?? {};
		});
	}

	/** Whether the pane is folded now: by the person, for the screen on show, or for want of room. */
	folded(id: PaneId): boolean {
		return this.shut(id) || this.squeezed.includes(id);
	}

	/** The same but for the room there is: what stands again in a wider window. */
	shut(id: PaneId): boolean {
		const now = this.tucked[id];
		return now ? !now.opened : (this.kept[id]?.folded ?? (PANES[id] as PaneSpec).folded ?? false);
	}

	/** Whether it folded itself, and not by the person. */
	isTucked(id: PaneId): boolean {
		return this.folded(id) && (this.tucked[id] !== undefined || !this.shut(id));
	}

	/** The size a person gave it; null while it stands at its default. */
	size(id: PaneId): number | null {
		return this.kept[id]?.size ?? null;
	}

	/** Its size as CSS. */
	css(id: PaneId): string {
		const spec: PaneSpec = PANES[id];
		const size = this.size(id);
		return size === null ? (spec.fluid ?? `${spec.size}px`) : `${size}px`;
	}

	/** Fold or open it. While a screen has it folded, only for as long as that screen is on show. One opened where there is no room for it takes another's. */
	set(id: PaneId, folded: boolean): void {
		if (!folded) this.last = id;
		if (this.shut(id) !== folded) {
			const now = this.tucked[id];
			if (now) this.tucked = { ...this.tucked, [id]: { ...now, opened: !folded } };
			else this.keep(id, { folded });
		}
		this.asked = !folded && this.squeezed.includes(id) ? id : null;
	}

	/** Size it, no further than the package beside it can give (`spare`): `drawn` is what it is drawn at now. */
	resize(id: PaneId, size: number, drawn: number = Infinity): void {
		const to = clamp(id, Math.min(size, drawn + Math.max(0, this.spare[id]?.() ?? Infinity)));
		// an edge that cannot move leaves the size a person gave it for a wider window
		if (to === Math.round(drawn)) return;
		this.last = id;
		this.keep(id, { size: to });
	}

	/** How readily it is drawn narrower than its size where there is no room for all: the one a person opened or sized last holds its own until the others are at their least. */
	gives(id: PaneId): number {
		return this.last === id ? 1 : 1000;
	}

	/** Back to its default size. */
	restore(id: PaneId): void {
		this.keep(id, { size: undefined });
	}

	/**
	 * Fold a pane while a screen that needs its room is on show (`on`), and let it go back to how the
	 * person had it afterwards. `why` names the screen's reason; each new one folds it again.
	 */
	tuck(id: PaneId, why: string, on: boolean): void {
		const now = this.tucked[id];
		if (on === (now?.whys.includes(why) ?? false)) return;
		const whys = on ? [...(now?.whys ?? []), why] : now!.whys.filter((each) => each !== why);
		this.tucked = { ...this.tucked, [id]: whys.length ? { whys, opened: on ? false : now!.opened } : undefined };
	}

	/** Read the record again: another part of the window (the Simulate frame) may have changed it. */
	reread(): void {
		const held = read(this.local);
		if (held) this.kept = held;
	}

	private keep(id: PaneId, change: Kept): void {
		// over the record as it is stored now, so two windows, or the frame and its window, do not undo each other
		const all = read(this.local) ?? this.kept;
		const next = { ...all, [id]: { ...all[id], ...change } };
		this.kept = next;
		try {
			this.local?.setItem(PANES_KEY, JSON.stringify(next));
		} catch {
			// kept for this session only
		}
	}
}

export const panes = new PanesState();
