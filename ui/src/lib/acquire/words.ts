/**
 * Plain words for the Random control surface: states, phases, outcomes, trips, alarms and
 * refusals. A refusal is shown by a heading chosen from its `reason` and the service's own
 * `message`, verbatim (the protocol's rule: a client branches on `reason`, never parses
 * `message`). Display only: nothing here computes a number.
 */

import { readOut } from './entryUnits.svelte';
import { RequestError } from '$lib/protocol/client.svelte';
import type {
	Alarm,
	LawFaultReason,
	LogKind,
	RandomLiveHead,
	RandomModelPhase,
	RandomOutcome,
	RandomPhase,
	RandomRunState,
	RandomState,
	RefusalReason,
	Status,
	Trip,
	StationClass
} from '$lib/protocol/types';
import { formatNumber, counted } from '$lib/viz/format';

/** A signed dB value: "+3.0 dB", "-12.0 dB". */
export function db(v: number | null | undefined, digits = 1): string {
	if (v === null || v === undefined || !Number.isFinite(v)) return '-';
	const s = Math.abs(v).toFixed(digits);
	const sign = Number(s) === 0 ? '' : v > 0 ? '+' : '-';
	return `${sign}${s} dB`;
}

/**
 * The level a run's readout shows. While the run lives, the level the drive is at and the level
 * commanded. Once it has ended, the last level in force (the end's) and nothing commanded: the last
 * frame and state hold the stop ramp's tail, which is never shown as the run's level.
 */
export function levelReadout(level: number | null, commanded: number | null, end: { level_db: number | null } | null | undefined): { level: number | null; commanded: number | null; ended: boolean } {
	if (end) return { level: end.level_db, commanded: null, ended: true };
	return { level, commanded, ended: false };
}

/** Run clock: "42.0 s" under a minute, "12:05" from a minute, "1:02:05" from an hour. */
export function clock(seconds: number | null | undefined): string {
	if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '-';
	if (seconds < 60) return `${seconds.toFixed(1)} s`;
	const t = Math.floor(seconds);
	const h = Math.floor(t / 3600);
	const m = Math.floor((t % 3600) / 60);
	const s = String(t % 60).padStart(2, '0');
	return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}

export const STATE_WORDS: Record<RandomRunState, string> = {
	unconfigured: 'Setup Not Applied',
	configured: 'Ready to Arm',
	blocked: 'Blocked',
	armed: 'Armed',
	running: 'Running',
	review: 'Holding for Review',
	stopping: 'Stopping',
	finished: 'Finished'
};

/** The phases every test type has while it starts from a stored model. */
export const MODEL_PHASE_WORDS: Record<RandomModelPhase, string> = {
	model_check: 'Holding for the check of the stored model',
	check_burst: 'Check of the stored model'
};

/** What a run is doing in one of those phases, for the line above the plots; null in any other. */
export function modelRunNow(phase: string | null | undefined): { mark: 'hold' | 'identify'; text: string; tone: 'info' } | null {
	if (phase === 'model_check') return { mark: 'hold', text: 'Holding for the check of the stored model, nothing driving', tone: 'info' };
	if (phase === 'check_burst') return { mark: 'identify', text: 'Playing the check of the stored model', tone: 'info' };
	return null;
}

const PHASE_WORDS: Record<RandomPhase | RandomModelPhase, string> = {
	idle: 'Idle',
	feasibility_blocked: 'Exceeds the shaker ratings',
	armed: 'Station open, nothing driven',
	sysid: 'System identification',
	coherence_gate: 'Coherence check',
	engaged: 'Level schedule',
	full_level: 'Full level',
	awaiting_review: 'Identification done, waiting for you',
	ramping_down: 'Ramping down',
	stopped: 'Stopped',
	aborted: 'Aborted',
	coherence_hold: 'Held at the coherence check',
	...MODEL_PHASE_WORDS
};

