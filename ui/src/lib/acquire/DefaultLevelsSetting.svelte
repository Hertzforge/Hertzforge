<script lang="ts">
	/**
	 * Default Levels: the levels a new setup's schedule starts with, for every test type. Taken
	 * when the box is left or Enter is pressed; what is wrong with them is said under it, and the last
	 * good ones stand until it is put right.
	 */
	import Findings from './Findings.svelte';
	import { defaultLevels, levelsProblem, levelsText, parseLevels, STANDARD_LEVELS } from './defaultLevels.svelte';

	interface Props {
		/** Keep these as the default. */
		onkeep: (levels: number[]) => void;
	}
	let { onkeep }: Props = $props();

	let typed = $state<string | null>(null);
	const text = $derived(typed ?? levelsText(defaultLevels()));
	const wrong = $derived(typed === null ? null : levelsProblem(parseLevels(typed)));
	const standard = $derived(levelsText(defaultLevels()) === levelsText(STANDARD_LEVELS));

	function keep() {
		if (typed === null || wrong) return;
		onkeep(parseLevels(typed));
		typed = null;
	}
</script>

<div class="aq-head">
	<h2 id="default-levels-title">Default Levels</h2>
	<span class="aq-sub">The levels a new setup's schedule starts with. A setup you have saved or opened keeps its own.</span>
</div>
<div class="line">
	<label for="default-levels" class="lbl">Levels</label>
	<span class="box"><input id="default-levels" class="field num" value={text} aria-invalid={!!wrong} data-testid="default-levels" oninput={(e) => (typed = e.currentTarget.value)} onchange={keep} /><span class="unit">dB</span></span>
	{#if !standard || wrong}
		<button
			class="btn ghost sm"
			data-testid="default-levels-standard"
			onclick={() => {
				typed = null;
				onkeep([...STANDARD_LEVELS]);
			}}>Put Back {levelsText(STANDARD_LEVELS)}</button
		>
	{/if}
</div>
<p class="aq-small aq-muted help">Rising, in dB from the test spec, with a comma between them. Any steps are allowed; the last is held for the full level's time.</p>
{#if wrong}<Findings items={[{ level: 'error', message: wrong }]} />{/if}

<style>
	.line {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.box {
		position: relative;
		width: min(340px, 100%);
	}

	.box input {
		width: 100%;
		padding-right: 28px;
	}

	.unit {
		position: absolute;
		top: 50%;
		right: 8px;
		transform: translateY(-50%);
		font-size: var(--text-xs);
		color: var(--text-3);
		pointer-events: none;
	}

	.help {
		margin: var(--sp-2) 0 0;
	}
</style>
