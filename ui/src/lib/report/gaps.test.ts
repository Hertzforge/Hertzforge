import { describe, expect, it } from 'vitest';
import { withoutGaps } from './gaps';

describe('a report read rather than edited', () => {
	it('leaves out the sentence that cites a figure or a value it has not got', () => {
		expect(withoutGaps('<p>It ran. [no figure starts "Drive forces"] shows <b>force</b>. It ended.</p>')).toBe('<p>It ran. It ended.</p>');
		expect(withoutGaps('<h2>Data</h2><p>[no value for @basis:Psd.num_averages] averages.</p>')).toBe('<h2>Data</h2>');
		expect(withoutGaps('<p>As [no figure starts &quot;A. B&quot;] says. It ended.</p>')).toBe('<p>It ended.</p>');
	});

	it('changes nothing else', () => {
		const text = '<p>Figure 1 shows 1.5 g. It ended [early].</p>';
		expect(withoutGaps(text)).toBe(text);
	});
});
