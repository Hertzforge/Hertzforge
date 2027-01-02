/**
 * What the shared setup bar needs of each test's store, one adapter per module over the module's
 * own conversions: the configuration the draft would send (exactly what its configure request
 * carries), the draft filled from a configuration, the same without filling (to name what the
 * draft cannot hold), and the service's words on the draft. Filling a draft is the module's own
 * "start the draft from a configuration" (what a reloaded screen does with the service's setup);
 * it changes the draft only, and the store then checks it with its dry run as it checks an edit.
 */

import type { AppState } from '$lib/app/state.svelte';
import type { ChannelRow, ChannelsSetResult } from '$lib/protocol/types';
import type { MimoReference, MimoSetup } from '$lib/protocol/mimo';
import type { AcquireState } from '../store.svelte';
import { fromConfig, toConfig } from '../setup';
import { fromSineConfig, toSineConfig } from '../sine/sineSetup';
import { fromMixedConfig, toMixedConfig } from '../mixed/mixedSetup';
import { fromShockConfig, toShockConfig } from '../shock/shockSetup';
import { fromSrsConfig, toSrsConfig } from '../srs/srsSetup';
import { fromTwrConfig, toTwrConfig, twrReferenceName } from '../twr/twrSetup';
import { fromExplorerConfig, toExplorerConfig } from '../explorer/explorerSetup';
import { fromRecorderConfig, toRecorderConfig } from '../recorder/recorderSetup';
import { fromPlaybackConfig, toPlaybackConfig } from '../playback/playbackSetup';
import { fromFinderConfig, toFinderConfig } from '../modelfinder/finderSetup';
import { fromModalConfig, toModalConfig } from '../modal_test/modalTestSetup';
import { fitChannels, fromMsConfig, toMsConfig } from '../mimoshock/msSetup';
import { fitChannels as fitMsineChannels, fromMsineConfig, toMsineConfig } from '../mimosine/msineSetup';
import { fitChannels as fitMmixChannels, fromMmixConfig, toMmixConfig } from '../mimomixed/mmixSetup';
import { fitMtwrChannels, fromMtwrConfig, toMtwrConfig } from '../mimotwr/mtwrSetup';
import { ensureSettings, shapeSpace, testChannels, toWireSetup } from '../mimo/mimoSetup';
import { fromMimoSetup } from '../mimo/mimoOpen';
import { tieOf } from '../controlTie';
import { broughtBy } from './brought';
import { shownNumber } from '../shownNumber';
import { controlChannels, type SeedImport } from './seed';
import type { SetupModule, SetupOrigin, SetupTable } from './setupFile';

type Config = Record<string, unknown>;

