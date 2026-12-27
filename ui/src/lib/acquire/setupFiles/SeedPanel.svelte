<script lang="ts">
	/**
	 * A seed read and waiting for the operator: what it is, what changes, and what to know before it
	 * is taken. What changes is open and short; what stays as it is, is folded under one line. It has
	 * no scroll of its own, so its buttons stand on the edge of whatever scrolls round it, however
	 * long it is. Where it gives protective numbers to type, the buttons come after their boxes and
	 * stay there, and a way to the boxes stands at the foot until they are in view: nothing is ever
	 * drawn over a box that takes an abort or a limit.
	 */
	import { counted } from '$lib/viz/format';
	import CellText from '$lib/viz/CellText.svelte';
	import { notFilledOf, notFilledWords, notesOf, noteWords, putsOf, stoppedParts, typedForm, typedHelp, typeFirst, type SeedAnswer } from './seed';
	import type { PendingSeed, PendingTable, SeedOptions } from './setupFiles.svelte';
	import { shortList } from './settingWords';
	import { seededWords, standingMark } from './setupFile';

	interface Props {
		/** A seed that needs another channel table first. */
		table: PendingTable | null;
		seed: PendingSeed | null;
		/** The seed's channel table is applied and the seed is not taken. */
		held?: boolean;
		/** The protective numbers not typed yet, by their paths. */
		untyped?: string[];
		busy?: boolean;
		onapply: () => void;
		ontake: () => void;
		oncancel: () => void;
		onlines: (name: string, options: SeedOptions) => void;
	}
	let { table, seed, held = false, untyped = [], busy = false, onapply, ontake, oncancel, onlines }: Props = $props();

	const answer = $derived((seed ?? table)?.answer ?? null);
	/** What the specification is, and what its reference is from, said of a seed nobody has taken yet. */
	const standing = $derived(answer ? (seededWords(answer.origin)?.replace(/^Setup seeded from /, 'Will be seeded from ') ?? null) : null);
	const mark = $derived(answer ? standingMark(answer.origin) : null);
	const vetting = $derived(seed?.vetting ?? null);
	const notes = $derived(seed ? notesOf(seed.answer) : []);
	const unfilled = $derived(seed && vetting ? notFilledOf(seed.answer, vetting.time) : []);
	const kept = $derived(vetting ? vetting.added.length + vetting.left.length + vetting.never.length : 0);
	/** The table's lines before the rest are folded: a row for each channel is a long read. */
	const FIRST = 8;

	let panel = $state<HTMLElement | null>(null);
	/** To the first protective number not typed yet, or to the button once all are. */
	function toTyped() {
		const at = panel?.querySelector<HTMLElement>('[data-testid="setup-seed-typed"][aria-invalid="true"]') ?? panel?.querySelector<HTMLElement>('[data-testid="setup-seed-take"]');
		at?.scrollIntoView({ block: 'center' });
		at?.focus({ preventScroll: true });
	}
</script>

