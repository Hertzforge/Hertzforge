<script lang="ts">
	/**
	 * The check of a stored model: what the run waits for, and the reading of every check taken.
	 * The verdict, the reading, the gates and what the change looks like are the service's, and so is
	 * whether the run holds for a person: on a change it does, whatever the setup is, until the
	 * operator goes on with a reason or stops it.
	 */
	import { formatNumber } from '$lib/viz/format';
	import OverrideDialog from '../OverrideDialog.svelte';
	import ModelMark from './ModelMark.svelte';
	import { HOLD_WORDS, MODE_WORDS, SETUP_WORDS, VERDICT_WORDS, burstsWords, change, extentWords, gateWords, gaugeReadingWords, lastCheck, ledgerProblemWords, modelName, onlyEarlierHold, openHoldWords, otherReadings, refreshWords, seconds, sentence, signed, sortingWords, worstGauge } from './model';
	import { MODEL_VERBS, type StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
	}
	let { model }: Props = $props();

	const s = $derived(model.status);
	const m = $derived(model.model);
	const c = $derived(lastCheck(m));
	const r = $derived(c?.reading ?? null);
	const holding = $derived(model.holding);
	const playing = $derived(model.playing);
	/** The bursts are spent without a verdict: the run may still identify as it always does. */
	const spent = $derived(holding && m?.waiting === 'identify');
	const blocked = $derived(spent || (holding && m?.waiting === 'acknowledge'));
	const earlierOnly = $derived(onlyEarlierHold(m));
	const open = $derived(m?.history.open_hold ?? null);
	const problem = $derived(m?.history.problem ?? null);
	const noLedger = $derived(!!m?.hold?.because.includes('ledger_unusable'));
	const why = $derived(model.checkWhy);
	const ackWhy = $derived(model.acknowledgeWhy);
	const worst = $derived(c ? worstGauge(c) : null);
	const own = $derived(m?.history.last_own ?? null);
	const verdict = $derived(c ? VERDICT_WORDS[c.verdict] : null);
	const gate = $derived(c ? gateWords(c) : null);
	const extent = $derived(extentWords(c?.extent ?? null));
	const earlier = $derived((m?.checks ?? []).slice(0, -1).reverse());
	const time = (unix: number) => new Date(unix * 1000).toLocaleTimeString();
	let ackOpen = $state(false);
	const ACK_VERBS: string[] = [MODEL_VERBS.acknowledge, MODEL_VERBS.identify];
	const CHECK_VERBS: string[] = [MODEL_VERBS.check, MODEL_VERBS.recent];
	const refusal = $derived(model.host.refusal);
	const recentWhy = $derived(model.host.takesRecent ? model.recentWhy : null);
	const refreshed = $derived(refreshWords(m?.refresh));
	const others = $derived(c ? otherReadings(c) : []);
	const drives = $derived(model.host.drives.length === 1 ? 'low-level random noise on the drive' : 'independent low-level random noise on every drive');
	const burst = $derived(m?.time ? seconds(m.time.check_burst_s).toLowerCase() : 'about 40 s');
	const differs = $derived(`The response differs from the stored model by ${r ? change(r.worst_third_octave.value) : '-'} in its worst third-octave band${worst?.worst ? ` and by ${change(worst.worst.value)} at its worst gauge, channel ${worst.channel}` : ''}, against an upper gate of ${c ? formatNumber(c.gates.changed_above) : '-'}.`);
	const ack = $derived(
		spent
			? { title: 'Let the Run Identify Instead', lead: 'No check burst is left, and none could be judged. The run then identifies as it always does, and the model is only compared with what it finds.' }
			: earlierOnly && noLedger
				? { title: 'Go On With a New Ledger', lead: `${m?.hold?.message ?? ''} ${differs}` }
			: earlierOnly
				? { title: 'Go On After an Earlier Hold', lead: `${open ? openHoldWords(open) : ''} ${differs}` }
				: { title: 'Go On With a Changed Response', lead: differs }
	);
</script>

