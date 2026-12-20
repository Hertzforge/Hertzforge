<script lang="ts">
	/**
	 * Which station a run on this screen drives, always in view: after a service restart the station
	 * is the simulator again, and nothing on a test screen said so (2026-12-12). While the service is
	 * on the simulator, the NI station this computer used last is offered back. Shared by the screen
	 * header and the screens with their own header line (MIMO Random).
	 */
	import { headerStation, nextStation, softeningWords, stationRestore, type StationSource } from './stationContext';
	import { stationWords } from '../words';

	interface Props {
		/** A run is live: its own station is named, not the next one's. */
		live: boolean;
		/** The station of the run the screen holds. */
		source: StationSource | null;
	}
	let { live, source }: Props = $props();

	const next = nextStation();
	const restoreOf = stationRestore();
	const restore = $derived(restoreOf?.() ?? null);
	const shown = $derived(headerStation(live, source, next?.()));
	const where = $derived(stationWords(shown));
	const softening = $derived(softeningWords(next?.()));
</script>

{#if where}
	<span class="where-chip" class:sim={where.sim} data-testid="screen-station" data-station={shown?.cls} title={where.sim ? 'Runs on this screen drive the simulator, not hardware. Choose a station in Configure.' : 'Runs on this screen drive the hardware station.'}>{where.text}</span>
	{#if where.sim && softening}<span class="where-chip sim" data-testid="screen-softening" title={softening.title}>{softening.text}</span>{/if}
	{#if where.sim && restore}
		<button type="button" class="restore" data-testid="screen-station-restore" aria-disabled={!!restore.why} title={restore.why ?? 'Choose the NI station this computer used last, as Configure would.'} onclick={() => { if (!restore.why) void restore.use(); }}>{restore.label}</button>
	{/if}
{/if}

<style>
	.where-chip {
		margin-left: var(--sp-2);
		padding: 1px 8px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--text-2);
		border: 1px solid var(--line-2);
		border-radius: 10px;
		white-space: nowrap;
	}

	/* The simulator is the case to notice: dashed, filled, and named, not told by hue alone. */
	.where-chip.sim {
		color: var(--amber-1);
		background: var(--amber-weak);
		border: 1px dashed var(--amber-line);
	}

	.restore {
		margin-left: 6px;
		padding: 1px 8px;
		border: 1px solid var(--blue-line, var(--line-2));
		border-radius: 999px;
		background: transparent;
		color: var(--blue-1);
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		cursor: pointer;
		white-space: nowrap;
	}

	.restore[aria-disabled='true'] {
		opacity: 0.55;
		cursor: default;
	}
</style>
