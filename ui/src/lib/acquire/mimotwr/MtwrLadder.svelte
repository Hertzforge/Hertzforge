<script lang="ts">
	/**
	 * How the run climbs to full level and what it plays there. Each rung is a level under the
	 * reference's, in dB, rising to 0 dB; at each the law corrects the drives between plays until a
	 * play passes, or the rung spends its plays and the run ends. At full level the passed drive plays
	 * again for the repeats asked: once, a count, or for a time.
	 */
	import Findings from '../Findings.svelte';
	import LevelSwitchTable from '../LevelSwitchTable.svelte';
	import NumberField from '../NumberField.svelte';
	import { offAsTyped } from '../levelsOff';
	import type { LevelOff } from '../levelsOff';
	import { parseRungs } from './mtwrSetup';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
	}
	let { mt }: Props = $props();

	const d = $derived(mt.setup);
	const l = $derived(d.ladder);
	const locked = $derived(mt.locked);
	const E = $derived(mt.fieldErrors);
	const errs = (k: string) => E[k] ?? [];
	let text = $state<string | null>(null);
	let began: { levels: number[]; rows: LevelOff[] } = { levels: [], rows: [] };
	const shown = $derived(text ?? l.rungs_db.join(', '));
	const recordS = $derived(mt.check && mt.checkedKey === mt.key ? (mt.check.derived?.grid.record_s ?? null) : null);
</script>

<section class="aq-panel" aria-labelledby="mtwr-lad-title" data-testid="mtwr-ladder">
	<div class="aq-head"><h2 id="mtwr-lad-title">Level Ladder</h2><span class="aq-sub">The levels the run climbs, then the repeats.</span></div>
	<div class="aq-fields">
		<div class="tf wide">
			<label class="lbl" for="mtwr-rungs">Levels</label>
			<input id="mtwr-rungs" class="field" class:invalid={errs('ladder.rungs_db').length > 0} type="text" value={shown} disabled={locked} oninput={(e) => { text = e.currentTarget.value; l.rungs_db = parseRungs(text); l.off = offAsTyped(l.rungs_db, began); }} onfocus={() => (began = { levels: [...l.rungs_db], rows: l.off.map((o) => ({ ...o })) })} onblur={() => (text = null)} aria-describedby="mtwr-rungs-help" data-testid="mtwr-rungs" />
			<span id="mtwr-rungs-help" class="aq-small aq-muted">In dB under the reference, rising, the last at 0. For example -12, -9, -6, -3, 0.</span>
		</div>
		<div class="tf">
			<span class="lbl" id="mtwr-mode-l">Ladder</span>
			<div class="aq-seg sm" role="radiogroup" aria-labelledby="mtwr-mode-l" data-testid="mtwr-mode">
				<button type="button" role="radio" aria-checked={l.mode === 'auto'} disabled={locked} onclick={() => (l.mode = 'auto')}>Automatic</button>
				<button type="button" role="radio" aria-checked={l.mode === 'manual'} disabled={locked} onclick={() => (l.mode = 'manual')}>Manual</button>
			</div>
			<span class="aq-small aq-muted">{l.mode === 'auto' ? 'The run goes on by itself after each play.' : 'The run waits for you after each play.'}</span>
		</div>
		<NumberField id="mtwr-max-plays" label="Plays a level, at most" integer step={1} min={1} max={8} bind:value={l.max_plays_per_rung} errors={errs('ladder.max_plays_per_rung')} help="A level that has not passed after these ends the run." disabled={locked} testid="mtwr-max-plays" />
	</div>
	<LevelSwitchTable levels={l.rungs_db} rows={l.off} disabled={locked} testid="mtwr-level" />
	<Findings items={errs('ladder.rungs_db').map((message) => ({ level: 'error' as const, message }))} />

	<div class="aq-group">
		<h3>Repeats at Full Level</h3>
		<div class="aq-fields">
			<div class="tf">
				<label class="lbl" for="mtwr-repeats">Play the passed drive</label>
				<select id="mtwr-repeats" class="field" bind:value={l.repeats.kind} disabled={locked} data-testid="mtwr-repeats">
					<option value="once">Once</option>
					<option value="count">A number of times</option>
					<option value="duration">For a time</option>
				</select>
			</div>
			{#if l.repeats.kind === 'count'}
				<NumberField id="mtwr-repeat-count" label="Times" integer step={1} min={1} bind:value={l.repeats.count} errors={errs('ladder.repeats')} disabled={locked} testid="mtwr-repeat-count" />
			{:else if l.repeats.kind === 'duration'}
				<NumberField id="mtwr-repeat-s" label="For" unit="s" step={10} min={0} bind:value={l.repeats.duration_s} errors={errs('ladder.repeats')} help={recordS ? `Whole records of ${recordS.toFixed(2)} s.` : undefined} disabled={locked} testid="mtwr-repeat-duration" />
			{/if}
		</div>
		<div class="aq-fields">
			<label class="aq-switch">
				<input type="checkbox" role="switch" aria-checked={l.correct_between_repeats} bind:checked={l.correct_between_repeats} disabled={locked} data-testid="mtwr-correct-repeats" />
				<span class="track" aria-hidden="true"><span class="thumb"></span></span>
				<span class="word">{l.correct_between_repeats ? 'Correct the drive between repeats' : 'Play the same drive every repeat'}</span>
			</label>
			<label class="aq-switch">
				<input type="checkbox" role="switch" aria-checked={l.end_on_repeat_miss} bind:checked={l.end_on_repeat_miss} disabled={locked} data-testid="mtwr-end-on-miss" />
				<span class="track" aria-hidden="true"><span class="thumb"></span></span>
				<span class="word">{l.end_on_repeat_miss ? 'A repeat that misses ends the run' : 'A repeat that misses is reported; the run goes on'}</span>
			</label>
		</div>
	</div>
</section>

<style>
	.tf {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.tf.wide {
		grid-column: span 2;
	}

	.lbl {
		font-size: var(--text-xs);
		color: var(--text-2);
	}
</style>