export interface SetupHost {
	module: SetupModule;
	/** The test's store: what the screen's run verbs are given, so the origin is found from it. */
	store: object;
	/** The configuration the draft describes, as its configure request carries it; null while it cannot make one. */
	config(): Config | null;
	/** The draft's configuration as a key. */
	key(): string;
	/** The draft's title, the name a saved setup is offered. */
	title(): string;
	/** What the draft would send after taking `config`, without taking it. */
	roundTrip(config: Config): Config | null;
	/** The draft takes `config`. Nothing is sent, applied or armed. */
	fill(config: Config, /** The channel table it was made with, where that is known: a reference in it is for that table's controls. */ rows?: ChannelRow[]): void;
	/** What the draft's stored reference is called, '' when not known; and the draft told it by a saved setup. */
	referenceName?(): string;
	nameReference?(name: string): void;
	/** The service's refusals of the draft as it stands, in its words. */
	findings(): string[];
	/** The service is checking the draft. */
	checking(): boolean;
	/** Why the draft cannot be filled now, or null. */
	locked(): string | null;
	/** The channel table the control service holds, or null when it has not said. */
	rows(): ChannelRow[] | null;
	/** The channel table on the screen has edits that are not applied. */
	tableEdited?(): boolean;
	/** The channel table to save with the setup: the one the service holds. */
	table(): SetupTable;
	/**
	 * Send `rows` as the station's channel table under the name of what asked for it, checked by the
	 * service's dry run first; why it was not taken, in words, or null when it was. The service holds
	 * it restored, and no run arms on it, until the operator reviews and applies it.
	 */
	setTable?(rows: ChannelRow[], name: string): Promise<string | null>;
	/** The station's own table is back after a seed not taken: apply it where it is the one last applied here; false when it waits for a review. */
	settleTable?(own: boolean): Promise<boolean>;
	/** The table the station holds came from a seed and waits for its review. */
	tableUnread?(): boolean;
	/** Keep every several-shaker draft as it is while the table changes under it, or let it follow again. */
	holdDrafts?(held: boolean): void;
	/** The channels a seed made controls without abort limits; `keep` replaces them. */
	seedControls?(keep?: number[]): number[];
	/** Proceed to Run waits for `why`, a seed not yet taken; null when none is. */
	awaitSeed?(why: string | null): void;
	/** A setup a seed was put into, with what the screen itself sets for such a target (the control law a response spectrum needs). */
	suit?(config: Config): Config;
	/** What of a setup a seed was put into has to be changed by hand before the test runs, in words. */
	needs?(config: Config): string[];
	/** Where the draft came from: what its notes are marked by, and which controls wait for abort limits. */
	keepOrigin(origin: SetupOrigin): void;
	/** What took the place of the reference the draft came with, in words; null while that one is in use. */
	replaced?(): string | null;
	/** The draft's setup fitted to the station's table, the draft untouched; null when it makes none. */
	fitted?(): Config | null;
	/** The protocol the control service speaks, or null while it is not connected. */
	protocol(): string | null;
	/** What a seed is read with on this screen (the TWR control channel's unit). */
	seedParams?(): Record<string, unknown>;
	/**
	 * Store what a seed needs on the control service (a TWR reference), or have the analysis service
	 * write it (Playback's drive), as the screen does with a file the operator picks; the value to put at the import's `set`, or null when it was not stored.
	 */
	importSeed?(imp: SeedImport): Promise<unknown>;
	/**
	 * The draft as a setup for a seed that brings its own reference to go into, on a screen whose
	 * draft makes no setup until it holds a reference (MIMO Random): the draft with the reference
	 * left empty, which the seed then sets. Null when the draft makes no setup for another reason.
	 */
	seedBase?(): Config | null;
}

/** What every test store offers the bar beyond its draft. */
interface Station {
	acq: AcquireState;
	protocol: () => string | null;
}

function stationParts(module: SetupModule, s: Station, live: () => boolean): Pick<SetupHost, 'locked' | 'rows' | 'tableEdited' | 'table' | 'setTable' | 'settleTable' | 'tableUnread' | 'holdDrafts' | 'seedControls' | 'awaitSeed' | 'keepOrigin' | 'protocol'> {
	return {
		locked: () => {
			if (live()) return 'The run is live; the setup is locked until it ends.';
			if (s.acq.isController) return null;
			// Take Control is off in these two, so asking for it would lead nowhere
			if (!s.acq.connected) return 'The control service is not connected, so there is no station to set up. Start it, or check its address.';
			const seat = s.acq.session?.controller;
			if (seat?.present) return `${seat.name} has control of the station. The setup can be changed here once it is released there.`;
			return 'Take control first: an observer does not edit the setup.';
		},
		rows: () => s.acq.server?.channels ?? null,
		tableEdited: () => s.acq.tableDirty,
		table: () => (s.acq.server ? { rows: structuredClone($snapshot(s.acq.server.channels)), revision: s.acq.server.revision } : {}),
		setTable: (rows, name) => applySeedTable(s.acq, rows, name),
		settleTable: (own) => s.acq.settleTable(own),
		tableUnread: () => !!s.acq.restored && s.acq.tableIsSeeds,
		holdDrafts: (held) => {
			s.acq.draftsHeld = held;
		},
		seedControls: (keep) => {
			if (keep) s.acq.keepSeedControls(keep);
			return s.acq.seedControls;
		},
		awaitSeed: (why) => {
			if (s.acq.seedAwaited !== why) s.acq.seedAwaited = why;
		},
		keepOrigin: (origin) => {
			s.acq.origins = { ...s.acq.origins, [module]: origin };
		},
		protocol: s.protocol
	};
}

