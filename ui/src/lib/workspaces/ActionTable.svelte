<script lang="ts">
	/**
	 * The action table beside the project tree: what the objects picked there
	 * can do together, every action one that uses all of them, and one line for what else could be
	 * picked. The person picks, always in the tree: nothing here names an object that is not picked
	 * or picks one for them.
	 * Rows are short verbs: a default is what the selection draws by itself, so it is not clicked
	 * (until a reading has taken its place, when it is the way back); a verb runs or opens its form,
	 * and one that cannot run now is not shown. The form opens in this column, so the plot stays in view.
	 */
	import { tick, untrack } from 'svelte';
	import { isMac } from '$lib/platform';
	import type { AppState } from '$lib/app/state.svelte';
	import { workspaceInfo } from '$lib/app/workspaces';
	import About from '$lib/forms/About.svelte';
	import ParamForm from '$lib/forms/ParamForm.svelte';
	import type { ActionRow, SolidRow, Workspace } from '$lib/protocol/types';
	import { moreIn, moreWords, nestedRows, rowsFor, type ShownRow } from '$lib/project/actionTable';
	import Glyph from '$lib/project/Glyph.svelte';
	import { nameSaid } from '$lib/project/runNames';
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
	/** The rows as they are drawn: a group's rows under it while it is open. */
	const rows = $derived(table ? nestedRows(rowsFor(table, only), (id, atFirst) => openChoice[id] ?? atFirst) : []);
	const more = $derived(table ? moreIn(table, only) : []);
	const picked = $derived(p.selection.objects);
	const one = $derived(picked.length === 1 ? picked[0] : null);

	const part = $derived(p.selection.part);
	/** The form applies as it goes (a solid's Edit): no Run. */
	const liveForm = $derived(!!a.formRow?.live);
	// an operation that takes a while shows how far it has got and offers Cancel; one that is
	// over in a blink never flashes them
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

	let fieldsBox = $state<HTMLElement | null>(null);
	let stopsSeen = untrack(() => a.stops);
	// what stopped the form may be out of sight: the first field to put right takes the focus
	$effect(() => {
		const { stops } = a;
		if (stops === stopsSeen) return;
		stopsSeen = stops;
		void tick().then(() => {
			const wrong = fieldsBox?.querySelector<HTMLElement>('.param.invalid :is(input, select, textarea, button)') ?? fieldsBox?.querySelector<HTMLElement>('[aria-invalid="true"]');
			wrong?.focus({ preventScroll: true });
			(wrong?.closest('.param') ?? wrong)?.scrollIntoView?.({ block: 'center' });
		});
	});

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
	function live(row: ActionRow): boolean {
		return row.ready && !(row.kind === 'default' && !a.reading && !a.shapeView);
	}

	// whether rows run past the pane's edge: a Mac's hidden scrollbar leaves the cue to us
	let scroller = $state<HTMLDivElement | null>(null);
	let below = $state(false);
	function measure() {
		if (scroller) below = scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 1;
	}
	$effect(() => {
		if (!scroller) return;
		void rows;
		measure();
		const seen = new ResizeObserver(measure);
		seen.observe(scroller);
		return () => seen.disconnect();
	});
</script>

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
			<button class="btn sm" data-testid="cancel-op" onclick={() => a.cancel()} disabled={a.cancelling} title="Stop it; the project is left as it was">{a.cancelling ? 'Canceling' : 'Cancel'}</button>
		</div>
	{/if}
{/snippet}

