<script lang="ts">
	/**
	 * Simulate: the project tree, what is flagged on it for a simulation, and the test screens of
	 * Acquire & Control on the control service that runs simulations only. The screens are this
	 * shell again in a frame of its own, connected to that service, so a simulation changes nothing
	 * the control service holds: not its station, its channel table or a run in progress. The frame
	 * works on the project open in this window (`project.join`) and takes the flags set here
	 * (`simulation.svelte.ts`).
	 */
	import { counted } from '$lib/viz/format';
	import { PAGE_SESSION, type AppState } from '$lib/app/state.svelte';
	import { simulation, SOFTENING, type SimulationFlags, type SimulationReport } from '$lib/app/simulation.svelte';
	import ProjectPanel from '$lib/project/ProjectPanel.svelte';
	import Icon from '$lib/shell/Icon.svelte';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	let frame = $state<HTMLIFrameElement | null>(null);

	// the tree and its flags, put away by the tree's close button so the test screens take the
	// window, and remembered apart from the Analysis workspace's tree
	const SIDE_KEY = 'hertzforge.simulateTree';
	let sideAway = $state((() => {
		try {
			return JSON.parse(localStorage.getItem(SIDE_KEY) ?? '{}').away === true;
		} catch {
			return false;
		}
	})());
	function keepSide(away: boolean) {
		sideAway = away;
		try {
			localStorage.setItem(SIDE_KEY, JSON.stringify({ away }));
		} catch {
			// kept for this session only
		}
	}

	const src = $derived.by(() => {
		const q = new URLSearchParams({ analysis: app.config.analysisUrl, control: app.config.simulateUrl, embed: 'simulate', project: PAGE_SESSION });
		if (app.config.theme) q.set('theme', app.config.theme);
		return `${location.pathname}?${q}#acquire`;
	});

	const flags = $derived(simulation.flags);
	const report = $derived(simulation.report);
	const objects = $derived(app.project.summary?.objects ?? []);
	const kinds = $derived(new Map(objects.map((o) => [o.name, o.kind])));
	const isSpecification = (kind: string | undefined) => kind === 'specification' || !!kind?.endsWith('_specification');

	/** What Flag Picked would flag: the shape set, channel table and specification among the objects picked. */
	const picked = $derived.by(() => {
		const sel = app.project.selection;
		const out: Partial<Pick<SimulationFlags, 'plant' | 'table' | 'specification'>> = {};
		for (const name of sel.objects) {
			const kind = kinds.get(name);
			if (kind === 'shape_set') {
				const modes = sel.records[name];
				out.plant = { source: name, modes: modes?.length ? [...modes].sort((a, b) => a - b) : null };
			} else if (kind === 'channel_table') out.table = name;
			else if (isSpecification(kind)) out.specification = name;
		}
		return out;
	});
	const pickedWords = $derived(
		[picked.plant ? `the plant (${picked.plant.source}${picked.plant.modes ? `, ${counted(picked.plant.modes.length, 'mode')}` : ''})` : null, picked.table ? `the channel table (${picked.table})` : null, picked.specification ? `the specification (${picked.specification})` : null].filter((w) => w !== null)
	);

	function post(message: Record<string, unknown>) {
		frame?.contentWindow?.postMessage(message, location.origin);
	}
	function send(next: SimulationFlags) {
		simulation.flags = next;
		post({ hertzforge: 'simulate', flags: $state.snapshot(next) });
	}
	function flagPicked() {
		send({ ...flags, ...picked });
	}
	/** The number typed in `field`, or `was`, put back in it, when it is none the field takes. */
	function numberIn(field: HTMLInputElement, was: number): number {
		if (field.value !== '' && field.checkValidity()) return Number(field.value);
		field.value = String(was);
		return was;
	}
	const anyFlagged = $derived(!!(flags.plant || flags.table || flags.specification));

	// a flagged object that has left the project is no longer flagged
	$effect(() => {
		const f = simulation.flags;
		const gone = (name: string | null | undefined) => !!name && !kinds.has(name);
		if (app.project.summary && (gone(f.plant?.source) || gone(f.table) || gone(f.specification))) {
			send({ ...f, plant: gone(f.plant?.source) ? null : f.plant, table: gone(f.table) ? null : f.table, specification: gone(f.specification) ? null : f.specification });
		}
	});

	// a frame out of sight does not go on asking for a simulation service that is not there
	$effect(() => post({ hertzforge: 'simulate-shown', shown: app.workspace === 'simulate' }));

	$effect(() => {
		// read here so the frame hears of every change to the project
		void app.project.summary;
		post({ hertzforge: 'project' });
	});

	$effect(() => {
		const hear = (e: MessageEvent) => {
			if (e.origin !== location.origin || e.source !== frame?.contentWindow) return;
			if (e.data?.hertzforge === 'simulation') simulation.report = e.data.report as SimulationReport;
			if (e.data?.hertzforge === 'simulation-ready') {
				post({ hertzforge: 'project' });
				post({ hertzforge: 'simulate', flags: $state.snapshot(simulation.flags) });
				post({ hertzforge: 'simulate-shown', shown: app.workspace === 'simulate' });
			}
		};
		window.addEventListener('message', hear);
		return () => window.removeEventListener('message', hear);
	});
</script>

