/**
 * The template Generate Report starts from is the analysis service's to choose
 * (`report.templates`), after the module the person came from and, from Acquire & Control, its
 * test. The service names a test as a run's manifest names it; the shell's screens name tests the
 * same way, except Classical Shock's.
 */
import type { AcquireView } from '$lib/acquire/testTypes.svelte';

/** The test Acquire & Control's screen `screen` is for, as `report.templates` names it; null off a test's screen, and on a series', which is of many tests. */
export function testOfScreen(screen: AcquireView | null): string | null {
	if (screen === null || screen === 'chooser' || screen === 'configure' || screen === 'calibrate' || screen === 'series') return null;
	return screen === 'shock' ? 'classical_shock' : screen;
}
