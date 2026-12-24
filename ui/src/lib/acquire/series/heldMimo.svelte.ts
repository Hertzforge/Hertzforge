/**
 * MIMO Random's working state, for a run that may belong to a test series: while one is under way
 * the run's own screen does not offer to go on past a check, which the control service would
 * refuse. The person decides on the Series board.
 */
import { MimoState } from '../mimo/mimoStore.svelte';
import { BELONGS } from './seriesWords';

export class HeldMimoState extends MimoState {
	/** Whether a series is under way; the shell sets it once it has both. */
	inSeries: () => boolean = () => false;

	override get modelAcknowledgeWhy(): string | null {
		return this.inSeries() ? BELONGS : super.modelAcknowledgeWhy;
	}

	override get modelCheckWhy(): string | null {
		return this.inSeries() ? BELONGS : super.modelCheckWhy;
	}
}