/** The controller's phase in words; a phase this shell does not know is shown as named. */
export function phaseWord(phase: string | null | undefined): string {
	if (!phase) return '-';
	return PHASE_WORDS[phase as RandomPhase] ?? phase.replaceAll('_', ' ').replace(/^./, (c) => c.toUpperCase());
}

export const OUTCOME_WORDS: Record<RandomOutcome, string> = {
	completed: 'Completed',
	operator_stop: 'Stopped on Command',
	operator_abort: 'Aborted on Command',
	safe_stop: 'Stopped: Nobody Held Control',
	aborted: 'Aborted by a Protection',
	held: 'Held at the Coherence Check',
	sysid_level_unreachable: 'Stopped: Identification Level Not Reached',
	fault: 'Stopped on a Fault',
	law_fault: 'Stopped: No Usable Drive From the Control Law',
	reset: 'Reset Before Start',
	cleared: 'Cleared Before Start',
	start_withdrawn: 'Start Withdrawn: Station Not Ready'
};

/** Every outcome but a completed schedule, the operator's own stop and a reset or clear before start is shown as an abort. */
export function outcomeTone(outcome: RandomOutcome | (string & {})): Status {
	if (outcome === 'completed') return 'pass';
	// Playback's controlled stop is the operator's, as `operator_stop` is everywhere else
	// a Modal Test's End Test is the operator's too
	if (outcome === 'operator_stop' || outcome === 'stopped' || outcome === 'ended') return 'info';
	// an armed Random run reset or cleared before it drove
	if (outcome === 'reset' || outcome === 'cleared') return 'info';
	return 'fail';
}

export const TRIP_WORDS: Record<Trip['kind'], string> = {
	envelope: 'Envelope Abort',
	kinematic: 'Kinematic Abort',
	drive_vrms: 'Drive Abort',
	divergence: 'Divergence Abort',
	law_fault: 'Control Law Stop',
	signal_lost: 'Control Signal Lost'
};

/** What was wrong with the control law's last unusable output, in words. */
export const LAW_FAULT_WORDS: Record<LawFaultReason, string> = {
	error: 'The control law reported an error',
	panicked: 'The control law failed while computing',
	over_budget: 'The control law took longer than its time budget',
	wrong_length: 'The drive had the wrong number of lines',
	non_finite: 'The drive was not a number',
	negative: 'The drive had a negative value',
	non_finite_level: 'The level was not a number',
	over_memory: 'The control law asked for more memory than its cap',
	bad_diagnostics: 'The control law reported diagnostics that broke the output rules'
};

const AXIS_WORDS = { accel: 'Acceleration', velocity: 'Velocity', displacement: 'Displacement' } as const;
const AXIS_UNITS = { accel: 'g', velocity: 'in/s', displacement: 'mil' } as const;

/** The trip's facts as labeled values, the axis first for a kinematic trip. */
export function tripFacts(trip: Trip): { label: string; value: string }[] {
	const common = [
		{ label: 'At level', value: db(trip.at_level_db) },
		{ label: 'At loop', value: String(trip.at_loop) }
	];
	switch (trip.kind) {
		case 'envelope':
			return [
				{ label: 'Lines outside the abort band', value: String(trip.abort_lines) },
				{ label: 'Worst line', value: db(trip.worst_db) },
				...(trip.drive_ceiling_vrms === undefined ? [] : [{ label: 'Drive held at ceiling', value: `${formatNumber(trip.drive_ceiling_vrms, 4)} V rms` }]),
				...common
			];
		case 'kinematic':
			return [
				{ label: 'Axis', value: AXIS_WORDS[trip.axis] ?? trip.axis },
				{ label: 'Channel', value: String(trip.channel) },
				{ label: 'Value', value: readOut(trip.value, AXIS_UNITS[trip.axis] ?? '').trim() },
				{ label: 'Limit', value: readOut(trip.limit, AXIS_UNITS[trip.axis] ?? '').trim() },
				...common
			];
		case 'drive_vrms':
			return [{ label: 'Drive', value: `${formatNumber(trip.realized_vrms, 4)} V rms` }, { label: 'Limit', value: `${formatNumber(trip.limit_vrms, 4)} V rms` }, ...common];
		case 'divergence':
			return [{ label: 'Loops in a row', value: String(trip.consecutive_loops) }, { label: 'Diverging lines', value: String(trip.divergent_bins) }, ...common];
		case 'law_fault':
			return [{ label: 'Loops in a row', value: String(trip.consecutive) }, { label: 'Last problem', value: LAW_FAULT_WORDS[trip.reason] ?? trip.reason }, ...common];
		case 'signal_lost':
			return [
				{ label: 'Channel', value: String(trip.channel) },
				{ label: 'Against what it read before', value: db(trip.level_db) },
				{ label: 'For', value: `${formatNumber(trip.seconds, 3)} s` },
				{ label: 'Check', value: 'The amplifier, and this channel\'s cable and gauge' },
				...common
			];
	}
	return common;
}