async function applySeedTable(acq: AcquireState, rows: ChannelRow[], name: string): Promise<string | null> {
	if (acq.tableDirty) return 'The channel table holds edits that are not applied. Apply them or put them back first.';
	try {
		const check = await acq.control.request<ChannelsSetResult>('channels.set', { revision: acq.base, channels: $snapshot(rows), dry_run: true });
		if (check.report.errors.length) return check.report.errors.map((e) => e.message).join(' ');
	} catch (err) {
		return err instanceof Error ? err.message : String(err);
	}
	return (await acq.applySeededTable($snapshot(rows), name)) ? null : (acq.refusal?.message ?? 'The control service did not take the table.');
}

/** A plain copy of possibly reactive state. */
function $snapshot<T>(v: T): T {
	return JSON.parse(JSON.stringify(v)) as T;
}

const messages = (items: { message: string }[] | undefined | null): string[] => (items ?? []).map((i) => i.message);

/** The stores that keep their draft as `setup`, its configuration as `wire`, and the dry run as `check`. */
interface WireStore {
	setup: unknown;
	readonly wire: unknown;
	readonly key: string;
	check: { errors: { message: string }[] } | null;
	checkedKey: string;
	checking: boolean;
	readonly locked: boolean;
	readonly acq: AcquireState;
}

function wireHost<D>(module: SetupModule, store: WireStore, protocol: () => string | null, from: (c: Config) => D, to: (d: D) => unknown, fill?: (d: D) => void): SetupHost {
	const own = stationParts(module, { acq: store.acq, protocol }, () => store.locked);
	const fit = (c: Config) => {
		const d = from($snapshot(c));
		fill?.(d);
		return $snapshot(to(d)) as Config;
	};
	return {
		module,
		store,
		fitted: () => (store.wire ? fit(store.wire as Config) : null),
		config: () => $snapshot(store.wire) as Config,
		key: () => store.key,
		title: () => String((store.wire as Config | null)?.title ?? ''),
		roundTrip: fit,
		fill: (c) => {
			const d = from($snapshot(c));
			fill?.(d);
			store.setup = d;
		},
		findings: () => (store.check && store.checkedKey === store.key ? messages(store.check.errors) : []),
		checking: () => store.checking,
		...own
	};
}

function randomHost(acq: AcquireState, protocol: () => string | null): SetupHost {
	return {
		module: 'random',
		store: acq,
		config: () => $snapshot(acq.config) as unknown as Config,
		key: () => acq.setupKey,
		title: () => acq.config.title ?? '',
		roundTrip: (c) => $snapshot(toConfig(fromConfig($snapshot(c) as never))) as unknown as Config,
		fill: (c) => {
			acq.setup = fromConfig($snapshot(c) as never);
		},
		findings: () => messages(acq.setupCheck?.errors),
		checking: () => acq.checking,
		...stationParts('random', { acq, protocol }, () => acq.locked)
	};
}

