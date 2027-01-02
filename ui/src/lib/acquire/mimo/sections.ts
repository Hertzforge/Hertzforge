/** The state of every section of a MIMO Random setup, as its summary lists it and its folded strip counts it. */
import { heldFrom } from '../setupFiles/setupFile';
import { knownOrigin } from '../setupFiles/setupOrigin.svelte';
import type { MimoState } from './mimoStore.svelte';
import { summarize } from './summary';

export const sectionsOf = (mimo: MimoState) =>
	summarize({
		draft: mimo.setup,
		channels: mimo.channels,
		space: mimo.space,
		labels: mimo.labels,
		ref: mimo.ref && mimo.refKey === mimo.refInputKey ? mimo.ref : null,
		refBusy: mimo.refBusy,
		held: mimo.setup.reference.method === 'field' && mimo.openedReference ? heldFrom(knownOrigin(mimo)?.origin) : null,
		law: mimo.law,
		lawsLoaded: mimo.laws !== null,
		check: mimo.check && mimo.checkedKey === mimo.key ? mimo.check : null,
		counts: mimo.counts,
		reasons: mimo.reasons,
		setupStatus: mimo.setupStatus,
		model: mimo.model.draft.source === 'model' ? { ready: mimo.model.missing === null || mimo.isLive } : null
	});
