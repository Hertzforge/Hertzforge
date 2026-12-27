<script lang="ts">
	/**
	 * A plant for the simulator from the open project, in Configure: a shape set at a channel
	 * table's rows, played in place of the simulator's own structure. The analysis service builds the
	 * plant and writes its file (`project.plant_file`); the control service is selected with it.
	 * The shell works nothing out: every refusal shown here is a service's.
	 */
	import type { AppState } from '$lib/app/state.svelte';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const acq = $derived(app.acquire);
	const objects = $derived(app.project.summary?.objects ?? []);
	const sets = $derived(objects.filter((o) => o.kind === 'shape_set').map((o) => o.name));
	const tables = $derived(objects.filter((o) => o.kind === 'channel_table').map((o) => o.name));
	const held = $derived(acq.plantHeld);
	const forceUnit = $derived(app.units.quantities['force']?.unit ?? 'N');

	let source = $state('');
	let table = $state('');
	let force = $state('');
	let maximum = $state('');
	let said = $state<string | null>(null);

	const chosenSource = $derived(sets.includes(source) ? source : (sets[0] ?? ''));
	const chosenTable = $derived(tables.includes(table) ? table : (tables[0] ?? ''));
	const why = $derived(
		acq.locked
			? 'The station is not changed while a run is live.'
			: !acq.connected
				? 'The control service is not connected.'
				: !acq.isController
					? 'Take control to change the station.'
					: !sets.length || !tables.length
						? 'Open a project with a shape set and a channel table.'
						: !(Number(force) > 0)
							? 'Say the force a volt of drive puts on the structure.'
							: null
	);
	const seat = $derived(acq.session?.controller ?? null);
	/** Control can be taken here: connected, not held, and nobody present holds it. */
	const canClaim = $derived(acq.connected && !acq.isController && (!seat || !seat.present));
	const refusal = $derived(acq.refusal?.verb === 'Use Structure' ? acq.refusal : null);

	async function use() {
		said = null;
		const file = await acq.usePlant({
			source: chosenSource,
			table: chosenTable,
			force_per_volt: `${Number(force)} ${forceUnit}`,
			maximum: Number(maximum) > 0 ? Number(maximum) : 0
		});
		if (file) said = `${file.name}: ${file.summary}.`;
	}
</script>

<section class="aq-panel" aria-labelledby="project-plant-title" data-testid="project-plant">
	<div class="aq-head">
		<h2 id="project-plant-title">Structure from the Project</h2>
		<span class="aq-sub">A shape set of the open project at a channel table's rows, played in place of the simulator's own structure. The table's Drive rows drive it, in volts, and its other rows read it. Random and MIMO Random run on it; take the same table as the channel table.</span>
	</div>
	<div class="fields">
		<div class="one">
			<label for="plant-source" class="lbl">Shape set</label>
			<select id="plant-source" class="field" value={chosenSource} onchange={(e) => (source = e.currentTarget.value)} disabled={!sets.length} data-testid="plant-source">
				{#each sets as name (name)}<option value={name}>{name}</option>{/each}
			</select>
		</div>
		<div class="one">
			<label for="plant-table" class="lbl">Channel table</label>
			<select id="plant-table" class="field" value={chosenTable} onchange={(e) => (table = e.currentTarget.value)} disabled={!tables.length} data-testid="plant-table">
				{#each tables as name (name)}<option value={name}>{name}</option>{/each}
			</select>
		</div>
		<div class="one">
			<label for="plant-force" class="lbl">Force per volt of drive ({forceUnit})</label>
			<input id="plant-force" class="field" type="number" min="0" step="any" bind:value={force} data-testid="plant-force" />
		</div>
		<div class="one">
			<label for="plant-maximum" class="lbl">Highest mode kept, Hz (blank: every mode)</label>
			<input id="plant-maximum" class="field" type="number" min="0" step="100" bind:value={maximum} data-testid="plant-maximum" />
		</div>
	</div>
	<div class="row">
		<p class="current" data-testid="plant-held">
			{#if held}
				<span class="eyebrow">Held</span> {held.name}, {held.outputs.length} {held.outputs.length === 1 ? 'output' : 'outputs'} and {held.drives.length} {held.drives.length === 1 ? 'drive' : 'drives'}. Use This Station with the simulator lets it go.
			{:else}
				<span class="aq-muted">The simulator plays its own structure.</span>
			{/if}
		</p>
		<div class="aq-actions">
			{#if why}<span class="aq-muted aq-small">{why}</span>{/if}
			{#if canClaim && !acq.locked}<button class="btn sm" data-testid="plant-claim" onclick={() => acq.claim()} disabled={acq.busy === 'Take Control'}>Take Control</button>{/if}
			<button class="btn primary sm" data-testid="plant-use" disabled={!!why || acq.busy !== null} onclick={use}>{acq.busy === 'Use Structure' ? 'Building' : 'Use This Structure'}</button>
		</div>
	</div>
	{#if acq.simSpeed !== null}
		<div class="row">
			<div class="one">
				<label for="sim-speed" class="lbl">Speed</label>
				<select id="sim-speed" class="field" value={String(acq.simSpeed)} disabled={acq.locked || !acq.isController || acq.busy !== null} onchange={(e) => acq.useSpeed(Number(e.currentTarget.value))} data-testid="sim-speed">
					<option value="1">Real time</option>
					<option value="4">4 times real time</option>
					<option value="20">20 times real time</option>
					<option value="0">As fast as it computes</option>
					{#if ![0, 1, 4, 20].includes(acq.simSpeed)}<option value={String(acq.simSpeed)}>{acq.simSpeed} times real time</option>{/if}
				</select>
			</div>
			<span class="aq-small aq-muted">How fast a simulated run goes. Recorder, Explorer, MIMO Shock and MIMO TWR keep real time.</span>
		</div>
	{/if}
	{#if refusal}<p class="aq-notice warn" role="alert" data-testid="plant-refusal">{refusal.message}</p>{/if}
	{#if said && !refusal}<p class="aq-small aq-muted" data-testid="plant-said">{said}</p>{/if}
</section>

<style>
	.fields {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
		gap: var(--sp-3);
	}

	.one {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: var(--sp-2) var(--sp-4);
		margin-top: var(--sp-3);
	}

	.current {
		margin: 0;
	}

	.eyebrow {
		font-size: var(--text-xs);
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-3);
		margin-right: var(--sp-2);
	}
</style>
