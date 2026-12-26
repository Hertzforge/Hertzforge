<script lang="ts">
	/**
	 * The action table beside the project tree (Brandon, 2026-11-06). Its first column is the
	 * selection; each other column is the selection with one more object. The columns stack downward
	 * in the pane's width, each under its own heading, and the pane scrolls when they do not all fit
	 * (columns running off to the right fit the pane worse than a stack).
	 * Rows are short verbs: a default is what the selection draws by itself, so it is not clicked
	 * (until a reading has taken its place, when it is the way back); a verb runs or opens its form,
	 * and one that cannot run now is not shown. A combination's verb adds the object it needs, asking in the
	 * tree when there is more than one. The form opens in this column, so the plot stays in view.
	 */
	import { isMac } from '$lib/platform';
	import type { AppState } from '$lib/app/state.svelte';
	import { workspaceInfo } from '$lib/app/workspaces';
	import ParamForm from '$lib/forms/ParamForm.svelte';
	import type { ActionColumn, ActionRow, SolidRow, Workspace } from '$lib/protocol/types';
	import { columnsFor, columnWords, hiddenBelow, kindWords, moreIn, nestedRows, type ShownRow } from '$lib/project/actionTable';
	import Glyph from '$lib/project/Glyph.svelte';
	import { solidIcon } from '$lib/project/icons';
	import UnitsEditor from '$lib/project/UnitsEditor.svelte';
	import Icon from '$lib/shell/Icon.svelte';
	import { rowGlyph } from './actionIcons';

	interface Props {
		app: AppState;
		/** The module whose verbs are offered. */
		only: Workspace;
	}
	let { app, only }: Props = $props();

	const a = $derived(app.analyze);
	const p = $derived(app.project);
	const table = $derived(a.actions?.table ?? null);
	/** The groups of actions opened or closed by hand, by the id of the row that holds them; kept across launches. */
	const OPEN_KEY = 'hertzforge.actions.open';
	let openChoice = $state<Record<string, boolean>>(readOpen());
	function readOpen(): Record<string, boolean> {
		try {
			const kept = JSON.parse(localStorage.getItem(OPEN_KEY) ?? '{}');
			return kept && typeof kept === 'object' ? kept : {};
		} catch {
			return {};
		}
	}
	function toggleOpen(row: ShownRow) {
		openChoice = { ...openChoice, [row.id]: !row.opened };
		try {
			localStorage.setItem(OPEN_KEY, JSON.stringify(openChoice));
		} catch {
			// no storage: the choice lasts as long as the window
		}
	}
	/** Each column's rows as they are drawn: a group's rows under it while it is open. */
	const columns = $derived(
		(table ? columnsFor(table, only) : []).map((column) => ({ ...column, rows: nestedRows(column.rows, (id, atFirst) => openChoice[id] ?? atFirst) }))
	);
	const current = $derived(columns.find((c) => c.current) ?? null);
	const more = $derived(table ? moreIn(table, only) : []);
	const picked = $derived(p.selection.objects);
	const one = $derived(picked.length === 1 ? picked[0] : null);

	const part = $derived(p.selection.part);
	/** The form applies as it goes (a solid's Edit): no Run. */
	const liveForm = $derived(!!a.formRow?.live);
	// an operation that takes a while shows how far it has got and offers Cancel; one that is
	// over in a blink never flashes them (Brandon, 2026-11-11)
	let slow = $state(false);
	$effect(() => {
		if (!a.running) {
			slow = false;
			return;
		}
		const timer = setTimeout(() => (slow = true), 400);
		return () => clearTimeout(timer);
	});
	const share = $derived(a.opProgress && a.opProgress.total > 0 ? Math.min(1, a.opProgress.done / a.opProgress.total) : null);
	const partIds = $derived(part ? (part.ids ?? [part.id]) : []);

	function findSolid(rows: SolidRow[], id: string | number): SolidRow | undefined {
		for (const row of rows) {
			if (row.id === id) return row;
			const inside = findSolid(row.children, id);
			if (inside) return inside;
		}
		return undefined;
	}

	/** The tree's icon for a part of a geometry: a solid's by its shape when it is one picked. */
	function partIcon(kind: string, id?: string | number): string {
		if (kind.startsWith('part:')) return kind.slice('part:'.length);
		if (kind === 'family') return String(id ?? 'hexes');
		if (kind === 'group') return 'groups';
		if (kind === 'mate' || kind === 'mates') return 'mates';
		if (kind === 'solid' && part && id !== undefined) {
			const kids = p.children[part.name];
			const solid = kids?.kind === 'geometry' ? findSolid(kids.solids, id) : undefined;
			if (solid) return solidIcon(solid.kind);
		}
		return 'solid_block';
	}

	/** A column's identity: its kinds, and its parts, since a column of parts has the selection's kinds. */
	function columnKey(column: ActionColumn): string {
		return [...column.kinds, ...(column.parts ?? []), column.current ? 'current' : ''].join('+');
	}

	/** A part kind in a sentence. */
	function partWords(kind: string): string {
		return kind === 'group' ? 'element group' : kind.replace(/^part:/, '').replace(/_/g, ' ');
	}

	let groupName = $state('');
	$effect(() => {
		if (p.namingGroup) {
			const group = (p.summary?.links ?? []).find((g) => g.members.includes(p.namingGroup ?? ''));
			groupName = group?.name ?? '';
		}
	});

	function focusField(node: HTMLInputElement) {
		node.focus();
		node.select();
	}

	/** A default is a plain word while it is drawn; once a reading or another view has replaced it, it is the way back. */
	function live(row: ActionRow, column: ActionColumn): boolean {
		if (!row.ready) return false;
		return !(row.kind === 'default' && column.current && !a.reading && !a.shapeView);
	}


	function onKey(e: KeyboardEvent) {
		if (e.key === 'Escape' && a.picking) {
			e.preventDefault();
			a.picking = null;
		}
	}

	// the columns that start below the pane's edge, counted for the cue a Mac's hidden scrollbar leaves to us
	let scroller = $state<HTMLDivElement | null>(null);
	let hidden = $state(0);
	let below = $state(false);
	function measure() {
		if (!scroller) return;
		const heads = [...scroller.querySelectorAll('.head.other')];
		hidden = hiddenBelow(scroller.getBoundingClientRect().bottom, heads.map((h) => h.getBoundingClientRect().top));
		below = scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 1;
	}
	$effect(() => {
		if (!scroller) return;
		void columns;
		measure();
		const seen = new ResizeObserver(measure);
		seen.observe(scroller);
		return () => seen.disconnect();
	});
