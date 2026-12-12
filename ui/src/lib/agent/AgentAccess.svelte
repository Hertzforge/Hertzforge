<script lang="ts">
	/**
	 * Agent access, on the station's Configure page: the agent seat setting, read only. The
	 * setting is changed only on the station by its administrator (`sds-control seat`); no screen
	 * and no network client can change it, so this page shows it and says how.
	 */
	import type { AgentSeatState } from '$lib/protocol/types';
	import AgentGate from './AgentGate.svelte';
	import { levelWords, type AgentClient, type SeatSettingNote } from './feed.svelte';

	interface Props {
		seat: AgentSeatState | null | undefined;
		/** The setting as the service last told it (`seat.setting`), or null before it has. */
		setting: SeatSettingNote | null;
		/** The installed clients and their ceilings, when the service lists them. */
		clients?: AgentClient[] | null;
		/** The agent listener's address, when the service says it. */
		listen?: string | null;
	}
	let { seat, setting, clients = null, listen = null }: Props = $props();

	const STATUS = 'sudo sds-control seat status';
</script>

<AgentGate {seat}>
	<section class="aq-panel access" aria-labelledby="agent-access-title" data-agent="access">
		<div class="aq-head">
			<h2 id="agent-access-title">Agent Access</h2>
			<span class="aq-sub">Read only. Changed only on this station, by its administrator, with the <code>sds-control seat</code> command.</span>
		</div>
		<dl class="cells">
			<div>
				<dt>Agent seat</dt>
				<dd><b>On</b> on this station</dd>
				<dd class="hint">Off in a fresh install. While it is off, every agent control is hidden.</dd>
			</div>
			<div>
				<dt>Site ceiling</dt>
				<dd><b>{levelWords(seat?.ceiling ?? 0)}</b></dd>
				<dd class="hint">An operator can hand the seat off at this level or lower, never higher.</dd>
			</div>
			<div>
				<dt>Installed clients</dt>
				{#if clients?.length}
					{#each clients as c (c.name)}<dd><b>{c.name}</b>{c.ceiling !== null ? `, up to level ${c.ceiling}` : ''}</dd>{/each}
				{:else}
					<dd><b>{setting?.clients ?? 'Not reported here'}</b>{setting?.clients !== null && setting?.clients !== undefined ? ` client${setting.clients === 1 ? '' : 's'}` : ''}</dd>
					<dd class="hint">Each by certificate, with its own ceiling. <code>{STATUS}</code> on the station lists them by name.</dd>
				{/if}
			</div>
			<div>
				<dt>Agent listener</dt>
				<dd><b>{listen ?? 'Not reported here'}</b></dd>
				<dd class="hint">TLS only, client certificates required. <code>{STATUS}</code> on the station shows the address.</dd>
			</div>
		</dl>
		{#if setting?.problem}<p class="problem" role="status"><b>Setting not honoured:</b> {setting.problem}</p>{/if}
		<p class="how">To change any of this, the station's administrator runs <code>sds-control seat</code> on the station (<code>enable</code>, <code>disable</code>, <code>set-ceiling</code>, <code>add-client</code>, <code>remove-client</code>), with the Hertzforge admin password. Every change is logged and appears in the run records.</p>
	</section>
</AgentGate>

<style>
	.cells {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
		gap: var(--sp-3);
		margin: 0;
	}

	.cells > div {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	dt {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	dd {
		margin: 0;
		font-size: var(--text-sm);
	}

	.hint,
	.how {
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.how {
		margin-top: var(--sp-3);
	}

	.problem {
		margin-top: var(--sp-2);
		font-size: var(--text-sm);
	}

	code {
		font-family: var(--font-mono);
		font-size: 0.95em;
	}
</style>
