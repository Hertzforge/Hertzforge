<script lang="ts">
	/**
	 * The project's channel table in the grid Analysis edits it in: every column, switches for the
	 * flags, lists for the choices, a block copied to and pasted from a spreadsheet, and the fill
	 * handle. Each edit is the analysis service's own operation on the project's table, so the
	 * table here is the one Analysis shows. Apply sends it to the control service, which judges it
	 * as it judges any table; its findings are listed under the grid after every edit. The channels
	 * that drive are on a tab of their own.
	 */
	import { inSi } from '$lib/app/state.svelte';
	import type { OpResult, ProjectChannelTable, TableEdit, TableView, ValidationReport } from '$lib/protocol/types';
	import TablePane from '$lib/viz/TablePane.svelte';
	import type { AcquireState } from './store.svelte';
	import ChannelTabs, { type ChannelTab } from './ChannelTabs.svelte';
	import { COLUMN_SETS, rowTabs, shownColumns, shownRows, type ColumnSet } from './projectGrid';

	interface Props {
		acq: AcquireState;
		/** The table to show; the project's only one when not given. */
		table?: string | null;
	}
	let { acq, table = null }: Props = $props();

	let name = $state<string | null>(null);
	let names = $state<string[]>([]);
	let whole = $state<TableView | null>(null);
	let problem = $state<string | null>(null);
	let note = $state<string | null>(null);
	let report = $state<ValidationReport | null>(null);
	let applied = $state<boolean | null>(null);
	let columns = $state<ColumnSet>((localStorage.getItem('hertzforge.channelColumns') as ColumnSet) || 'test');
	let checking: ReturnType<typeof setTimeout> | null = null;

	const words = (err: unknown) => (err instanceof Error ? err.message : String((err as { message?: string })?.message ?? err));
	let tab = $state<ChannelTab>('inputs');
	const tabs = $derived(whole ? rowTabs(whole) : []);
	/** The table's rows on the tab, by their place in the whole table. */
	const at = $derived(tabs.flatMap((t, i) => (t === tab ? [i] : [])));
	const view = $derived(whole ? shownColumns(shownRows(whole, at), columns) : null);
	const side = (of: ChannelTab) => ({ rows: tabs.filter((t) => t === of).length, errors: 0, warnings: 0 });
	const applyWhy = $derived(
		!acq.connected ? 'The control service is not connected.' : !acq.isController ? 'Take control to apply a table.' : acq.locked ? 'The table is locked while a run is live.' : report?.errors.length ? 'The control service refuses this table; see below.' : null
	);

	async function run(op: string, params: Record<string, unknown>): Promise<OpResult> {
		if (!acq.tableFiles) throw new Error('No analysis service is connected, so there is no project.');
		return acq.tableFiles.request<OpResult>('op.run', { op, params }, { timeoutMs: 60_000 });
	}

	function took(res: OpResult) {
		const t = res.views.find((v): v is TableView => v.view === 'table');
		if (t) whole = t;
	}

	async function load(wanted: string | null) {
		problem = null;
		note = null;
		try {
			if (!acq.tableFiles) throw new Error('No analysis service is connected, so there is no project.');
			const t = await acq.tableFiles.request<ProjectChannelTable>('project.channel_table', wanted ? { name: wanted } : {});
			names = t.tables;
			name = t.name;
			// a table that has never run a test is given the test's settings, at their defaults
			const res = await run('project.add_controller_settings', { table: t.name });
			took(res);
			if (t.warnings.length) note = `${t.name} had no test settings, so they were added: every channel on, unbound, with no abort limits.`;
			applied = null;
			void check();
		} catch (err) {
			whole = null;
			problem = words(err);
		}
	}

	async function check() {
		if (!name) return;
		report = await acq.checkProjectTable(name);
	}

	function edited() {
		applied = false;
		if (checking) clearTimeout(checking);
		checking = setTimeout(() => void check(), 300);
	}

	async function onedit(row: number, column: string, value: string): Promise<string | null> {
		const edit = whole?.edit as TableEdit;
		try {
			took(await run(edit.op, { ...edit.params, row: edit.rows ? edit.rows[at[row]] : at[row] + 1, column, value: inSi(edit, column, value) }));
			edited();
			return null;
		} catch (err) {
			return words(err);
		}
	}

	async function onremove(ids: string[]): Promise<string | null> {
		const remove = whole?.edit?.remove;
		if (!remove) return null;
		try {
			took(await run(remove.op, { ...remove.params, ids: ids.join(', ') }));
			edited();
			return null;
		} catch (err) {
			return words(err);
		}
	}

	async function add() {
		if (!name) return;
		try {
			took(await run('project.add_channels', { table: name, count: 1 }));
			edited();
		} catch (err) {
			problem = words(err);
		}
	}

	/**
	 * A service that runs simulations only takes the table at once. On hardware it goes the way a
	 * project's table always has: what would change is shown first, and the table arrives restored,
	 * to be applied by the operator before a run arms on it.
	 */
	async function apply() {
		if (!name) return;
		if (acq.simulateOnly) applied = await acq.applyProjectTable(name);
		else if (await acq.reviewProjectTable(name)) applied = null;
		void check();
	}

	function setColumns(next: ColumnSet) {
		columns = next;
		localStorage.setItem('hertzforge.channelColumns', next);
	}

	$effect(() => {
		void load(table);
	});
