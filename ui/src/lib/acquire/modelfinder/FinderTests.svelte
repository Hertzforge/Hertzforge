<script lang="ts">
	/**
	 * The series the model is for: each test's name and reference. The bursts are shaped to the one
	 * with the highest response, which the service picks and this says once it has checked them. A
	 * reference is breakpoints, one table for every control or one each, or one already made.
	 */
	import Findings from '../Findings.svelte';
	import { rowName } from '../mimo/mimoSetup';
	import NumberField from '../NumberField.svelte';
	import SampleRateField from '$lib/acquire/SampleRateField.svelte';
	import ProfileEditor from '../ProfileEditor.svelte';
	import { under, type ProfileHost } from '../setup';
	import { db } from '../words';
	import { isExample, newTest, tableKey, tableOf, within, type FinderTestDraft } from './finderSetup';
	import type { ModelFinderStore } from './finderStore.svelte';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();

	const d = $derived(finder.setup);
	const locked = $derived(finder.locked);
	const E = $derived(finder.fieldErrors);
	const W = $derived(finder.fieldWarnings);
	const controls = $derived(finder.channels.controls);
	const planned = $derived(finder.current?.plan?.series ?? null);
	let picked = $state(0);
	const k = $derived(Math.min(picked, d.tests.length - 1));
	const t = $derived(d.tests[k]);
	let control = $state<number | null>(null);
	const shownControl = $derived(controls.find((c) => c.index === control) ?? controls[0]);
	const key = $derived(t && shownControl ? tableKey(t, shownControl.index) : 'all');

	/** The profile editor on this test's table: its findings are the service's and the editor's for that table alone. */
	const host = $derived.by((): ProfileHost => {
		const at = `series.${k}.table.${key}`;
		return {
			setup: { title: t.name, breakpoints: tableOf(t, key), alarm_db: [3, 3], abort_db: [6, 6] },
			locked,
			fieldErrors: within(E, at),
			fieldWarnings: within(W, at)
		} as ProfileHost;
	});
	// a control turned on since the tables were parted gets one of its own to edit
	$effect(() => {
		if (t && !t.same && !t.tables[key]) t.tables[key] = $state.snapshot(tableOf(t, 'all')) as never;
	});
	const said = $derived([...under(E, `series.${k}.reference`).map((message) => ({ level: 'error' as const, message })), ...under(W, `series.${k}`).filter((m) => !(W[`series.${k}.example`] ?? []).includes(m)).map((message) => ({ level: 'warning' as const, message }))]);
	const general = $derived((E.series ?? []).map((message) => ({ level: 'error' as const, message })));

	function ownTables(test: FinderTestDraft, same: boolean) {
		if (!same) for (const c of controls) test.tables[String(c.index)] ??= $state.snapshot(tableOf(test, 'all')) as never;
		test.same = same;
	}
	function add() {
		d.tests.push(newTest(`Test ${d.tests.length + 1}`));
		picked = d.tests.length - 1;
	}
	function remove() {
		d.tests.splice(k, 1);
		picked = Math.max(0, k - 1);
	}
</script>