/** The adapter for `module` over the shell's own stores. */
export function hostFor(app: AppState, module: SetupModule): SetupHost {
	const protocol = () => (app.control.isOpen ? (app.control.hello?.protocol ?? null) : null);
	switch (module) {
		case 'random':
			return randomHost(app.acquire, protocol);
		case 'sine': {
			const s = app.sine;
			return { ...wireHost(module, s, protocol, (c) => fromSineConfig(c as never), (d) => toSineConfig(d, s.sineLaws.find((l) => l.id === d.law.id) ?? null, s.acq.rows)), suit: suitSine };
		}
		case 'mixed': {
			const s = app.mixed;
			return wireHost(module, s, protocol, (c) => fromMixedConfig(c as never), (d) =>
				toMixedConfig(d, { floor: s.floorLaws.find((l) => l.id === d.lawFloor.id) ?? null, tones: s.toneLaws.find((l) => l.id === d.lawTones.id) ?? null }, s.acq.rows)
			);
		}
		case 'classical_shock': {
			const s = app.shock;
			return wireHost(module, s, protocol, (c) => fromShockConfig(c as never), (d) => toShockConfig(d, s.classicalLaws.find((l) => l.id === d.law.id) ?? null));
		}
		case 'srs': {
			const s = app.srs;
			return wireHost(module, s, protocol, (c) => fromSrsConfig(c as never), (d) => toSrsConfig(d, s.srsLaws.find((l) => l.id === d.law.id) ?? null));
		}
		case 'twr': {
			const s = app.twr;
			return {
				...wireHost(module, s, protocol, (c) => fromTwrConfig(c as never, s.setup.facts), (d) => toTwrConfig(d, s.twrLaws.find((l) => l.id === d.law.id) ?? null)),
				needs: (c) => (Number.isFinite((c.limits as { drive_vpk_ceiling?: number | null } | undefined)?.drive_vpk_ceiling ?? NaN) ? [] : ['The drive ceiling has no usual value and no specification gives one: type it under Limits, in volts peak, before the test runs.']),
				referenceName: () => twrReferenceName(s.setup),
				nameReference: (name) => void (s.setup.reference.name = name),
				// a seed's record is read in the control channel's unit, and stored as a pasted reference
				seedParams: () => ({ units: s.unit }),
				importSeed: async (imp) => {
					if (imp.method !== 'twr.reference.import') return null;
					const p = imp.params as { text: string; fs_hz?: number; units?: string; name?: string };
					return (await s.importReference({ text: p.text }, { fs_hz: p.fs_hz, units: p.units, name: p.name })) ? { sha256: s.setup.reference?.sha256 ?? '' } : null;
				}
			};
		}
		case 'explorer': {
			const s = app.explorer;
			return wireHost(module, s, protocol, (c) => fromExplorerConfig(c as never, s.setup.steps), (d) => toExplorerConfig(d));
		}
		case 'recorder': {
			const s = app.recorder;
			return wireHost(module, s, protocol, (c) => fromRecorderConfig(c as never), (d) => toRecorderConfig(d));
		}
		case 'mimo_shock': {
			const s = app.mimoShock;
			const host = wireHost(
				module,
				s,
				protocol,
				(c) => fromMsConfig(c as never),
				(d) => toMsConfig(d, (s.laws ?? []).find((l) => l.id === d.law.id) ?? null),
				// as the screen takes the service's setup: the draft fitted to the table's channels
				(d) => void fitChannels(d, s.acq.rows)
			);
			// a target of another kind takes the law of its kind, as a target typed here does
			return { ...host, suit: (c) => s.suitLaw(c) };
		}
		case 'mimo_sine': {
			const s = app.mimoSine;
			const host = wireHost(
				module,
				s,
				protocol,
				(c) => fromMsineConfig(c as never),
				(d) => toMsineConfig(d, (s.laws ?? []).find((l) => l.id === d.law.id) ?? null),
				// as the screen takes the service's setup: the draft fitted to the table's channels
				(d) => void fitMsineChannels(d, s.acq.rows)
			);
			return { ...host, needs: sweepsNeed };
		}
		case 'mimo_mixed': {
			const s = app.mimoMixed;
			// as MIMO Random: a setup brings its reference, which the draft holds as it was given
			const read = (c: Config) => {
				const opened = fromMmixConfig($snapshot(c) as never);
				fitMmixChannels(opened.draft, s.acq.rows);
				return opened;
			};
			const send = ({ draft, reference }: ReturnType<typeof read>) => $snapshot(toMmixConfig(draft, reference, { floor: s.floorLaws?.find((l) => l.id === draft.laws.floor.id) ?? null, tones: s.toneLaws?.find((l) => l.id === draft.laws.tones.id) ?? null })) as unknown as Config;
			return {
				...wireHost(module, s, protocol, read, send),
				needs: (c) => linesNeed(c),
				replaced: () => s.replacedBy,
				fill: (c, rows) => {
					const { draft, reference } = read(c);
					s.openSetup(draft, reference, tieOf(controlChannels(c) ?? [], rows ?? s.acq.rows));
				}
			};
		}
		case 'mimo_twr': {
			const s = app.mimoTwr;
			const host = wireHost(
				module,
				s,
				protocol,
				(c) => fromMtwrConfig(c as never),
				(d) => toMtwrConfig(d, (s.laws ?? []).find((l) => l.id === d.law.id) ?? null),
				// as the screen takes the service's setup: the draft fitted to the table's channels
				(d) => {
					fitMtwrChannels(d, s.acq.rows);
					if (d.reference.sha256) d.reference.brought = { ...broughtBy(d), sha256: d.reference.sha256 };
				}
			);
			return {
				...host,
				replaced: () => s.replacedBy,
				// a seed's records are read in the controls' unit, when they share one
				seedParams: () => {
					const units = new Set(s.acq.rows.filter((r) => s.setup.controls.some((c) => c.channel === r.index)).map((r) => r.units));
					return units.size === 1 ? { units: [...units][0] } : {};
				},
				// the service keeps the set the analysis side wrote; its columns are offered to the channels
				importSeed: async (imp) => (imp.method === 'mimo_twr.reference.import' && (await s.importReference(String(imp.params.path), true)) ? s.setup.reference.sha256 : null)
			};
		}
		case 'playback': {
			const s = app.playback;
			return {
				...wireHost(module, s, protocol, (c) => fromPlaybackConfig(c as never), (d) => toPlaybackConfig(d)),
				importSeed: async (imp) => {
					if (imp.service !== 'analysis' || imp.method !== 'drive.convert') return null;
					if (!(await s.convertSeed(imp.params))) throw new Error(s.fileError ?? 'the drive file was not written');
					return { ...s.setup.drive };
				}
			};
		}
		case 'modal_test': {
			const s = app.modalTest;
			return wireHost(module, s, protocol, (c) => fromModalConfig(c as never), (d) => toModalConfig(d));
		}
		case 'model_finder':
			return finderHost(app, protocol);
		case 'mimo_random':
			return mimoHost(app, protocol);
	}
}

