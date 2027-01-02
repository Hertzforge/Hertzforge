/**
 * The levels of a schedule whose alarms or aborts on the control are switched off, in dB, each one
 * of the schedule's own levels. Absent, every level has both (PROTOCOL.md, "Alarms and Aborts by
 * Level"). In every test type's `schedule` (`ladder` in MIMO TWR) and in its run state.
 */
export interface LevelsOff {
	alarms_off_db?: number[];
	aborts_off_db?: number[];
}