export function alarmText(a: Alarm, channelName?: (index: number) => string): string {
	if (a.kind === 'envelope') return `${a.lines} ${a.lines === 1 ? 'line' : 'lines'} outside the alarm band, worst ${db(a.worst_db)}`;
	if (a.kind === 'overload') return `${channelName?.(a.channel) ?? `Channel ${a.channel}`} reached the top of its range`;
	return 'Alarm';
}

/** What the Inputs card's Range column means, for its heading's tooltip. */
export const RANGE_MEANING = 'OK, or Overload once the input reaches the top of its range in this run: 90 % of it in the run, or 98 % at the station.';

/** The Inputs card's note while inputs are in overload: which, and what it means; null when none is. */
export function overloadNote(channels: number[]): string | null {
	if (!channels.length) return null;
	const which = channels.length === 1 ? `channel ${channels[0]} reached the top of its range` : `channels ${channels.join(', ')} reached the top of their range`;
	return `Overload: ${which} during this run (90 % of it in the run, or 98 % at the station).`;
}

/** The level card's status line: what the run is doing now, in plain words. */
export interface LevelStatus {
	/** The shape beside the words: no meaning rests on the color alone. */
	mark: 'idle' | 'armed' | 'identify' | 'hold' | 'control' | 'ramp' | 'stop' | 'done' | 'ended';
	text: string;
	tone: Status;
}

/** The run is moving to a new level: the drive is not yet where it was commanded. */
export function ramping(frame: Pick<RandomLiveHead, 'level_db' | 'commanded_db'> | null): boolean {
	return !!frame && frame.level_db !== null && frame.commanded_db !== null && Math.abs(frame.level_db - frame.commanded_db) > 0.05;
}

export function levelStatus(run: RandomState | null, frame: RandomLiveHead | null): LevelStatus {
	const state = run?.state ?? 'unconfigured';
	const f = frame && run && frame.run_id === run.run_id ? frame : null;
	switch (state) {
		case 'unconfigured':
			return { mark: 'idle', text: 'Setup not applied', tone: 'info' };
		case 'configured':
			return { mark: 'idle', text: 'Set up, not started', tone: 'info' };
		case 'blocked':
			return { mark: 'hold', text: "Blocked: the profile exceeds the shaker's ratings", tone: 'warn' };
		case 'armed':
			return { mark: 'armed', text: 'Armed, nothing driving', tone: 'info' };
		case 'review':
			return modelRunNow(run?.phase) ?? { mark: 'hold', text: 'Holding for review', tone: 'info' };
		case 'stopping':
			return { mark: 'stop', text: f?.level_db !== null && f?.level_db !== undefined ? `Stopping, ramping down from ${db(f.level_db)}` : 'Stopping', tone: 'info' };
		case 'finished': {
			const outcome = run?.end?.outcome;
			if (!outcome) return { mark: 'ended', text: 'Finished', tone: 'info' };
			const tone = outcomeTone(outcome);
			return { mark: tone === 'pass' ? 'done' : 'ended', text: OUTCOME_WORDS[outcome], tone };
		}
		case 'running':
			break;
	}
	const now = modelRunNow(run?.phase);
	if (now) return now;
	if (run?.phase === 'sysid') return { mark: 'identify', text: `Identifying the system at ${db(run.level_db)} against the reference`, tone: 'info' };
	if (run?.phase === 'coherence_gate') return { mark: 'identify', text: 'Checking the coherence', tone: 'info' };
	if (ramping(f)) return { mark: 'ramp', text: `Ramping to ${db(f?.commanded_db)}`, tone: 'info' };
	const level = f?.level_db ?? run?.level_db ?? null;
	if (run?.phase === 'full_level') return { mark: 'control', text: `Controlling at full level, ${db(level)}`, tone: 'pass' };
	return { mark: 'control', text: `Controlling at ${db(level)}`, tone: 'pass' };
}

