<script lang="ts">
	/**
	 * The technician's route (`/technician`): the shell's own state and connection, shown as the
	 * tablet view. Abort goes to whichever test type has a live run. With the agent seat off, or no
	 * setting, the route shows no agent control, only the way to the shell.
	 */
	import { onMount } from 'svelte';
	import { getApp } from '$lib/app/state.svelte';
	import { theme } from '$lib/theme/theme.svelte';
	import AgentGate from './AgentGate.svelte';
	import TechnicianView from './TechnicianView.svelte';
	import { agentControlsShown } from './seat';
	import { checklistOf } from './technician';

	const app = getApp();
	onMount(() => {
		theme.init(app.config.theme);
		app.start();
	});

	const acq = $derived(app.acquire);
	const feed = $derived(acq.agent);
	const items = $derived(checklistOf(acq.rows));

	interface Abortable {
		actions: { abort: { enabled: boolean } };
		abort(): unknown;
		isLive: boolean;
		name?: string;
	}
	const stores = $derived<Abortable[]>([acq, app.mimo, app.shock, app.srs, app.sine, app.mixed, app.twr, app.explorer, app.recorder, app.mimoShock, app.mimoSine, app.mimoMixed, app.mimoTwr, app.modalTest, app.playback]);
	const live = $derived(stores.find((s) => s.actions.abort.enabled) ?? null);
	const runWords = $derived(app.tests.live ? `A ${app.tests.type(app.tests.live)?.title ?? ''} run is live.` : null);
	const refusal = $derived(feed.refusal && feed.busy === null ? `${feed.refusal.title}: ${feed.refusal.message}` : null);
</script>

<svelte:head><title>Technician | Hertzforge</title></svelte:head>

<AgentGate seat={acq.agentSeat}>
	<TechnicianView
		seat={feed.seat}
		holder={feed.holder}
		{items}
		setupReady={feed.setupReady}
		requests={feed.pending}
		connected={acq.connected}
		busy={feed.busy !== null}
		{refusal}
		abortEnabled={live !== null}
		{runWords}
		onsetupready={(ready) => void feed.markSetupReady(ready)}
		onabort={() => void live?.abort()}
		onapprove={(id) => void feed.approve(id)}
		ondecline={(id, why) => void feed.decline(id, why)}
		onwhy={(id, q) => void feed.why(id, q)}
	/>
</AgentGate>
{#if !agentControlsShown(acq.agentSeat)}
	<p class="off">{acq.connected ? 'There is nothing to show here on this station.' : 'Waiting for the control service.'} <a href="/">Open Hertzforge</a></p>
{/if}

<style>
	.off {
		padding: var(--sp-5);
		font-size: var(--text-sm);
		color: var(--text-3);
	}
</style>
