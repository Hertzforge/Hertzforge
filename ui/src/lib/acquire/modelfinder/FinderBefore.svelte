<script lang="ts">
	/** What Start is about to do, in one place beside it: how high, how long, what ends the run by itself, which protections are off, and what Stop leaves out. */
	import { timeWords } from '$lib/model/modelWords';
	import { FINDER_PROTECTIONS } from '$lib/protocol/modelFinder';
	import FinderMark from './FinderMark.svelte';
	import { percentWords } from './finderSetup';
	import type { ModelFinderStore } from './finderStore.svelte';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();
	const s = $derived(finder.now && (finder.now.state === 'configured' || finder.now.state === 'armed') ? finder.now : null);
	const levels = $derived(s?.plan.rows.filter((r) => r.part === 'level') ?? []);
	const top = $derived(Math.max(0, ...levels.map((r) => r.response_percent)));
	const off = $derived(s ? FINDER_PROTECTIONS.filter((p) => !s.protections[p].on).map((p) => s.protections[p].label) : []);
	const cut = $derived(s?.protections.measured_limit.on ? 'A reading over a response limit cuts a burst. ' : '');
</script>

{#if s}
	<section class="aq-panel before" aria-label="What Start does" data-testid="mf-before">
		<p><strong>Start shakes the article:</strong> two quiet surveys, then {levels.length} {levels.length === 1 ? 'level' : 'levels'} up to <strong>{percentWords(top)} of the highest test</strong>, about {timeWords(s.plan.time_s)} of drive, and up to {timeWords(s.plan.longest_s)} if the article is slow to come back.</p>
		{#if off.length}<p class="off" data-testid="mf-before-off"><FinderMark mark="warn" word={off.length === 1 ? 'A Protection Is Off' : `${off.length} Protections Are Off`} /> {off.join(', ')}.</p>{/if}
		<p class="aq-small">{cut}The run holds for a person when the response changes abruptly or a gauge with a limit reads far too low, and ends by itself at a drive ceiling, when {timeWords(s.plan.budget_s)} at the ceiling is spent, or when nobody holds control. Stop ramps down and Abort cuts at once; both leave out the closing survey, or what is left of it, so nothing then says whether the article changed.</p>
	</section>
{/if}

<style>
	.before {
		display: flex;
		flex-direction: column;
		gap: var(--sp-1);
	}

	p {
		margin: 0;
		font-size: var(--text-sm);
	}

	.off {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
		color: var(--text-1);
	}
</style>
