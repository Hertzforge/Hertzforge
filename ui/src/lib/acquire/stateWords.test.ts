/** A run's state is named with the same words in every test's header. */
import { describe, expect, it } from 'vitest';
import { STATE_WORDS } from './words';
import { MMIX_STATE_WORDS } from './mimomixed/mmixWords';
import { MS_STATE_WORDS } from './mimoshock/msWords';
import { MSINE_STATE_WORDS } from './mimosine/msineWords';
import { MTWR_STATE_WORDS } from './mimotwr/mtwrWords';
import { TWR_STATE_WORDS } from './twr/twrWords';

const TESTS: Record<string, Record<string, string>> = { 'MIMO Mixed Mode': MMIX_STATE_WORDS, 'MIMO Shock': MS_STATE_WORDS, 'MIMO Sine': MSINE_STATE_WORDS, 'MIMO TWR': MTWR_STATE_WORDS, TWR: TWR_STATE_WORDS };

describe.each(Object.entries(TESTS))("%s's states", (_name, words) => {
	it.each(Object.entries(words).filter(([state]) => state in STATE_WORDS))('names %s "%s", as Random does', (state, word) => {
		expect(word).toBe(STATE_WORDS[state as keyof typeof STATE_WORDS]);
	});
});