/** The control against its limits at a run's last control loop, as the end of the run says it. */
export function limitsVerdict(lines: { alarm: number; abort: number }): { status: 'pass' | 'warn'; text: string } {
	const of = (n: number) => `${n} ${n === 1 ? 'line' : 'lines'}`;
	if (lines.abort > 0) return { status: 'warn', text: `Control ended with ${of(lines.abort)} outside abort` };
	if (lines.alarm > 0) return { status: 'warn', text: `Control ended with ${of(lines.alarm)} outside alarm, none outside abort` };
	return { status: 'pass', text: 'Control ended within alarm and abort' };
}

export const LOG_WORDS: Record<LogKind, string> = {
	state: 'State',
	feasibility: 'Feasibility',
	override: 'Override',
	station: 'Station',
	gate: 'Gate',
	level: 'Level',
	alarm: 'Alarm',
	overload: 'Overload',
	trip: 'Trip',
	note: 'Note',
	pulse: 'Pulse',
	law: 'Control Law',
	record: 'Recording',
	seat: 'Seat',
	agent_note: 'Agent',
	sequence: 'Sequence',
	model: 'Stored Model'
};

// ---------------------------------------------------------------------------------------------
// The run's record

/** The last part of a folder's path, whichever separator the service's machine uses. */
export function folderName(path: string): string {
	const parts = path.split(/[\\/]+/).filter(Boolean);
	return parts.at(-1) ?? path;
}

/**
 * The notice while the run's record has a problem: the run goes on. Once the run has ended, what
 * went wrong stays said, in the past. Null when there is no problem.
 */
export function recordProblem(record: { problem: string | null } | null | undefined, ended = false): { title: string; text: string } | null {
	const problem = record?.problem?.trim();
	if (!problem) return null;
	const said = `${problem.replace(/^./, (c) => c.toUpperCase())}${/[.!?]$/.test(problem) ? '' : '.'}`;
	return ended ? { title: 'Recording Had a Problem', text: said } : { title: 'Recording Has a Problem', text: `The run goes on. ${said}` };
}

// ---------------------------------------------------------------------------------------------
// Refusals

