/**
 * The station's agent seat as the shell sees it, and the one gate every agent control goes
 * through.
 *
 * The control service says in `session.state` and `session.changed` (`agent_seat`) whether the
 * station's agent seat is on and the highest level its site allows an agent client. The shell
 * keeps that in one store value (`AcquireState.agentSeat`). A control that acts on the agent
 * seat (handing it off, approving a request, marking the setup ready) is shown only when
 * `agentControlsShown` says so, or inside `AgentGate.svelte`, which asks it: while the seat is
 * off, or the service does not say (a service from before the seat), no such control renders.
 */
import type { AgentSeatState } from '$lib/protocol/types';

/** The seat off: what the shell assumes until the service says otherwise. */
export const SEAT_OFF: AgentSeatState = Object.freeze({ enabled: false, ceiling: 0 });

/** The `agent_seat` member as the service sent it, or `SEAT_OFF` when it is missing or malformed. */
export function agentSeatOf(v: unknown): AgentSeatState {
	if (typeof v !== 'object' || v === null) return SEAT_OFF;
	const { enabled, ceiling } = v as Record<string, unknown>;
	if (typeof enabled !== 'boolean' || typeof ceiling !== 'number' || !Number.isInteger(ceiling) || ceiling < 0 || ceiling > 3) return SEAT_OFF;
	return enabled ? { enabled, ceiling } : SEAT_OFF;
}

/** Whether agent controls may be shown: only while the station's agent seat is on. */
export function agentControlsShown(seat: AgentSeatState | null | undefined): boolean {
	return seat?.enabled === true;
}