/**
 * A Sine setup with a seed put in. Levels the seed gives replace an end the draft was saved with; and
 * a draft's own levels held for seconds say nothing to a sweep it now makes, so they take the usual sweeps.
 */
export function suitSine(config: Config): Config {
	const c = structuredClone(config) as { test?: Config; schedule?: Config };
	const holds = c.schedule?.holds as object[] | null | undefined;
	if (!holds || !c.test) return c as Config;
	delete c.test.end;
	if (c.test.kind === 'sweep' && holds.some((h) => 'seconds' in h)) delete c.schedule!.holds;
	return c as Config;
}

/** A level held for a count of sweeps says nothing in a dwell or a step test: what to give in its place. */
export function sweepsNeed(config: Config): string[] {
	const { test, schedule } = config as { test?: { kind?: string }; schedule?: Record<string, { sweeps?: number } | string | null> };
	if (!test?.kind || test.kind === 'sweep' || !schedule || schedule.mode === 'manual') return [];
	const counts = (key: string) => typeof (schedule[key] as { sweeps?: number } | null | undefined)?.sweeps === 'number';
	const which = [counts('per_level') ? 'each level but the last' : '', counts('full_level') ? 'full level' : ''].filter(Boolean);
	return which.length ? [`The setup is not complete once the seed is taken: the draft holds ${which.join(' and ')} for a count of sweeps, and this test does not sweep. After taking it, give seconds there, under Schedule.`] : [];
}