<div class="stack" data-testid="mf-tests">
	<section class="aq-panel" aria-labelledby="mf-frame-t">
		<div class="aq-head"><h2 id="mf-frame-t">Frame</h2><span class="aq-sub">Every reference and response is on these lines.</span></div>
		<div class="aq-fields">
			<SampleRateField id="mf-fs" label="Sample rate" unit="Hz" bind:value={d.estimation.fs_hz} errors={under(E, 'estimation.fs_hz')} warnings={under(W, 'estimation.fs_hz')} disabled={locked} testid="mf-fs" />
			<NumberField id="mf-npts" label="Frame" unit="samples" integer bind:value={d.estimation.n_pts} errors={under(E, 'estimation.n_pts')} disabled={locked} testid="mf-npts" />
		</div>
	</section>
	<section class="aq-panel" aria-labelledby="mf-series-t">
		<div class="aq-head"><h2 id="mf-series-t">Tests This Model Is For</h2><span class="aq-sub">The bursts are shaped to the one with the highest response.</span></div>
		<Findings items={general} />
		<div class="scroll">
			<table class="aq-table" data-testid="mf-series">
				<thead><tr><th>Name</th><th>Reference</th><th class="num">Against the Highest</th><th>Bursts</th></tr></thead>
				<tbody>
					{#each d.tests as x, i (i)}
						{@const p = planned?.[i]}
						<tr class:on={i === k}>
							<td><button class="btn ghost sm" aria-pressed={i === k} onclick={() => (picked = i)} data-testid="mf-test-{i}">{x.name || `Test ${i + 1}`}</button></td>
							<td>{x.source === 'profile' ? (isExample(x) ? 'Example, Not Yet Set' : 'Breakpoints') : (x.held?.from ?? 'Not chosen')}</td>
							<td class="num">{p ? db(p.below_highest_db === 0 ? 0 : -p.below_highest_db) : '-'}</td>
							<td>{p?.shaped_to ? 'Shaped to this test' : ''}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		<div class="acts">
			<button class="btn sm" onclick={add} disabled={locked} data-testid="mf-test-add">Add Test</button>
			<button class="btn ghost sm" onclick={remove} disabled={locked || d.tests.length < 2}>Remove {t?.name || 'Test'}</button>
		</div>
	</section>

	{#if t}
		<section class="aq-panel" aria-labelledby="mf-test-t">
			<div class="aq-head"><h2 id="mf-test-t">{t.name || `Test ${k + 1}`}</h2></div>
			<div class="aq-fields">
				<div class="tf">
					<label for="mf-test-name">Name</label>
					<input id="mf-test-name" class="field" bind:value={t.name} disabled={locked} autocomplete="off" data-testid="mf-test-name" />
					<Findings items={(E[`series.${k}.name`] ?? []).map((message) => ({ level: 'error' as const, message }))} />
				</div>
				<div class="tf">
					<span class="lbl" id="mf-src">Reference</span>
					<div class="aq-seg" role="radiogroup" aria-labelledby="mf-src">
						<button role="radio" aria-checked={t.source === 'profile'} disabled={locked} onclick={() => (t.source = 'profile')} data-testid="mf-source-profile">Breakpoints</button>
						<button role="radio" aria-checked={t.source === 'held'} disabled={locked} onclick={() => (t.source = 'held')} data-testid="mf-source-held">Already Made</button>
					</div>
				</div>
			</div>
			{#if isExample(t)}
				<div class="aq-notice warn example" data-testid="mf-example"><strong>Example, Not Yet Set.</strong> <span>These values were filled in by the screen. They set how hard the article is shaken: enter your test's own.</span><button class="btn sm" disabled={locked} onclick={() => (t.example = false)} data-testid="mf-example-mine">These Are My Values</button></div>
			{/if}
			<Findings items={said} testid="mf-reference-said" />
			{#if t.source === 'held'}
				<p class="aq-small" data-testid="mf-held">{t.held?.from ?? 'No reference is chosen.'}</p>
				<div class="acts">
					<button class="btn sm" disabled={locked || !finder.hasMimoReference} title={finder.hasMimoReference ? 'Copy the reference with its coherence and phase.' : 'The MIMO Random setup has no reference yet.'} onclick={() => finder.takeMimoReference(k)} data-testid="mf-take-mimo">Use MIMO Random's Reference</button>
				</div>
				<div class="tf file">
					<label for="mf-test-path">Reference file, by its full path on the control computer</label>
					<div class="acts"><input id="mf-test-path" class="field" bind:value={t.path} disabled={locked} autocomplete="off" data-testid="mf-test-path" /><button class="btn sm" disabled={locked || !t.path.trim() || finder.busy !== null} onclick={() => void finder.importReference(k)} data-testid="mf-read-path">Read</button></div>
				</div>
			{:else}
				<div class="acts">
					<label class="aq-switch" for="mf-same">
						<input id="mf-same" type="checkbox" role="switch" checked={t.same} disabled={locked} onchange={(e) => ownTables(t, e.currentTarget.checked)} />
						<span class="track" aria-hidden="true"><span class="thumb"></span></span>
						<span>The same profile at every control</span>
						<span class="word">{t.same ? 'On' : 'Off'}</span>
					</label>
					{#if !t.same}
						<label class="pick">Control <select class="field" value={shownControl?.index} onchange={(e) => (control = Number(e.currentTarget.value))}>{#each controls as c (c.index)}<option value={c.index}>{c.index}, {rowName(c)}</option>{/each}</select></label>
					{/if}
				</div>
				<p class="aq-small aq-muted">The controls are independent of each other here. Coherence and phase between them come with a reference already made.</p>
				{#key `${k}-${key}`}<ProfileEditor acq={host} heading={t.same || !shownControl ? 'Profile at Every Control' : `Profile at ${rowName(shownControl)}`} sub="The PSD at full level." rowBands={false} showBands={false} fileName={t.name || 'Reference'} />{/key}
			{/if}
		</section>
	{/if}
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.scroll {
		overflow-x: auto;
	}

	tr.on td {
		background: var(--bg-2);
	}

	.acts {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
		margin-top: var(--sp-2);
	}

	.acts .field {
		flex: 1;
	}

	.tf {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}

	.example {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
		margin-top: var(--sp-2);
	}

	.example span {
		flex: 1 1 240px;
	}

	.file {
		margin-top: var(--sp-3);
	}

	label:not(.aq-switch),
	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	p {
		margin: var(--sp-2) 0;
	}
</style>
