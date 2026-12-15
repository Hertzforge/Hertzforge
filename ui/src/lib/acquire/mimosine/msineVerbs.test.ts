/**
 * The MIMO Sine run bar waits on a channel table the service restored across a restart: Arm and
 * Start say why before the click, not after the service refuses it.
 */
import { describe, expect, it } from 'vitest';
import { TABLE_RESTORED_WAIT } from '../actions';
import { msineBarActions, type MsineVerbContext } from './msineVerbs';

function ctx(over: Partial<MsineVerbContext> = {}): MsineVerbContext {
	const run = { state: 'configured' as const, phase: 'idle' as const, mode: 'auto' as const, test: 'sweep' as const, held: false };
	return { connected: true, controller: true, run, setup: 'applied', setupErrors: 0, busy: null, pending: null, ...over };
}

describe('MIMO Sine run bar on a restored channel table', () => {
	it('offers Arm and Start once the table is applied', () => {
		const a = msineBarActions(ctx());
		expect(a.arm.enabled).toBe(true);
		expect(a.start.enabled).toBe(true);
	});

	it('holds Arm and Start, with the reason, while the table is the restored one', () => {
		const a = msineBarActions(ctx({ tableRestored: true }));
		expect(a.arm).toMatchObject({ visible: true, enabled: false, reason: TABLE_RESTORED_WAIT });
		expect(a.start).toMatchObject({ visible: true, enabled: false, reason: TABLE_RESTORED_WAIT });
	});
});