<div class="column" data-testid="action-column">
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
			<div class="fields" bind:this={fieldsBox}>
			{#if a.op.summary}{#key a.op.id}<About summary={a.op.summary} />{/key}{/if}
			{#if a.formRow?.reads}
				{@const reads = a.formRow.reads}
				<dl class="reads" data-testid="form-reads">
					<dt>Element Groups</dt>
					{#each reads.groups as group (group)}<dd>{group}</dd>{/each}
					{#if !reads.picked && reads.groups.length > 1}<dd class="muted">{isMac ? 'Cmd' : 'Ctrl'}-click groups in the project tree to use only those.</dd>{/if}
				</dl>
			{/if}
			<ParamForm params={a.formParams} bind:values={a.values[a.op.id]} required={a.required} problems={a.problems} refusals={a.refusals} showAllErrors={a.triedRun} idPrefix={a.op.id.replace('.', '-')} oncommit={liveForm ? () => a.applyLive() : undefined} onsuggest={(p) => a.suggest(p)} notes={a.notes} />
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
			</div>
			<!-- a live form that also makes something keeps its Apply, for that alone -->
			{#if !liveForm || a.op.commits || a.runError}
			<footer class="runfoot">
				{#if a.stopped}<p class="error" role="alert" data-testid="form-waiting">{a.stopped}</p>
				{:else if a.runError}<p class="error" role="alert" data-testid="run-error">{a.refusedAt ?? a.runError}</p>
				{:else if a.waiting}<p class="muted" data-testid="form-waiting">{a.waiting}</p>{/if}
				{#if !liveForm || a.op.commits}
				{#if a.op.previews && !a.previewButton && !liveForm}<p class="muted" data-testid="form-previews">The preview is drawn as the form changes. Nothing is made until Apply.</p>{/if}
				{@render progress()}
				<div class="runrow">
					{#if a.previewButton && !liveForm}
						<button class="btn run" data-testid="preview-op" onclick={() => a.run(true)} disabled={a.running || !app.analysis.isOpen} title="Show what Apply would do, without changing the project">Preview</button>
					{/if}
					<button class="btn primary run" data-testid="run-op" onclick={() => a.run()} disabled={a.running || !app.analysis.isOpen}>
						{#if a.running}Applying{:else}<Icon name="play" size={13} /> Apply{/if}
					</button>
					<span class="keys"><kbd>{isMac ? 'Cmd' : 'Ctrl'}</kbd><kbd>Enter</kbd></span>
				</div>
				{/if}
			</footer>
			{/if}
		</section>
	{:else if table}
		<!-- an action with no form that takes a while says so here -->
		{@render progress()}
		{#if a.runError}<p class="error" role="alert">{a.runError}</p>{/if}
		<div class="wrap">
			<div class="scroll" bind:this={scroller} onscroll={measure} data-testid="action-table">
				<h3 class="head" title={picked.length ? picked.join(', ') : 'The project'}>
					{#if table.parts && part}
						<span class="heads" data-testid="action-head-parts">{#each partIds.slice(0, 3) as id, i (i)}<Glyph name={partIcon(table.parts[0], id)} of="child" parent="geometry" size={16} />{/each}{#if partIds.length > 3}<span class="count">+{partIds.length - 3}</span>{/if}</span>
					{:else if table.kinds.length}
						<span class="heads">{#each table.kinds.slice(0, 3) as kind, i (i)}<Glyph name={kind} size={16} />{/each}{#if table.kinds.length > 3}<span class="count">+{table.kinds.length - 3}</span>{/if}</span>
						<span class="word">{picked.map(nameSaid).join(', ')}</span>
					{:else}
						<span class="word">Project</span>
					{/if}
				</h3>
				{#each rows as row, i (i)}
					{#if live(row)}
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
								<button class="verb" class:default={row.kind === 'default'} class:on={a.readingId === row.id || row.id === `show.${a.shapeView}`} data-testid="action-{row.id}" title={row.tip} onclick={() => a.perform(row)}>{@render glyph(row)}{row.label}</button>
							{/if}
						</div>
					{:else}
						<div class="line" class:nested={row.depth > 0}><span class="twist blank"></span><span class="verb default still" data-testid="action-{row.id}" title="Drawn by itself when this is selected">{@render glyph(row)}{row.verb}</span></div>
					{/if}
				{/each}
				{#if table.more.length}
					<p class="also" data-testid="action-also">{isMac ? 'Cmd' : 'Ctrl'}-click {moreWords(table)} in the project tree to use it with this selection.</p>
				{/if}
			</div>
			{#if below}<div class="fade" aria-hidden="true"></div>{/if}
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
	/* the fields scroll, and the buttons with what stopped them stay in sight under them */
	.pane.form {
		display: flex;
		flex-direction: column;
		overflow: hidden;
		padding: 0;
	}
	.fields {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 0 var(--sp-3) var(--sp-3);
	}
	.runfoot {
		flex: none;
		padding: var(--sp-2) var(--sp-3);
		border-top: 1px solid var(--line-1);
	}
	.runfoot > p {
		max-height: 30vh;
		margin: 0 0 var(--sp-2);
		overflow-y: auto;
	}
	.runfoot > .muted {
		padding: 0;
		font-size: var(--text-xs);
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
	.runrow {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
	}
	.oprogress {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		margin-bottom: var(--sp-2);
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
		padding: 0 2px 4px;
		background: var(--bg-2);
	}
	/* the heading stays in view while the rows scroll under it */
	.head {
		position: sticky;
		top: 0;
		z-index: 1;
		display: flex;
		align-items: center;
		gap: 6px;
		margin: 0 -2px 2px;
		padding: 6px 8px;
		background: var(--bg-2);
		border-bottom: 1px solid var(--line-1);
		font-size: inherit;
		font-weight: normal;
		white-space: nowrap;
	}
	.heads {
		display: inline-flex;
		flex: none;
		align-items: center;
		gap: 2px;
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
		background: linear-gradient(to bottom, transparent, var(--bg-2));
		pointer-events: none;
	}
	.also {
		margin: var(--sp-2) 0 0;
		padding: 0 6px var(--sp-2) 20px;
		color: var(--text-3);
		font-size: var(--text-xs);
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
