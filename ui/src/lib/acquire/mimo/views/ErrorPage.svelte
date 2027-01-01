<script lang="ts">
	/**
	 * The control error page: how far the controls are from their references in dB, flat at 0, with
	 * the alarm and abort lines about it; where a limit holds the drives down, the limited channel's
	 * error against its limit in their place, its stretch named. Every control's worst few, which
	 * the service picks, or the one chosen.
	 */
	import type { MimoPageSpec } from '$lib/acquire/display/mimoLayout';
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';
	import type { MimoViewsState } from './mimoViews.svelte';
	import { errorSettings, plotId } from './pages';

	interface Props {
		views: MimoViewsState;
		page: MimoPageSpec;
	}
	let { views, page }: Props = $props();

	const s = $derived(errorSettings(page));
	const view = $derived(views.plotData(plotId(page, 'error'))?.views[0] ?? null);

	let box = $state<HTMLDivElement | null>(null);
	$effect(() => {
		if (!box) return;
		const el = box;
		const measure = () => views.setWidth(page.id, 'main', Math.max(64, el.clientWidth - 90));
		const obs = new ResizeObserver(measure);
		obs.observe(el);
		measure();
		return () => obs.disconnect();
	});
</script>

<div class="error" bind:this={box} data-testid="mimo-error-page">
	<header>
		<h3>Control Error</h3>
		<label class="pick">
			<span class="eyebrow">Control</span>
			<select
				class="field"
				data-testid="error-control"
				value={s.control === null ? '' : String(s.control)}
				onchange={(e) => views.patch(page.id, { control: e.currentTarget.value === '' ? null : Number(e.currentTarget.value) })}
			>
				<option value="">{views.labels.length > 4 ? 'Four Furthest Out' : 'Every Control'}</option>
				{#each views.labels as n, i (i)}<option value={String(i)}>{n}</option>{/each}
			</select>
		</label>
		<p class="help">Each control over its reference, in dB. Where a limit is active, the limited channel over its limit.</p>
	</header>
	{#if view}
		<div class="pane"><ViewRenderer {view} live showTitle={false} minHeight={320} /></div>
	{:else}
		<div class="waiting">Waiting for the first judged loop.</div>
	{/if}
</div>

<style>
	.error {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		height: 100%;
		min-height: 0;
		min-width: 0;
		padding: var(--sp-3);
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
	}

	header {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px var(--sp-3);
	}

	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.pick {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
	}

	.help {
		color: var(--text-2);
		font-size: var(--text-xs);
	}

	.pane {
		flex: 1;
		min-height: 0;
	}

	.waiting {
		display: grid;
		flex: 1;
		place-items: center;
		min-height: 320px;
		color: var(--text-2);
		font-size: var(--text-sm);
	}
</style>