const REFUSAL_TITLES: Record<RefusalReason, string> = {
	format_leaves_out: 'Not All Would Be Saved',
	bringing_back: 'The Project Is Being Brought Back',
	file_changed: 'The File Changed',
	file_exists: 'The File Is Already There',
	name_too_long: 'The Name Is Too Long',
	other_project: 'Another Project Is Open',
	setup_changed: 'The Setup of the Test Has Changed',
	voids_signature: 'A Signature Would Not Stand',
	bad_params: 'Request Not Accepted',
	not_controller: 'This Screen Is Observing',
	controller_held: 'Another Screen Has Control',
	run_active: 'A Run Is Live',
	not_configured: 'Setup Not Applied',
	run_finished: 'The Run Has Finished',
	wrong_state: 'Not Available Now',
	manual_mode_required: 'Manual Mode Needed',
	not_a_rung: 'Not a Level of the Schedule',
	feasibility_exceeded: 'Exceeds the Shaker Ratings',
	override_not_needed: 'No Override Needed',
	above_spec_unconfirmed: 'Above the Test Spec',
	arm_refused: 'The Station Refused to Arm',
	ni_driver_unavailable: 'NI-DAQmx Is Not Installed',
	no_ni_devices: 'No NI Devices Found',
	dt9837_driver_unavailable: 'The DT9837A Driver Is Not Installed',
	no_dt9837_devices: 'No DT9837A Found',
	device_not_chosen: 'Choose a Device',
	unsupported_product: 'Not a DT9837A',
	no_lanxi_addresses: 'No LAN-XI Module Added',
	lanxi_no_answer: 'No LAN-XI Module Answered',
	lanxi_hardware_off: 'This Build Runs No LAN-XI Module',
	experimental_not_acknowledged: 'Confirm the Experimental Station',
	scan_failed: 'The Device Scan Failed',
	devices_absent: 'Devices Not Found',
	mixed_simulated_and_real: 'Simulated and Physical Devices Mixed',
	mixed_timing_families: 'Devices Cannot Share One Clock',
	not_enough_channels: 'Not Enough Channels',
	hardware_busy: 'The Hardware Is In Use',
	stale_revision: 'The Channel Table Changed',
	table_invalid: 'The Channel Table Has Errors',
	table_not_applied: 'The Channel Table Is Not Applied',
	nothing_to_apply: 'The Channel Table Is Already Applied',
	config_invalid: 'The Setup Has Errors',
	shaker_record_invalid: 'The Shaker Record Does Not Read',
	setup_invalid: 'The Setup Has Errors',
	gate_failed: 'Identification Failed a Gate',
	prediction_exceeded: 'A Drive Is Predicted Over Its Ceiling',
	law_import_failed: 'The Law Was Not Imported',
	catalog_unavailable: 'The Law Catalog Cannot Be Read',
	law_unknown: 'The Law Is Not in the Catalog',
	law_params_invalid: 'The Law Parameters Are Not Valid',
	law_check_unsupported: 'This Law Cannot Be Checked Here',
	law_check_running: 'A Law Check Is Already Running',
	law_check_not_recorded: 'The Check Was Not Recorded',
	law_not_checked: 'The Law Has Not Passed Its Check',
	shutting_down: 'The Control Service Is Shutting Down',
	record_unwritable: "The Run's Record Cannot Be Written",
	start_withdrawn: 'The Station Was Not Ready in Time'
};