{#if m}
	<section class="aq-panel check" class:blocked aria-labelledby="mk-title" data-testid="model-check" data-verdict={c?.verdict ?? ''} data-waiting={m.waiting ?? ''}>
		<div class="aq-head">
			<h2 id="mk-title">Stored Model</h2>
			<span class="aq-sub">{modelName(m)}</span>
			<span class="aq-spacer"></span>
			{#if verdict}<span data-testid="model-verdict"><ModelMark mark={verdict.mark} word={verdict.word} /></span>{/if}
		</div>

		<div aria-live="polite">
			{#if playing}
				<p class="aq-small" data-testid="model-check-playing">The check is playing: {drives}, for {burst}. The reading appears here when it is over. Stop and Abort are in the run bar.</p>
			{:else if holding && !blocked && !c}
				<p class="aq-small">The run holds with nothing driven. The check plays {drives} for {burst} and compares the response with the model.</p>
			{:else if !c && m.mode === 'compare'}
				<p class="aq-small">In Compare the run identifies as it always does. How that differs from the model appears here afterwards.</p>
			{:else if !c}
				<p class="aq-small">The run holds for the check before anything is driven.</p>
			{/if}
			{#if c && !playing}<p class="aq-small message" data-testid="model-message">{c.message}</p>{/if}
		</div>
		{#if open && !m.acknowledged && m.mode !== 'compare'}
			<p class="aq-notice warn aq-small" data-testid="model-open-hold"><ModelMark mark="fail" word="Open Hold" /> <span>{openHoldWords(open)}</span></p>
		{/if}

		{#if problem && !m.acknowledged && m.mode !== 'compare'}
			<p class="aq-notice warn aq-small" data-testid="model-ledger-problem"><ModelMark mark="fail" word="Ledger Not Usable" /> <span>{ledgerProblemWords(problem)}</span></p>
		{/if}
		{#if m.hold && m.hold.recorded === false}
			<p class="aq-notice warn aq-small" role="alert" data-testid="model-not-recorded"><ModelMark mark="fail" word="Hold Not Recorded" /> <span>{noLedger ? "The model's ledger cannot take this hold. A person's acknowledgment starts a new one." : "The hold could not be written to the model's ledger. Nothing starts from this model until it can be, and going on tries again."}</span></p>
		{/if}

		{#if c && !playing}
			{#if r}
				<table class="aq-table reading" data-testid="model-reading">
					<thead><tr><th>Reading</th><th class="num">Difference</th><th>Against the Gates</th></tr></thead>
					<tbody>
						<tr class="judged" data-testid="model-worst">
							<td>{c.against_refresh ? 'Against the measurement, worst' : 'Worst'} third-octave band, at {formatNumber(r.worst_third_octave.center_hz)} Hz</td>
							<td class="num">{change(r.worst_third_octave.value)}</td>
							<td>{gate ?? 'Not judged'}</td>
						</tr>
						{#if worst?.worst}
							{@const w = gaugeReadingWords(worst, c.gates)}
							<tr class="judged" data-testid="model-worst-gauge">
								<td>Worst gauge by itself, channel {worst.channel} ({worst.label}), at {formatNumber(worst.worst.center_hz)} Hz</td>
								<td class="num">{change(worst.worst.value)}</td>
								<td><ModelMark mark={w.mark} word={w.word} /></td>
							</tr>
						{/if}
						{#each others as x (x.id)}
							<tr class="judged" data-testid="model-against-{x.id}" data-verdict={x.verdict}>
								<td>{x.label}{x.center_hz !== null ? `, at ${formatNumber(x.center_hz)} Hz` : ''}</td>
								<td class="num">{x.value === null ? '-' : change(x.value)}</td>
								<td><ModelMark mark={VERDICT_WORDS[x.verdict].mark} word={VERDICT_WORDS[x.verdict].word} /></td>
							</tr>
						{/each}
						<tr data-testid="model-median"><td>Median over the whole band</td><td class="num">{change(r.whole_band_median)}</td><td>Shown</td></tr>
						<tr data-testid="model-significant"><td>Lines changed by more than noise</td><td class="num">{Math.round(r.significant_line_fraction * 100)}%</td><td>Shown</td></tr>
					</tbody>
				</table>
				<p class="help" data-testid="model-gates">
					0.05 is five percent of the response. The larger of the first two decides: Current under {formatNumber(c.gates.current_below)}, Changed over {formatNumber(c.gates.changed_above)}, Drifted between. {c.gates.basis === 'repeat' ? "The gates come from the model's own repeated survey." : 'These are the usual gates; the model has no repeated survey to set its own.'}{c.worst_band_noise !== null ? ` Noise alone could make ${change(c.worst_band_noise)} of the worst band.` : ''} {c.lines.compared} of {c.lines.band} lines compared.
				</p>

				{#if c.gauges.length}
					<details open={c.gauges.some((g) => g.changed || g.judged < 0.5)}>
						<summary>Each Gauge by Itself</summary>
						<table class="aq-table" data-testid="model-gauges">
							<thead><tr><th>Gauge</th><th class="num">Worst Band, Hz</th><th class="num">Difference</th><th>Reads</th></tr></thead>
							<tbody>
								{#each c.gauges as g (g.channel)}
									{@const w = gaugeReadingWords(g, c.gates)}
									<tr data-channel={g.channel}><td>{g.channel}, {g.label}</td><td class="num">{g.worst ? formatNumber(g.worst.center_hz) : '-'}</td><td class="num">{g.worst ? change(g.worst.value) : '-'}</td><td><ModelMark mark={w.mark} word={w.word} /></td></tr>
								{/each}
							</tbody>
						</table>
					</details>
				{/if}

				<h3>Resonances</h3>
				{#if r.resonance_shifts.length || r.resonances_appeared.length || r.resonances_gone.length}
					<table class="aq-table" data-testid="model-resonances">
						<thead><tr><th>Resonance</th><th class="num">Model, Hz</th><th class="num">Now, Hz</th><th class="num">Shift</th><th class="num">Bandwidths</th><th class="num">Peak</th><th>Reads as</th></tr></thead>
						<tbody>
							{#each r.resonance_shifts as x (x.mode)}
								<tr>
									<td>{x.mode}</td>
									<td class="num">{formatNumber(x.f_before_hz, 5)}</td>
									<td class="num">{formatNumber(x.f_after_hz, 5)}</td>
									<td class="num">{signed(x.shift_percent, 2)}%</td>
									<td class="num">{signed(x.shift_bandwidths, 2)}</td>
									<td class="num">{x.peak_change_db === undefined ? '-' : `${signed(x.peak_change_db, 1)} dB`}</td>
									<td>{x.moved === undefined ? '-' : x.moved ? 'Moved' : "Within the fit's scatter"}</td>
								</tr>
							{/each}
							{#each r.resonances_appeared as x, i (i)}
								<tr><td>New</td><td class="num">-</td><td class="num">{formatNumber(x.f_hz, 5)}</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td>Appeared</td></tr>
							{/each}
							{#each r.resonances_gone as x, i (i)}
								<tr><td>{x.mode ?? 'Not numbered'}</td><td class="num">{formatNumber(x.f_hz, 5)}</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td>Gone</td></tr>
							{/each}
						</tbody>
					</table>
				{:else}
					<p class="aq-muted aq-small" data-testid="model-resonances">The check lists no resonances.</p>
				{/if}
			{/if}

			{#if c.sorting.length || extent}
				<h3>What the Change Looks Like</h3>
				<ul class="aq-small" data-testid="model-sorting">
					{#each c.sorting as x, i (i)}<li>{sentence(sortingWords(x))}</li>{/each}
					{#if extent}<li>{extent}</li>{/if}
				</ul>
			{/if}

			<dl class="facts aq-small">
				<div><dt>Taken</dt><dd>{c.kind === 'after_test' ? 'After the run' : 'Before the test'}, {time(c.at_unix)}{c.repeat ? ', the second burst' : ''}</dd></div>
				<div><dt>Setup</dt><dd>{SETUP_WORDS[c.setup].word}</dd></div>
				{#if c.would_read}
					<div><dt>On the model's own setup it would read</dt><dd data-testid="model-would-read" data-verdict={c.would_read}><ModelMark mark={VERDICT_WORDS[c.would_read].mark} word={VERDICT_WORDS[c.would_read].word} /></dd></div>
				{/if}
				<div><dt>Exposure</dt><dd class="num">{formatNumber(c.exposure.seconds, 3)} s{c.overall_db !== null ? ` at ${signed(c.overall_db, 1)} dB from the reference` : ''}</dd></div>
				{#if c.relied_on}<div><dt>Taken from</dt><dd data-testid="model-relied-on">The check after the last test, ledger entry {c.relied_on.seq}, {time(c.relied_on.at_unix)}. No burst was played.</dd></div>{/if}
				{#if c.renewed}<div><dt>Refresh kept</dt><dd class="mono path" data-testid="model-renewed">{c.renewed.path}</dd></div>{/if}
				<div><dt>Ledger entry</dt><dd class="num">{c.ledger_seq ?? 'Not written'}</dd></div>
			</dl>
			{#if c.exposure.response_rms.length}
				<details>
					<summary>Response During the Check</summary>
					<table class="aq-table" data-testid="model-exposure">
						<thead><tr><th>Gauge</th><th class="num">Response</th></tr></thead>
						<tbody>
							{#each c.exposure.response_rms as g (g.channel)}<tr><td>{g.label}</td><td class="num">{g.rms === null ? '-' : `${formatNumber(g.rms, 3)} ${g.unit} rms`}</td></tr>{/each}
						</tbody>
					</table>
				</details>
			{/if}
			{#if earlier.length}
				<h3>Earlier in This Run</h3>
				<ul class="earlier aq-small" data-testid="model-earlier">
					{#each earlier as x, i (i)}
						<li><ModelMark mark={VERDICT_WORDS[x.verdict].mark} word={VERDICT_WORDS[x.verdict].word} /> <span>{time(x.at_unix)}{x.reading ? `, worst band ${change(x.reading.worst_third_octave.value)}` : ''}</span></li>
					{/each}
				</ul>
			{/if}
		{/if}

		<dl class="facts aq-small">
			{#if m.mode !== 'compare'}<div><dt>Check bursts</dt><dd class="num" data-testid="model-bursts" data-left={m.bursts.left}>{burstsWords(m.bursts)}</dd></div>{/if}
			<div>
				<dt>Last verdict before this run</dt>
				<dd data-testid="model-history" data-verdict={own?.verdict ?? ''}>{#if own}<ModelMark mark={VERDICT_WORDS[own.verdict].mark} word={VERDICT_WORDS[own.verdict].word} />{:else}{problem ? 'Not known' : 'Not checked before on its own unit and setup'}{/if}</dd>
			</div>
		</dl>

		{#if refreshed && m.mode !== 'compare'}<p class="aq-small" data-testid="model-check-refresh">{refreshed}</p>{/if}
		{#if m.mode_in_force !== m.mode}
			<p class="aq-small" data-testid="model-mode-changed">The run is in {MODE_WORDS[m.mode_in_force].label}, not {MODE_WORDS[m.mode].label}. {m.mode_reason ? sentence(m.mode_reason) : ''}</p>
		{/if}
		{#if m.acknowledged}
			<p class="aq-small" data-testid="model-acknowledged">Acknowledged: "{m.acknowledged.reason}" ({m.acknowledged.by}).</p>
		{/if}

		{#if spent}
			<p class="aq-notice warn aq-small" role="alert" data-testid="model-spent"><strong data-testid="model-hold">No check burst is left: {(m.hold?.because ?? []).map((b) => HOLD_WORDS[b]).join('; ')}.</strong> With a person's reason the run identifies as it always does, and the model is only compared with what it finds. Or stop the run and find out why the check gives no verdict.</p>
		{:else if blocked}
			<p class="aq-notice warn aq-small" role="alert" data-testid="model-blocked"><strong data-testid="model-hold">The run is blocked: {(m.hold?.because ?? []).map((b) => HOLD_WORDS[b]).join('; ')}.</strong> Look at the article, its fixture and the gauges first. To go on anyway takes a person's reason, and the run then keeps the setup's own schedule.</p>
		{/if}
		{#if holding}
			<div class="aq-actions">
				<button class="btn" class:primary={!blocked} disabled={why !== null} title={why ?? undefined} onclick={() => model.check()} data-testid="model-check-go">{c ? 'Check Again' : 'Run the Check'}</button>
				{#if blocked}
					<button class="btn" disabled={ackWhy !== null} title={ackWhy ?? undefined} onclick={() => (ackOpen = true)} data-testid="model-acknowledge">{spent ? 'Identify Instead' : earlierOnly && noLedger ? 'Go On With a New Ledger' : earlierOnly ? 'Acknowledge the Earlier Hold' : 'Acknowledge the Change'}</button>
				{/if}
				{#if model.host.takesRecent && !blocked && !c}
					<button class="btn" disabled={model.recentWhy !== null} title={model.recentWhy ?? 'The check made at the end of the last test stands for this one: no burst is played.'} onclick={() => model.useLastCheck()} data-testid="model-check-recent">Use the Last Check</button>
				{/if}
				{#if why ?? (c ? null : recentWhy)}<span class="aq-small" data-testid="model-check-why">{why ?? recentWhy}</span>{/if}
			</div>
			{#if refusal && CHECK_VERBS.includes(refusal.verb)}
				<p class="aq-notice warn aq-small" role="alert" data-testid="model-check-refusal"><span><strong>{refusal.title}.</strong> {refusal.message}</span></p>
			{/if}
		{/if}
		<p class="help">The check compares responses at a low level. It does not say that the article is undamaged, and it cannot see what shows only at a higher level.</p>
	</section>
{/if}

<OverrideDialog
	acq={model.host.acq}
	bind:open={ackOpen}
	variant={{
		title: ack.title,
		lead: ack.lead,
		verb: 'Going on',
		confirm: 'Go On With This Reason',
		send: (text) => model.acknowledge(text),
		refusal: refusal && ACK_VERBS.includes(refusal.verb) ? `${refusal.title}: ${refusal.message}` : null,
		busy: model.host.busy !== null
	}}
/>

<style>
	.check {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	.check.blocked {
		border: 2px solid var(--amber-2);
	}

	.check p,
	.check ul {
		margin: 0;
	}

	.check ul {
		padding-left: 18px;
	}

	.check .earlier {
		padding: 0;
		list-style: none;
	}

	.message {
		font-weight: var(--weight-medium);
	}

	h3 {
		margin: var(--sp-2) 0 0;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.judged td {
		font-weight: var(--weight-strong);
	}

	.help {
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.facts {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-1) var(--sp-5);
		margin: 0;
	}

	.facts dt {
		font-size: var(--text-2xs);
		color: var(--text-3);
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}

	.facts dd {
		margin: 0;
	}

	.path {
		overflow-wrap: anywhere;
	}

	summary {
		font-size: var(--text-sm);
		color: var(--text-2);
		cursor: pointer;
	}
</style>