</script>

<div class="grid" data-testid="project-grid">
	<div class="bar">
		{#if names.length > 1}
			<select class="field sm" aria-label="Project channel table" value={name} onchange={(e) => load(e.currentTarget.value)} data-testid="project-grid-name">
				{#each names as n (n)}<option value={n}>{n}</option>{/each}
			</select>
		{:else if name}
			<span class="name">{name}</span>
		{/if}
		<div class="aq-seg sm" role="radiogroup" aria-label="Columns shown">
			{#each COLUMN_SETS as set (set.id)}
				<button type="button" role="radio" aria-checked={columns === set.id} class:on={columns === set.id} onclick={() => setColumns(set.id)} data-testid="project-grid-columns-{set.id}">{set.label}</button>
			{/each}
		</div>
		<span class="aq-spacer"></span>
		<span class="state" data-testid="project-grid-state">
			{#if applied === true}Applied, revision {acq.base}{:else if applied === false}Edited since it was applied{:else}Not applied from here yet{/if}
		</span>
		<button class="btn sm" disabled={!name} onclick={add} data-testid="project-grid-add">Add Channel</button>
		<button class="btn primary sm" disabled={!name || !!applyWhy || acq.busy !== null} title={applyWhy ?? (acq.simulateOnly ? 'Send this table to the simulator.' : 'Show what this table would change on the control service.')} onclick={apply} data-testid="project-grid-apply">{acq.simulateOnly ? 'Apply' : 'Review and Apply'}</button>
	</div>
	{#if problem}<p class="said bad" data-testid="project-grid-problem">{problem}</p>{/if}
	{#if note}<p class="said">{note}</p>{/if}
	{#if view}
		<ChannelTabs {tab} sides={{ inputs: side('inputs'), outputs: side('outputs') }} controls="project-grid-rows" id="project-grid-tab" onchange={(next) => (tab = next)} />
		<div class="pane" id="project-grid-rows" role="tabpanel" aria-labelledby="project-grid-tab-{tab}">
			<TablePane {view} showTitle={false} {onedit} {onremove} />
		</div>
	{/if}
	{#if report && (report.errors.length || report.warnings.length)}
		<ul class="findings" data-testid="project-grid-findings">
			{#each report.errors as f, i (i)}<li class="bad">{f.message}</li>{/each}
			{#each report.warnings as f, i (i)}<li>{f.message}</li>{/each}
		</ul>
	{/if}
</div>

<style>
	.grid {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		min-height: 0;
	}
	.bar {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		flex-wrap: wrap;
	}
	.name {
		font-weight: 600;
	}
	.state {
		font-size: var(--text-sm);
		color: var(--text-2);
	}
	.pane {
		min-height: 220px;
		max-height: 60vh;
		overflow: auto;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}
	.said {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-2);
	}
	.findings {
		margin: 0;
		padding-left: var(--sp-4);
		font-size: var(--text-sm);
		color: var(--text-2);
		max-height: 9em;
		overflow: auto;
	}
	.bad {
		color: var(--amber-2);
	}
</style>
