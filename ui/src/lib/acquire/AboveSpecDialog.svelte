<script lang="ts">
	/**
	 * A run that goes above its test spec is confirmed once before it arms. The numbers are the
	 * service's, and so is the question where a minus sign may be missing.
	 */
	import { trapFocus } from '$lib/shell/trapFocus';
	import AboveSpecTag from './AboveSpecTag.svelte';

	interface Props {
		/** The store of the test that asks. */
		acq: { readonly aboveSpecAsk: { message: string; question?: string } | null; readonly busy: string | null; cancelAboveSpec(): void; confirmAboveSpec(): unknown };
	}
	let { acq }: Props = $props();

	const ask = $derived(acq.aboveSpecAsk);
	const close = () => acq.cancelAboveSpec();
</script>

{#if ask}
	<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
	<div class="scrim" onclick={close}></div>
	<div class="dialog" role="alertdialog" aria-modal="true" aria-labelledby="above-title" aria-describedby="above-words" data-testid="above-spec-dialog" tabindex="-1" use:trapFocus={{ close }}>
		<div class="band"><AboveSpecTag testid="above-spec-dialog-tag" /></div>
		<h2 id="above-title">Run Above the Test Spec?</h2>
		<p id="above-words">{ask.message}{ask.question ? ` ${ask.question}` : ''}</p>
		<p class="aq-muted aq-small">The drive ceiling and every abort stay as they are. The run's report says it went above the test spec.</p>
		<div class="row">
			<button class="btn primary" data-first data-testid="above-spec-cancel" onclick={close}>Go Back</button>
			<button class="btn" data-testid="above-spec-confirm" disabled={acq.busy !== null} onclick={() => acq.confirmAboveSpec()}>Arm Above Test Spec</button>
		</div>
	</div>
{/if}

<style>
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 40;
		background: var(--scrim);
	}

	.dialog {
		position: fixed;
		z-index: 41;
		top: 14vh;
		left: 50%;
		width: min(520px, calc(100vw - 32px));
		transform: translateX(-50%);
		padding: var(--sp-5);
		background: var(--bg-2);
		border: 1.5px solid var(--above-1);
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-pop);
	}

	.band {
		margin: calc(-1 * var(--sp-5)) calc(-1 * var(--sp-5)) var(--sp-4);
		padding: var(--sp-2) var(--sp-5);
		background: var(--above-stripes);
		border-radius: var(--radius-lg) var(--radius-lg) 0 0;
	}

	h2 {
		margin-bottom: var(--sp-2);
		font-size: var(--text-lg);
		font-weight: var(--weight-strong);
	}

	p {
		margin-bottom: var(--sp-2);
		font-size: var(--text-sm);
	}

	.row {
		display: flex;
		justify-content: flex-end;
		gap: var(--sp-2);
		margin-top: var(--sp-4);
	}
</style>
