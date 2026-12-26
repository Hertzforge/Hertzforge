/**
 * Every test type's setup is laid out alike: Channels first, the test's own sections, then
 * Identification, Schedule, Control and Limits under those names, and Run Record last. A finding
 * on the run's record or its title is counted on that last section, whichever test it is.
 */
import { describe, expect, it } from 'vitest';
import { EXPLORER_SECTIONS, explorerSectionOf } from './explorer/explorerSetup';
import { itemKey as mimoItemKey, MIMO_SECTIONS, sectionOf as mimoSectionOf } from './mimo/mimoSetup';
import { MMIX_SECTIONS, mmixSectionOf } from './mimomixed/mmixSetup';
import { MS_SECTIONS, msItemKey, msSectionOf } from './mimoshock/msSetup';
import { MSINE_SECTIONS, msineItemKey, msineSectionOf } from './mimosine/msineSetup';
import { MTWR_SECTIONS, mtwrItemKey, mtwrSectionOf } from './mimotwr/mtwrSetup';
import { MIXED_SECTIONS, mixedItemKey, mixedSectionOf } from './mixed/mixedSetup';
import { modalSectionOf, modalSections } from './modal_test/modalTestSetup';
import { FINDER_SECTIONS, finderSectionOf } from './modelfinder/finderSetup';
import { PLAYBACK_SECTIONS, playbackSectionOf } from './playback/playbackSetup';
import { RECORDER_SECTIONS, recorderSectionOf } from './recorder/recorderSetup';
import { SHOCK_SECTIONS, shockItemKey, shockSectionOf } from './shock/shockSetup';
import { SINE_SECTIONS, sineItemKey, sineSectionOf } from './sine/sineSetup';
import { SRS_SECTIONS, srsItemKey, srsSectionOf } from './srs/srsSetup';
import { TWR_SECTIONS, twrItemKey, twrSectionOf } from './twr/twrSetup';

type Row = [string, { id: string; label: string }[], (key: string) => string];
const TESTS: Row[] = [
	['Sine', SINE_SECTIONS, sineSectionOf],
	['Shock', SHOCK_SECTIONS, shockSectionOf],
	['SRS', SRS_SECTIONS, srsSectionOf],
	['TWR', TWR_SECTIONS, twrSectionOf],
	['Mixed Mode', MIXED_SECTIONS, mixedSectionOf],
	['MIMO Random', MIMO_SECTIONS, mimoSectionOf],
	['MIMO Sine', MSINE_SECTIONS, msineSectionOf],
	['MIMO Shock', MS_SECTIONS, msSectionOf],
	['MIMO TWR', MTWR_SECTIONS, mtwrSectionOf],
	['MIMO Mixed', MMIX_SECTIONS, mmixSectionOf],
	['Playback', PLAYBACK_SECTIONS, playbackSectionOf],
	['Recorder', RECORDER_SECTIONS, recorderSectionOf],
	['Explorer', EXPLORER_SECTIONS, explorerSectionOf],
	['Model Finder', FINDER_SECTIONS, finderSectionOf],
	['Modal, impact', modalSections('impact'), modalSectionOf],
	['Modal, shaker', modalSections('shaker'), modalSectionOf]
];
const ORDER = ['Identification', 'Schedule', 'Control', 'Limits', 'Run Record'];

describe.each(TESTS)('the %s setup sections', (_name, sections, sectionOf) => {
	const labels = sections.map((s) => s.label);

	it('open with Channels and end with Run Record', () => {
		expect(labels[0]).toBe('Channels');
		expect(labels.at(-1)).toBe('Run Record');
	});

	it('name the shared sections alike and keep their order', () => {
		const shared = labels.filter((l) => ORDER.includes(l));
		expect(shared).toEqual(ORDER.filter((l) => shared.includes(l)));
		for (const l of labels) expect(l).not.toMatch(/\bLaws?\b|Ladder|Tolerances|Aborts|Protections|^Records$/);
	});

	it("count the title and the record's words on Run Record", () => {
		for (const key of ['title', 'operator', 'article', 'notes', 'specification.document', 'metadata']) expect(sectionOf(key)).toBe(sections.at(-1)!.id);
	});
});

it('a finding that names no field is the setup\'s own, not the title\'s', () => {
	const item = { reason: 'not_known' };
	for (const key of [twrItemKey(item), srsItemKey(item), shockItemKey(item), msItemKey(item), msineItemKey(item), mtwrItemKey(item, null), mixedItemKey({ tones: [], bands: [] }, item), sineItemKey(item), mimoItemKey(item as never, null)]) expect(key).toBe('setup');
});
