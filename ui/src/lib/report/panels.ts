import type { View } from '$lib/protocol/types';

/**
 * What a figure of small plots draws against what, said once under them all, as in "Acceleration
 * (g²/Hz) against Frequency (Hz)". Of plots in several units it names none, and says where each
 * plot has its own.
 */
export function axesSaid(views: readonly View[]): string {
	const drawn = views.flatMap((view) => (view.view === 'spectrum' ? [view] : []));
	if (!drawn.length) return '';
	const x = drawn[0].x;
	const across = x.unit ? `${x.label} (${x.unit})` : x.label;
	const names = [...new Set(drawn.map((view) => view.y.label))];
	const units = [...new Set(drawn.map((view) => view.y.unit))];
	const up = names.length > 1 ? 'Level' : names[0];
	if (units.length > 1) return `${up} against ${across}; each plot's unit is in its title`;
	return `${units[0] ? `${up} (${units[0]})` : up} against ${across}`;
}
