/**
 * Whether the setup screens show their explanatory paragraphs (the `aq-lead` text under each
 * group's heading). Off by default, so a section opens on its fields; one toggle beside the
 * setup tabs shows them, and the choice is kept on this computer. Field help (a range, a usual
 * value) and every error and warning stay shown either way.
 *
 * HMI review, 2026-12-12: each setup tab opened on paragraphs of small grey text ahead of the
 * fields, and a new user had to read through them to find what to type.
 */
const KEY = 'hertzforge.setupHelp';

function stored(): boolean {
	try {
		return typeof localStorage !== 'undefined' && localStorage.getItem(KEY) === 'shown';
	} catch {
		return false;
	}
}

class SetupHelp {
	shown = $state(stored());

	toggle() {
		this.shown = !this.shown;
		try {
			localStorage.setItem(KEY, this.shown ? 'shown' : 'hidden');
		} catch {
			/* a private window keeps the choice for this session only */
		}
	}
}

export const setupHelp = new SetupHelp();
