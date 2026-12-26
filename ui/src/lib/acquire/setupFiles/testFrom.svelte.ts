/**
 * From a specification in the project to the test it is for: which test screens its seed fits, as
 * the analysis service says (`project.seeds` for each), and one request to open a screen with that
 * seed ready. The screen's setup bar takes the request up as it opens (`SetupFileBar`): it reads
 * the seed and shows what it changes, or says why it cannot be taken yet and goes on once it can.
 * Nothing is put in the draft before the operator takes it there.
 */
import type { TestTypeId } from '../testTypes.svelte';
import { MODULE_TITLES, type SetupModule } from './setupFile';
import { SEED_MODULES, type SeedOffer } from './seed';
import type { AnalysisClient } from './setupFiles.svelte';

/** A test screen a specification was asked of. */
export interface Place {
	module: SetupModule;
	title: string;
	/** Why its seed does not fit there, in the service's words; null where it does. */
	refused: string | null;
}

/** The test screen of a setup's module. */
export const screenOf = (module: SetupModule): TestTypeId => (module === 'classical_shock' ? 'shock' : module);

/** What opening a test's screen takes of the shell. */
export interface TestFromShell {
	readonly analysis: AnalysisClient;
	readonly tests: { whyNot(id: TestTypeId): string | null };
	openTest(id: TestTypeId): boolean;
	readonly config: { control: unknown };
	/** Go to the setup step of a test whose screen may stand on its run. */
	toSetup(module: SetupModule): void;
}

/** The window's own bars and a screen's tabs, px from the top: what is under them is not in view. */
const BARS = 140;
/** The action bar and the console line at the foot, the same. */
const FOOT = 80;

/** Brings what came into view from its top, and moves nothing where it is in view already, its foot with it. */
export function showTop(node: Pick<HTMLElement, 'getBoundingClientRect' | 'scrollIntoView'>, height: number = innerHeight): void {
	const { top, bottom } = node.getBoundingClientRect();
	if (top < BARS || top > height * 0.7 || bottom > height - FOOT) node.scrollIntoView({ block: 'start' });
}

/** Do `then` once a screen just opened stands where it will: a scroll asked for sooner finds nothing to scroll. */
export async function afterLayout(then: () => void, frame: (done: () => void) => unknown = requestAnimationFrame): Promise<void> {
	for (let i = 0; i < 2; i++) await new Promise<void>((done) => frame(done));
	then();
}

export class TestFrom {
	/** The seed a test screen was opened for, until its setup bar has read it. */
	wanted = $state.raw<{ module: SetupModule; name: string } | null>(null);

	/** The test screen being asked now, and how far the asking is; null while none is. */
	looking = $state.raw<{ title: string; at: number; of: number } | null>(null);
	/** Which asking the answers belong to: one that was stopped or overtaken asks no more. */
	private asking = 0;

	constructor(private readonly shell: TestFromShell) {}

	/**
	 * The test screens that list `name` among their seeds, those it fits first. The service tries
	 * each object it lists, which takes seconds on a large project: the screens are asked one at a
	 * time, so that what is asked can be said and stopped, and `sofar` is told what is known after
	 * each answer. Null where it was stopped.
	 */
	async places(name: string, sofar: (places: Place[]) => void = () => {}): Promise<Place[] | null> {
		const asking = ++this.asking;
		const found: Place[] = [];
		const sorted = () => {
			found.sort((a, b) => SEED_MODULES.indexOf(a.module) - SEED_MODULES.indexOf(b.module));
			return [...found.filter((p) => !p.refused), ...found.filter((p) => p.refused)];
		};
		try {
			for (const [i, module] of SEED_MODULES.entries()) {
				this.looking = { title: MODULE_TITLES[module], at: i + 1, of: SEED_MODULES.length };
				const { seeds } = await this.shell.analysis.request<{ seeds: SeedOffer[] }>('project.seeds', { module });
				if (asking !== this.asking) return null;
				const offer = seeds.find((o) => o.name === name);
				if (!offer) continue;
				found.push({ module, title: MODULE_TITLES[module], refused: offer.refused ?? null });
				sofar(sorted());
			}
		} finally {
			if (asking === this.asking) this.looking = null;
		}
		return sorted();
	}

	/** Ask no further screen: the answer still to come is let go. */
	stopLooking(): void {
		this.asking++;
		this.looking = null;
	}

	/** Why `module`'s screen cannot be opened now, in words, or null. */
	whyNot(module: SetupModule): string | null {
		if (!this.shell.config.control) return 'This window has no control service, so it has no test screens.';
		return this.shell.tests.whyNot(screenOf(module));
	}

	/** Open `module`'s screen on its setup with the seed of `name` ready to be taken. */
	open(name: string, module: SetupModule): boolean {
		if (this.whyNot(module)) return false;
		// the seed is read by the same service: it does not wait behind the screens not asked yet
		this.stopLooking();
		this.wanted = { module, name };
		this.shell.toSetup(module);
		if (this.shell.openTest(screenOf(module))) return true;
		this.wanted = null;
		return false;
	}

	/** `module`'s setup bar takes up what it was opened for. */
	take(module: SetupModule): string | null {
		const w = this.wanted;
		if (w?.module !== module) return null;
		this.wanted = null;
		return w.name;
	}
}
