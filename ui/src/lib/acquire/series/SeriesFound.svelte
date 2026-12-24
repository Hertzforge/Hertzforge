<script lang="ts">
	/**
	 * What a step answered, as the service kept it: a check's reading against its gates, a run's
	 * verdicts, a prediction's shares or a tailored revision's changes. Nothing is judged here.
	 */
	import type { MimoModelGates, MimoModelGaugeReading, MimoModelSetupState, MimoModelSorting, MimoModelVerdict } from '$lib/protocol/mimo';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import { gateWords, gaugeReadingWords, sentence, SETUP_WORDS, sortingWords, VERDICT_WORDS, worstGauge } from '../mimo/mimoModel';
	import { formatNumber } from '$lib/viz/format';
	import { changeWords, folderName, list, obj, share, str, VALUE_WORDS, verdictWords } from './seriesWords';

	interface Props {
		saw: Record<string, unknown> | null;
	}
	let { saw }: Props = $props();

	const entry = $derived(obj(saw?.entry));
	const reading = $derived(obj(entry.reading));
	const worst = $derived(obj(reading.worst_third_octave));
	const gates = $derived(obj(entry.gates));
	const verdict = $derived(VERDICT_WORDS[entry.verdict as MimoModelVerdict] ?? null);
	const against = $derived(typeof worst.value === 'number' && typeof gates.current_below === 'number' ? gateWords({ reading, gates, verdict: entry.verdict } as unknown as Parameters<typeof gateWords>[0]) : null);
	/** The module's own table of the check, where the service kept it: each gauge by itself. */
	const shown = $derived(obj(saw?.shown));
	const gauges = $derived(list(shown.gauges) as MimoModelGaugeReading[]);
	const worstOne = $derived(gauges.length ? worstGauge({ gauges }) : null);
	const setup = $derived(SETUP_WORDS[entry.setup as MimoModelSetupState] ?? null);
	const seconds = $derived(obj(shown.exposure).seconds ?? entry.time_at_level_s);
	const exposure = $derived(list(obj(shown.exposure).response_rms).map(obj).filter((x) => typeof x.rms === 'number'));
	const reached = $derived(obj(saw?.reached));
	const shifts = $derived(list(reading.resonance_shifts).map(obj).filter((s) => s.moved !== false && typeof s.f_before_hz === 'number'));
	const shares = $derived(saw?.outcome === 'predicted' ? [...list(obj(saw.prediction).responses).map(obj), ...list(obj(saw.prediction).drives).map(obj)] : []);
	const revision = $derived(saw?.outcome === 'tailored' ? obj(saw.revision) : null);
	const verdicts = $derived(saw?.outcome === 'completed' ? list(saw.verdicts).map(verdictWords) : []);
</script>

