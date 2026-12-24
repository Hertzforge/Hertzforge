<script lang="ts">
	/**
	 * Which directions of the drives each level measured. At each line the drives' directions are
	 * taken strongest first; one too weak to measure is carried from another level. Filled is
	 * measured, hatched is carried, and an outline alone is unknown; the counts say it in words.
	 */
	import type { ArticleModelDirections } from '$lib/protocol/articleModel';
	import { dbWords } from './modelWords';

	interface Props {
		directions: ArticleModelDirections;
	}
	let { directions }: Props = $props();

	const RANKS = ['Strongest', 'Second', 'Third'];
	const rank = (i: number) => RANKS[i] ?? `Number ${i + 1}`;
	const uid = $props.id();

	type Level = ArticleModelDirections['levels'][number];
	/** The spans of direction `j` across the level's lines, in hundredths of its width. */
	function parts(level: Level, j: number) {
		const spans = level.spans ?? [];
		if (!spans.length) return [];
		const low = spans[0].low_hz;
		const width = spans[spans.length - 1].high_hz - low || 1;
		return spans.map((s, k) => {
			const from = (100 * (s.low_hz - low)) / width;
			// a span is drawn up to the next one: the line after it belongs to that
			const to = (100 * ((spans[k + 1]?.low_hz ?? s.high_hz) - low)) / width;
			const source = s.sources[j];
			return { from, width: Math.max(to - from, 0.2), how: source < 0 ? 'unknown' : source === level.level ? 'measured' : 'carried' };
		});
	}
	const counts = (s: Level['strengths'][number]) =>
		[
			s.measured ? `${s.measured} measured` : '',
			...s.carried.map((c) => `${c.lines} from level ${c.level}`),
			s.unknown ? `${s.unknown} unknown` : ''
		].filter(Boolean).join(', ');
</script>

<table class="mt" data-testid="model-directions">
	<thead><tr><th>Level</th><th>Direction</th><th class="strip">Across the Band</th><th>Lines</th></tr></thead>
	<tbody>
		{#each directions.levels as level (level.level)}
			{#each level.strengths as s, j (j)}
				<tr>
					{#if j === 0}<td rowspan={level.strengths.length}>{level.level}<span class="sub"> {dbWords(level.reached_db)}</span></td>{/if}
					<td>{rank(j)}</td>
					<td class="strip">
						{#if level.spans}
							<svg viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true">
								<defs><pattern id="{uid}-{level.level}-{j}" width="1.6" height="10" patternUnits="userSpaceOnUse"><rect width="0.6" height="10" fill="var(--blue-2)" /></pattern></defs>
								{#each parts(level, j) as p, k (k)}
									<rect data-how={p.how} x={p.from} width={p.width} y="0.5" height="9" fill={p.how === 'measured' ? 'var(--blue-2)' : p.how === 'carried' ? `url(#${uid}-${level.level}-${j})` : 'none'} />
								{/each}
								<rect x="0" y="0.5" width="100" height="9" fill="none" stroke="var(--line-3)" vector-effect="non-scaling-stroke" />
							</svg>
						{:else}<span class="sub">Changes too often to draw</span>{/if}
					</td>
					<td>{counts(s)}</td>
				</tr>
			{/each}
		{/each}
	</tbody>
</table>
<p class="sub">Filled is measured at the level, striped is carried from another level, and empty is unknown.</p>

<style>
	.strip {
		width: 34%;
	}

	svg {
		display: block;
		width: 100%;
		height: 12px;
	}
</style>
