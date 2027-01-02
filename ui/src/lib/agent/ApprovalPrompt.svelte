<script lang="ts">
	/**
	 * An agent's request to start a run or a series, for a person to answer: each run's module, its
	 * setup's digest and its pre-run checks, the agent's note and the questions asked so far; then
	 * Approve, Decline or Ask Why. Approval waits for Gate 2, a person's word that the setup is
	 * ready, which this prompt also gives. Nothing starts without a person.
	 */
	import type { AgentSeatState, SeatRequest } from '$lib/protocol/types';
	import AgentGate from './AgentGate.svelte';
	import { actRows, asksWords, checkLines, fieldWords, moduleTitle, valueWords } from './feed.svelte';

	interface Props {
		seat: AgentSeatState | null | undefined;
		request: SeatRequest;
		setupReady: boolean;
		connected: boolean;
		busy: boolean;
		/** The service's refusal of the last answer, in words, or null. */
		refusal: string | null;
		onapprove: (id: string) => void;
		ondecline: (id: string, reason: string) => void;
		onwhy: (id: string, question: string) => void;
		onsetupready: (ready: boolean) => void;
	}
	let { seat, request, setupReady, connected, busy, refusal, onapprove, ondecline, onwhy, onsetupready }: Props = $props();

	let asking = $state(false);
	let question = $state('');
	let declining = $state(false);
	let reason = $state('');

	const pending = $derived(request.state === 'pending');
	const table = $derived(request.table ?? null);
	const act = $derived(request.act ?? null);
	/** A table alone or a proposed act starts nothing, so it does not wait for the setup to be ready. */
	const alone = $derived(request.kind === 'table' || request.kind === 'act');
	const done = $derived(act ? 'Carry this out now, as your own act.' : 'Put this table in place. It starts nothing.');
	const tableWarnings = $derived(table ? checkLines({ warnings: table.warnings }) : []);
	const approveLabel = $derived(request.kind === 'table' ? 'Verify Table' : table ? 'Verify Table and Approve' : 'Approve');
	const approveWhy = $derived(!connected ? 'The control service is not connected.' : !setupReady && !alone ? 'Approval waits until a person says the setup is ready.' : null);
</script>