/** Refusals of one test type's own methods (classical shock's, Sine's, TWR's, Explorer's), beside the shared ones. */
const MORE_REFUSAL_TITLES: Record<string, string> = {
	not_yet: 'Not Yet',
	series_simulator_only: 'Simulator Only',
	series_running: 'A Series Has the Station',
	sequence_running: 'A Sequence Has the Station',
	bad_series: 'The Series Cannot Be Loaded',
	bad_plan: 'The Series Cannot Be Built',
	no_series: 'No Series Is Loaded',
	not_signed: 'Not Signed',
	already_started: 'Already Started',
	nothing_to_sign: 'Nothing Waits for a Signature',
	not_what_is_signed: 'Not What Was Shown',
	not_shown: 'It Cannot Be Shown',
	would_stop: 'The Series Would Stop',
	same_person: 'Another Person Must Sign',
	not_stopped: 'The Series Is Not Stopped',
	not_offered: 'Not Offered Here',
	no_reason: 'A Reason Is Needed',
	not_running: 'No Step Is Under Way',
	stopped_meanwhile: 'Stopped Meanwhile',
	run_held: 'The Test Is Still Held',
	record_altered: 'The Record Was Altered',
	record_not_written: 'The Record Could Not Be Written',
	record_unreadable: 'The Record Could Not Be Read',
	wrong_mode: 'Not in This Ladder Mode',
	drive_ceiling: 'Over the Drive Abort',
	not_a_sweep: 'Not a Sweep',
	out_of_band: 'Outside the Band',
	adjust_refused: 'Parameter Not Changed',
	reference_unreadable: 'The Reference Could Not Be Read',
	not_converged: 'The Level Has Not Met Its Gate',
	coherence_hold: 'Held at the Coherence Floor',
	level_zero: 'The Level Is 0 V',
	no_model: 'No Stored Model Is Loaded',
	model_held: 'The Run Holds a Stored Model',
	model_incomplete: 'The Model Is Not Complete',
	model_exists: 'The Folder Is Already There',
	model_damaged: 'The Model Is Damaged',
	model_unreadable: 'The Model Could Not Be Read',
	model_hash_mismatch: 'Another Model Than the One Named',
	model_mismatch: 'The Model Is Not of This Test',
	model_grid: 'The Model Does Not Fit This Test\'s Lines',
	model_incomplete_lines: 'The Model Lacks Lines This Test Needs',
	start_at_level_refused: 'Start at Level Is Not Allowed Here',
	refresh_not_built: 'Not Offered',
	acknowledgment_awaited: 'A Person Goes On First',
	check_playing: 'The Check Is Playing',
	no_check_left: 'No Check Is Left in This Run',
	model_simulated: 'The Model Is of the Simulator',
	model_computed: 'The Model Was Not Measured',
	model_hardware_off: 'Starting From a Model Is Off on Hardware',
	model_hold_not_recorded: 'The Register of Holds Cannot Be Written',
	person_only: 'Only a Person Can Do This',
	simulator_only: 'Only on the Simulator',
	protected_setting: 'A Person Sets This',
	ceiling_needs_person: 'A Person Raises the Ceiling',
	nothing_measured: 'Nothing Is Measured Yet',
	nothing_to_survey: 'Nothing to Survey Again',
	no_such_burst: 'No Burst by That Number',
	no_such_level: 'That Level Was Not Measured',
	model_other_structure: 'The Model Is of Another Simulated Structure',
	model_is_refresh: 'This Is a Refresh of Another Model',
	no_recent_check: 'No Recent Check Can Stand In',
	start_at_level_not_offered: 'This Test Type Has No Start at Level'
};

/** Why a live law parameter was not changed (`adjust_refused`'s `why`). */
const ADJUST_WHY: Record<string, string> = {
	unknown_key: 'The law has no parameter by that name.',
	not_live: 'That parameter is fixed for the run.',
	out_of_range: "The value is outside the parameter's range.",
	law_refused: 'The control law refused the value.'
};

export function refusalTitle(reason: string | null | undefined, code?: string): string {
	if (reason && reason in REFUSAL_TITLES) return REFUSAL_TITLES[reason as RefusalReason];
	if (reason && reason in MORE_REFUSAL_TITLES) return MORE_REFUSAL_TITLES[reason];
	switch (code) {
		case 'timeout':
			return 'No Answer in Time';
		case 'disconnected':
		case 'offline':
			return 'Not Connected';
		case 'unknown_method':
			return 'Not Supported by This Service';
		case 'internal':
			return 'The Service Failed';
		default:
			return 'Not Done';
	}
}

const some = (v: unknown, noun: string): string => (typeof v === 'number' ? counted(v, noun) : `- ${noun}s`);
const list = (v: unknown): string => (Array.isArray(v) ? v.map(String).join(', ') : String(v));

/** What a person does when the service's register of holds cannot be written. */
export const REGISTER_HELP = "Check that the data folder's disk is there and has room, and that its folder model_holds may be written. Leave the control service running: a hold that waits to be written is tried every two seconds, and is lost when the service is closed before.";

