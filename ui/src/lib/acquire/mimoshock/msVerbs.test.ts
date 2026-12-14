/**
 * MIMO Shock's run bar from the desktop app (HMI pass, 2026-12-14): on a channel table the
 * service restored after a restart, Arm and Start wait and say why, as on the other screens.
 */
import { describe, expect, it } from 'vitest';
import { TABLE_RESTORED_WAIT } from '../actions';
import { msBarActions, type MsVerbContext } from './msVerbs';

const ctx = (over: Partial<MsVerbContext> = {}): MsVerbContext => ({
	connected: true,
	controller: true,
	run: { state: 'configured', phase: null, mode: 'auto', next_pulse_s: null, review: null } as unknown as MsVerbContext['run'],
	setup: 'applied',
	setupErrors: 0,
	busy: null,
	pending: null,
	acknowledgement: '',
	...over
});

describe('MIMO Shock run bar on a restored channel table', () => {
	it('offers Start on an applied table', () => {
		expect(msBarActions(ctx()).start).toMatchObject({ visible: true, enabled: true });
	});

	it('holds Arm and Start, with the reason, on a restored table', () => {
		const a = msBarActions(ctx({ tableRestored: true }));
		for (const v of [a.arm, a.start]) expect(v).toMatchObject({ visible: true, enabled: false, reason: TABLE_RESTORED_WAIT });
	});
});