</script>

<svelte:window onkeydown={onKey} />

{#snippet glyph(row: ActionRow)}
	{@const markup = rowGlyph(row.id)}
	{#if markup}<svg class="glyph" viewBox="0 0 64 64" width="14" height="14" aria-hidden="true">{@html markup}</svg>{/if}
{/snippet}

{#snippet progress()}
	{#if (a.running && slow) || (a.suggestAsked && a.opProgress)}
		<div class="oprogress" class:bare={!a.formOpen} data-testid="op-progress">
			<span class="obar" class:busy={share === null} role="progressbar" aria-label="{a.formTitle} progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={share === null ? undefined : Math.round(share * 100)}>
				<span style:width={share === null ? undefined : `${(share * 100).toFixed(1)}%`}></span>
			</span>
			<span class="onum">{share === null ? 'Working' : `${Math.round(share * 100)}%`}</span>
			<button class="btn sm" data-testid="cancel-op" onclick={() => a.cancel()} disabled={a.cancelling} title="Stop it; the project is left as it was">{a.cancelling ? 'Cancelling' : 'Cancel'}</button>
		</div>
	{/if}
{/snippet}

<div class="column" data-testid="action-column">
	{#if a.picking}
		<p class="banner" role="status" data-testid="action-picking">
			Pick a {kindWords(a.picking.kind)} for {a.picking.verb}.
			<button class="link" onclick={() => (a.picking = null)}>Cancel</button>
		</p>
	{/if}
	{#if p.namingGroup && one}
		<form class="banner" onsubmit={(e) => { e.preventDefault(); const text = groupName; p.namingGroup = null; void p.nameGroup(one, text); }}>
			<input class="field" aria-label="Name for the group of {one}" data-testid="group-name" bind:value={groupName} use:focusField placeholder="Group name; blank removes it" onkeydown={(e) => e.key === 'Escape' && (p.namingGroup = null)} />
			<button class="btn primary sm" type="submit">Name</button>
		</form>
	{/if}

	{#if p.units}
		<div class="phead">
			<button class="btn ghost icon sm" data-testid="units-back" aria-label="Back to the table" title="Back to the table" onclick={() => (p.units = null)}><Icon name="chevron" size={13} /></button>
			<h2>Units of {p.units.name}</h2>
		</div>
		<div class="pane"><UnitsEditor project={p} tables={p.units} /></div>
	{:else if a.formOpen && a.op}
		<section class="pane form" aria-labelledby="op-title">
			<div class="phead">
				<button class="btn ghost icon sm" data-testid="form-back" aria-label="Back to the table" title="Back to the table" onclick={() => a.closeForm()}><Icon name="chevron" size={13} /></button>
				<h2 id="op-title">{a.formTitle}</h2>
				<button class="btn ghost sm" onclick={() => a.resetParams()} title="Reset every field to its default">Defaults</button>
			</div>
			{#if a.op.summary}<p class="psum">{a.op.summary}</p>{/if}
			{#if a.formRow?.reads}
				{@const reads = a.formRow.reads}
				<dl class="reads" data-testid="form-reads">
					<dt>Element Groups</dt>
					{#each reads.groups as group (group)}<dd>{group}</dd>{/each}
					{#if !reads.picked && reads.groups.length > 1}<dd class="muted">{isMac ? 'Cmd' : 'Ctrl'}-click groups in the project tree to use only those.</dd>{/if}
				</dl>
			{/if}
			<ParamForm params={a.formParams} bind:values={a.values[a.op.id]} problems={a.problems} refusals={a.refusals} showAllErrors={a.triedRun} idPrefix={a.op.id.replace('.', '-')} oncommit={liveForm ? () => a.applyLive() : undefined} onsuggest={(p) => a.suggest(p)} notes={a.notes} />
			{#if liveForm}
				{#if a.formRow?.shows}
					<!-- a reading that asks nothing has no field to leave: its summary says what is dragged on it -->
					{#if a.formParams.length}<p class="muted live" data-testid="form-live">Drawn again after each change, when you leave its field.</p>{/if}
				{:else if a.op.commits}
					<p class="muted live" data-testid="form-live">Drag the span on the plot, or type it here. Each change is stored when you leave its field or let go on the plot.</p>
				{:else}
					<p class="muted live" data-testid="form-live">Each change applies when you leave its field{a.formRow?.part ? ', or let go of the gimbal' : ', or let go of a handle on the plot'}.</p>
				{/if}
			{/if}
			<!-- a live form that also makes something keeps its Apply, for that alone -->
			{#if !liveForm || a.op.commits}
			{#if a.waiting}<p class={a.triedRun ? 'error' : 'muted'} role={a.triedRun ? 'alert' : undefined} data-testid="form-waiting">{a.triedRun ? 'Nothing was run. ' : ''}{a.waiting}</p>{/if}
			<div class="runrow">
				{#if a.previewButton && !liveForm}
					<button class="btn run" data-testid="preview-op" onclick={() => a.run(true)} disabled={a.running || !app.analysis.isOpen} title="Show what Apply would do, without changing the project">Preview</button>
				{/if}
				<button class="btn primary run" data-testid="run-op" onclick={() => a.run()} disabled={a.running || !app.analysis.isOpen}>
					{#if a.running}Applying{:else}<Icon name="play" size={13} /> Apply{/if}
				</button>
				<span class="keys"><kbd>{isMac ? 'Cmd' : 'Ctrl'}</kbd><kbd>Enter</kbd></span>
			</div>
			{@render progress()}
			{/if}
			{#if a.runError}<p class="error" role="alert">{a.runError}</p>{/if}
		</section>
	{:else if current}
		<!-- an action with no form that takes a while says so here -->
		{@render progress()}
		{#if a.runError}<p class="error" role="alert">{a.runError}</p>{/if}
		<div class="wrap">
			<div class="scroll" bind:this={scroller} onscroll={measure} data-testid="action-table">
				{#each columns as column (columnKey(column))}
					<section class="stack" class:sel={column.current} data-testid="action-stack">
						{#if column.current}
							<h3 class="head" title={picked.length ? picked.join(', ') : 'The project'}>
								{#if column.parts && part}
									<span class="heads" data-testid="action-head-parts">{#each partIds.slice(0, 3) as id, i (i)}<Glyph name={partIcon(column.parts[0], id)} of="child" parent="geometry" size={16} />{/each}{#if partIds.length > 3}<span class="count">+{partIds.length - 3}</span>{/if}</span>
								{:else if column.kinds.length}
									<span class="heads">{#each column.kinds.slice(0, 3) as kind, i (i)}<Glyph name={kind} size={16} />{/each}{#if column.kinds.length > 3}<span class="count">+{column.kinds.length - 3}</span>{/if}</span>
									<span class="word">{picked.join(', ')}</span>
								{:else}
									<span class="word">Project</span>
								{/if}
							</h3>
						{:else if column.parts}
							{@const kind = column.parts[column.parts.length - 1]}
							<h3 class="head other" title="With another {partWords(kind)}" data-testid="action-head-{kind}">
								<span class="heads"><Glyph name={partIcon(kind, partIds[0])} of="child" parent="geometry" size={16} /><Glyph name={partIcon(kind)} of="child" parent="geometry" size={16} /></span>
								<span class="word">{columnWords(column)}</span>
							</h3>
						{:else}
							{@const last = column.kinds[column.kinds.length - 1]}
							<h3 class="head other" title="With a {kindWords(last)}" data-testid="action-head-{last}">
								<span class="heads">
									{#each column.kinds.slice(0, -1).slice(0, 2) as kind, i (i)}<Glyph name={kind} size={16} />{/each}
									{#if last === '*'}<span class="any" aria-label="any object">*</span>{:else}<Glyph name={last} size={16} />{/if}
								</span>
								<span class="word">{columnWords(column)}</span>
							</h3>
						{/if}
						{#each column.rows as row, i (i)}
							{#if live(row, column)}
								<div class="line" class:nested={row.depth > 0}>
									{#if row.holds}
										<button class="twist" class:open={row.opened} aria-expanded={row.opened} aria-label="{row.opened ? 'Close' : 'Open'} the actions under {row.verb}" data-testid="action-twist-{row.id}" onclick={() => toggleOpen(row)}>
											<svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3 1.5l4 3.5-4 3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
										</button>
									{:else}
										<span class="twist blank"></span>
									{/if}
									{#if row.kind === 'group'}
										<button class="verb grouphead" aria-expanded={row.opened} data-testid="action-{row.id}" onclick={() => toggleOpen(row)}>{row.label}</button>
									{:else}
										<button class="verb" class:default={row.kind === 'default'} class:on={a.readingId === row.id || (column.current && row.id === `show.${a.shapeView}`)} data-testid="action-{row.id}" title={column.current ? row.tip : column.parts ? `Adds another ${partWords(column.parts[column.parts.length - 1])}` : `Adds a ${kindWords(column.kinds[column.kinds.length - 1])}`} onclick={() => a.perform(row, column)}>{@render glyph(row)}{row.label}</button>
									{/if}
								</div>
							{:else}
								<div class="line" class:nested={row.depth > 0}><span class="twist blank"></span><span class="verb default still" data-testid="action-{row.id}" title="Drawn by itself when this is selected">{@render glyph(row)}{row.verb}</span></div>
							{/if}
						{/each}
					</section>
				{/each}
			</div>
			{#if below}<div class="fade" aria-hidden="true"></div>{/if}
			{#if hidden > 0}
				<span class="hiddencount" data-testid="action-hidden" title="{hidden} more below">+{hidden}</span>
			{/if}
		</div>
		{#if more.length}
			<p class="more" data-testid="action-more">
				More in
				{#each more as m, i (m.module)}{#if i > 0}{', '}{/if}<button class="link" data-testid="action-more-{m.module}" onclick={() => app.go(m.module)}>{workspaceInfo(m.module).title} ({m.count})</button>{/each}
			</p>
		{/if}
	{:else if p.summary && a.actionsError}
		<p class="error" role="alert" data-testid="actions-error">{a.actionsError}</p>
	{:else if p.summary}
		<p class="muted">Asking what the selection can take.</p>
	{/if}
</div>

<style>
	.column {
		display: flex;
		flex-direction: column;
		min-height: 0;
		height: 100%;
		min-width: 0;
		overflow: hidden;
		background: var(--bg-1);
		font-size: var(--text-sm);
	}
	.banner {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-2) var(--sp-3);
		border-bottom: 1px solid var(--line-1);
		background: var(--blue-weak);
		color: var(--text-1);
	}
	.banner .field {
		flex: 1;
		min-width: 80px;
	}
	.phead {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-2) var(--sp-3);
	}
	.phead h2 {
		flex: 1;
		min-width: 0;
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}
	.phead :global(svg) {
		transform: rotate(180deg);
	}
	.pane {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 0 var(--sp-3) var(--sp-3);
	}
	.pane.form {
		padding: 0 0 var(--sp-3);
	}
	.pane.form > :global(*:not(.phead)) {
		margin-left: var(--sp-3);
		margin-right: var(--sp-3);
	}
	.reads {
		margin: 0 0 var(--sp-4);
		font-size: var(--text-sm);
	}
	.reads dt {
		margin-bottom: 4px;
		color: var(--text-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
	}
	.reads dd {
		margin: 0;
		color: var(--text-1);
		overflow-wrap: anywhere;
	}
	.reads dd.muted {
		padding: 4px 0 0;
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.psum {
		margin-bottom: var(--sp-3);
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.runrow {
		display: flex;
		align-items: center;
		gap: var(--sp-3);
		margin-top: var(--sp-3);
	}
	.oprogress {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		margin-top: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
	}
	.oprogress.bare {
		margin: 0;
		padding: var(--sp-2) var(--sp-3);
	}
	.obar {
		position: relative;
		flex: 1;
		height: 4px;
		background: var(--bg-3);
		border-radius: 2px;
		overflow: hidden;
	}
	.obar span {
		display: block;
		height: 100%;
		background: var(--accent);
	}
	/* a stage that cannot count itself: a bar that moves until the next count */
	.obar.busy span {
		position: absolute;
		width: 30%;
		animation: obusy 1.2s ease-in-out infinite;
	}
	@keyframes obusy {
		from {
			left: -30%;
		}
		to {
			left: 100%;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.obar.busy span {
			animation: none;
			left: 0;
			width: 100%;
			opacity: 0.5;
		}
	}
	.onum {
		min-width: 4.5em;
		font-variant-numeric: tabular-nums;
	}
	.keys {
		display: flex;
		gap: 2px;
		color: var(--text-4);
		font-size: var(--text-2xs);
	}
	.wrap {
		position: relative;
		flex: 1;
		min-height: 0;
	}
	.scroll {
		height: 100%;
		overflow-x: hidden;
		overflow-y: auto;
	}
	.stack {
		padding: 0 2px 4px;
	}
	.stack + .stack {
		border-top: 1px solid var(--line-2);
	}
	.stack.sel {
		background: var(--bg-2);
	}
	/* each column's heading stays in view while its rows scroll under it */
	.head {
		position: sticky;
		top: 0;
		z-index: 1;
		display: flex;
		align-items: center;
		gap: 6px;
		margin: 0 -2px 2px;
		padding: 6px 8px;
		background: var(--bg-1);
		border-bottom: 1px solid var(--line-1);
		font-size: inherit;
		font-weight: normal;
		white-space: nowrap;
	}
	.stack.sel .head {
		background: var(--bg-2);
	}
	.heads {
		display: inline-flex;
		flex: none;
		align-items: center;
		gap: 2px;
	}
	.any {
		width: 16px;
		color: var(--text-2);
		font-size: var(--text-md);
		line-height: 1;
		text-align: center;
	}
	.word,
	.count {
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.head .word {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.verb {
		display: flex;
		align-items: center;
		gap: 6px;
		width: 100%;
		padding: 3px 6px;
		border: 0;
		border-radius: var(--radius-sm);
		background: none;
		color: var(--accent);
		font: inherit;
		text-align: left;
		white-space: nowrap;
	}
	/* the control gray of the glyphs it was drawn with, whatever color the word takes */
	.glyph {
		flex: none;
		color: var(--text-3);
	}
	button.verb {
		cursor: pointer;
	}
	button.verb:hover {
		background: var(--blue-weak);
	}
	button.verb.on {
		background: var(--blue-weak);
		color: var(--text-1);
	}
	.verb.default {
		color: var(--action-default);
	}
	/* a row and the arrow that opens the actions under it; a nested row sits in from its holder */
	.line {
		display: flex;
		align-items: center;
	}
	.line.nested {
		padding-left: 14px;
	}
	.line .verb {
		flex: 1;
		min-width: 0;
	}
	.twist {
		display: inline-flex;
		flex: none;
		align-items: center;
		justify-content: center;
		width: 14px;
		height: 14px;
		padding: 0;
		border: 0;
		background: none;
		color: var(--text-4);
		cursor: pointer;
	}
	.twist.open svg {
		transform: rotate(90deg);
	}
	.twist:hover {
		color: var(--text-1);
	}
	.twist.blank {
		cursor: default;
	}
	.verb.grouphead {
		color: var(--text-2);
	}
	button.verb.default {
		text-decoration: underline;
		text-underline-offset: 2px;
	}
	.verb.still {
		font-weight: var(--weight-strong);
		cursor: default;
	}
	.fade {
		position: absolute;
		right: 0;
		bottom: 0;
		left: 0;
		height: 28px;
		background: linear-gradient(to bottom, transparent, var(--bg-1));
		pointer-events: none;
	}
	.hiddencount {
		position: absolute;
		right: 6px;
		bottom: 6px;
		padding: 0 5px;
		border-radius: var(--radius-sm);
		background: var(--bg-4);
		color: var(--text-2);
		font-size: var(--text-xs);
		pointer-events: none;
	}
	.more {
		padding: var(--sp-2) var(--sp-3);
		border-top: 1px solid var(--line-1);
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.link {
		border: 0;
		padding: 0;
		background: none;
		color: var(--accent);
		font: inherit;
		cursor: pointer;
	}
	.muted {
		padding: var(--sp-3);
		color: var(--text-3);
	}
	.error {
		margin: var(--sp-2) var(--sp-3);
		padding: 6px 8px;
		font-size: var(--text-xs);
		color: var(--amber-2);
		background: var(--amber-weak);
		border-left: 2px solid var(--amber-2);
		border-radius: var(--radius-sm);
	}
</style>
