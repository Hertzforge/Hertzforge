<script lang="ts">
	/**
	 * One bar on every test's setup screen: Save Setup (the draft into the open project), Open
	 * Setup (a saved setup from the project) and Open Setup From Run (the setup a run's record in
	 * the project holds), with where the draft came from; and, on a test an analysis object can
	 * seed, Seed From Project: a specification, a time history or a pulse in the project fills part
	 * of the draft, every member it changes listed first and each protective number it gives typed
	 * by the operator before it is taken. Opening fills the draft only; the screen
	 * checks it as it checks an edit, and nothing is applied or armed by opening it. The browser's
	 * storage keeps the draft as a cache; the project is where a setup is saved.
	 */
	import { onDestroy, tick, untrack } from 'svelte';
	import type { AppState } from '$lib/app/state.svelte';
	import { afterLayout, showTop } from './testFrom.svelte';
	import { LINES_SHOWN, MODULE_TITLES, savedWords, standingMark, type SetupModule } from './setupFile';
	import { setupFilesOf } from './setupFilesOf';
	import SeedPanel from './SeedPanel.svelte';
	import type { RecordHost } from '../setup';
	import { offerRecord } from '../record/operator';
	import WaitLine from './WaitLine.svelte';
	import { offerLine, readBy, typedForm, type SeedOffer } from './seed';
	import type { SeedOptions } from './setupFiles.svelte';
	import { simulation } from '$lib/app/simulation.svelte';

	interface Props {
		app: AppState;
		module: SetupModule;
	}
	let { app, module }: Props = $props();

	// One bar per screen: the screen's app and module do not change while it is mounted.
	const files = untrack(() => setupFilesOf(app, module));
	const host = files.host;
	// a seed not taken leaves nothing behind it, whatever screen comes next
	onDestroy(() => void files.leave());
	const origin = files.origin;
	// every test's setup has this bar, so the run record names the operator and the article whether or not its tab is opened
	$effect(() => {
		const said = app.project.summary?.details;
		offerRecord(host.store as RecordHost, 'operator', said?.operator || app.person.name);
		offerRecord(host.store as RecordHost, 'article', said?.article_said);
	});

	let open = $state<'save' | 'setup' | 'run' | 'seed' | null>(null);
	/** The channel (or record) each offered object is read at, by its name. */
	let readAt = $state<Record<string, string>>({});
	/** Random and SRS read a specification at a channel; Classical Shock and TWR a record. */
	const by = $derived(readBy(module));
	/** The differences listed before the rest are counted. */
	const SHOWN = LINES_SHOWN;

	async function show(which: 'save' | 'setup' | 'run' | 'seed') {
		files.refused = null;
		// with a seed or a setup waiting the list behind it is not on screen: this press asks for it
		const listed = open === which && !files.seedPending && !files.pending;
		if (!(await files.cancel())) return;
		open = listed ? null : which;
		if (open === 'save') files.offerName(host.title());
		if (open === 'seed') await files.refreshSeeds();
		else if (open) await files.refresh();
	}

	function seedOptions(name: string, channels: string[], tones?: string): SeedOptions {
		// what the list shows is what is read, picked or not
		const at = readAt[name] ?? channels[0];
		const beside = tones ? { tones } : {};
		if (!at || !by || new Set(channels).size < 2) return beside;
		return { ...beside, ...(by === 'record' ? { record: Math.max(0, channels.indexOf(at)) } : { channel: at }) };
	}

	let bar = $state<HTMLElement | null>(null);
	/** What a press put away leaves the keyboard on: what came in its place, else the button that opened the list. */
	async function settle() {
		await tick();
		const at = document.activeElement;
		if (at && at !== document.body && at.isConnected) return;
		// what came is read before it is answered: the keyboard goes to its top, not to a control past it
		const came = bar?.querySelector<HTMLElement>('.pending');
		if (came) {
			came.focus({ preventScroll: true });
			await afterLayout(() => showTop(came));
			return;
		}
		const next = bar?.querySelector<HTMLElement>(`[data-testid="setup-${open === 'run' ? 'open-run' : open === 'setup' ? 'open' : (open ?? 'seed')}"]`);
		next?.focus();
	}
	async function pick(name: string, options?: SeedOptions) {
		await files.chooseSeed(name, options);
		await settle();
	}
	async function take() {
		if (files.seedPending && files.untyped.length) {
			await files.takeSeed();
			bar?.querySelector<HTMLElement>('[data-testid="setup-seed-typed"][aria-invalid="true"]')?.focus();
			return;
		}
		if (await files.takeSeed()) open = null;
		await settle();
	}
	async function applyTable() {
		await files.applySeedTable();
		await settle();
	}
	async function putAway() {
		// Cancel puts the list away with what came from it, so the next press opens it
		if (await files.cancel()) open = null;
		await settle();
	}
	/** Stop waiting for the seed this screen was opened for, or for the one just picked. */
	function stopWaiting() {
		if (wanted) app.testFrom.take(module);
		files.stopReading();
	}

	// a revision issued, or a specification changed, while this setup is open is said without opening it again
	$effect(() => {
		if (app.project.summary && files.projectOpen && origin.origin.object) untrack(() => void files.restand());
	});

	// in one column this bar stands under the whole setup, where nobody would look for what was just asked for
	const toBar = () => bar?.scrollIntoView({ block: 'start' });
	// opened from an issued specification: its seed is read as soon as the draft can take one
	const wanted = $derived(app.testFrom?.wanted?.module === module ? app.testFrom.wanted.name : null);
	$effect(() => {
		if (!wanted || !files.seedable) return;
		open = 'seed';
		if (files.openBlocked) return;
		untrack(() => {
			const name = app.testFrom.take(module);
			// the seed asked for first: the list of all there are takes far longer, and does not decide it
			if (name)
				void pick(name)
					.then(() => afterLayout(toBar))
					.then(() => files.refreshSeeds());
		});
	});
	$effect(() => {
		if (wanted) void afterLayout(toBar);
	});
	// opened from the project tree: the setup asked for, with what differs shown before the draft takes it
	const asked = $derived(app.projectTests?.wanted?.module === module ? app.projectTests.wanted : null);
	$effect(() => {
		if (!asked || files.openBlocked) return;
		untrack(() => {
			const from = app.projectTests.take(module);
			if (from) void openAsked(from.name, from.test);
		});
	});
	/** The test the setup being reviewed is of: the screen is on it once the draft has taken it. */
	let pendingTest: string | null = null;
	/** A setup that is a test's own opens that test with it, from the list as from the tree. */
	const testOf = (name: string) => app.projectTests?.all.find((t) => t.setup === name)?.id ?? null;
	async function openSaved(name: string, test = testOf(name)) {
		pendingTest = test;
		const taken = await files.openSaved(name);
		if (taken) app.projectTests?.opened(module, test);
		return taken;
	}
	function confirmPending() {
		if (files.confirm()) app.projectTests?.opened(module, pendingTest);
	}
	async function openAsked(name: string, test: string | null) {
		open = null;
		if (!(await files.cancel())) return;
		if (!(await openSaved(name, test)) && files.pending) await afterLayout(toBar);
		await settle();
	}
	const inProject = $derived(app.projectTests && app.project.summary ? app.projectTests.line(module) : null);
	const setupTold = $derived(app.projectTests?.setupTold[module] ?? null);
	$effect(() => files.host.awaitSeed?.(wanted ? `The seed of "${wanted}" is awaited. Take it, or cancel it, before a run.` : files.awaiting));
	const seat = $derived(app.acquire.session?.controller ?? null);
	const canClaim = $derived(app.acquire.connected && !app.acquire.isController && !seat?.present);

	// Simulate: the specification flagged on the project tree seeds this screen once for each
	// flagging, its protective numbers taken as it gives them (a simulation has nothing to protect)
	$effect(() => {
		const name = simulation.flags.specification;
		const flagging = `${simulation.stamp}:${name}`;
		// the table is applied first: a setup is seeded into the channels it will run on
		const applied = !!simulation.report.table && !simulation.report.busy;
		if (!app.config.embed || !name || !applied || !files.seedable || !app.project.summary || simulation.seeded[module] === flagging) return;
		simulation.seeded[module] = flagging;
		untrack(() => void seedFlagged(name));
	});
	async function seedFlagged(name: string) {
		if (!(await files.chooseSeed(name))) return;
		const p = files.seedPending;
		if (!p) return;
		for (const n of p.answer.protective) p.typed[n.path] = typedForm(n.value);
		await files.takeSeed();
	}

	const saveWhy = $derived(files.saveBlocked);
	const openWhy = $derived(files.openBlocked);
	const pending = $derived(files.pending);
	const stateMark = $derived(standingMark(origin.origin));
	const service = $derived(files.serviceWords);
	const seedPending = $derived(files.seedPending);
	const untyped = $derived(files.untyped);
	const tablePending = $derived(files.tablePending);
	const offered = $derived(files.seedList);
