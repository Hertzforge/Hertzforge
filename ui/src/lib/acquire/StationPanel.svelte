<script lang="ts">
	/**
	 * The station picker, in Configure: the simulator, NI-DAQmx devices from the service's scan, a
	 * DT9837A, or a LAN-XI module. Driver-simulated NI devices and the two emulators are named as such
	 * and give SIM data; only physical devices give LIVE data. A physical LAN-XI module is
	 * an experimental station, and is labeled so. A module is on a network, so no scan finds it: it is
	 * added by its address, and until one is, nothing here names LAN-XI but the form that adds it. Several
	 * modules are kept in step by PTP, and how is asked only once more than one is chosen. The choice is a draft until Configure's Use This Station; the service checks
	 * it against a fresh scan and says by name why a selection cannot be used. Nothing is opened
	 * until a run arms.
	 */
	import { counted, formatNumber } from '$lib/viz/format';
	import type { DeviceCapabilities, NiDevice } from '$lib/protocol/types';
	import { dt9837StationOf, lanxiStationOf, niStationOf } from '$lib/protocol/types';
	import type { AcquireState } from './store.svelte';

	interface Props {
		acq: AcquireState;
		/** This window may take control: the list of modules changes only with it. */
		canClaim: boolean;
	}
	let { acq, canClaim }: Props = $props();

	const sim = $derived(acq.stations?.stations[0] ?? null);
	const ni = $derived(niStationOf(acq.stations));
	const dt = $derived(dt9837StationOf(acq.stations));
	const lx = $derived(lanxiStationOf(acq.stations));
	const sel = $derived(acq.selected);
	const draft = $derived(acq.stationDraft);
	const disabled = $derived(acq.locked);
	const why = $derived(acq.locked ? 'The station is locked while a run is live.' : null);

	interface Group {
		chassis: NiDevice | null;
		modules: NiDevice[];
	}

	/** Chassis with their modules by slot, then standalone devices. */
	const groups = $derived.by((): Group[] => {
		const devices = ni?.devices ?? [];
		const chassis = devices.filter((d) => d.parent === null && d.inputs.length === 0 && d.outputs.length === 0);
		const out: Group[] = chassis.map((c) => ({ chassis: c, modules: devices.filter((d) => d.parent === c.id).sort((a, b) => (a.slot ?? 0) - (b.slot ?? 0)) }));
		const placed = new Set(out.flatMap((g) => [g.chassis?.id, ...g.modules.map((m) => m.id)]));
		const loose = devices.filter((d) => !placed.has(d.id));
		if (loose.length) out.push({ chassis: null, modules: loose });
		return out;
	});

	const clockTime = (unix: number | null | undefined) => (unix ? new Date(unix * 1000).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) : null);
	const scanned = $derived(clockTime(ni?.scanned_unix));
	const dtScanned = $derived(clockTime(dt?.scanned_unix));
	const lxScanned = $derived(clockTime(lx?.scanned_unix));
	const usable = (d: NiDevice) => d.inputs.length + d.outputs.length > 0;

	function allOn(g: Group): boolean | 'mixed' {
		const on = g.modules.filter((m) => draft.devices.includes(m.id)).length;
		return on === 0 ? false : on === g.modules.length ? true : 'mixed';
	}

	const modules = $derived(lx ? new Set([...lx.addresses, ...lx.devices.map((d) => d.id)]).size : 0);
	const several = $derived(draft.kind === 'lanxi' && draft.devices.length > 1);
	/** The form that adds a module is open with none added yet. */
	let adding = $state(false);
	let address = $state('');
	const mayAdd = $derived(!disabled && acq.connected && acq.isController && acq.busy === null);

	async function add(e: SubmitEvent) {
		e.preventDefault();
		if (!(await acq.addModule(address.trim()))) return;
		address = '';
		adding = false;
	}

	const volts = (v: number[] | null | undefined) => (v?.length ? `${v.map((x) => `±${formatNumber(x, 4)}`).join(' or ')} V` : 'range not reported');
	/** "4, ±5 V, IEPE": how many, the ranges, and whether they power an IEPE sensor where anyone has said. */
	const inputsOf = ({ inputs, capabilities: c }: NiDevice) => [inputs.length, volts(c?.input_ranges_v), ...(typeof c?.iepe === 'boolean' ? [c.iepe ? 'IEPE' : 'no IEPE'] : [])].join(', ');
	const outputsOf = ({ outputs, capabilities: c }: NiDevice) => `${outputs.length}, ${volts(c?.output_ranges_v)}`;
	function rateSpan(c: DeviceCapabilities | undefined): string | null {
		const { min = null, max = null } = c?.sample_rate_hz ?? {};
		const n = (r: number) => Math.round(r).toLocaleString('en-US');
		// A rate below 1 Hz is a converter's own floor, not one a test runs at.
		if (max === null) return null;
		return min === null || min < 1 ? `Up to ${n(max)} Hz` : `${n(min)} to ${n(max)} Hz`;
	}

	function rates(hz: number[]): string {
		const n = (r: number) => r.toLocaleString('en-US');
		if (hz.length < 3) return `${hz.map(n).join('; ')} Hz`;
		return `${n(Math.min(...hz))} to ${n(Math.max(...hz))} Hz, ${hz.length} rates`;
	}
