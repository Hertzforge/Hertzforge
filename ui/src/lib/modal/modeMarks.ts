import { formatFixed } from '$lib/viz/format';
import type { PaneMarks } from '$lib/viz/paneOptions';
import { DASH_STYLES } from '$lib/viz/roles';

/**
 * A dotted line at each confirmed mode on the fit's CMIF, labeled with its frequency to the
 * digits the modes table shows, so the plot says where modes already stand.
 */
export function modeMarks(modes: readonly { frequency: number }[]): PaneMarks {
	return {
		lines: modes.map((mode) => ({ x: mode.frequency, label: `${formatFixed(mode.frequency, 5)} Hz`, dash: DASH_STYLES.dotted.dash })),
		points: [],
		box: []
	};
}