</script>

{#snippet blocked(why: string)}
	<p class="aq-small" role="status">{why}</p>
	{#if canClaim}<button class="btn sm" data-testid="setup-claim" onclick={() => app.acquire.claim()} disabled={app.acquire.busy === 'Take Control'}>Take Control</button>{/if}
{/snippet}

{#snippet offers(title: string, list: SeedOffer[])}
	{#if list.length}
		<h4>{title}</h4>
		<ul>
			{#each list as o (o.name)}
				<li>
					<button class="btn link name" data-testid="setup-seed-item" disabled={files.busy !== null} onclick={() => pick(o.name, seedOptions(o.name, o.channels, o.tones))}>{o.name}</button>
					<span class="aq-small">{#if o.issued?.superseded_by}<strong class="mark">Superseded</strong> {/if}{offerLine(o, true).text}</span>
					{#if by && new Set(o.channels).size > 1}
						<label class="aq-small">{by === 'record' ? 'Record' : 'Channel'}
							<select class="field" data-testid="setup-seed-at" value={readAt[o.name] ?? o.channels[0]} onchange={(e) => (readAt = { ...readAt, [o.name]: (e.currentTarget as HTMLSelectElement).value })}>
								{#each new Set(o.channels) as ch, i (i)}<option value={ch}>{ch}</option>{/each}
							</select>
						</label>
					{/if}
				</li>
			{/each}
		</ul>
	{/if}
{/snippet}

<section class="aq-panel sfb" bind:this={bar} aria-label="Setup file" data-testid="setup-file-{module}">
	{#if inProject}<p class="in-project" data-testid="setup-in-project">{inProject}</p>{/if}
	{#if setupTold}<p class="aq-small" role="status" data-testid="setup-not-kept">{setupTold.text}</p>{/if}
	{#if asked && openWhy}
		<div class="form" data-testid="setup-asked">
			<p>"{asked.name}" opens here as soon as this setup can take it. <button class="btn sm" data-testid="setup-asked-cancel" onclick={() => app.projectTests.take(module)}>Cancel</button></p>
			{@render blocked(openWhy)}
		</div>
	{/if}
	<div class="line">
		<span class="origin" data-testid="setup-origin" data-kind={origin.origin.kind} data-edited={origin.edited}>{#if stateMark}<strong class="mark" data-testid="setup-origin-mark">{stateMark}</strong> {/if}{files.originWords}</span>
		<button class="btn" data-testid="setup-save" aria-expanded={open === 'save'} aria-disabled={!!saveWhy} title={saveWhy ?? 'Save this setup into the open project'} onclick={() => show('save')}>Save Setup</button>
		<button class="btn" data-testid="setup-open" aria-expanded={open === 'setup'} aria-disabled={!!openWhy} title={openWhy ?? 'Open a setup saved in the project'} onclick={() => show('setup')}>Open Setup</button>
		<button class="btn" data-testid="setup-open-run" aria-expanded={open === 'run'} aria-disabled={!!openWhy} title={openWhy ?? "Open the setup a run in the project ran with"} onclick={() => show('run')}>Open Setup From Run</button>
		{#if files.seedable}
			<button class="btn" data-testid="setup-seed" aria-expanded={open === 'seed'} aria-disabled={!!openWhy} title={openWhy ?? 'Fill part of this setup from an object in the project'} onclick={() => show('seed')}>Seed From Project</button>
		{/if}
	</div>

	<!-- while one is asked about, the list it was picked from is not in its way -->
	{#if open === 'seed' && !tablePending && !seedPending && !files.reading}
		<div class="form" data-testid="setup-seed-list">
			{#if openWhy}
				{#if wanted}<p>The seed of "{wanted}" is read as soon as this setup can take it. <button class="btn sm" data-testid="setup-seed-stop" onclick={stopWaiting}>Cancel</button></p>{/if}
				{@render blocked(openWhy)}
			{:else if files.seedOffers === null}
				<WaitLine what="Reading what the project holds" onstop={() => (open = null)} />
			{:else}
				{#if !offered.issued.length && !offered.others.length}<p class="aq-small">The project holds no object that can fill this setup.</p>{/if}
				{@render offers('Issued Specifications', offered.issued)}
				{@render offers(offered.issued.length ? 'Other Objects That Fit, Not Issued' : 'Objects That Fit', offered.others)}
				{#if offered.not.length}
					<details class="nothere" open={!offered.issued.length && !offered.others.length} data-testid="setup-seed-not">
						<summary>Not for This Test ({offered.not.length})</summary>
						<ul>
							{#each offered.not as n (n.name)}
								<li>
									<strong class="name">{n.name}</strong>
									<span class="aq-small">{n.why}.</span>
									{#each n.modules as m (m)}
										{@const why = app.testFrom.whyNot(m)}
										<button class="btn sm" data-testid="setup-seed-elsewhere" aria-disabled={!!why} title={why ?? `Open ${MODULE_TITLES[m]} with this specification ready to take`} onclick={() => app.testFrom.open(n.name, m)}>Open {MODULE_TITLES[m]} With This</button>
									{/each}
								</li>
							{/each}
						</ul>
					</details>
				{/if}
			{/if}
		</div>
	{/if}

	{#if open === 'save'}
		<div class="form" data-testid="setup-save-form">
			{#if saveWhy}
				<p class="aq-small" role="status">{saveWhy}</p>
			{:else}
				<label>Name <input class="field" size="44" data-testid="setup-save-name" bind:value={files.saveName} /></label>
				<label class="notes">Notes <textarea class="field" rows="2" data-testid="setup-save-notes" bind:value={files.saveNotes}></textarea></label>
				{#if files.replacing}
					<p class="aq-small" role="alert">The project already holds a setup named "{files.replacing}".</p>
					<button class="btn primary" data-testid="setup-save-replace" onclick={() => files.save(true)}>Replace It</button>
					<button class="btn" onclick={() => files.cancel()}>Cancel</button>
				{:else}
					<button class="btn primary" data-testid="setup-save-go" disabled={files.busy !== null} onclick={() => files.save()}>Save Into the Project</button>
				{/if}
			{/if}
		</div>
	{/if}

	{#if open === 'setup' || open === 'run'}
		<div class="form" data-testid="setup-open-list">
			{#if openWhy}
				{@render blocked(openWhy)}
			{:else if open === 'setup'}
				{#if files.setups.length === 0}<p class="aq-small">The project holds no saved setup.</p>{/if}
				<ul>
					{#each files.setups as s (s.name)}
						<li>
							<button class="btn link name" data-testid="setup-open-item" disabled={files.busy !== null} onclick={() => openSaved(s.name)}>{s.name}</button>
							<span class="aq-small">{savedWords(s, module)}</span>
						</li>
					{/each}
				</ul>
			{:else}
				{#if files.runs.length === 0}<p class="aq-small">The project holds no run with a setup. Open a run's folder or its project to bring one in.</p>{/if}
				<ul>
					{#each files.runs as r (r.name)}
						<li>
							<button class="btn link name" data-testid="setup-open-run-item" disabled={files.busy !== null} onclick={() => ((pendingTest = null), files.openRun(r.name))}>Run {r.run_id || r.run_uid}</button>
							<span class="aq-small">{r.title || r.name}, {r.module === module ? (r.outcome || 'did not end cleanly') : `a ${r.module} run`}{r.source ? `, ${r.source}` : ''}</span>
						</li>
					{/each}
				</ul>
			{/if}
		</div>
	{/if}

	{#if files.refused}
		<p class="msg refused" role="alert" data-testid="setup-refused"><strong>{open === 'seed' ? 'Not seeded.' : 'Not opened.'}</strong> {files.refused}</p>
	{/if}

	{#if pending}
		<div class="msg pending" role="alert" tabindex="-1" data-testid="setup-pending">
			<p><strong>Check before opening "{pending.name}".</strong> Nothing has changed yet.</p>
			{#if pending.vetting.table.length}
				<p>It was made with a different channel table:</p>
				<ul data-testid="setup-pending-table">
					{#each pending.vetting.table.slice(0, SHOWN) as line, i (i)}<li>{line}</li>{/each}
					{#if pending.vetting.table.length > SHOWN}<li>and {pending.vetting.table.length - SHOWN} more channels</li>{/if}
				</ul>
			{/if}
			{#if pending.vetting.config.length}
				<p>This screen cannot hold it exactly:</p>
				<ul data-testid="setup-pending-config">
					{#each pending.vetting.config.slice(0, SHOWN) as line, i (i)}<li>{line}</li>{/each}
					{#if pending.vetting.config.length > SHOWN}<li>and {pending.vetting.config.length - SHOWN} more</li>{/if}
				</ul>
			{/if}
			<div class="actions">
				<button class="btn primary" data-testid="setup-pending-open" onclick={confirmPending}>Open Into the Draft Anyway</button>
				<button class="btn" data-testid="setup-pending-cancel" onclick={() => files.cancel()}>Cancel</button>
			</div>
		</div>
	{/if}

	{#if files.reading}<WaitLine what={`Reading "${files.reading}"`} onstop={stopWaiting} />{/if}

	{#if tablePending || seedPending}
		<SeedPanel table={tablePending} seed={seedPending} held={files.tableHeld} {untyped} busy={files.busy !== null} onapply={applyTable} ontake={take} oncancel={putAway} onlines={(name, options) => pick(name, options)} />
	{/if}

	{#if files.said}
		<p class="msg {files.said.tone}" role="status" data-testid="setup-note">{files.said.text}</p>
	{/if}

	{#if service.length}
		<div class="msg refused" role="alert" data-testid="setup-service-words">
			<p><strong>The control service refuses this setup as it stands:</strong></p>
			<ul>{#each service as line, i (i)}<li>{line}</li>{/each}</ul>
		</div>
	{/if}
</section>

<style>
	.sfb {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.in-project {
		font-size: var(--text-md);
		font-weight: 600;
	}
	.line {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.origin {
		margin-right: auto;
		font-weight: 600;
	}
	.form {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		gap: 8px;
	}
	.mark {
		margin-right: var(--sp-1, 4px);
		padding: 0 5px;
		border: 1px solid currentColor;
		border-radius: var(--radius-sm, 4px);
	}
	.form ul,
	.msg ul {
		margin: 0;
		padding-left: 18px;
	}
	.form ul {
		list-style: none;
		padding-left: 0;
		width: 100%;
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	/* the whole name of an object, on as many lines as it takes: two may differ in their last words */
	.name {
		max-width: 100%;
		height: auto;
		white-space: normal;
		text-align: left;
		overflow-wrap: anywhere;
	}
	.form h4 {
		width: 100%;
		margin: 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}
	.nothere {
		width: 100%;
	}
	.nothere summary {
		cursor: pointer;
		font-size: var(--text-xs);
	}
	.nothere li {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 3px;
		margin-top: 6px;
	}
	.form label {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.form .notes {
		flex: 1 1 240px;
	}
	.msg {
		overflow-wrap: anywhere;
		margin: 0;
		padding: 6px 8px;
		border-left: 3px solid var(--line-3);
	}
	.msg.pending {
		scroll-margin-top: var(--sp-4);
		padding-bottom: 0;
	}
	.msg.pending:focus {
		outline: none;
	}
	/* what answers it stays on the edge of what scrolls round it while it is read */
	.actions {
		position: sticky;
		bottom: calc(-1 * var(--foot, 0px));
		z-index: 1;
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin: 6px -8px 0;
		padding: 8px;
		background: var(--bg-1);
		border-top: 1px solid var(--line-3);
	}
	.msg p {
		margin: 0 0 4px;
	}
	.msg.refused,
	.msg.pending,
	.msg.warn {
		border-left-style: double;
		border-left-width: 4px;
	}
</style>
