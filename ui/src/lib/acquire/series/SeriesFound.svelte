<script lang="ts">
	/**
	 * What a step answered, as the service kept it: a check's reading against its gates, a run's
	 * verdicts, a prediction's shares or a tailored revision's changes. Nothing is judged here.
	 */
	import type { MimoModelSorting, MimoModelVerdict } from '$lib/protocol/mimo';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import { change, gateWords, sentence, sortingWords, VERDICT_WORDS } from '../mimo/mimoModel';
	import { formatNumber } from '$lib/viz/format';
	import { changeWords, list, obj, shortHash, str, VALUE_WORDS, verdictWords } from './seriesWords';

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
				<tr><td>Worst third-octave band</td><td>{change(worst.value)} at {formatNumber(Number(worst.center_hz))} Hz{against ? `. ${against}` : ''}</td></tr>
				<tr><td>Gates</td><td>Current under {str(gates.current_below)}, Changed over {str(gates.changed_above)}, Drifted between</td></tr>
			{/if}
			{#if typeof reading.whole_band_median === 'number'}<tr><td>Median over the whole band</td><td>{change(reading.whole_band_median)}</td></tr>{/if}
			{#each shifts as s, i (i)}<tr><td>Resonance {str(s.mode)}</td><td>{formatNumber(Number(s.f_before_hz), 5)} Hz in the model, {formatNumber(Number(s.f_after_hz), 5)} Hz now</td></tr>{/each}
			{#each list(reading.resonances_appeared).map(obj) as s, i (i)}<tr><td>Resonance appeared</td><td>{formatNumber(Number(s.f_hz), 5)} Hz</td></tr>{/each}
			{#each list(reading.resonances_gone).map(obj) as s, i (i)}<tr><td>Resonance gone</td><td>{formatNumber(Number(s.f_hz), 5)} Hz</td></tr>{/each}
			{#each list(entry.sorting) as s, i (i)}<tr><td>Looks like</td><td>{sentence(sortingWords(s as MimoModelSorting))}</td></tr>{/each}
			<tr><td>Against model</td><td class="hash" title={str(saw.model_hash)}>{shortHash(str(saw.model_hash))}</td></tr>
		</tbody>
	</table>
{:else if saw?.outcome === 'completed'}
	<table class="aq-table" data-testid="found-run">
		<tbody>
			<tr><td>Run</td><td class="wrap">{str(saw.run_uid)}<div class="hash">{str(saw.folder)}</div></td></tr>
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
	<p class="aq-small">Revision {str(revision.revision)}, specification <span class="hash">{str(revision.specification_sha256)}</span></p>
	<ul class="aq-small">{#each list(revision.changes) as c, i (i)}<li>{changeWords(c)}</li>{/each}</ul>
{:else if saw?.outcome === 'model'}
	<p class="aq-small">{str(saw.design)}{saw.unit ? `, serial ${str(saw.unit)}` : ''}, model <span class="hash">{str(saw.content_hash)}</span></p>
{/if}

<style>
	td:first-child {
		width: 210px;
		color: var(--text-2);
	}

	.hash {
		font-family: var(--font-mono);
		font-size: var(--text-2xs);
		overflow-wrap: anywhere;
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
