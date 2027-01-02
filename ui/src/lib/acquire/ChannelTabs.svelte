<script lang="ts" module>
	export type ChannelTab = 'inputs' | 'outputs';
</script>

<script lang="ts">
	/**
	 * A channel table's Inputs and Outputs tabs, each with its number of rows and a mark, in words,
	 * for the errors and warnings on its rows, so one on the tab not shown is seen. The table says
	 * what is on each; a tab changes what is shown and nothing in the table.
	 */
	interface Side {
		rows: number;
		errors: number;
		warnings: number;
	}

	interface Props {
		tab: ChannelTab;
		sides: Record<ChannelTab, Side>;
		/** The id of the element that holds the rows. */
		controls: string;
		/** Starts the tabs' ids and test ids. */
		id: string;
		onchange: (tab: ChannelTab) => void;
	}
	let { tab, sides, controls, id, onchange }: Props = $props();

	const TABS: { id: ChannelTab; word: string }[] = [
		{ id: 'inputs', word: 'Inputs' },
		{ id: 'outputs', word: 'Outputs' }
	];
	let buttons = $state<HTMLButtonElement[]>([]);

	function onkeydown(e: KeyboardEvent, at: number) {
		if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
		e.preventDefault();
		const to = (at + (e.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length;
		onchange(TABS[to].id);
		buttons[to]?.focus();
	}
</script>

<div class="aq-seg tabs" role="tablist" aria-label="Channels shown">
	{#each TABS as t, k (t.id)}
		{@const side = sides[t.id]}
		<button
			bind:this={buttons[k]}
			type="button"
			role="tab"
			id="{id}-{t.id}"
			aria-selected={tab === t.id}
			aria-controls={controls}
			tabindex={tab === t.id ? 0 : -1}
			data-testid="{id}-{t.id}"
			onclick={() => onchange(t.id)}
			onkeydown={(e) => onkeydown(e, k)}
		>
			{t.word} <span class="num">{side.rows}</span>
			{#if side.errors}<span class="mark" data-testid="{id}-{t.id}-errors"><svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true"><path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--status-fail-text)" stroke-width="1.7" stroke-linecap="round" /></svg>{side.errors} {side.errors === 1 ? 'Error' : 'Errors'}</span>{/if}
			{#if side.warnings}<span class="mark" data-testid="{id}-{t.id}-warnings"><svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true"><path d="M7 1.6l5.8 10.6H1.2z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /><path d="M7 5.4v3.2M7 10.3v.3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /></svg>{side.warnings} {side.warnings === 1 ? 'Warning' : 'Warnings'}</span>{/if}
		</button>
	{/each}
</div>

<style>
	.tabs {
		align-self: flex-start;
		margin: var(--sp-2) 0;
	}

	.mark {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		margin-left: 6px;
		color: var(--amber-1);
	}
</style>
