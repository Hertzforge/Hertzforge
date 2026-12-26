<script lang="ts">
	/** The app's question before it takes something away (`ask.svelte.ts`). It opens on the button that changes nothing. */
	import { asking } from './ask.svelte';
	import { trapFocus } from './trapFocus';

	$effect(() => {
		asking.shown = true;
		return () => {
			asking.shown = false;
			asking.answer(false);
		};
	});
	const q = $derived(asking.question);
</script>

{#if q}
	{#key q}
		<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions (Escape and the button close it too) -->
		<div class="scrim" onclick={() => asking.answer(false)}></div>
		<div class="box" role="alertdialog" aria-modal="true" aria-labelledby="ask-title" aria-describedby="ask-text" data-testid="ask" use:trapFocus={{ close: () => asking.answer(false) }}>
			<h2 id="ask-title">{q.title}</h2>
			<p id="ask-text" data-testid="ask-text">{q.text}</p>
			<div class="row">
				<button class="btn" data-first data-testid="ask-cancel" onclick={() => asking.answer(false)}>{q.cancel}</button>
				{#if q.ok}<button class="btn danger" data-testid="ask-ok" onclick={() => asking.answer(true)}>{q.ok}</button>{/if}
			</div>
		</div>
	{/key}
{/if}

<style>
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 60;
		background: var(--scrim);
	}

	.box {
		position: fixed;
		z-index: 61;
		top: 14vh;
		left: 50%;
		display: flex;
		flex-direction: column;
		width: min(520px, calc(100vw - 32px));
		max-height: 74vh;
		transform: translateX(-50%);
		padding: var(--sp-5);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-pop);
	}

	h2 {
		margin-bottom: var(--sp-2);
		font-size: var(--text-lg);
		font-weight: var(--weight-strong);
		overflow-wrap: anywhere;
	}

	p {
		overflow-y: auto;
		color: var(--text-1);
		font-size: var(--text-sm);
		line-height: 1.45;
		white-space: pre-line;
		overflow-wrap: anywhere;
	}

	.row {
		display: flex;
		justify-content: flex-end;
		gap: var(--sp-2);
		margin-top: var(--sp-4);
	}
</style>