/** The facts a refusal carries, in words. Only the facts the protocol names are shown. */
export function refusalFacts(reason: string | null | undefined, detail: Record<string, unknown> | undefined): string[] {
	if (reason === 'model_hold_not_recorded') return ['Nothing was played by this request.', 'When another service is using the register, ask again in a moment.', REGISTER_HELP];
	if (!detail) return [];
	const out: string[] = [];
	const has = (k: string) => detail[k] !== undefined && detail[k] !== null;
	switch (reason) {
		case 'not_controller':
		case 'controller_held':
		case 'hardware_busy':
			if (has('holder')) out.push(`Held by ${String(detail.holder)}`);
			break;
		case 'run_active':
			if (has('run_id')) out.push(`Run ${String(detail.run_id)}`);
			break;
		case 'run_finished':
			if (has('outcome')) out.push(`Outcome: ${OUTCOME_WORDS[detail.outcome as RandomOutcome] ?? String(detail.outcome)}`);
			break;
		case 'wrong_state':
			if (has('state')) out.push(`State: ${STATE_WORDS[detail.state as RandomRunState] ?? String(detail.state)}, ${phaseWord(String(detail.phase ?? ''))}`);
			break;
		case 'manual_mode_required':
			if (has('mode')) out.push(`Ladder mode: ${String(detail.mode)}`);
			break;
		case 'not_a_rung':
			if (has('levels_db')) out.push(`Schedule levels: ${list(detail.levels_db)} dB`);
			break;
		case 'devices_absent':
			if (has('missing')) out.push(`Missing: ${list(detail.missing)}`);
			if (has('found')) out.push(`Found: ${list(detail.found)}`);
			break;
		case 'mixed_simulated_and_real':
			if (has('simulated')) out.push(`Driver-simulated: ${list(detail.simulated)}`);
			if (has('real')) out.push(`Physical: ${list(detail.real)}`);
			break;
		case 'mixed_timing_families':
			if (has('families')) out.push(`Clock families: ${list(detail.families)}`);
			break;
		case 'not_enough_channels':
			out.push(`Needed ${some(detail.want_inputs, 'input')} and ${some(detail.want_outputs, 'output')}; the devices have ${String(detail.have_inputs ?? '-')} and ${String(detail.have_outputs ?? '-')}`);
			break;
		case 'stale_revision':
			if (has('current')) out.push(`The service holds revision ${String(detail.current)}; these edits started from revision ${String(detail.provided ?? '-')}`);
			break;
		case 'bad_params':
			if (has('param')) out.push(`Parameter: ${String(detail.param)}`);
			break;
		case 'not_yet':
			if (has('seconds')) out.push(`Ready in ${String(detail.seconds)} s`);
			break;
		case 'wrong_mode':
			if (has('mode')) out.push(`Ladder mode: ${String(detail.mode)}`);
			break;
		case 'drive_ceiling':
			// TWR has no drive abort: its refusal names the ceiling.
			if (has('vpk') && has('ceiling_vpk')) out.push(`Drive ${String(detail.vpk)} V pk at ${String(detail.level_db ?? '-')} dB; the drive ceiling is ${String(detail.ceiling_vpk)} V pk`);
			else if (has('ceiling_vpk')) out.push(`At ${String(detail.level_db ?? '-')} dB the drive would pass the drive ceiling, ${String(detail.ceiling_vpk)} V pk`);
			else if (has('vpk')) out.push(`Drive ${String(detail.vpk)} V pk at ${String(detail.level_db ?? '-')} dB; the drive abort is ${String(detail.abort_vpk ?? '-')} V pk`);
			break;
		case 'not_converged':
			if (has('gate_pct')) out.push(`Gate: ${String(detail.gate_pct)}% rms error`);
			break;
		case 'law_not_checked':
			if (has('tool_version') && has('current')) out.push(`Checked with ${String(detail.tool_version)}; the check in force is ${String(detail.current)}`);
			break;
		case 'coherence_hold':
			if (has('coherence_mean') && has('min_mean_coherence')) out.push(`Mean coherence ${String(detail.coherence_mean)}, under ${String(detail.min_mean_coherence)}`);
			break;
		case 'reference_unreadable':
			if (has('line')) out.push(`Line ${String(detail.line)}`);
			if (has('path')) out.push(`File: ${String(detail.path)}`);
			break;
		case 'not_a_sweep':
			if (has('test')) out.push(`Test: ${String(detail.test)}`);
			break;
		case 'out_of_band':
			if (Array.isArray(detail.band_hz)) out.push(`Band: ${String(detail.band_hz[0])} to ${String(detail.band_hz[1])} Hz`);
			break;
		case 'record_unwritable':
			if (has('path')) out.push(`Path: ${String(detail.path)}`);
			if (has('reason')) out.push(`Reason: ${String(detail.reason)}`);
			break;
		case 'adjust_refused':
			if (has('key')) out.push(`Parameter: ${String(detail.key)}`);
			if (has('why')) out.push(ADJUST_WHY[String(detail.why)] ?? String(detail.why));
			break;
	}
	return out;
}