/** A tone wants lines no wider apart than half what is kept clear about it: what to type where the seed's are wider. */
function linesNeed(config: Config): string[] {
	const { estimation, exclusion_hz, parts } = config as { estimation?: { fs_hz?: number; n_pts?: number }; exclusion_hz?: number; parts?: { enabled?: boolean; body?: { kind?: string } }[] };
	const apart = (estimation?.fs_hz ?? 0) / (estimation?.n_pts ?? 1);
	if (!parts?.some((p) => p.enabled !== false && p.body?.kind === 'tone') || !exclusion_hz || apart <= exclusion_hz / 2 + 1e-9) return [];
	return [`The setup is not complete once the seed is taken: its lines are ${shownNumber(apart)} Hz apart, and with tones they are at most half of what is kept clear about a tone, now ${shownNumber(exclusion_hz)} Hz. After taking it, type at least ${shownNumber(2 * apart)} Hz there, under Parts.`];
}

/** The Model Finder's setup holds each test's reference, so its draft makes none until the service has built them from its tables. */
function finderHost(app: AppState, protocol: () => string | null): SetupHost {
	const s = app.modelFinder;
	const open = (c: Config) => fromFinderConfig($snapshot(c) as never, 'From the opened setup.');
	return {
		module: 'model_finder',
		store: s,
		config: () => (s.wire ? ($snapshot(s.wire) as unknown as Config) : null),
		key: () => s.key,
		title: () => s.setup.title,
		roundTrip: (c) => {
			const d = open(c);
			return $snapshot(toFinderConfig(d, s.rows, d.tests.map((t) => t.held!.reference))) as unknown as Config;
		},
		fill: (c) => {
			s.setup = open(c);
		},
		findings: () => messages(s.current?.errors),
		checking: () => s.checking,
		...stationParts('model_finder', { acq: s.acq, protocol }, () => s.locked)
	};
}

function mimoHost(app: AppState, protocol: () => string | null): SetupHost {
	const m = app.mimo;
	const send = (d: ReturnType<typeof fromMimoSetup>) => {
		const law = m.laws?.find((l) => l.id === d.draft.law.id) ?? null;
		// a reference opened with the setup brings its own space, as the operator's matrices
		const space = { kind: d.draft.space.kind, dofs: d.draft.space.dofs, response: d.draft.space.kind === 'virtual' ? d.draft.space.response : null, drive: d.draft.space.kind === 'virtual' && d.draft.space.driveOn ? d.draft.space.drive : null, from: 'operator' as const };
		return toWireSetup(d.draft, { rows: m.rows, space, reference: d.reference, law });
	};
	/** The draft's setup with `reference`, its settings and matrices following the station's rows. */
	const fitted = (reference: MimoReference): Config | null => {
		const draft = $snapshot(m.setup);
		ensureSettings(m.acq.rows, draft);
		const t = testChannels(m.acq.rows, draft);
		shapeSpace(draft, t.controls.length, t.drives.length);
		const law = m.laws?.find((l) => l.id === draft.law.id) ?? null;
		const out = toWireSetup(draft, { rows: $snapshot(m.rows), space: m.space, reference: $snapshot(reference), law });
		return out ? ($snapshot(out) as unknown as Config) : null;
	};
	return {
		module: 'mimo_random',
		store: m,
		config: () => (m.wire ? ($snapshot(m.wire) as unknown as Config) : null),
		seedBase: () => fitted({} as never),
		replaced: () => m.replacedBy,
		fitted: () => (m.reference ? fitted(m.reference) : null),
		key: () => m.key,
		title: () => m.setup.title,
		roundTrip: (c) => {
			const out = send(fromMimoSetup($snapshot(c) as unknown as MimoSetup));
			return out ? ($snapshot(out) as unknown as Config) : null;
		},
		fill: (c, rows) => {
			const { draft, reference } = fromMimoSetup($snapshot(c) as unknown as MimoSetup);
			m.openSetup(draft, reference, [...tieOf(controlChannels(c) ?? [], rows ?? m.acq.rows), ...(draft.space.kind === 'virtual' ? draft.space.dofs : [])]);
		},
		findings: () => (m.check && m.checkedKey === m.key ? messages(m.check.errors) : []),
		checking: () => m.checking,
		...stationParts('mimo_random', { acq: m.acq, protocol }, () => m.locked)
	};
}
