/** Said on a test's button while the tests are still being asked: the first to answer may not be the one that takes all of the specification. */
export const STILL_READING = 'Opens once every test has been asked: another may take more of this specification.';

/** Why a test's button is held; null where it opens. `whyNot` is the screen's own reason. */
export const heldFor = (done: boolean, stopped: boolean, whyNot: string | null): string | null => (done || stopped ? whyNot : STILL_READING);
