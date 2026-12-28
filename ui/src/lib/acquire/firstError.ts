/** The way from "12 errors" to the first of them: brought into view, and the keyboard put on it where it is a field. */
import { tick } from 'svelte';

/** A field in error, a row's count of its errors, or a finding in words. */
const WRONG = '[aria-invalid="true"], .count.err, .aq-findings .error';

export async function toFirstError(section: HTMLElement | null): Promise<void> {
	// the section named may only now be drawn, and opens at its top first
	await tick();
	const at = section?.querySelector<HTMLElement>(WRONG);
	if (!at) return;
	at.scrollIntoView({ block: 'center' });
	if (at.matches('input, select, textarea')) at.focus({ preventScroll: true });
}
