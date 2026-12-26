<script lang="ts">
	/**
	 * How loud the check burst will be, for how long, and what that is beside the test: said before
	 * a model is loaded and before the burst is run. The numbers are the service's, by the model.
	 */
	import type { ModelBurst } from '$lib/protocol/mimo';
	import { formatNumber } from '$lib/viz/format';
	import ModelMark from './ModelMark.svelte';
	import { burstRows, playsWords } from './model';

	interface Props {
		burst: ModelBurst;
		testid?: string;
	}
	let { burst, testid = 'model-burst' }: Props = $props();
	const rows = $derived(burstRows(burst));
	const volts = (d: { rms: number; peak: number }) => `${formatNumber(d.rms, 3)} V rms and ${formatNumber(d.peak, 3)} V peak`;
	const drives = $derived(burst.drives.length > 1 ? burst.drives.map((d) => `${volts(d)} on drive channel ${d.channel}`).join(', ') : `${volts(burst.drive_v)} on the drive`);
	const plays = $derived(playsWords(burst));
</script>

<section class="burst" aria-label="The check burst" data-testid={testid} data-above={burst.above_test}>
	<h4>The Check Burst</h4>
	<table class="aq-table">
		<thead><tr><th>Gauge</th><th class="num">The Burst</th><th class="num">The Test, Full Level</th><th class="num">rms</th><th class="num">Peak</th></tr></thead>
		<tbody>
			{#each rows as r (r.channel)}
				<tr><td>{r.channel}, {r.label}</td><td class="num">{r.burst}</td><td class="num">{r.test}</td><td class="num">{r.rms}</td><td class="num">{r.peak}</td></tr>
			{/each}
		</tbody>
	</table>
	<p class="aq-small" data-testid="{testid}-exposure">
		Random noise for about {Math.round(burst.seconds)} s, {Math.round(burst.at_level_s)} s of it at this level: {drives}.{plays ? ` ${plays}` : ''}
	</p>
	{#if burst.above_test}
		<p class="aq-notice warn aq-small" data-testid="{testid}-above"><ModelMark mark="warn" word="Louder Than the Test" /> <span>The burst's rms is above the test's: noise keeps its level, and the test's waveform does not. Its peak is held to the test's.</span></p>
	{/if}
</section>

<style>
	.burst {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	h4,
	p {
		margin: 0;
	}

	h4 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}
</style>
