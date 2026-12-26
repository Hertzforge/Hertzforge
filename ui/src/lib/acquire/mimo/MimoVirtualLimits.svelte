<script lang="ts">
	/**
	 * Virtual limits: a ceiling on a weighted sum of the controls, which the controller holds as
	 * it holds a limit channel. Each has a name, a weight per control, a ceiling (one density or a
	 * spectrum) and an abort margin. Beside them, the choice to hold the limited motions a
	 * reference folder carries, off unless chosen; and the limits the service resolved from all of
	 * it, those of a setup another client sent included.
	 */
	import Findings from '../Findings.svelte';
	import NumberField from '../NumberField.svelte';
	import { density, headroomWords } from './limitWords';
	import MimoLimitsInForce from './MimoLimitsInForce.svelte';
	import { MAX_VIRTUAL_LIMITS, newVirtualLimit, rowName, strayWeights, UNIT_CHOICES, type VirtualLimitDraft } from './mimoSetup';
	import type { MimoState } from './mimoStore.svelte';

	interface Props {
		mimo: MimoState;
	}
	let { mimo }: Props = $props();

	const d = $derived(mimo.setup);
	const locked = $derived(mimo.locked);
	const E = $derived(mimo.fieldErrors);
	const W = $derived(mimo.fieldWarnings);
	const controls = $derived(mimo.channels.controls);
	const check = $derived(mimo.check && mimo.checkedKey === mimo.key && mimo.check.ok ? mimo.check : null);
	/** The setup the service holds, when it is not the one shown here. */
	const held = $derived(mimo.heldCheck && (mimo.setupStatus === 'changed' || mimo.setupStatus === 'unread') ? mimo.heldCheck : null);
	const motions = $derived(mimo.motions);
	const holding = $derived(d.reference_limits !== null);

	/** The limits of this setup as the service resolved them, its own rows first and in their order. */
	const ownLimits = $derived((check?.virtual_limits ?? []).filter((l) => l.source === 'setup'));
	const carriedLimits = $derived((check?.virtual_limits ?? []).filter((l) => l.source === 'reference'));

	const at = (k: string) => E[`channels.virtual_limits.${k}`] ?? [];

	/** A limit's findings that no field of it shows. */
	function others(i: number) {
		const under = (map: Record<string, string[]>) =>
			Object.entries(map)
				.filter(([k]) => (k === `channels.virtual_limits.${i}` || k.startsWith(`channels.virtual_limits.${i}.`)) && !/\.(ceiling|abort_margin_db)$/.test(k))
				.flatMap(([, v]) => v);
		return [...under(E).map((message) => ({ level: 'error' as const, message })), ...under(W).map((message) => ({ level: 'warning' as const, message }))];
	}

	const setWide = (key: string) => [...(E[key] ?? []).map((message) => ({ level: 'error' as const, message })), ...(W[key] ?? []).map((message) => ({ level: 'warning' as const, message }))];

	/** The controls, then any other channel the limit still has a weight for. */
	const weighed = (l: VirtualLimitDraft) => [
		...controls.map((r) => ({ key: String(r.index), name: rowName(r) })),
		...strayWeights(l, controls).map((ch) => ({ key: String(ch), name: `Channel ${ch} (not a control)` }))
	];
	const complex = (l: VirtualLimitDraft) => Object.values(l.weights_im).some((x) => x !== 0);

	function asSpectrum(l: VirtualLimitDraft) {
		if (!l.points.length) {
			const v = Number.isFinite(l.ceiling) ? l.ceiling : NaN;
			l.points = [
				{ freq_hz: 20, value: v },
				{ freq_hz: 2000, value: v }
			];
		}
		l.ceiling_as = 'spectrum';
	}
</script>