<AgentGate {seat}>
	<section class="req" data-agent="approval" data-request={request.id} aria-labelledby="req-{request.id}">
		<header class="top">
			<svg viewBox="0 0 12 12" width="13" height="13" aria-hidden="true"><path d="M6 0.8L11.2 6 6 11.2 0.8 6z" fill="currentColor" /></svg>
			<div>
				<h3 id="req-{request.id}">{request.agent} {asksWords(request)}</h3>
				<p class="sub">Request {request.id} · {pending ? 'waiting for a person' : `approved by ${request.approved_by ?? 'a person'}`}</p>
			</div>
		</header>
		{#if request.note}<p class="note">“{request.note}”</p>{/if}

		{#if table}
			<div class="table" data-agent="table">
				<span class="eyebrow">Channel table: {table.changes.length} of {table.rows} row{table.rows === 1 ? '' : 's'} changed</span>
				{#each table.changes as row, i (i)}
					<div class="row-change" data-change={row.change}>
						<b>Channel {row.channel ?? '?'}{row.description ? `, ${row.description}` : ''}</b>
						{#if row.change !== 'changed'}<span class="tag">{row.change === 'added' ? 'Added' : 'Removed'}</span>{/if}
						<table>
							<thead><tr><th scope="col">Setting</th><th scope="col">Now</th><th scope="col">New</th></tr></thead>
							<tbody>
								{#each [...row.fields].sort((a, b) => Number(b.protected) - Number(a.protected)) as f (f.field)}
									<tr class:key={f.protected}>
										<th scope="row">{fieldWords(f.field)}</th>
										<td>{row.change === 'added' ? '' : valueWords(f.before)}</td>
										<td>{row.change === 'removed' ? '' : valueWords(f.after)}</td>
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
				{/each}
				{#if tableWarnings.length}
					<ul class="checks">
						{#each tableWarnings as c, j (j)}
							<li class:warn={c.tone === 'warn'}><span class="verdict">{c.tone === 'warn' ? 'Warning' : 'Info'}</span><span>{c.text}</span></li>
						{/each}
					</ul>
				{/if}
				<p class="hint">Verifying puts this exact table in place. Nothing has to be loaded.</p>
			</div>
		{/if}

		{#if act}
			<div class="table" data-agent="act">
				<div class="row-change">
					<table>
						<thead><tr><th scope="col">Setting</th><th scope="col">Proposed</th></tr></thead>
						<tbody>
							{#each actRows(act.params) as r, i (i)}
								<tr><th scope="row">{r.field}</th><td>{r.value}</td></tr>
							{/each}
						</tbody>
					</table>
				</div>
				{#each act.files as f (f.param)}
					<p class="hint" title="SHA-256: {f.sha256}">File {f.path}, {f.sha256.slice(0, 12)}. It is not used if it changes before you answer.</p>
				{/each}
				<p class="hint">Approving does this at once, as your own act. The agent keeps the seat.</p>
			</div>
		{/if}

		{#if request.runs.length}<ol class="runs">
			{#each request.runs as r, i (i)}
				{@const lines = checkLines(r.checks)}
				<li>
					<div class="run-head">
						<b>{request.runs.length > 1 ? `Run ${i + 1}: ` : ''}{moduleTitle(r.module)}</b>
						{#if r.used}<span class="tag">Used</span>{/if}
						<span class="digest" title="Setup digest (SHA-256): {r.digest}">Setup <code>{r.digest.slice(0, 12)}</code></span>
					</div>
					<span class="eyebrow">Pre-run checks</span>
					{#if lines.length}
						<ul class="checks">
							{#each lines as c, j (j)}
								<li class:warn={c.tone === 'warn'}><span class="verdict">{c.tone === 'warn' ? 'Warning' : 'Info'}</span><span>{c.text}</span></li>
							{/each}
						</ul>
					{:else}
						<p class="none">{r.checks === null || r.checks === undefined ? 'No pre-run checks reported for this setup.' : 'No warnings.'}</p>
					{/if}
				</li>
			{/each}
		</ol>{/if}

		{#if request.questions.length}
			<dl class="qa">
				{#each request.questions as q, i (i)}
					<dt>{q.by} asked: {q.question}</dt>
					<dd>{q.answer ?? 'No answer yet.'}</dd>
				{/each}
			</dl>
		{/if}

		{#if pending}
			{#if !alone}<div class="gate" data-agent="gate-2" data-ready={setupReady}>
				{#if setupReady}
					<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><path d="M2.5 7.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" /></svg>
					<span><b>Setup is ready.</b> A person said so (Gate 2).</span>
				{:else}
					<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="2 2" /></svg>
					<span><b>Setup is not ready.</b> Say so once the fixture, cables and amplifier are set (Gate 2).</span>
					<button class="btn sm" disabled={!connected || busy} onclick={() => onsetupready(true)}>Setup Is Ready</button>
				{/if}
			</div>{/if}

			{#if asking}
				<div class="ask">
					<label class="lbl" for="why-{request.id}">Your question</label>
					<input id="why-{request.id}" class="field" type="text" bind:value={question} placeholder="For example: why the X axis next?" />
					<div class="row">
						<button class="btn ghost sm" onclick={() => (asking = false)}>Cancel</button>
						<button class="btn sm" disabled={!question.trim() || busy || !connected} onclick={() => { onwhy(request.id, question); question = ''; asking = false; }}>Send Question</button>
					</div>
				</div>
			{:else if declining}
				<div class="ask">
					<label class="lbl" for="decline-{request.id}">Reason (optional)</label>
					<input id="decline-{request.id}" class="field" type="text" bind:value={reason} />
					<div class="row">
						<button class="btn ghost sm" onclick={() => (declining = false)}>Cancel</button>
						<button class="btn sm" disabled={busy || !connected} onclick={() => { ondecline(request.id, reason); reason = ''; declining = false; }}>Decline Request</button>
					</div>
				</div>
			{:else}
				<div class="row">
					<button class="btn ghost sm" data-agent="decline" disabled={busy || !connected} onclick={() => (declining = true)}>Decline</button>
					<button class="btn sm" data-agent="ask-why" disabled={busy || !connected} onclick={() => (asking = true)}>Ask Why</button>
					<button class="btn primary sm" data-agent="approve" disabled={busy || approveWhy !== null} title={approveWhy ?? (alone ? done : 'Approve this request. The agent may then start it on exactly this setup.')} onclick={() => onapprove(request.id)}>{approveLabel}</button>
				</div>
				{#if approveWhy}<p class="hint">{approveWhy}</p>{/if}
			{/if}
		{/if}
		{#if refusal}<p class="err" role="alert">{refusal}</p>{/if}
	</section>
</AgentGate>

<style>
	.req {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-3);
		font-size: var(--text-sm);
		background: var(--bg-2);
		border: 1.5px dashed var(--line-3);
		border-radius: var(--radius-lg);
	}

	.top {
		display: flex;
		align-items: flex-start;
		gap: var(--sp-2);
	}

	.top svg {
		margin-top: 3px;
		flex: none;
	}

	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.sub,
	.hint,
	.none {
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.note {
		color: var(--text-2);
	}

	.runs {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.table {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	.row-change table {
		width: 100%;
		margin-top: 3px;
		font-size: var(--text-xs);
		border-collapse: collapse;
	}

	.row-change th,
	.row-change td {
		padding: 2px 6px;
		text-align: left;
		overflow-wrap: anywhere;
		border-bottom: 1px solid var(--line-2);
	}

	.row-change tbody th {
		font-weight: inherit;
		color: var(--text-2);
	}

	.row-change .key th,
	.row-change .key td {
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.run-head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: var(--sp-2);
	}

	.digest {
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.tag {
		padding: 0 6px;
		font-size: var(--text-2xs);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm);
	}

	.checks {
		display: flex;
		flex-direction: column;
		gap: 3px;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.checks li {
		display: flex;
		gap: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.verdict {
		flex: none;
		min-width: 58px;
		padding: 0 6px;
		text-align: center;
		font-weight: var(--weight-strong);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm);
	}

	.warn .verdict {
		color: var(--amber-1);
		border: 1.5px solid currentColor;
	}

	.qa {
		margin: 0;
		font-size: var(--text-xs);
	}

	.qa dt {
		color: var(--text-2);
	}

	.qa dd {
		margin: 0 0 4px var(--sp-3);
		color: var(--text-1);
	}

	.gate {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-2);
		font-size: var(--text-xs);
		background: var(--bg-1);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.ask {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: var(--sp-2);
	}

	.err {
		font-size: var(--text-xs);
		color: var(--amber-1);
	}
</style>
