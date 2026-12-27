<script lang="ts">
	/**
	 * The check of a stored model: what it read and what to do about it, then the evidence. The
	 * verdict, the reading, the gates and what the change looks like are the service's, and so is
	 * whether the run holds for a person: on a change it does, whatever the setup is, until the
	 * operator goes on with a reason or stops it. The most cautious way on comes first.
	 */
	import { tick } from 'svelte';
	import { formatNumber } from '$lib/viz/format';
	import ModelBurst from './ModelBurst.svelte';
	import ModelHolds from './ModelHolds.svelte';
	import ModelMark from './ModelMark.svelte';
	import ModelReason from './ModelReason.svelte';
	import {
		HOLD_WORDS,
		PATTERN_WORDS,
		oneGaugeWords,
		onlyInRegister,
		plainWords,
		rateWords,
		MODE_WORDS,
		VERDICT_WORDS,
		verdictOf,
		answerOf,
		burstsWords,
		change,
		closedWords,
		decidedWords,
		differsWords,
		toJudge,
		extentWords,
		gateValue,
		gateWords,
		gaugeReadingWords,
		hz,
		isAcknowledgment,
		lastReading,
		ledgerProblemWords,
		modelName,
		movedTo,
		onlyEarlierHold,
		openHolds,
		otherReadings,
		playingWords,
		recordedWords,
		refreshWords,
		sentence,
		setupWords,
		signed,
		sortingWords,
		verdictWords,
		when,
		worstGauge,
		endedEarly,
		notCheckedWords
	} from './model';
	import { MODEL_VERBS, type StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
	}
	let { model }: Props = $props();

	const s = $derived(model.status);
	const m = $derived(model.model);
	const over = $derived(s?.state === 'finished');
	const now_ = $derived(m?.playing ?? null);
	const playing = $derived(model.playing || !!now_);
	const holding = $derived(model.holding);
	const c = $derived(lastReading(m));
	const r = $derived(c?.reading ?? null);
	/** The bursts are spent without a verdict: the run may still identify as it always does. */
	const spent = $derived(holding && m?.waiting === 'identify');
	const blocked = $derived(spent || (holding && m?.waiting === 'acknowledge'));
	const because = $derived((m?.hold?.because ?? []).map((b) => HOLD_WORDS[b]).join('; '));
	const earlierOnly = $derived(onlyEarlierHold(m));
	/** The run waited at this reading, and a person has answered since: what the service said then is past. */
	const answered = $derived(!!m?.acknowledged && !!c && m.acknowledged.at_unix >= c.at_unix);
	/** One gauge stands apart and nothing else moved with it. */
	const apart = $derived(!!m?.hold?.because.includes('one_gauge') && !!c && oneGaugeWords(c) === PATTERN_WORDS.one_gauge);
	const early = $derived(endedEarly(m));
	const unread = $derived(notCheckedWords(m));
	const setupFault = $derived(c?.verdict === 'not_judged_setup');
	const holds = $derived(openHolds(m));
	const problem = $derived(m?.history.problem ?? null);
	const why = $derived(model.checkWhy);
	const ackWhy = $derived(model.acknowledgeWhy);
	const worst = $derived(c ? worstGauge(c) : null);
	const own = $derived(m?.history.last_own ?? null);
	const verdict = $derived(c ? verdictOf(c.verdict, m) : null);
	const toLouder = $derived(c && m ? toJudge(c, m.mode) : null);
	const both = $derived(c ? verdictWords(c, m?.refresh?.used) : null);
	const extent = $derived(extentWords(c?.extent ?? null));
	const moved = $derived(r ? movedTo(r) : null);
	const resonances = $derived(!!r && r.resonance_shifts.length + r.resonances_appeared.length + r.resonances_gone.length > 0);
	/** Nothing is said of what a change looks like when none was found. */
	const changed = $derived(!!c && c.verdict !== 'current' && (c.sorting.length > 0 || (!!extent && c.extent?.kind !== 'nowhere')));
	const earlier = $derived((m?.checks ?? []).filter((x) => x !== c && !isAcknowledgment(x)).reverse());
	const unit = $derived(m ? setupWords(m.identity.setup, m.identity.unit, m.identity.not_same_because) : null);
	let ackOpen = $state(false);
	const ACK_VERBS: string[] = [MODEL_VERBS.acknowledge, MODEL_VERBS.identify];
	const CHECK_VERBS: string[] = [MODEL_VERBS.check, MODEL_VERBS.recent];
	const refusal = $derived(model.host.refusal);
	const recentWhy = $derived(model.host.takesRecent ? model.recentWhy : null);
	const refreshed = $derived(refreshWords(m?.refresh, m?.mode_in_force ?? m?.mode));
	const others = $derived(c ? otherReadings(c, m?.refresh?.used) : []);
	const answer = $derived(m ? answerOf(m, model.next) : null);
	const about = $derived.by(() => {
		if (early) return m?.hold?.message ?? because;
		const differs = c ? differsWords(c) : null;
		if (spent || !differs) return sentence(because || 'No check could be judged');
		return `${earlierOnly ? '' : `${sentence(because)} `}${differs}`;
	});
	/** An answer that only allows another check, or lets the run identify, closes no hold. */
	const closes = $derived(answer && !early && !spent ? holds : []);

	// The service says where the burst is now and then; the seconds between are this screen's.
	let clock = $state(performance.now());
	$effect(() => {
		if (!playing) return;
		clock = performance.now();
		const t = setInterval(() => (clock = performance.now()), 500);
		return () => clearInterval(t);
	});
	const left = $derived(now_ ? model.secondsLeft(clock) : 0);

	/** The button pressed goes away with the press, so the focus goes to what took its place. */
	let head = $state<HTMLElement | null>(null);
	// So does Start, when the run comes to its hold: a keyboard goes on from this page. Focus that is somewhere stays there.
	$effect(() => {
		if (holding && (document.activeElement === null || document.activeElement === document.body)) head?.focus();
	});
	async function run(ask: () => Promise<boolean>) {
		if (await ask()) {
			await tick();
			head?.focus();
		}
	}
