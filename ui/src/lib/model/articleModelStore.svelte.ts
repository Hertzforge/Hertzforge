/**
 * One article model of the open project, as its page shows it. Everything is read through the
 * analysis service, which checks the model's hashes first; a model that was altered is `refused`,
 * and then nothing else of it is asked for or kept.
 */

import { RequestError } from '$lib/protocol/client.svelte';
import type {
	ArticleModelDirections,
	ArticleModelExposure,
	ArticleModelLevels,
	ArticleModelResonances,
	ArticleModelSummary,
	ArticleModelTimeline
} from '$lib/protocol/articleModel';

export interface ArticleModelClient {
	request<R>(method: string, params?: Record<string, unknown>): Promise<R>;
}

export interface ArticleModelParts {
	summary: ArticleModelSummary;
	resonances: ArticleModelResonances;
	exposure: ArticleModelExposure;
	directions: ArticleModelDirections;
	/** Null when the ledger is refused; the model itself is whole. */
	timeline: ArticleModelTimeline | null;
	timelineError: string | null;
}

const words = (err: unknown): string => (err instanceof Error ? err.message : String(err));

export class ArticleModelStore {
	/** The object the page is on. */
	object = $state<string | null>(null);
	loading = $state(false);
	/** Why the model is refused: it is not what was written. */
	refused = $state<string | null>(null);
	/** Why it could not be read at all: the service is gone, or the object is. */
	error = $state<string | null>(null);
	parts = $state.raw<ArticleModelParts | null>(null);
	overlay = $state.raw<ArticleModelLevels | null>(null);
	overlayError = $state<string | null>(null);
	/** The gauge and drive asked for, which the overlay follows. */
	picked = $state.raw<{ gauge?: number; drive?: number }>({});
	/** The levels taken off the overlay. */
	hidden = $state.raw<number[]>([]);
	/** What was copied last, and whether it reached the clipboard. */
	copied = $state<{ hash: string; ok: boolean } | null>(null);

	private seq = 0;
	private overlaySeq = 0;

	constructor(private readonly client: ArticleModelClient) {}

	/** Read the model `object` whole. Reading the same one again keeps what is picked on its page. */
	async open(object: string): Promise<void> {
		const seq = ++this.seq;
		const drawing = ++this.overlaySeq;
		if (object !== this.object) this.clear();
		this.object = object;
		this.loading = true;
		const ask = <R>(what: string, more: Record<string, unknown> = {}) => this.client.request<R>(`article_model.${what}`, { object, ...more });
		try {
			const summary = await ask<ArticleModelSummary>('read');
			if (seq !== this.seq) return;
			const same = this.parts?.summary.content_hash === summary.content_hash;
			if (!same) this.picked = {};
			const at = this.picked;
			let timelineError: string | null = null;
			const [resonances, exposure, directions, overlay, timeline] = await Promise.all([
				ask<ArticleModelResonances>('resonances'),
				ask<ArticleModelExposure>('exposure'),
				ask<ArticleModelDirections>('directions'),
				ask<ArticleModelLevels>('levels', at),
				ask<ArticleModelTimeline>('timeline').catch((err: unknown) => {
					timelineError = words(err);
					return null;
				})
			]);
			if (seq !== this.seq) return;
			if (!same) {
				this.hidden = [];
				this.copied = null;
			}
			this.parts = { summary, resonances, exposure, directions, timeline, timelineError };
			// a gauge or drive picked while this was on its way is the one drawn
			if (drawing === this.overlaySeq) {
				this.overlay = overlay;
				this.overlayError = null;
			}
			this.refused = null;
			this.error = null;
		} catch (err) {
			if (seq !== this.seq) return;
			this.clear();
			this.object = object;
			if (err instanceof RequestError && err.code === 'refused') this.refused = err.message;
			else this.error = words(err);
		} finally {
			if (seq === this.seq) this.loading = false;
		}
	}

	/** Draw another gauge or another drive at every level. */
	async choose(at: { gauge?: number; drive?: number }): Promise<void> {
		if (!this.overlay || !this.object) return;
		const seq = ++this.overlaySeq;
		// a second choice made before the first is answered keeps the first
		this.picked = { gauge: this.overlay.gauge, drive: this.overlay.drive, ...this.picked, ...at };
		try {
			const overlay = await this.client.request<ArticleModelLevels>('article_model.levels', { object: this.object, ...this.picked });
			if (seq !== this.overlaySeq) return;
			this.overlay = overlay;
			this.overlayError = null;
		} catch (err) {
			if (seq !== this.overlaySeq) return;
			this.overlayError = words(err);
			this.picked = {};
		}
	}

	/** Put a level on the overlay or take it off; the last one stays. */
	toggleLevel(level: number): void {
		if (this.hidden.includes(level)) this.hidden = this.hidden.filter((l) => l !== level);
		else if (this.hidden.length + 1 < (this.overlay?.levels.length ?? 0)) this.hidden = [...this.hidden, level];
	}

	showAll(): void {
		this.hidden = [];
	}

	async copyHash(clipboard: Pick<Clipboard, 'writeText'> | undefined = globalThis.navigator?.clipboard): Promise<void> {
		const hash = this.parts?.summary.content_hash;
		if (!hash) return;
		let ok = false;
		try {
			if (clipboard) {
				await clipboard.writeText(hash);
				ok = true;
			}
		} catch {
			ok = false;
		}
		this.copied = { hash, ok };
	}

	private clear(): void {
		this.parts = null;
		this.overlay = null;
		this.overlayError = null;
		this.refused = null;
		this.error = null;
		this.hidden = [];
		this.picked = {};
		this.copied = null;
	}
}