export interface Refusal {
	/** What the operator asked for, in words ("Arm", "Take Control"). */
	verb: string;
	reason: string | null;
	code: string;
	title: string;
	/** The service's words, shown verbatim. */
	message: string;
	facts: string[];
	detail: Record<string, unknown> | undefined;
}

/** A request that was not answered in time, without the request's own name: the operator needs to know it may still be under way. */
function noAnswerWords(message: string): string {
	const s = /within (\d+) s/.exec(message)?.[1];
	return `The service did not answer${s ? ` within ${s} s` : ' in time'}. It may still be at work on it: look at the state shown before you try again.`;
}

export function toRefusal(verb: string, err: unknown): Refusal {
	if (err instanceof RequestError) {
		// A drive-ceiling refusal that names the ceiling (TWR's) is over the ceiling, not an abort.
		const ceiling = (err.reason as string | undefined) === 'drive_ceiling' && err.detail?.ceiling_vpk !== undefined;
		return {
			verb,
			reason: err.reason ?? null,
			code: err.code,
			title: ceiling ? 'Over the Drive Ceiling' : refusalTitle(err.reason, err.code),
			message: err.code === 'timeout' ? noAnswerWords(err.message) : err.message,
			facts: refusalFacts(err.reason, err.detail),
			detail: err.detail
		};
	}
	const message = err instanceof Error ? err.message : String(err);
	return { verb, reason: null, code: 'internal', title: refusalTitle(null, 'internal'), message, facts: [], detail: undefined };
}

/** The station a test screen's runs drive, for its header: the simulator is named as such. */
export function stationWords(source: { source: 'SIM' | 'HARDWARE'; cls: StationClass } | null): { text: string; sim: boolean } | null {
	if (!source) return null;
	switch (source.cls) {
		case 'sim':
			return { text: 'Simulator', sim: true };
		case 'ni_simulated':
			return { text: 'NI simulated device', sim: true };
		case 'ni_real':
			return { text: 'NI hardware', sim: false };
		case 'dt9837_emulated':
			return { text: 'DT9837A emulator', sim: true };
		case 'dt9837_real':
			return { text: 'DT9837A hardware', sim: false };
		case 'lanxi_emulated':
			return { text: 'LAN-XI emulator', sim: true };
		case 'lanxi_real':
			return { text: 'LAN-XI hardware, experimental', sim: false };
	}
}

/**
 * The setup footer's sentence once nothing is missing: how many warnings are left
 * to read, and on which tabs. "The setup checks clean, with 1 warning" read as a
 * contradiction to a new user (HMI review, 2026-12-12), and did not say where the
 * warning was.
 */
export function readyNote(tabs: { label: string; warnings: number }[], first: string | null = null): string {
	return first ? `1 thing before a run: ${first}` : `${nothingMissing(tabs)} Proceed to Run applies the setup.`;
}

/** That nothing is missing, with the warnings left to read and the tabs they are on: what a setup's summary and its footer both say. */
export function nothingMissing(tabs: { label: string; warnings: number }[]): string {
	const warned = tabs.filter((t) => t.warnings > 0);
	const n = warned.reduce((s, t) => s + t.warnings, 0);
	if (n === 0) return 'Nothing is missing.';
	const where = warned.map((t) => t.label);
	const on = where.length === 1 ? where[0] : `${where.slice(0, -1).join(', ')} and ${where[where.length - 1]}`;
	return `Nothing is missing; ${n === 1 ? '1 warning' : `${n} warnings`} to read on ${on}.`;
}
