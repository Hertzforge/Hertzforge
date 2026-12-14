<script lang="ts">
	/**
	 * Channels against their bounds, one row each: the value as a bar over a track that ends at the
	 * bound, the number and the bound in words, and a mark when it is near or over. The bar's length
	 * and the words carry the meaning; color only repeats it.
	 */
	import { formatNumber } from '$lib/viz/format';
	import type { Bar } from './mtwrGrid';

	interface Props {
		bars: Bar[];
		empty: string;
		testid: string;
		boundWord: string;
	}
	let { bars, empty, testid, boundWord }: Props = $props();

	const share = (b: Bar) => (b.value === null || !b.bound ? 0 : b.value / b.bound);
	const level = (b: Bar) => {
		const s = share(b);
		return s > 1 || b.flag ? 'over' : s >= 0.8 ? 'near' : 'ok';
	};
</script>

<div class="bars" data-testid={testid}>
	{#if !bars.length || bars.every((b) => b.value === null)}
		<p class="aq-small aq-muted">{empty}</p>
	{:else}
		<ul>
			{#each bars as b (b.channel)}
				{@const lv = level(b)}
				<li data-level={lv} data-testid="{testid}-{b.channel}">
					<span class="nm">{b.label}</span>
					<span class="track" aria-hidden="true">
						<span class="fill {lv}" style:width="{Math.min(100, 100 * share(b))}%"></span>
					</span>
					<span class="val num">
						{b.value === null ? '-' : formatNumber(b.value, 3)}{b.bound !== null ? ` of ${formatNumber(b.bound, 3)} ${b.unit}` : ` ${b.unit}`}
						{#if lv === 'over'}
							<span class="mk over"><svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true"><path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--bg-1)" stroke-width="1.6" stroke-linecap="round" /></svg>{b.flag ?? `Over its ${boundWord}`}</span>
						{:else if lv === 'near'}
							<span class="mk near"><svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true"><path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" /></svg>Near</span>
						{/if}
					</span>
				</li>
			{/each}
		</ul>
	{/if}
</div>

<style>
	.bars {
		min-width: 0;
	}

	ul {
		display: flex;
		flex-direction: column;
		gap: 5px;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	li {
		display: grid;
		grid-template-columns: minmax(4.5rem, max-content) minmax(4rem, 1fr) minmax(0, max-content);
		align-items: center;
		gap: var(--sp-2);
		font-size: var(--text-xs);
	}

	.nm {
		font-weight: var(--weight-strong);
		white-space: nowrap;
	}

	.track {
		position: relative;
		height: 8px;
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: 2px;
		overflow: hidden;
	}

	.fill {
		position: absolute;
		inset: 0 auto 0 0;
		background: var(--blue-2);
	}

	.fill.near {
		background: repeating-linear-gradient(135deg, var(--amber-2) 0 3px, var(--bg-2) 3px 5px);
	}

	.fill.over {
		background: var(--amber-1);
	}

	.val {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		white-space: nowrap;
	}

	.mk {
		display: inline-flex;
		align-items: center;
		gap: 3px;
	}

	.mk.over {
		color: var(--amber-1);
		font-weight: var(--weight-strong);
	}

	.mk.near {
		color: var(--text-2);
	}

	p {
		margin: 0;
	}
</style>