<section class="aq-panel" aria-labelledby="mv-title" data-testid="mimo-virtual-limits">
	<div class="aq-head">
		<h2 id="mv-title">Limits on Combinations of Controls</h2>
		<span class="aq-spacer"></span>
		<button class="btn sm" disabled={locked || !controls.length || d.virtual_limits.length >= MAX_VIRTUAL_LIMITS} onclick={() => d.virtual_limits.push(newVirtualLimit(d))} data-testid="mimo-virtual-add">Add Virtual Limit</button>
	</div>
	<p class="aq-lead aq-small">
		A virtual limit is a weighted sum of the controls that the controller holds under its own ceiling, as it holds a limit channel: a table rotation from sensors at its corners, or the difference of two points.
	</p>
	<Findings items={setWide('channels.virtual_limits')} testid="mimo-virtual-findings" />

	<datalist id="mimo-virtual-units">{#each UNIT_CHOICES as u (u)}<option value={u}></option>{/each}</datalist>
	{#if !d.virtual_limits.length}<p class="aq-muted aq-small">None set.</p>{/if}
	{#each d.virtual_limits as l, i (i)}
		<div class="limit" data-testid="mimo-virtual-{i}">
			<div class="row">
				<label class="name"><span class="lbl">Name</span><input class="field" bind:value={l.label} disabled={locked} aria-invalid={at(`${i}.label`).length > 0} data-testid="mimo-virtual-{i}-label" /></label>
				<label class="unit"><span class="lbl">Unit</span><input class="field" list="mimo-virtual-units" bind:value={l.unit} disabled={locked} data-testid="mimo-virtual-{i}-unit" /></label>
				<NumberField id="mv-{i}-mar" label="Abort above the ceiling" unit="dB" bind:value={l.abort_margin_db} errors={at(`${i}.abort_margin_db`)} disabled={locked} testid="mimo-virtual-{i}-margin" />
				<span class="aq-spacer"></span>
				<button class="btn sm ghost" disabled={locked} onclick={() => d.virtual_limits.splice(i, 1)} data-testid="mimo-virtual-{i}-remove">Remove</button>
			</div>
			<fieldset>
				<legend class="lbl">Weight of each control</legend>
				<div class="weights">
					{#each weighed(l) as c (c.key)}
						<div class="weight">
							<span class="lbl">{c.name}</span>
							<NumberField id="mv-{i}-w{c.key}" label="{l.label} weight of {c.name}" compact value={l.weights[c.key] ?? 0} onchange={(v) => (l.weights[c.key] = v ?? NaN)} disabled={locked} testid="mimo-virtual-{i}-weight-{c.key}" />
							{#if complex(l)}
								<NumberField id="mv-{i}-i{c.key}" label="{l.label} imaginary weight of {c.name}" compact unit="i" value={l.weights_im[c.key] ?? 0} onchange={(v) => (l.weights_im[c.key] = v ?? NaN)} disabled={locked} testid="mimo-virtual-{i}-imaginary-{c.key}" />
							{/if}
						</div>
					{/each}
				</div>
			</fieldset>
			<div class="row">
				<div class="aq-seg" role="radiogroup" aria-label="{l.label} ceiling as">
					<button type="button" role="radio" aria-checked={l.ceiling_as === 'number'} disabled={locked} onclick={() => (l.ceiling_as = 'number')} data-testid="mimo-virtual-{i}-number">One Ceiling</button>
					<button type="button" role="radio" aria-checked={l.ceiling_as === 'spectrum'} disabled={locked} onclick={() => asSpectrum(l)} data-testid="mimo-virtual-{i}-spectrum">Spectrum</button>
				</div>
				{#if l.ceiling_as === 'number'}
					<NumberField id="mv-{i}-ceil" label="Ceiling" unit={density(l.unit)} bind:value={l.ceiling} errors={at(`${i}.ceiling`)} disabled={locked} testid="mimo-virtual-{i}-ceiling" />
				{/if}
			</div>
			{#if l.ceiling_as === 'spectrum'}
				<table class="aq-table points">
					<thead><tr><th class="num">Frequency</th><th class="num">Ceiling</th><th></th></tr></thead>
					<tbody>
						{#each l.points as p, j (j)}
							<tr>
								<td class="num"><NumberField id="mv-{i}-f{j}" label="{l.label} point {j + 1} frequency" compact unit="Hz" bind:value={p.freq_hz} disabled={locked} testid="mimo-virtual-{i}-freq-{j}" /></td>
								<td class="num"><NumberField id="mv-{i}-v{j}" label="{l.label} point {j + 1} ceiling" compact unit={density(l.unit)} bind:value={p.value} disabled={locked} testid="mimo-virtual-{i}-value-{j}" /></td>
								<td><button class="btn sm ghost" disabled={locked || l.points.length <= 2} aria-label="Remove point {j + 1}" onclick={() => l.points.splice(j, 1)}>Remove</button></td>
							</tr>
						{/each}
					</tbody>
				</table>
				<div class="row">
					<button class="btn sm" disabled={locked} onclick={() => l.points.push({ freq_hz: NaN, value: l.points.at(-1)?.value ?? NaN })}>Add Point</button>
					<span class="aq-muted aq-small">Straight between the points on logarithmic axes; the points cover the controlled band.</span>
				</div>
				<Findings items={at(`${i}.ceiling`).map((message) => ({ level: 'error' as const, message }))} />
			{/if}
			{#if ownLimits[i]}<p class="aq-small headroom" data-testid="mimo-virtual-{i}-headroom">{headroomWords(ownLimits[i])}</p>{/if}
			<Findings items={others(i)} />
		</div>
	{/each}

	{#if motions || holding}
		<div class="motions" data-testid="mimo-motions" data-held={holding}>
			<h3>Limited Motions of the Reference</h3>
			<label class="aq-switch">
				<input type="checkbox" role="switch" aria-checked={holding} aria-label="Hold the limited motions the reference carries" checked={holding} disabled={locked || (!holding && !motions)} onchange={(e) => mimo.holdMotions(e.currentTarget.checked)} data-testid="mimo-motions-hold" />
				<span class="track" aria-hidden="true"><span class="thumb"></span></span>
				<span class="word">{holding ? 'Held' : 'Not held'}</span>
			</label>
			<p class="aq-small">
				{#if motions}The reference's folder carries limited motions: {motions.motions.join(', ')}. Held, each is a virtual limit at the ceiling the file states.{:else}The limited motions in the file with SHA-256 <span class="num">{d.reference_limits?.sha256.slice(0, 12)}</span> are to be held.{/if}
			</p>
			{#if d.reference_limits}
				<div class="row"><NumberField id="mv-ref-mar" label="Abort above the ceiling" unit="dB" bind:value={d.reference_limits.abort_margin_db} errors={E['channels.reference_limits.abort_margin_db'] ?? []} disabled={locked} testid="mimo-motions-margin" /></div>
				{#each carriedLimits as l (l.label)}
					<p class="aq-small" data-testid="mimo-motions-headroom">{l.label}: {headroomWords(l)}</p>
				{/each}
			{/if}
		</div>
	{/if}
	<Findings items={setWide('channels.reference_limits')} testid="mimo-motions-findings" />

	{#if check && (check.limits || check.virtual_limits)}
		<MimoLimitsInForce validation={{ ...check, reference_motions: check.reference_motions?.held ? check.reference_motions : undefined }} sub="As the service resolved this setup." testid="mimo-limits-setup" />
	{/if}
	{#if held}
		<MimoLimitsInForce validation={held} title="Limits in Force on the Service" sub="The service holds another setup than the one shown here, from this screen or another client. A run started now holds these." testid="mimo-limits-held" />
	{/if}
</section>

<style>
	section {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
	}

	.limit,
	.motions {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding-top: var(--sp-3);
		border-top: 1px solid var(--line-1);
	}

	.headroom,
	.motions p,
	.motions h3 {
		margin: 0;
	}

	.motions h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		gap: var(--sp-2) var(--sp-3);
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.name,
	.unit {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.name {
		width: 220px;
	}

	.unit {
		width: 90px;
	}

	fieldset {
		margin: 0;
		padding: 0;
		border: 0;
	}

	.weights {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
		gap: var(--sp-2);
		margin-top: 4px;
	}

	.weight {
		display: flex;
		flex-direction: column;
		gap: 2px;
		min-width: 0;
	}

	.points {
		max-width: 480px;
	}
</style>