</script>

{#if m && unit}
	<section class="aq-panel check" class:blocked aria-labelledby="mk-title" data-testid="model-check" data-verdict={playing ? '' : (c?.verdict ?? '')} data-waiting={m.waiting ?? ''}>
		<div class="aq-head">
			<h2 id="mk-title" tabindex="-1" bind:this={head}>{now_?.after ? 'Check After the Run' : 'Check of the Stored Model'}</h2>
			<span class="aq-sub">{modelName(m)}</span>
			<span class="aq-spacer"></span>
			{#if playing}<ModelMark mark="unknown" word="Checking" />{:else if verdict}<span data-testid="model-verdict"><ModelMark mark={verdict.mark} word={verdict.word} /></span>{/if}
		</div>

		<div aria-live="polite">
			{#if playing}
				<div class="now" data-testid="model-check-playing">
					<p class="message">{now_ ? playingWords(now_, left) : 'The check burst is starting.'}</p>
					{#if now_}
						<progress max={now_.seconds + now_.seconds_left} value={now_.seconds + now_.seconds_left - left} aria-label="The check burst"></progress>
						{#if now_.gauges.length}
							<dl class="facts aq-small" data-testid="model-check-gauges">
								{#each now_.gauges as g (g.channel)}<div><dt>{g.channel}, {g.label}</dt><dd class="num">{formatNumber(g.rms, 3)} {g.unit} rms</dd></div>{/each}
							</dl>
						{/if}
					{/if}
					<p class="aq-small">{now_?.after ? 'The test itself is over. ' : ''}The reading appears here when the burst is over. Stop and Abort stay in reach.</p>
				</div>
			{:else if over && !c}
				<p class="aq-small message">The run ended before a check was read.</p>
			{:else if holding && !blocked && !c}
				<p class="aq-small">The run holds with nothing driven. {model.afterCheck} This page then gives way to the plots; the reading stays under Show the Check.</p>
			{:else if !c && m.mode === 'compare'}
				<p class="aq-small">In Compare the run identifies as it always does. How that differs from the model appears here afterwards.</p>
			{:else if !c}
				<p class="aq-small">Nothing is driven until the check has been run.</p>
			{/if}
			{#if c && !playing}
				<p class="message" data-testid="model-message">{over && m.hold ? `The run was stopped at this reading. ${sentence(because)}` : `${answered ? 'Before the reason below was given: ' : ''}${plainWords(c.message)}${onlyInRegister(m)}`}</p>
				{#if both}<p class="aq-small" data-testid="model-both">{both}</p>{/if}
				{#if toLouder}<p class="aq-small" data-testid="model-to-judge">{toLouder}</p>{/if}
			{/if}
		</div>
		{#if over && m.hold}
			<p class="aq-notice warn aq-small" data-testid="model-stays-open"><ModelMark mark="fail" word="The Hold Stays Open" /> <span>The run ended without a person's reason. The next run from a stored model on this setup stops for one after its check.</span></p>
		{/if}

		{#if spent}
			<div class="aq-notice warn aq-small" role="alert" data-testid="model-spent"><p><strong data-testid="model-hold">{m.bursts.left > 0 ? 'Another check burst would read no better' : 'No check burst is left'}: {because}.</strong> Stop the run and find out why the check gives no verdict, or let the run identify as it always does: the model is then only compared with what it finds.</p></div>
		{:else if blocked}
			<div class="aq-notice warn aq-small" role="alert" data-testid="model-blocked"><p><strong data-testid="model-hold">The run is held: {because}.</strong> {early === 'limit_reached' ? 'Look at that gauge, the setup and the limit before another burst.' : early ? 'Check the sensitivity in the channel table first, then the cable and the mounting of that gauge.' : earlierOnly ? 'Find out what the earlier holds were about before this run goes on.' : apart ? 'Look at that gauge first: its cable, its mounting and which way round it is.' : 'Look at the article, its fixture and the gauges first.'} Nothing is driven while the run holds.</p></div>
		{:else if holding && setupFault}
			<p class="aq-notice warn aq-small" data-testid="model-fault"><span>Correct the input or the setup, then check again.</span></p>
		{/if}
		{#if holding && !blocked && m.burst}<ModelBurst burst={m.burst} testid="model-check-burst" />{/if}
		{#if holding}
			<div class="aq-actions" data-testid="model-actions">
				{#if blocked}
					<button class="btn" onclick={() => model.host.stop()} data-testid="model-stop">Stop the Run</button>
					<button class="btn" disabled={ackWhy !== null} title={ackWhy ?? undefined} onclick={() => (ackOpen = true)} data-testid="model-acknowledge">{spent ? 'Identify Instead' : early && m.bursts.left > 0 ? 'Give a Reason to Check Again' : 'Go On With a Reason'}</button>
					{#if ackWhy}<span class="aq-small" data-testid="model-ack-why">{ackWhy}</span>{/if}
				{:else}
					<button class="btn primary" disabled={why !== null} title={why ?? undefined} onclick={() => run(() => model.check())} data-testid="model-check-go">{c ? 'Check Again' : 'Run the Check'}</button>
					{#if model.host.takesRecent && !c}
						<button class="btn" disabled={model.recentWhy !== null} title={model.recentWhy ?? 'The check made at the end of the last test stands for this one: no burst is played.'} onclick={() => run(() => model.useLastCheck())} data-testid="model-check-recent">Use the Last Check</button>
					{/if}
					<button class="btn" onclick={() => model.host.stop()} data-testid="model-stop">Stop the Run</button>
					{#if why ?? (c ? null : recentWhy)}<span class="aq-small" data-testid="model-check-why">{why ?? recentWhy}</span>{/if}
				{/if}
			</div>
			{#if refusal && CHECK_VERBS.includes(refusal.verb)}
				<p class="aq-notice warn aq-small" role="alert" data-testid="model-check-refusal"><span><strong>{refusal.title}.</strong> {[refusal.message, ...refusal.facts].join(' ')}</span></p>
			{/if}
		{/if}
		{#if m.acknowledged}
			<p class="aq-small" data-testid="model-acknowledged">Reason given: "{m.acknowledged.reason}" ({m.acknowledged.by}, {when(m.acknowledged.at_unix)}). {closedWords(m.acknowledged.closes)}{#if m.acknowledged.recorded_in.length}{' '}<span class="path" data-testid="model-acknowledged-in">{recordedWords(m.acknowledged.recorded_in, typeof m.checks.at(-1)?.ledger_seq === 'number')}</span>{/if}</p>
		{/if}
		{#if !m.acknowledged && m.mode !== 'compare'}<ModelHolds {holds} />{/if}

		{#if problem && !m.acknowledged && m.mode !== 'compare'}
			<p class="aq-notice warn aq-small" data-testid="model-ledger-problem"><ModelMark mark="fail" word="Ledger Not Usable" /> <span>{ledgerProblemWords(problem)}</span></p>
		{/if}
		{#if m.hold && m.hold.recorded === false}
			<p class="aq-notice warn aq-small" role="alert" data-testid="model-not-recorded"><ModelMark mark="fail" word="Hold Not Recorded" /> <span>Neither the model's ledger nor the service's register of holds could be written, so nothing starts from any stored model until one of them can. Going on tries again.</span></p>
		{/if}

		{#if c && !playing}
			{#if r}
				{#if changed}
					<h3>What the Change Looks Like</h3>
					<ul class="aq-small" data-testid="model-sorting">
						{#if moved}<li data-testid="model-moved">A resonance moved from {hz(moved.from)} to {hz(moved.to)} Hz: the article or its fixture.</li>{/if}
						{#each c.sorting.filter((x) => !(moved && (x.pattern === 'resonance_appeared' || x.pattern === 'resonance_gone'))) as x, i (i)}<li>{sentence(sortingWords(x, c))}</li>{/each}
						{#if r.resonances_appeared.length && !moved}<li data-testid="model-unmatched">It matches no resonance the model lists: a stored one may have moved there. A model stored from a test lists none.</li>{/if}
						{#if extent}<li>{extent}</li>{/if}
						{#if rateWords(m.identity.differences)}<li data-testid="model-rate">{rateWords(m.identity.differences)}</li>{/if}
					</ul>
				{/if}
				<table class="aq-table reading" data-testid="model-reading">
					<thead><tr><th>Reading</th><th class="num">Difference</th><th>Reads</th></tr></thead>
					<tbody>
						<tr class="judged" data-testid="model-worst">
							<td>{c.against_refresh ? 'Against the measurement, worst' : 'Worst'} third-octave band, at {hz(r.worst_third_octave.center_hz)} Hz</td>
							<td class="num">{change(r.worst_third_octave.value)}</td>
							<td>{gateWords(c) ?? 'Not judged'}</td>
						</tr>
						{#each others as x (x.id)}
							<tr class="judged" data-testid="model-against-{x.id}" data-verdict={x.verdict}>
								<td>{x.label}{x.decided ? `, at ${hz(x.decided.center_hz)} Hz${x.decided.channel === null ? '' : `, channel ${x.decided.channel}`}` : ''}{x.id === 'refresh' && c.against_refresh?.decides ? ' (the run goes by this one)' : ''}</td>
								<td class="num">{x.decided ? change(x.decided.value) : '-'}</td>
								<td><ModelMark mark={verdictOf(x.verdict, m).mark} word={verdictOf(x.verdict, m).word} /></td>
							</tr>
						{/each}
						{#if worst?.worst}
							{@const w = gaugeReadingWords(worst, c.gates, r)}
							<tr class="judged" data-testid="model-worst-gauge">
								<td>Worst gauge by itself, channel {worst.channel} ({worst.label}), at {hz(worst.worst.center_hz)} Hz</td>
								<td class="num">{change(worst.worst.value)}</td>
								<td><ModelMark mark={w.mark} word={w.word} /></td>
							</tr>
						{/if}
						{#each r.bands_not_judged ?? [] as b (b.center_hz)}
							<tr data-testid="model-band-aside" data-center={b.center_hz}>
								<td>Third-octave band at {hz(b.center_hz)} Hz{b.whole ? '' : `, ${(b.gauges ?? []).length > 1 ? 'channels' : 'channel'} ${(b.gauges ?? []).join(', ')} alone`}</td>
								<td class="num">{change(b.value)}</td>
								<td><ModelMark mark="unknown" word="Not judged: noise alone reads {change(b.noise)}{b.modes?.length ? `. Resonance ${b.modes.join(', ')} is in it` : ''}" /></td>
							</tr>
						{/each}
						<tr data-testid="model-median"><td>Median over the whole band</td><td class="num">{change(r.whole_band_median)}</td><td>-</td></tr>
						<tr data-testid="model-significant"><td>Lines changed by more than noise</td><td class="num">{Math.round(r.significant_line_fraction * 100)}%</td><td>-</td></tr>
					</tbody>
				</table>
				<p class="help" data-testid="model-gates">
					A difference is a share of the response. Current under {gateValue(c.gates.current_below)}, Changed over {gateValue(c.gates.changed_above)}, Drifted between. {c.gates.basis === 'repeat' ? "The gates come from the model's own repeated survey." : 'The model has no repeated survey to set gates of its own, so these are the standard ones.'}{c.worst_band_noise !== null ? ` Noise alone could make ${change(c.worst_band_noise)} of the worst band judged.` : ''} {c.lines.compared} of {c.lines.band} lines compared.
				</p>

				{#if c.gauges.length}
					<details open={c.gauges.some((g) => g.changed || g.judged < 0.5)}>
						<summary>Each Gauge by Itself</summary>
						<table class="aq-table" data-testid="model-gauges">
							<thead><tr><th>Gauge</th><th class="num">Worst Band, Hz</th><th class="num">Difference</th><th>Reads</th></tr></thead>
							<tbody>
								{#each c.gauges as g (g.channel)}
									{@const w = gaugeReadingWords(g, c.gates, r)}
									<tr data-channel={g.channel}><td>{g.channel}, {g.label}</td><td class="num">{g.worst ? hz(g.worst.center_hz) : '-'}</td><td class="num">{g.worst ? change(g.worst.value) : '-'}</td><td><ModelMark mark={w.mark} word={w.word} /></td></tr>
								{/each}
							</tbody>
						</table>
					</details>
				{/if}

				{#if unread}<p class="aq-small" data-testid="model-not-checked">{unread}</p>{/if}

				{#if resonances}
					<h3>Resonances</h3>
					<table class="aq-table" data-testid="model-resonances">
						<thead><tr><th>Resonance</th><th class="num">Model, Hz</th><th class="num">Now, Hz</th><th class="num">Shift</th><th class="num">Bandwidths</th><th class="num">Peak</th><th>Reads as</th></tr></thead>
						<tbody>
							{#each r.resonance_shifts as x (x.mode)}
								<tr>
									<td>{x.mode}</td>
									<td class="num">{hz(x.f_before_hz)}</td>
									<td class="num">{hz(x.f_after_hz)}</td>
									<td class="num">{signed(x.shift_percent, 2)}%</td>
									<td class="num">{signed(x.shift_bandwidths, 2)}</td>
									<td class="num">{x.peak_change_db === undefined ? '-' : `${signed(x.peak_change_db, 1)} dB`}</td>
									<td>{x.moved === undefined ? '-' : x.moved ? 'Moved' : "Within the fit's scatter"}</td>
								</tr>
							{/each}
							{#if moved}
								<tr><td>{r.resonances_gone[0].mode ?? '-'}</td><td class="num">{hz(moved.from)}</td><td class="num">{hz(moved.to)}</td><td class="num">{signed((moved.to / moved.from - 1) * 100, 2)}%</td><td class="num">-</td><td class="num">-</td><td>Moved</td></tr>
							{:else}
								{#each r.resonances_appeared as x, i (i)}
									<tr><td>New</td><td class="num">-</td><td class="num">{hz(x.f_hz)}</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td>Appeared</td></tr>
								{/each}
								{#each r.resonances_gone as x, i (i)}
									<tr><td>{x.mode ?? '-'}</td><td class="num">{hz(x.f_hz)}</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td>Gone</td></tr>
								{/each}
							{/if}
						</tbody>
					</table>
				{/if}
			{/if}

			<dl class="facts aq-small">
				<div><dt>Taken</dt><dd>{c.kind === 'after_test' ? 'After the run' : 'Before the test'}, {when(c.at_unix)}{c.repeat ? ', the second burst' : ''}</dd></div>
				<div><dt>Setup</dt><dd>{unit.word}</dd></div>
				{#if c.would_read && !c.against_refresh}
					<div><dt>On the model's own setup it would read</dt><dd data-testid="model-would-read" data-verdict={c.would_read}><ModelMark mark={verdictOf(c.would_read, m).mark} word={verdictOf(c.would_read, m).word} /></dd></div>
				{/if}
				<div><dt>Exposure</dt><dd class="num">{c.exposure.seconds > 0 ? `${formatNumber(c.exposure.seconds, 3)} s${c.overall_db !== null ? ` at ${signed(c.overall_db, 1)} dB from the reference` : ''}` : 'No burst was played'}</dd></div>
				{#if c.relied_on}<div><dt>Taken from</dt><dd data-testid="model-relied-on">The check after the last test, ledger entry {c.relied_on.seq}, {when(c.relied_on.at_unix)}. No burst was played.</dd></div>{/if}
				{#if c.renewed}<div><dt>Refresh kept</dt><dd class="mono path" data-testid="model-renewed">{c.renewed.path}</dd></div>{/if}
				<div><dt>Ledger entry</dt><dd class="num" title={m.ledger}>{c.ledger_seq ?? 'Not written'}</dd></div>
			</dl>
			{#if c.exposure.response_rms.length}
				<details>
					<summary>Response During the Check</summary>
					<table class="aq-table" data-testid="model-exposure">
						<thead><tr><th>Gauge</th><th class="num">rms</th><th class="num">Peak</th></tr></thead>
						<tbody>
							{#each c.exposure.response_rms as g (g.channel)}<tr><td>{g.label}</td><td class="num">{g.rms === null ? '-' : `${formatNumber(g.rms, 3)} ${g.unit}`}</td><td class="num">{g.peak === null || g.peak === undefined ? '-' : `${formatNumber(g.peak, 3)} ${g.unit}`}</td></tr>{/each}
						</tbody>
					</table>
				</details>
			{/if}
			{#if earlier.length}
				<h3>Earlier in This Run</h3>
				<ul class="earlier aq-small" data-testid="model-earlier">
					{#each earlier as x, i (i)}
						<li><ModelMark mark={verdictOf(x.verdict, m).mark} word={verdictOf(x.verdict, m).word} /> <span>{when(x.at_unix)}{x.decided ? `, ${decidedWords(x.decided)}` : ''}</span></li>
					{/each}
				</ul>
			{/if}
		{/if}

		<dl class="facts aq-small">
			{#if m.mode !== 'compare'}<div><dt>Check bursts</dt><dd class="num" data-testid="model-bursts" data-left={m.bursts.left}>{burstsWords(m.bursts)}</dd></div>{/if}
			<div>
				<dt>Last verdict before this run</dt>
				<dd data-testid="model-history" data-verdict={own?.verdict ?? ''}>{#if own}<ModelMark mark={VERDICT_WORDS[own.verdict].mark} word={VERDICT_WORDS[own.verdict].word} />{:else}{problem ? 'Not known' : 'This copy was not checked before on its own unit and setup'}{/if}</dd>
			</div>
		</dl>

		{#if refreshed && m.mode !== 'compare'}<p class="aq-small" data-testid="model-check-refresh">{refreshed}</p>{/if}
		{#if m.mode_in_force !== m.mode && !over}
			<p class="aq-small" data-testid="model-mode-changed">The run is in {MODE_WORDS[m.mode_in_force].label}, not {MODE_WORDS[m.mode].label}. {m.mode_reason ? sentence(m.mode_reason) : ''}</p>
		{/if}
		<p class="help">The check compares responses at the burst's level. It does not say that the article is undamaged, and it cannot see what shows only at another level.</p>
	</section>

	{#if answer}
		<ModelReason
			bind:open={ackOpen}
			{answer}
			{about}
			{closes}
			refusal={refusal && ACK_VERBS.includes(refusal.verb) ? [`${refusal.title}: ${refusal.message}`, ...refusal.facts].join(' ') : null}
			busy={model.host.busy !== null}
			send={(name, text) => model.acknowledge(name, text)}
			stop={() => model.host.stop()}
		/>
	{/if}
{/if}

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
		font-weight: var(--weight-strong);
	}

	h2:focus {
		outline: none;
	}

	.now {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	progress {
		width: 100%;
		height: 8px;
		accent-color: var(--blue-2);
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
