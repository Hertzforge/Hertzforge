<script lang="ts">
	/**
	 * The verbs of a sine test, one drive or several: Hold and Resume, which freeze and restart the
	 * test's progress with the tone still under control, and on a sweep Reverse (one drive), Jog
	 * and Go to, which turn the sweep and move the frequency with no break in the tone's phase.
	 */
	import type { ActionState } from '../actions';
	import VerbButton from './VerbButton.svelte';
	import VerbRow from './VerbRow.svelte';

	interface Host {
		verbs: Record<'hold' | 'resume' | 'jog' | 'goto', ActionState> & { reverse?: ActionState };
		busy: string | null;
		hold(): unknown;
		resume(): unknown;
		reverse?(): unknown;
		jog(deltaHz: number): unknown;
		gotoHz(hz: number): Promise<number | null>;
	}
	let { host }: { host: Host } = $props();

	const v = $derived(host.verbs);
	const any = $derived(Object.values(v).some((s) => s.visible));
	let jogHz = $state(10);
	let gotoText = $state('');
	const gotoHz = $derived(Number(gotoText));
	/** Go to waits for a frequency once the run itself would take one. */
	const goto = $derived<ActionState>(v.goto.enabled && !(gotoText.trim() !== '' && Number.isFinite(gotoHz) && gotoHz > 0) ? { visible: v.goto.visible, enabled: false, reason: 'Give a frequency above 0 Hz.' } : v.goto);

	async function move() {
		if ((await host.gotoHz(gotoHz)) !== null) gotoText = '';
	}
</script>

{#if any}
	<VerbRow label="Test progress" testid="sine-verbs">
		<VerbButton verb={v.hold} label="Hold" icon="pause" testid="act-hold" busy={host.busy === 'Hold'} run={() => host.hold()} />
		<VerbButton verb={v.resume} label="Resume" icon="play" primary testid="act-resume" busy={host.busy === 'Resume'} run={() => host.resume()} />
		{#if v.reverse}<VerbButton verb={v.reverse} label="Reverse" icon="reverse" testid="act-reverse" busy={host.busy === 'Reverse'} run={() => host.reverse?.()} />{/if}
		{#if v.jog.visible}
			<div class="group" role="group" aria-label="Jog the frequency">
				<VerbButton verb={v.jog} label="Jog down {jogHz} Hz" icon="minus" iconOnly testid="jog-down" run={() => host.jog(-jogHz)} />
				<select class="field num step" aria-label="Jog step" bind:value={jogHz} data-testid="jog-step">
					{#each [1, 10, 100] as s (s)}<option value={s}>{s} Hz</option>{/each}
				</select>
				<VerbButton verb={v.jog} label="Jog up {jogHz} Hz" icon="plus" iconOnly testid="jog-up" run={() => host.jog(jogHz)} />
			</div>
		{/if}
		{#if v.goto.visible}
			<form class="group" onsubmit={(e) => e.preventDefault()}>
				<input class="field num hz" aria-label="Go to frequency, Hz" placeholder="Hz" inputmode="decimal" bind:value={gotoText} data-testid="goto-hz" />
				<VerbButton verb={goto} label="Go To" type="submit" testid="act-goto" run={move} />
			</form>
		{/if}
	</VerbRow>
{/if}

<style>
	.group {
		display: flex;
		align-items: center;
		gap: 4px;
	}

	.step {
		width: 76px;
	}

	.hz {
		width: 84px;
	}
</style>