{#if saw?.outcome === 'checked'}
	<table class="aq-table" data-testid="found-check">
		<tbody>
			<tr><td>Verdict</td><td>{#if verdict}<MimoModelMark mark={verdict.mark} word={verdict.word} />{:else}{str(entry.verdict)}{/if}</td></tr>
			{#if typeof worst.value === 'number'}
				<tr><td>Worst third-octave band</td><td>{share(worst.value)} of the response, at {formatNumber(Number(worst.center_hz))} Hz{against ? `. ${against}` : ''}</td></tr>
			{/if}
			{#if worstOne?.worst}<tr data-testid="found-worst-gauge"><td>Worst gauge by itself</td><td>{worstOne.label}: {share(worstOne.worst.value)}, at {formatNumber(worstOne.worst.center_hz)} Hz</td></tr>{/if}
			{#if typeof gates.current_below === 'number'}<tr><td>The gates</td><td>Under {share(gates.current_below)} it is Current, over {share(gates.changed_above)} Changed, and between them Drifted.</td></tr>{/if}
			{#each shifts as s, i (i)}<tr><td>Resonance {str(s.mode)}</td><td>{formatNumber(Number(s.f_before_hz), 5)} Hz in the model, {formatNumber(Number(s.f_after_hz), 5)} Hz now</td></tr>{/each}
			{#each list(reading.resonances_appeared).map(obj) as s, i (i)}<tr><td>Resonance appeared</td><td>{formatNumber(Number(s.f_hz), 5)} Hz</td></tr>{/each}
			{#each list(reading.resonances_gone).map(obj) as s, i (i)}<tr><td>Resonance gone</td><td>{formatNumber(Number(s.f_hz), 5)} Hz</td></tr>{/each}
			{#each list(entry.sorting) as s, i (i)}<tr><td>Looks like</td><td>{sentence(sortingWords(s as MimoModelSorting))}</td></tr>{/each}
			{#if setup}<tr><td>The setup</td><td>{setup.word}. {setup.text}</td></tr>{/if}
			{#if typeof seconds === 'number'}<tr data-testid="found-exposure"><td>The check gave the article</td><td>{formatNumber(seconds, 3)} s{typeof entry.overall_db === 'number' ? ` at ${formatNumber(entry.overall_db, 3)} dB from full level` : ''}{exposure.length ? `: ${exposure.map((r) => `${str(r.label)} ${formatNumber(Number(r.rms), 3)} ${str(r.unit)} rms`).join(', ')}` : ''}</td></tr>{/if}
		</tbody>
	</table>
	{#if gauges.length}
		<table class="aq-table gauges" data-testid="found-gauges">
			<thead><tr><th>Gauge</th><th class="num">Difference</th><th class="num">At</th><th>Against the Gates</th></tr></thead>
			<tbody>
				{#each gauges as g (g.channel)}
					{@const w = gaugeReadingWords(g, gates as unknown as MimoModelGates)}
					<tr><td>{g.label}</td><td class="num">{g.worst ? share(g.worst.value) : '-'}</td><td class="num">{g.worst ? `${formatNumber(g.worst.center_hz)} Hz` : '-'}</td><td><MimoModelMark mark={w.mark} word={w.word} /></td></tr>
				{/each}
			</tbody>
		</table>
	{/if}
	<p class="aq-small">A difference is the change of the response as a share of it: 5% is a twentieth of the response.</p>
{:else if saw?.outcome === 'ended'}
	<table class="aq-table" data-testid="found-ended">
		<tbody>
			{#if typeof reached.level_db === 'number'}<tr><td>Level it ended at</td><td>{reached.level_db === 0 ? 'Full level' : `${formatNumber(reached.level_db)} dB from full level`}</td></tr>{/if}
			{#if typeof reached.full_level_s === 'number'}<tr><td>Time at full level</td><td>{formatNumber(reached.full_level_s, 3)} s of {formatNumber(Number(reached.of_s), 3)} s</td></tr>{/if}
			<tr><td>Run folder</td><td class="wrap" title={str(saw.folder)}>{folderName(saw.folder) || 'The run left no record'}</td></tr>
			{#if typeof reached.of_s === 'number'}<tr><td>Running it again</td><td>Adds {formatNumber(reached.of_s, 3)} s at full level to the {formatNumber(Number(reached.full_level_s), 3)} s already given, and its lower levels again.</td></tr>{/if}
		</tbody>
	</table>
{:else if saw?.outcome === 'completed'}
	<table class="aq-table" data-testid="found-run">
		<tbody>
			<tr><td>Run</td><td class="wrap" title={str(saw.folder)}>{folderName(saw.folder)}</td></tr>
			<tr><td>Started in</td><td>{VALUE_WORDS[saw.started as keyof typeof VALUE_WORDS] ?? str(saw.started)}</td></tr>
			{#each verdicts as v, i (i)}<tr><td>{v.name || `Pass condition ${i + 1}`}</td><td><span class="pair"><MimoModelMark mark={v.mark} word={v.word} /> <span>{v.why}</span></span></td></tr>{/each}
		</tbody>
	</table>
{:else if shares.length}
	<table class="aq-table" data-testid="found-prediction">
		<thead><tr><th>Predicted</th><th class="num">Share of Its Limit</th></tr></thead>
		<tbody>{#each shares as s, i (i)}<tr><td>{str(s.name)}</td><td class="num">{Math.round(Number(s.share) * 1000) / 10}%</td></tr>{/each}</tbody>
	</table>
{:else if revision}
	<p class="aq-small" title="Specification {str(revision.specification_sha256)}">Revision {str(revision.revision)}</p>
	<ul class="aq-small">{#each list(revision.changes) as c, i (i)}<li>{changeWords(c)}</li>{/each}</ul>
{:else if saw?.outcome === 'model'}
	<p class="aq-small">{str(saw.design)}{saw.unit ? `, serial ${str(saw.unit)}` : ''}{saw.source ? `. Measured ${saw.source === 'SIM' ? 'on the simulator' : 'on hardware'}` : ''}</p>
{/if}

<style>
	td:first-child {
		width: 210px;
		color: var(--text-2);
	}

	.gauges {
		margin-top: var(--sp-2);
	}

	.pair {
		display: flex;
		align-items: baseline;
		gap: var(--sp-2);
	}

	.wrap {
		overflow-wrap: anywhere;
	}

	ul {
		margin: 0;
		padding-left: var(--sp-4);
	}
</style>
