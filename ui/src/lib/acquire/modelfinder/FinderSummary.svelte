<script lang="ts">
	/**
	 * The Model Finder setup in a few lines, beside every section: what the run plays and costs as the
	 * service plans it, whether the selected station may run it, every refusal and warning in the
	 * service's own words, and what is left to fix, each a click from its section.
	 */
	import { timeWords } from '$lib/model/modelWords';
	import { FINDER_PROTECTIONS } from '$lib/protocol/modelFinder';
	import FinderHere from './FinderHere.svelte';
	import { FINDER_SECTIONS, type FinderSection } from './finderSetup';
	import type { ModelFinderStore } from './finderStore.svelte';

	interface Props {
		finder: ModelFinderStore;
		onopen: (s: FinderSection) => void;
		onconfigure?: (() => void) | null;
	}
	let { finder, onopen, onconfigure = null }: Props = $props();

	const d = $derived(finder.setup);
	const plan = $derived(finder.plan);
	const check = $derived(finder.current);
	const ch = $derived(finder.channels);
	const todo = $derived(FINDER_SECTIONS.filter((s) => finder.counts[s.id].errors > 0));
	const off = $derived(finder.setupStatus === 'applied' && finder.now ? FINDER_PROTECTIONS.filter((p) => !finder.now?.protections[p].on).map((p) => finder.now?.protections[p].label) : []);
	const shaped = $derived(plan?.series.find((s) => s.shaped_to));
	const count = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
	const refused = $derived(finder.current ? [...new Set(Object.entries(finder.fieldErrors).filter(([k]) => !(k in finder.local)).flatMap(([, v]) => v))] : []);
</script>

<aside class="aq-panel summary" aria-label="Setup summary" data-testid="mf-summary">
	<h2>Summary</h2>
	<FinderHere {finder} {onconfigure} />
	<dl>
		<div><dt>Article</dt><dd data-testid="mf-summary-article">{[d.identity.design || d.record.article || 'Not named', d.identity.serial && `serial ${d.identity.serial}`].filter(Boolean).join(', ')}</dd></div>
		<div><dt>Channels</dt><dd>{count(ch.controls.length, 'control')}, {count(ch.drives.length, 'drive')}, {count(ch.limits.length, 'limit')}, {count(ch.monitors.length, 'other gauge')}</dd></div>
		<div><dt>Tests</dt><dd>{count(d.tests.length, 'test')}{shaped ? `, bursts shaped to ${shaped.name}` : ''}</dd></div>
		{#if finder.setupStatus === 'applied' && finder.now?.narrow_dips.on}<div><dt>Last Burst</dt><dd data-testid="mf-summary-narrow">With narrow dips</dd></div>{/if}
		<div><dt>Protections</dt><dd data-testid="mf-summary-protections">{off.length ? `Off: ${off.join(', ')}` : 'All three on'}</dd></div>
	</dl>
	{#if plan}
		<h3>From the Control Service</h3>
		<dl data-testid="mf-summary-plan">
			<div><dt>Climb</dt><dd class="num">{count(plan.rows.filter((r) => r.part === 'level').length, 'level')} up to {plan.ceiling_percent}% of the highest test</dd></div>
			<div><dt>Time driven</dt><dd class="num">{timeWords(plan.time_s)}</dd></div>
			<div><dt>At the ceiling</dt><dd class="num">{timeWords(plan.ceiling_s)} of {timeWords(plan.budget_s)}{plan.budget_from === 'plan' ? ', three times the plan' : ''}</dd></div>
			<div><dt>Lines</dt><dd class="num">{plan.grid.band_hz[0]} to {plan.grid.band_hz[1]} Hz, every {Number(plan.grid.df_hz.toPrecision(4))} Hz</dd></div>
		</dl>
	{:else if finder.checking}
		<p class="aq-muted aq-small">Checking the setup.</p>
	{:else if finder.acq.tableDirty}
		<p class="aq-muted aq-small">The table has edits: the service checks the setup once it is applied. Apply Setup sends both.</p>
	{/if}

	{#if refused.length || check?.warnings.length}
		<h3>The Service Says</h3>
		<ul class="said" data-testid="mf-said">
			{#each refused as m, i (i)}<li class="error"><strong>Refused.</strong> {m}</li>{/each}
			{#each check?.warnings ?? [] as w, i (i)}<li><strong>Note.</strong> {w.message}</li>{/each}
		</ul>
	{/if}

	{#if finder.setupStatus === 'unread' && !finder.isLive}
		<h3>Another Setup Is Applied</h3>
		<p class="aq-small">The service holds "{finder.now?.title}", which this screen has not read.</p>
		<button class="btn sm" onclick={() => finder.adoptServed()} disabled={!finder.served?.config} data-testid="mf-adopt">Edit That Setup</button>
	{/if}

	<div data-testid="mf-ready" data-ready={todo.length === 0 && !!check?.ok}>
		{#if todo.length}
			<h3>Left to Fix</h3>
			<ul>
				{#each todo as s (s.id)}<li><button class="btn ghost sm" onclick={() => onopen(s.id)} data-testid="mf-todo-{s.id}">{s.label}: {count(finder.counts[s.id].errors, 'error')}</button></li>{/each}
			</ul>
		{:else if check?.ok}<p class="aq-small ok">Nothing is missing: the setup checks clean.</p>{/if}
	</div>
</aside>

<style>
	h2 {
		margin-bottom: var(--sp-2);
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}

	h3 {
		margin: var(--sp-3) 0 var(--sp-1);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	dl {
		display: flex;
		flex-direction: column;
		gap: 6px;
		margin: 0;
	}

	dt {
		margin-top: var(--sp-2);
		font-size: var(--text-2xs);
		color: var(--text-3);
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}

	dd {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	ul {
		margin: 0;
		padding: 0;
		list-style: none;
	}

	p {
		margin: var(--sp-2) 0;
	}

	.said li {
		margin-top: var(--sp-1);
		padding-left: 8px;
		font-size: var(--text-xs);
		color: var(--text-2);
		border-left: 3px dashed var(--line-3);
	}

	.said li.error {
		color: var(--text-1);
		border-left: 3px solid var(--status-fail);
	}

	.ok {
		color: var(--blue-1);
	}
</style>
