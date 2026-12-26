<script lang="ts">
	/**
	 * The report of a series that is over, made by the analysis service from the series' own folder
	 * into the open project, and shown in Report.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import type { SeriesStore } from './seriesStore.svelte';

	interface Props {
		app: AppState;
		series: SeriesStore;
	}
	let { app, series }: Props = $props();

	let making = $state(false);
	let failed = $state<string | null>(null);
	const why = $derived(!series.connected ? 'The control service is not connected.' : !app.analysis.isOpen ? 'The analysis service makes the report, and it is not connected.' : making ? 'The report is being made.' : null);

	async function make() {
		if (why) return;
		making = true;
		failed = null;
		try {
			const whole = await series.whole();
			if (whole) failed = await app.report.ofSeries(whole.path);
			if (whole && failed === null) app.go('report');
		} finally {
			making = false;
		}
	}
</script>

<section class="aq-panel" aria-labelledby="sv-title" data-testid="series-report">
	<div class="aq-head"><h2 id="sv-title">Report of the Series</h2></div>
	<p class="aq-small">What was signed and by whom, each step with its rule and outcome, each check's verdict, each stop with its release, reason and name, the model by its hash, and the times.</p>
	<div class="aq-actions">
		<button class="btn" class:off={!!why} aria-disabled={!!why} data-testid="series-report-act" onclick={make}>Make the Report</button>
		<span class="aq-small" aria-live="polite" data-testid="series-report-why">{failed ?? why ?? 'It goes into the open project, and Report shows it.'}</span>
	</div>
</section>

<style>
	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
