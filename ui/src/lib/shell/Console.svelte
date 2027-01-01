<script lang="ts">
	/**
	 * The console along the bottom edge of the views: the session as Python, every act as the line
	 * that replays it, read-only, selectable and copyable. Folded, its bar still shows that it
	 * exists; read-only by decision, because the journal's value is copying out.
	 */
	import { untrack } from 'svelte';
	import type { ConsoleState } from '$lib/app/state.svelte';
	import Pane from './pane/Pane.svelte';
	import { panes } from './pane/panes.svelte';

	interface Props {
		console: ConsoleState;
	}
	let { console: c }: Props = $props();

	// the journal is asked for only while it is on show
	const shown = $derived(!panes.folded('console'));
	$effect(() => {
		if (shown) void untrack(() => c.sync());
	});

	let copied = $state(false);
	async function copy() {
		try {
			await navigator.clipboard.writeText(c.text);
			copied = true;
			setTimeout(() => (copied = false), 1500);
		} catch {
			// the page selects the text instead
		}
	}
</script>

<Pane id="console" testid="console" fixed>
	{#snippet tools()}
		<span class="count num" title="Lines">{c.lines.length}</span>
		<button class="btn ghost sm" data-testid="console-copy" onclick={copy} disabled={!c.lines.length}>{copied ? 'Copied' : 'Copy'}</button>
	{/snippet}
	<pre class="scrollback" data-testid="console-text">{#if c.error}{c.error}{:else}{c.text}{/if}</pre>
</Pane>

<style>
	.count {
		color: var(--text-3);
		font-size: var(--text-xs);
	}

	.scrollback {
		flex: 1;
		min-height: 0;
		margin: 0;
		padding: var(--sp-2) var(--sp-3);
		overflow: auto;
		font-family: var(--font-mono);
		font-size: var(--text-xs);
		line-height: 1.5;
		color: var(--text-2);
		background: var(--bg-plot);
		border-top: 1px solid var(--line-1);
		user-select: text;
		white-space: pre;
	}
</style>