<div class="simulate" class:away={sideAway}>
	<aside class="side" aria-label="The project">
		<div class="tree"><ProjectPanel {app} onaway={() => keepSide(true)} /></div>
		<section class="flags" aria-labelledby="sim-flags-title" data-testid="sim-flags">
			<h2 class="eyebrow" id="sim-flags-title">Simulation</h2>
			<p class="muted">Pick a shape set, a channel table and a specification in the tree, then flag them. The plant is driven at the table's Drive rows, or at its force references when it has none; modes picked under the shape set are the only ones it keeps.</p>
			<button class="btn primary sm" data-testid="sim-flag" disabled={!pickedWords.length} title={pickedWords.length ? `Flag ${pickedWords.join(', ')}` : 'Pick a shape set, a channel table or a specification in the tree.'} onclick={flagPicked}>Flag Picked</button>
			<button class="btn ghost sm" data-testid="sim-clear" disabled={!anyFlagged} onclick={() => send({ ...flags, plant: null, table: null, specification: null })}>Clear Flags</button>
			<label class="check">
				<input type="checkbox" data-testid="sim-softening" checked={!!flags.softening} onchange={(e) => send({ ...flags, softening: e.currentTarget.checked ? SOFTENING : null })} />
				<span>Softening Modes</span>
			</label>
			{#if flags.softening}
				{@const softening = flags.softening}
				<label class="fld">
					<span>Largest Frequency Drop [%]</span>
					<input class="field" type="number" min="1" max="90" step="1" data-testid="sim-softening-percent" value={softening.percent} onchange={(e) => send({ ...flags, softening: { ...softening, percent: numberIn(e.currentTarget, softening.percent) } })} />
				</label>
				<label class="fld">
					<span>Modes That Soften Are Above [Hz]</span>
					<input class="field" type="number" min="1" step="1" data-testid="sim-softening-above" value={softening.above} onchange={(e) => send({ ...flags, softening: { ...softening, above: numberIn(e.currentTarget, softening.above) } })} />
				</label>
				<p class="muted">A mode's frequency falls as it responds: by about half the largest drop at the specification's full level, and hardly at all 20 dB below it. Rigid-body modes do not soften: for a structure on soft supports, give a frequency above them.</p>
			{/if}
			<label class="fld">
				<span>Speed</span>
				<select class="field" data-testid="sim-speed-flag" value={String(flags.speed)} onchange={(e) => send({ ...flags, speed: Number(e.currentTarget.value) })}>
					<option value="1">Real time</option>
					<option value="4">4 times real time</option>
					<option value="20">20 times real time</option>
					<option value="0">As fast as it computes</option>
				</select>
			</label>
			{#if report.busy}<p class="said" data-testid="sim-busy">{report.busy}.</p>{/if}
			{#if report.problem}<p class="said problem" data-testid="sim-problem">{report.problem}</p>{/if}
			{#if report.plant}<p class="said" data-testid="sim-held">Plant: {report.plant}.</p>{/if}
			{#if report.table}<p class="said" data-testid="sim-applied">Channel table applied: {report.table}.</p>{/if}
		</section>
	</aside>
	<div class="main">
		{#if sideAway}
			<div class="chips">
				<button class="btn ghost sm chip" data-testid="project-tree-back" title="Bring the project tree back" onclick={() => keepSide(false)}><Icon name="chevron" size={12} /> Project</button>
			</div>
		{/if}
		<iframe class="frame" title="Simulate" {src} bind:this={frame} data-testid="simulate-frame"></iframe>
	</div>
</div>

<style>
	.simulate {
		display: grid;
		grid-template-columns: 316px minmax(0, 1fr);
		height: 100%;
		min-height: 0;
	}

	/* put away, the side keeps its place and its state and takes no room; the frame is never
	   moved or reloaded, so a simulation running in it carries on */
	.simulate.away {
		grid-template-columns: 0 minmax(0, 1fr);
	}
	.simulate.away .side {
		visibility: hidden;
		overflow: hidden;
	}

	.main {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
	}

	.chips {
		display: flex;
		padding: var(--sp-1) var(--sp-2);
		border-bottom: 1px solid var(--line-1);
	}

	.chip {
		display: inline-flex;
		gap: 4px;
		align-items: center;
		border: 1px dashed var(--line-2);
	}

	.chip :global(svg) {
		transform: rotate(180deg);
	}

	.side {
		display: grid;
		grid-template-rows: minmax(0, 1fr) auto;
		min-height: 0;
		background: var(--bg-1);
		border-right: 1px solid var(--line-1);
	}

	.tree {
		min-height: 0;
		overflow-y: auto;
	}

	.flags {
		max-height: 60vh;
		overflow-y: auto;
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-4);
		border-top: 1px solid var(--line-1);
	}

	.fld {
		display: flex;
		flex-direction: column;
		gap: 2px;
		font-size: var(--fs-sm, 12px);
	}

	.check {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		font-size: var(--fs-sm, 12px);
	}

	.muted {
		color: var(--fg-3);
		font-size: var(--fs-sm, 12px);
		margin: 0;
	}

	.said {
		margin: 0;
		font-size: var(--fs-sm, 12px);
		overflow-wrap: anywhere;
	}

	.problem {
		color: var(--warn, #d9a441);
	}

	.frame {
		display: block;
		flex: 1;
		width: 100%;
		min-height: 0;
		border: 0;
	}
</style>
