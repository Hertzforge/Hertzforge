import { describe, expect, it } from 'vitest';
import type { ParamDescriptor } from '$lib/protocol/types';
import { asSentence, plainLabel } from './told';

it('names a field without what its label says of leaving it blank', () => {
	const named = (label: string) => plainLabel({ label } as ParamDescriptor);
	expect(['Channels, blank for all', 'Events, a line each; blank for all', 'Cross terms (choose one)', 'Records combined by'].map(named)).toEqual(['Channels', 'Events', 'Cross terms', 'Records combined by']);
});

describe('a sentence of the service, standing alone', () => {
	it('opens with a capital, but for a name, which is kept as it is', () => {
		expect(asSentence('the channels are several')).toBe('The channels are several.');
		expect(asSentence('long_run has several channels')).toBe('long_run has several channels.');
		expect(asSentence('flight1 is out of date.')).toBe('flight1 is out of date.');
	});
});
