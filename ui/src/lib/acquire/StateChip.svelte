<script lang="ts">
	/**
	 * The run's state as a shape, a word and a color together. Running pulses; a finished run shows
	 * its outcome, and every outcome but a completed schedule or the operator's stop reads as an abort.
	 * A test type with a state of its own (TWR's coherence hold, Explorer's start) gives its words;
	 * the hold reads as a pause, and a start, while the station opens, reads as armed.
	 */
	import type { RunHead } from './actions';
	import { OUTCOME_WORDS, outcomeTone, STATE_WORDS } from './words';

	interface Props {
		run: RunHead | null;
		/** A test type's own words for its outcomes (classical shock's); the shared ones otherwise. */
		words?: Record<string, string>;
		/** A test type's own words for its states (TWR's `held`); the shared ones otherwise. */
		stateWords?: Record<string, string>;
		/** The run is set up and cannot start: the chip does not call it ready. */
		held?: boolean;
		/** A completed run whose words name something to look into: a triangle in place of the tick. */
		caution?: boolean;
	}
	let { run, words, stateWords, held = false, caution = false }: Props = $props();

	const state = $derived(run?.state ?? 'unconfigured');
	const outcome = $derived(run?.end?.outcome ?? null);
	const tone = $derived(outcome ? outcomeTone(outcome) : null);
	/** A hold of a stored model's check is no review of the drive: it waits for the check, or for a person's reason. */
	const modelHold = $derived(state === 'review' && (run as { phase?: string } | null)?.phase === 'model_check');
	/** Held for a person's answer, which reads as an alarm; the check every run from a model waits for does not. */
	const forPerson = $derived(modelHold && ['acknowledge', 'identify'].includes(run?.model?.waiting ?? ''));
	const word = $derived(forPerson ? 'Holding for a Person' : modelHold ? 'Holding for the Model Check' : state === 'finished' && outcome ? (words?.[outcome] ?? OUTCOME_WORDS[outcome] ?? outcome) : held && state === 'configured' ? 'Set Up, Start Waits' : (stateWords?.[state] ?? STATE_WORDS[state] ?? state));
	const shape = $derived.by(() => {
		if (state === 'finished') return tone === 'pass' ? (caution ? 'triangle' : 'check') : tone === 'info' ? 'square' : 'octagon';
		return state;
	});
</script>

<span class="chip {state}" class:held={forPerson} class:abort={tone === 'fail'} class:done={tone === 'pass' && !caution} class:caution={tone === 'pass' && caution} data-testid="run-state" data-state={state} data-outcome={outcome ?? ''} data-mark={shape} role="status" aria-label="Run state: {word}">
	<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true">
		{#if shape === 'unconfigured'}
			<circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-dasharray="2.2 2" />
		{:else if shape === 'configured'}
			<circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.5" />
		{:else if shape === 'blocked'}
			<path d="M4.8 1.5h4.4L12.5 4.8v4.4L9.2 12.5H4.8L1.5 9.2V4.8z" fill="none" stroke="currentColor" stroke-width="1.4" />
			<path d="M4.5 7h5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
		{:else if shape === 'armed' || (shape as string) === 'starting'}
			<circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.5" />
			<path d="M7 2a5 5 0 010 10z" fill="currentColor" />
		{:else if shape === 'running'}
			<circle cx="7" cy="7" r="5.2" fill="currentColor" />
		{:else if shape === 'review' || (shape as string) === 'held'}
			<rect x="3.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" />
			<rect x="8.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" />
		{:else if shape === 'stopping'}
			<path d="M2 3.5h10L7 11.5z" fill="currentColor" />
		{:else if shape === 'check'}
			<circle cx="7" cy="7" r="6" fill="none" stroke="currentColor" stroke-width="1.3" />
			<path d="M4.2 7.2l1.9 1.9 3.8-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
		{:else if shape === 'triangle'}
			<path d="M7 1.6l5.8 10.6H1.2z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
			<path d="M7 5.4v3.2M7 10.3v.1" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
		{:else if shape === 'square'}
			<rect x="2.5" y="2.5" width="9" height="9" rx="1.3" fill="currentColor" />
		{:else}
			<path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--status-fail-text)" stroke-width="1.7" stroke-linecap="round" />
			<path d="M5 5l4 4M9 5l-4 4" stroke="var(--status-fail-text)" stroke-width="1.6" stroke-linecap="round" />
		{/if}
	</svg>
	<span>{word}</span>
</span>

<style>
	.chip {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		height: 28px;
		padding: 0 11px 0 9px;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
		color: var(--text-2);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: 14px;
		white-space: nowrap;
	}

	.chip.configured,
	.chip.armed,
	.chip.starting {
		color: var(--text-1);
		border-color: var(--line-3);
	}

	.chip.running,
	.chip.review,
	.chip.stopping {
		color: var(--blue-1);
		border-color: var(--blue-line);
		background: var(--blue-weak);
	}

	.chip.running svg {
		animation: pulse 1.2s ease-in-out infinite;
	}

	.chip.blocked,
	.chip.caution,
	.chip.held {
		color: var(--amber-1);
		border-color: var(--amber-line);
		background: var(--amber-weak);
	}

	.chip.done {
		color: var(--blue-1);
		border-color: var(--blue-line);
	}

	.chip.abort {
		color: var(--status-fail-text);
		background: var(--status-fail-fill);
		border-color: var(--status-fail-fill);
	}

	.chip.abort svg path:first-child {
		fill: var(--status-fail-text);
	}

	.chip.abort svg path:last-child {
		stroke: var(--status-fail-fill);
	}

	@keyframes pulse {
		50% {
			opacity: 0.4;
		}
	}
</style>
