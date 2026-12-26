<script lang="ts">
	/**
	 * A person's reason for going on past a hold. It says first what happens on confirming, since
	 * that may start the drive, then which holds the reason closes. The most cautious way on comes
	 * first and nothing is chosen for the reader. What was typed stays when the dialog is closed.
	 */
	import { tick } from 'svelte';
	import type { ModelOpenHold } from '$lib/protocol/mimo';
	import { REASON_LEAST, holdKey, openHoldWords, reasonWhy, type Answer } from './model';

	interface Props {
		open: boolean;
		answer: Answer;
		/** What the reason is about, in a sentence. */
		about: string;
		/** The holds the reason closes, the oldest first. */
		closes: ModelOpenHold[];
		/** The run has no stored model: the reason is about the earlier holds alone. */
		only?: boolean;
		refusal: string | null;
		busy: boolean;
		send: (name: string, text: string) => Promise<boolean>;
		/** The controlled stop, or null when it cannot be asked for. */
		stop: () => Promise<boolean>;
	}
	let { open = $bindable(), answer, about, closes, only = false, refusal, busy, send, stop }: Props = $props();

	/** Whose reason it is: asked for every time, and never filled in from the last one. */
	let name = $state('');
	let text = $state('');
	let box = $state<HTMLElement | null>(null);
	let restore: HTMLElement | null = null;
	const why = $derived(reasonWhy(name, text));

	$effect(() => {
		if (!open) return;
		restore = document.activeElement as HTMLElement | null;
		void tick().then(() => box?.focus());
	});

	function close() {
		open = false;
		restore?.focus?.();
	}

	async function confirm() {
		if (why || busy) return;
		if (await send(name, text)) {
			name = '';
			text = '';
			close();
		} else await refused();
	}

	async function halt() {
		if (await stop()) close();
		else await refused();
	}

	/** The button pressed was off while the call ran, which drops the focus out of the dialog. */
	async function refused() {
		await tick();
		if (open && !box?.contains(document.activeElement)) box?.focus();
	}

	function onKey(e: KeyboardEvent) {
		if (e.key === 'Escape') {
			e.preventDefault();
			close();
		} else if (e.key === 'Tab' && box) {
			// The page behind is not reached while the dialog is open.
			const all = [...box.querySelectorAll<HTMLElement>('input, textarea, button:not(:disabled)')];
			const edge = e.shiftKey ? all[0] : all[all.length - 1];
			if (document.activeElement === edge || (e.shiftKey && document.activeElement === box)) {
				e.preventDefault();
				(e.shiftKey ? all[all.length - 1] : all[0]).focus();
			}
		}
	}
</script>

{#if open}
	<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
	<div class="scrim" onclick={close}></div>
	<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="mr-title" aria-describedby="mr-then" data-testid="model-reason" tabindex="-1" bind:this={box} onkeydown={onKey}>
		<h2 id="mr-title">{answer.title}</h2>
		<p class="then" id="mr-then" data-testid="model-reason-then">{answer.then}</p>
		<p class="lead" data-testid="model-reason-about">{about}</p>
		{#if closes.length}
			<div class="lead" data-testid="model-reason-closes" data-count={closes.length}>
				<p>{only ? 'This reason closes' : 'This reason also closes'} {closes.length === 1 ? 'an earlier hold' : `${closes.length} earlier holds`}:</p>
				<ul>{#each closes as h (holdKey(h))}<li data-seq={h.seq}>{openHoldWords(h)}</li>{/each}</ul>
			</div>
		{/if}
		<label for="mr-name" class="lbl">Your name</label>
		<input id="mr-name" class="field" bind:value={name} autocomplete="name" data-testid="model-reason-name" />
		<label for="mr-text" class="lbl">Reason, in at least {REASON_LEAST} characters</label>
		<textarea id="mr-text" class="field" rows="3" bind:value={text} data-testid="model-reason-text" placeholder="For example: the 2 kg mass was added on purpose for this test; fixture bolts checked."></textarea>
		<p class="help">Both are kept, as written, with the run and in the service's register of holds{only ? '' : ", and in the model's ledger when it can be written"}.</p>
		{#if refusal}<p class="err" role="alert">{refusal}</p>{/if}
		<div class="row">
			<button class="btn" onclick={close} data-testid="model-reason-keep">Keep Holding</button>
			<button class="btn" disabled={busy} onclick={halt} data-testid="model-reason-stop">Stop the Run</button>
			<button class="btn" disabled={why !== null || busy} title={why ?? undefined} onclick={confirm} data-testid="model-reason-go">{answer.confirm}</button>
		</div>
		{#if why}<p class="help" data-testid="model-reason-why">{why}</p>{/if}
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
		top: 8vh;
		left: 50%;
		width: min(620px, calc(100vw - 32px));
		max-height: 84vh;
		padding: var(--sp-5);
		overflow-y: auto;
		background: var(--bg-2);
		border: 1.5px solid var(--amber-2);
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-pop);
		transform: translateX(-50%);
	}

	h2 {
		margin-bottom: var(--sp-2);
		font-size: var(--text-lg);
		font-weight: var(--weight-strong);
	}

	p {
		margin: 0;
	}

	ul {
		margin: 4px 0 0;
		padding-left: 18px;
	}

	.then {
		margin-bottom: var(--sp-2);
		font-weight: var(--weight-strong);
	}

	.lead {
		margin-bottom: var(--sp-2);
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.lbl {
		display: block;
		margin: var(--sp-3) 0 4px;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	input {
		width: 100%;
	}

	textarea {
		height: auto;
		padding: 8px;
		resize: vertical;
		line-height: 1.4;
	}

	.help {
		margin-top: 4px;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.err {
		margin-top: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--amber-1);
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: var(--sp-2);
		margin-top: var(--sp-4);
	}
</style>