</script>

<section class="aq-panel station" aria-labelledby="station-title" data-testid="station-panel">
	<div class="aq-head">
		<h2 id="station-title">Station</h2>
		<span class="aq-sub">Where the run's inputs and drive come from.</span>
		<span class="aq-spacer"></span>
		{#if why}<span class="aq-muted aq-small">{why}</span>{/if}
		{#if ni && !ni.available}
			<!-- The device table, and its Rescan, show only once NI is available; a chassis
			     plugged in after the first scan needs a way back without a restart. -->
			<button class="btn sm" data-testid="rescan-unavailable" onclick={() => acq.rescan()} disabled={acq.scanning || !acq.connected}>
				{acq.scanning ? 'Scanning' : 'Rescan for NI Devices'}
			</button>
		{/if}
		{#if lx && modules === 0 && !adding}
			<button class="btn sm" data-testid="add-by-address" {disabled} onclick={() => (adding = true)}>Add a Module by Address</button>
		{/if}
	</div>

	<div class="kinds" role="radiogroup" aria-label="Station">
		<button class="kind" role="radio" aria-checked={draft.kind === 'sim'} data-testid="station-sim" disabled={disabled} onclick={() => acq.chooseStation('sim')}>
			<span class="radio" aria-hidden="true"></span>
			<span class="body">
				<span class="name">Simulator {#if sel?.kind === 'sim'}<span class="inuse">In use</span>{/if}</span>
				<span class="desc">A simulated test setup with resonances near 200 and 550 Hz, on one shared clock{sim ? `, ${counted(sim.inputs, 'input')} and ${counted(sim.outputs, 'output')}` : ''}. Its data is SIM.</span>
			</span>
		</button>
		{#if !acq.simulateOnly}
		<button class="kind" role="radio" aria-checked={draft.kind === 'ni'} data-testid="station-ni" disabled={disabled || !ni?.available} onclick={() => acq.chooseStation('ni')}>
			<span class="radio" aria-hidden="true"></span>
			<span class="body">
				<span class="name">NI-DAQmx {#if sel?.kind === 'ni'}<span class="inuse">In use</span>{/if}</span>
				{#if ni && !ni.available}
					<span class="desc unavailable" data-testid="ni-unavailable">{ni.unavailable?.message ?? 'Not available.'}</span>
				{:else if ni}
					<span class="desc">{ni.devices.filter(usable).length} {ni.devices.filter(usable).length === 1 ? 'device' : 'devices'} in the last scan{scanned ? `, at ${scanned}` : ''}. Physical devices give LIVE data; driver-simulated devices give SIM data.</span>
				{:else}
					<span class="desc">Waiting for the service's scan.</span>
				{/if}
			</span>
		</button>
		{#if dt}
		<button class="kind" role="radio" aria-checked={draft.kind === 'dt9837'} data-testid="station-dt9837" disabled={disabled || !dt.available} onclick={() => acq.chooseStation('dt9837')}>
			<span class="radio" aria-hidden="true"></span>
			<span class="body">
				<span class="name">DT9837A {#if sel?.kind === 'dt9837'}<span class="inuse">In use</span>{/if}</span>
				{#if !dt.available}
					<span class="desc unavailable" data-testid="dt9837-unavailable">{dt.unavailable?.message ?? 'Not available.'}</span>
				{:else}
					<span class="desc">{dt.devices.length} {dt.devices.length === 1 ? 'device' : 'devices'} in the last scan{dtScanned ? `, at ${dtScanned}` : ''}. Four inputs with sensor power and one output, on USB.</span>
				{/if}
			</span>
		</button>
		{/if}
		{#if lx && modules > 0}
		<button class="kind" role="radio" aria-checked={draft.kind === 'lanxi'} data-testid="station-lanxi" {disabled} onclick={() => acq.chooseStation('lanxi')}>
			<span class="radio" aria-hidden="true"></span>
			<span class="body">
				<span class="name">LAN-XI <span class="tag experimental" data-testid="lanxi-experimental">Experimental</span> {#if sel?.kind === 'lanxi'}<span class="inuse">In use</span>{/if}</span>
				{#if !lx.available}
					<span class="desc unavailable" data-testid="lanxi-unavailable">{lx.unavailable?.message ?? 'Not available.'}</span>
				{:else}
					<span class="desc">{lx.devices.length} {lx.devices.length === 1 ? 'module' : 'modules'} answered{lxScanned ? ` at ${lxScanned}` : ''}. Inputs only: a run that drives is refused.</span>
				{/if}
			</span>
		</button>
		{/if}
		{/if}
	</div>

	{#if draft.kind === 'ni' && ni?.available}
		<div class="devices">
			<div class="aq-head devhead">
				<h3>Devices</h3>
				<span class="aq-sub">All of a run's channels must share one sample clock: choose modules in one chassis, or one standalone device.</span>
				<span class="aq-spacer"></span>
				<button class="btn sm" data-testid="rescan" onclick={() => acq.rescan()} disabled={acq.scanning || !acq.connected}>
					{acq.scanning ? 'Scanning' : 'Rescan'}
				</button>
			</div>
			<div class="aq-scroll">
				<table class="aq-table" data-testid="device-table">
					<thead>
						<tr>
							<th><span class="visually-hidden">Use</span></th>
							<th>Device</th>
							<th>Product</th>
							<th>Serial</th>
							<th class="num">Slot</th>
							<th>Inputs</th>
							<th>Outputs</th>
							<th>Sample Rates</th>
							<th>Clock</th>
							<th>Kind</th>
						</tr>
					</thead>
					<tbody>
						{#each groups as g (g.chassis?.id ?? 'standalone')}
							{#if g.chassis}
								{@const state = allOn(g)}
								<tr class="chassis">
									<td>
										<input
											type="checkbox"
											aria-label="Use every module in {g.chassis.id}"
											checked={state === true}
											{@attach (el: HTMLInputElement) => {
												el.indeterminate = state === 'mixed';
											}}
											{disabled}
											onchange={(e) => g.modules.filter(usable).forEach((m) => acq.toggleDevice(m.id, e.currentTarget.checked))}
										/>
									</td>
									<td class="mono">{g.chassis.id}</td>
									<td>{g.chassis.product}</td>
									<td class="mono">{g.chassis.serial || '-'}</td>
									<td></td>
									<td colspan="3" class="aq-muted aq-small">Chassis, {g.modules.length} {g.modules.length === 1 ? 'module' : 'modules'}</td>
									<td class="mono">{g.chassis.timing_family ?? '-'}</td>
									<td>{@render kind(g.chassis)}</td>
								</tr>
							{/if}
							{#each g.modules as m (m.id)}
								<tr class:module={!!g.chassis} class:on={draft.devices.includes(m.id)}>
									<td>
										<input type="checkbox" aria-label="Use {m.id}" data-testid="device-{m.id}" checked={draft.devices.includes(m.id)} disabled={disabled || !usable(m)} onchange={(e) => acq.toggleDevice(m.id, e.currentTarget.checked)} />
									</td>
									<td class="mono">{m.id}{#if sel?.devices.includes(m.id)}<span class="inuse">In use</span>{/if}</td>
									<td>{m.product}</td>
									<td class="mono">{m.serial || '-'}</td>
									<td class="num">{m.slot ?? '-'}</td>
									{@render can(m)}
									<td class="mono">{m.timing_family ?? '-'}</td>
									<td>{@render kind(m)}</td>
								</tr>
							{/each}
						{/each}
					</tbody>
				</table>
			</div>
		</div>
	{/if}

	{#if draft.kind === 'dt9837' && dt?.available}
		<div class="devices">
			<div class="aq-head devhead">
				<h3>Devices</h3>
				<span class="aq-sub">A run uses one DT9837A: its four inputs and its output.</span>
				<span class="aq-spacer"></span>
				<button class="btn sm" data-testid="dt9837-rescan" onclick={() => acq.rescan()} disabled={acq.scanning || !acq.connected}>
					{acq.scanning ? 'Scanning' : 'Rescan'}
				</button>
			</div>
			<div class="aq-scroll">
				<table class="aq-table" data-testid="dt9837-device-table">
					<thead>
						<tr>
							<th><span class="visually-hidden">Use</span></th>
							<th>Device</th>
							<th>Product</th>
							<th>Serial</th>
							<th>Inputs</th>
							<th>Outputs</th>
							<th>Sample Rates</th>
							<th>Kind</th>
						</tr>
					</thead>
					<tbody>
						{#each dt.devices as d (d.id)}
							<tr class:on={draft.devices.includes(d.id)}>
								<td>
									<input type="radio" name="dt9837-device" aria-label="Use {d.id}" data-testid="dt9837-device-{d.id}" checked={draft.devices.includes(d.id)} {disabled} onchange={() => acq.chooseOnly('dt9837', d.id)} />
								</td>
								<td class="mono">{d.id}{#if sel?.devices.includes(d.id)}<span class="inuse">In use</span>{/if}</td>
								<td>{d.product}</td>
								<td class="mono">{d.serial || '-'}</td>
								{@render can(d)}
								<td>
									{#if d.simulated}
										<span class="tag simulated" title="The emulator: no physical device is behind this name.">Emulator</span>
									{:else}
										<span class="tag physical">Physical</span>
									{/if}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		</div>
	{/if}

	{#if lx && (draft.kind === 'lanxi' || (adding && modules === 0))}
		<div class="devices" data-testid="lanxi-modules">
			<div class="aq-head devhead">
				<h3>LAN-XI Modules</h3>
				<span class="aq-sub">A run uses one module's inputs, or those of several kept in step. The control service asks the addresses added here and no others, and forgets them when it stops.</span>
				<span class="aq-spacer"></span>
				{#if modules > 0}
					<button class="btn sm" data-testid="lanxi-rescan" onclick={() => acq.rescan()} disabled={acq.scanning || !acq.connected}>
						{acq.scanning ? 'Asking' : 'Ask Again'}
					</button>
				{/if}
			</div>
			{#if modules > 0}
				<div class="aq-scroll">
					<table class="aq-table" data-testid="lanxi-device-table">
						<thead>
							<tr>
								<th><span class="visually-hidden">Use</span></th>
								<th>Address</th>
								<th>Type</th>
								<th>Serial</th>
								<th>Firmware</th>
								<th class="num">Inputs</th>
								<th>Sample Rates</th>
								{#if several}<th>Sets the Clock</th>{/if}
								<th>Kind</th>
								<th><span class="visually-hidden">Remove</span></th>
							</tr>
						</thead>
						<tbody>
							{#each lx.devices as d (d.id)}
								<tr class:on={draft.devices.includes(d.id)}>
									<td>
										<input type="checkbox" aria-label="Use the module at {d.id}" data-testid="lanxi-device-{d.id}" checked={draft.devices.includes(d.id)} disabled={disabled || (!!d.in_use && !draft.devices.includes(d.id))} onchange={(e) => acq.toggleDevice(d.id, e.currentTarget.checked)} />
									</td>
									<td class="mono">{d.id}{#if sel?.devices.includes(d.id)}<span class="inuse">In use</span>{/if}</td>
									<td>{d.product}</td>
									<td class="mono">{d.serial || '-'}</td>
									<td class="mono">{d.firmware}</td>
									<td class="num">{d.inputs.length}</td>
									<td>{rates(d.sample_rates_hz)}</td>
									{#if several}
										<td>{#if draft.devices.includes(d.id)}<input type="radio" name="lanxi-master" aria-label="{d.id} sets the clock" data-testid="lanxi-master-{d.id}" checked={draft.devices[0] === d.id} {disabled} onchange={() => acq.chooseMaster(d.id)} />{/if}</td>
									{/if}
									<td>
										{#if d.simulated}
											<span class="tag simulated" title="The emulator: no physical module is behind this address.">Emulator</span>
										{:else}
											<span class="tag physical">Physical</span> <span class="tag experimental">Experimental</span>
										{/if}
										{#if d.in_use}<span class="desc unavailable" data-testid="lanxi-busy-{d.id}">Another program has it ({d.in_use}).</span>{/if}
									</td>
									<td>{#if lx.addresses.includes(d.id)}{@render remove(d.id)}{/if}</td>
								</tr>
							{/each}
							{#each lx.unanswered as u (u.address)}
								<tr>
									<td></td>
									<td class="mono">{u.address}</td>
									<td colspan={several ? 7 : 6}><span class="desc unavailable" data-testid="lanxi-unanswered-{u.address}">{u.message}</span></td>
									<td>{@render remove(u.address)}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{/if}
			{#if several}
				<div class="address" data-testid="lanxi-ptp">
					<label for="lanxi-domain" class="lbl">PTP domain</label>
					<input id="lanxi-domain" class="field num" type="number" min="0" max="127" step="1" data-testid="lanxi-domain" value={draft.ptp.domain} {disabled} oninput={(e) => acq.choosePtp({ domain: e.currentTarget.valueAsNumber })} />
					<label for="lanxi-switch" class="lbl">Network switch</label>
					<select id="lanxi-switch" class="field switch" data-testid="lanxi-switch" value={draft.ptp.switch} {disabled} onchange={(e) => acq.choosePtp({ switch: e.currentTarget.value as 'ptp' | 'nonptp' })}>
						<option value="ptp">Set Up for PTP</option>
						<option value="nonptp">Not a PTP Switch</option>
					</select>
					<span class="aq-muted aq-small">The modules keep time by PTP. The domain is a number from 0 to 127 that nothing else on the network uses. How closely they keep time has not been measured.</span>
				</div>
			{/if}
			<form class="address" onsubmit={add}>
				<label for="lanxi-address" class="lbl">Module's IP address</label>
				<input id="lanxi-address" class="field mono" data-testid="lanxi-address" bind:value={address} placeholder="192.168.1.20" autocomplete="off" spellcheck="false" {disabled} {@attach (el: HTMLInputElement) => { if (adding) el.focus(); }} />
				<button class="btn sm" type="submit" data-testid="lanxi-add" disabled={!mayAdd || !address.trim()}>{acq.busy === 'Add Module' ? 'Asking' : 'Add'}</button>
				{#if modules === 0}<button class="btn ghost sm" type="button" data-testid="lanxi-add-cancel" onclick={() => (adding = false)}>Cancel</button>{/if}
				{#if canClaim}
					<span class="aq-muted aq-small">Take control to change the list.</span>
					<button class="btn sm" type="button" data-testid="lanxi-claim" onclick={() => acq.claim()} disabled={acq.busy === 'Take Control'}>Take Control</button>
				{/if}
			</form>
		</div>
	{/if}

</section>

{#snippet remove(at: string)}
	{@const used = sel?.kind === 'lanxi' && sel.devices.includes(at)}
	<button class="btn ghost sm" data-testid="lanxi-remove-{at}" aria-label="Remove {at}" title={used ? 'The module in use stays on the list.' : undefined} disabled={!mayAdd || used} onclick={() => acq.removeModule(at)}>Remove</button>
{/snippet}

{#snippet can(d: NiDevice)}
	<td data-testid="can-input-{d.id}">{d.inputs.length ? inputsOf(d) : '-'}</td>
	<td data-testid="can-output-{d.id}">{d.outputs.length ? outputsOf(d) : '-'}</td>
	<td data-testid="can-rate-{d.id}">{usable(d) ? (rateSpan(d.capabilities) ?? 'Not reported') : '-'}</td>
{/snippet}

{#snippet kind(d: NiDevice)}
	{#if d.simulated}
		<span class="tag simulated" title="The driver reports that no physical device is behind this name.">Driver-simulated</span>
	{:else}
		<span class="tag physical">Physical</span>
	{/if}
{/snippet}

<style>
	.kinds {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
		gap: var(--sp-3);
	}

	.kind {
		display: flex;
		align-items: flex-start;
		gap: var(--sp-3);
		padding: var(--sp-3);
		text-align: left;
		color: var(--text-1);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.kind:hover:not(:disabled) {
		border-color: var(--line-3);
	}

	.kind[aria-checked='true'] {
		border-color: var(--blue-2);
		box-shadow: inset 0 0 0 1px var(--blue-2);
		background: var(--blue-weak);
	}

	.kind:disabled {
		cursor: default;
	}

	.kind:disabled:not([aria-checked='true']) {
		opacity: 0.7;
	}

	.radio {
		flex: none;
		width: 16px;
		height: 16px;
		margin-top: 1px;
		border: 1.5px solid var(--line-3);
		border-radius: 50%;
	}

	.kind[aria-checked='true'] .radio {
		border-color: var(--blue-2);
		background: radial-gradient(circle, var(--blue-2) 0 4px, transparent 4.5px);
	}

	.body {
		display: flex;
		flex-direction: column;
		gap: 3px;
	}

	.name {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		font-weight: var(--weight-strong);
	}

	.desc {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.desc.unavailable {
		color: var(--amber-1);
	}

	.inuse {
		display: inline-block;
		margin-left: 6px;
		padding: 0 6px;
		font-family: var(--font-ui);
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--blue-1);
		border: 1px solid var(--blue-line);
		border-radius: 3px;
	}

	.devices {
		margin-top: var(--sp-4);
	}

	.address {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: var(--sp-2);
		margin-top: var(--sp-3);
	}

	.address .field {
		width: 22ch;
	}

	.address .field.num {
		width: 8ch;
	}

	.devhead {
		margin-bottom: var(--sp-2);
	}

	.devhead h3 {
		font-size: var(--text-sm);
	}

	tr.chassis td {
		background: var(--bg-2);
		font-weight: var(--weight-medium);
	}

	tr.module td:nth-child(2) {
		padding-left: 22px;
	}

	tr.on td {
		background: var(--blue-weak);
	}

	td input[type='checkbox'] {
		margin: 0;
		accent-color: var(--blue-2);
	}

	.tag {
		display: inline-block;
		padding: 1px 7px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		border-radius: 3px;
		white-space: nowrap;
	}

	.tag.simulated {
		color: var(--amber-1);
		border: 1px dashed var(--amber-2);
		background: repeating-linear-gradient(-45deg, transparent 0 4px, var(--amber-weak) 4px 7px);
	}

	.tag.physical {
		color: var(--text-on-accent);
		background: var(--blue-2);
		border: 1px solid var(--blue-2);
	}

	.tag.experimental {
		color: var(--amber-1);
		border: 1px solid var(--amber-line);
		background: var(--amber-weak);
	}

	td input[type='radio'] {
		margin: 0;
		accent-color: var(--blue-2);
	}
</style>