{#snippet mapped(a: SeedAnswer)}
	{#if a.mapping?.length}
		<div class="mapped">
			<table class="map" data-testid="setup-seed-mapping">
				<caption>Where each control goes</caption>
				<thead><tr><th scope="col">Specification Control</th><th scope="col">Name in It</th><th scope="col">Station Channel</th><th scope="col">Channel Name</th><th scope="col">What Is Put There</th></tr></thead>
				<tbody>
					{#each a.mapping as m (m.number)}
						<tr>
							<td>{m.number}</td>
							<td>{m.control}</td>
							<td>{m.channel ?? 'No channel'}{m.channel !== null && m.matched === 'name' ? ' (matched by its name)' : ''}</td>
							<td>{m.name || 'No name'}</td>
							<td>{putsOf(a, m).join('; ') || 'Nothing'}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
{/snippet}

{#snippet lines(all: string[])}
	{@const short = shortList(all)}
	{#if short.lines.length === 1}{short.lines[0]}{:else}<ul>{#each short.lines as line, k (k)}<li>{line}</li>{/each}</ul>{/if}
	{#if short.all}<details class="points"><summary>Every point</summary><ul>{#each short.all as line, k (k)}<li>{line}</li>{/each}</ul></details>{/if}
{/snippet}

{#snippet listed(title: string, all: string[], id: string)}
	{#if all.length}
		<p>{title}</p>
		<ul class="all" data-testid={id}>{#each all as line, i (i)}<li><CellText text={line} /></li>{/each}</ul>
	{/if}
{/snippet}

{#snippet answers(seed: PendingSeed, still: boolean)}
	<div class="actions{still ? ' still' : ''}">
		<button class="btn primary" data-testid="setup-seed-take" aria-disabled={untyped.length > 0 || busy} title={untyped.length ? 'Type each protective number first' : 'Put the seed into the draft'} onclick={ontake}>Take Into the Draft</button>
		<button class="btn" data-testid="setup-seed-cancel" onclick={oncancel}>Cancel</button>
		{#if untyped.length}<span class="aq-small">{typeFirst(seed.answer.protective, untyped)}</span>{/if}
	</div>
{/snippet}

{#if table}
	{@const stopped = !!table.answer.stopped?.length}
	{@const stop = stoppedParts(table.answer)}
	<div class="msg pending" role="alert" tabindex="-1" data-testid="setup-seed-table">
		{#if stopped}
			<p data-testid="setup-seed-stopped"><strong>"{table.name}" cannot fill this setup yet.</strong> {stop.lead}</p>
			<ul>{#each stop.each as line, i (i)}<li>{line}</li>{/each}</ul>
			{#each stop.how as line, i (i)}<p>{line}</p>{/each}
			<p>A channel that is off is added by switching it on in the channel table. Apply the table before you take the seed again: a seed is matched to the table in use.</p>
			{@render mapped(table.answer)}
		{:else}
			<p><strong>"{table.name}" needs another channel table.</strong> Nothing has changed yet.</p>
			{#if standing}<p data-testid="setup-seed-standing">{#if mark}<strong class="mark">{mark}</strong> {/if}{standing}</p>{/if}
			<p>{table.table.summary}</p>
			{@render mapped(table.answer)}
			{#if table.changes.length}
				<p>What it changes in the channel table:</p>
				<ul data-testid="setup-seed-table-changes">{#each table.changes.slice(0, FIRST) as line, i (i)}<li>{line}</li>{/each}</ul>
				{#if table.changes.length > FIRST}<details><summary>And {counted(table.changes.length - FIRST, 'more channel')}</summary><ul>{#each table.changes.slice(FIRST) as line, i (i)}<li>{line}</li>{/each}</ul></details>{/if}
			{/if}
			{#if table.noLimits.length}
				<p data-testid="setup-seed-no-limits"><strong>No measured-level abort:</strong> {table.noLimits.join(', ')}. Type one for each in the channel table before this setup can be armed.</p>
			{/if}
			<p>It is sent as a restored table: no run arms on it until you review and apply it in Channels. The draft does not change, and Cancel puts the former table back, as does leaving this screen before the seed is taken.</p>
			{#each table.table.unmatched as u (u.control)}<p><strong>{u.control}</strong>: {u.why}. {u.how}</p>{/each}
		{/if}
		<div class="actions">
			{#if !stopped}<button class="btn primary" data-testid="setup-seed-table-apply" disabled={busy} onclick={onapply}>Apply This Channel Table</button>{/if}
			<button class="btn" onclick={oncancel}>{stopped ? 'Close' : 'Cancel'}</button>
		</div>
	</div>
{/if}

{#if seed && vetting}
	<div class="msg pending" role="alert" tabindex="-1" bind:this={panel} data-testid="setup-seed-pending">
		<p data-testid="setup-seed-state"><strong>Check before seeding from "{seed.name}".</strong> {held ? 'Its channel table is on the station; the draft has not changed. Cancel, or leaving this screen, puts the former table back.' : 'Nothing has changed yet.'}</p>
		{#if standing}<p data-testid="setup-seed-standing">{#if mark}<strong class="mark">{mark}</strong> {/if}{standing}</p>{/if}
		{#each vetting.time as line, i (i)}<p data-testid="setup-seed-time"><strong>{line}</strong></p>{/each}
		{#if vetting.heed.length}
			<ul class="heed" data-testid="setup-seed-heed">{#each vetting.heed as line, i (i)}<li><strong>Note:</strong> {line}</li>{/each}</ul>
		{/if}
		{@render mapped(seed.answer)}
		{#if vetting.said.length || vetting.unsaid.length}
			<p>What changes in the draft:</p>
			<ul data-testid="setup-seed-changes">
				{#each vetting.said as each, i (i)}<li><strong>{each.label}</strong>: {@render lines(each.lines)}</li>{/each}
				{#each vetting.unsaid as line, i (i)}<li><CellText text={line} /></li>{/each}
			</ul>
		{:else if !vetting.changes.length}
			<p>The draft already holds what it gives.</p>
		{/if}
		{#if vetting.lost.length}
			<p>What the draft cannot hold as the seed has it:</p>
			<ul data-testid="setup-seed-lost">{#each vetting.lost as line, i (i)}<li>{line}</li>{/each}</ul>
		{/if}
		{#if unfilled.length}
			<p>What the seed does not fill:</p>
			<ul data-testid="setup-seed-not-filled">
				{#each unfilled as each, i (i)}<li><strong>{each.label}</strong>: {notFilledWords(each)}</li>{/each}
			</ul>
		{/if}
		{#if seed.answer.lines && !seed.answer.lines.as_specified}
			{@const own = seed.answer.lines}
			{#if own.offer}
				{@const offer = own.offer}
				<div class="lines" data-testid="setup-seed-lines">
					<p>{offer.words}</p>
					<button class="btn sm" disabled={busy} onclick={() => onlines(seed.name, { ...seed.options, lines: { fs_hz: offer.fs_hz, n_pts: offer.n_pts } })}>Put It on These Lines</button>
				</div>
			{:else if own.why}<p>{own.why}</p>{/if}
		{/if}
		{#if seed.answer.protective.length}
			<!-- it stands before the boxes: what sticks to the foot of the view is only ever drawn over what comes before it -->
			<div class="actions">
				<button class="btn" data-testid="setup-seed-to-typed" onclick={toTyped}>Go to the {seed.answer.protective.length === 1 ? 'Protective Number' : `${seed.answer.protective.length} Protective Numbers`}</button>
				<button class="btn" onclick={oncancel}>Cancel</button>
			</div>
			<p>It gives protective numbers. Type each one as it is given to take it:</p>
			{#each seed.answer.protective as n (n.path)}
				{@const help = typedHelp(n.value)}
				<label class="typed">
					<span>{n.words}: <strong>{typedForm(n.value)}</strong>{vetting.now[n.path] !== 'null' && vetting.now[n.path] !== typedForm(n.value) ? ` (now ${vetting.now[n.path]})` : ''}</span>
					<input class="field" data-testid="setup-seed-typed" aria-invalid={untyped.includes(n.path)} bind:value={seed.typed[n.path]} />
					<span class="aq-small">{untyped.includes(n.path) ? 'Not typed yet' : 'Typed'}{help && untyped.includes(n.path) ? `. ${help}` : ''}</span>
				</label>
			{/each}
			{@render answers(seed, true)}
		{/if}
		<details class="kept" data-testid="setup-seed-kept">
			<summary>What stays as the draft has it ({counted(kept, 'setting')})</summary>
			{@render listed("The seed does not say, so this screen's own value stands:", vetting.added, 'setup-seed-added')}
			{@render listed('No seed ever sets these:', vetting.never, 'setup-seed-never')}
			{#if vetting.unstated.never.length}<p data-testid="setup-seed-never-unstated">Nor these, which the draft does not state: {vetting.unstated.never.join('; ')}.</p>{/if}
			{@render listed('This seed leaves these:', vetting.left, 'setup-seed-left')}
			{#if vetting.unstated.left.length}<p data-testid="setup-seed-left-unstated">And these, which neither it nor the draft states: {vetting.unstated.left.join('; ')}.</p>{/if}
		</details>
		{#if notes.length}
			<details class="kept" data-testid="setup-seed-notes">
				<summary>How the seed was made ({counted(notes.length, 'note')})</summary>
				{#each notes as line, i (i)}
					{@const note = noteWords(line)}
					<p class="aq-small">{note.said}</p>
					{#if note.checksum}<p class="aq-small checksum" data-testid="setup-seed-checksum">Checksum of the record: SHA-256 {note.checksum}</p>{/if}
				{/each}
			</details>
		{/if}
		{#if !seed.answer.protective.length}{@render answers(seed, false)}{/if}
	</div>
{/if}

<style>
	.msg {
		overflow-wrap: anywhere;
		margin: 0;
		padding: 6px 8px 0;
		border-left: 4px double var(--line-3);
	}
	.msg ul {
		margin: 0 0 6px;
		padding-left: 18px;
	}
	.msg p {
		margin: 0 0 4px;
	}
	.mark {
		margin-right: var(--sp-1, 4px);
		padding: 0 5px;
		border: 1px solid currentColor;
		border-radius: var(--radius-sm, 4px);
	}
	.pending {
		scroll-margin-top: var(--sp-4);
	}
	.pending:focus {
		outline: none;
	}
	.msg summary {
		cursor: pointer;
	}
	.msg .heed {
		list-style: none;
		padding: 6px 8px;
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm, 4px);
	}
	.points summary {
		font-size: var(--text-xs);
	}
	.points ul {
		columns: 130px;
		font-size: var(--text-xs);
	}
	.kept {
		margin: 0 0 6px;
	}
	.kept summary {
		font-weight: 600;
	}
	/* what answers the panel, on the edge of whatever scrolls round it, while any of the panel is in view */
	.actions {
		position: sticky;
		bottom: calc(-1 * var(--foot, 0px));
		z-index: 1;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
		margin: 6px -8px 0;
		padding: 8px;
		background: var(--bg-1);
		border-top: 1px solid var(--line-3);
	}
	/* after boxes to type in, they stay in their place */
	.actions.still {
		position: static;
	}
	.typed {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px;
		margin: 0 0 4px;
	}
	/* a field the keyboard comes to stands clear of them */
	.typed input {
		scroll-margin-bottom: 90px;
	}
	.checksum {
		overflow-wrap: anywhere;
	}
	.map {
		border-collapse: collapse;
		margin: 0 0 6px;
		font-size: var(--text-xs);
	}
	.map caption {
		text-align: left;
		font-weight: 600;
	}
	.map th,
	.map td {
		text-align: left;
		vertical-align: top;
		padding: 2px 10px 2px 0;
		overflow-wrap: break-word;
		border-bottom: 1px solid var(--line-3);
	}
	/* where the setup bar is a narrow column, what is put there goes on a line of its own */
	.mapped {
		container-type: inline-size;
	}
	@container (max-width: 560px) {
		.map,
		.map caption,
		.map thead,
		.map tbody {
			display: block;
		}
		.map tr {
			display: grid;
			grid-template-columns: 1.5fr 0.8fr 0.9fr 1.2fr;
			border-bottom: 1px solid var(--line-3);
		}
		.map th,
		.map td {
			border-bottom: 0;
		}
		.map th:last-child,
		.map td:last-child {
			grid-column: 1 / -1;
		}
	}
</style>
