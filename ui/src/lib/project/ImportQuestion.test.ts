import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';
import ImportQuestion from './ImportQuestion.svelte';

const ask = { title: 'A newer version of a file in this project', question: 'Flight came from flight1.unv, which has changed since.', label: '1 to replace it, 2 to bring it in beside', value: 1, answer: 'Import' };
const drawn = (more: object) => render(ImportQuestion as never, { props: { project: { question: { file: 'flight1.unv', ask: { ...ask, ...more } }, answer: vi.fn() } } as never }).body.replace(/<!--.*?-->/g, '');
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();

describe('the question an import asks', () => {
	it('is a button for each answer where the service gives them, with no number to type, and says that replacing cannot be undone', () => {
		const html = drawn({ param: 'replaces', choices: [{ value: 1, label: 'Replace Flight' }, { value: 2, label: 'Bring It In Beside' }] });
		expect(html).not.toContain('<input');
		expect(text(html)).toContain('Replacing cannot be undone.');
		expect(text(html)).toMatch(/Cancel Replace Flight Bring It In Beside$/);
	});
	it('is words to type where the answer is a quantity, with one as the example, and may be left blank', () => {
		const html = drawn({ param: 'full_scale', kind: 'text', example: '50 g', value: '', label: 'Full scale, with its unit' });
		expect(html).toContain('placeholder="50 g"');
		expect(html).not.toContain('inputmode="numeric"');
		expect(html).not.toContain('import-question-why');
		expect(html.split('data-testid="import-question-answer"')[1].split('>')[0]).not.toContain('disabled');
	});
	it('shows in the blank field the full scale a blank keeps, where the file was read at one before', () => {
		const html = drawn({ param: 'full_scale', kind: 'text', example: '50 g', value: '100 g', question: 'Left blank, it is read at 100 g full scale, as before.', label: 'Full scale, with its unit' });
		expect(html).toContain('placeholder="100 g, as before"');
		expect(text(html)).toContain('Left blank, it is read at 100 g full scale, as before.');
	});
	it('says on the question why its answer was refused', () => {
		const html = render(ImportQuestion as never, { props: { project: { question: { file: 'mic.wav', refused: 'full scale needs its unit, and 50 is a number alone', ask: { ...ask, param: 'full_scale', kind: 'text', value: '' } }, answer: vi.fn() } } as never }).body.replace(/<!--.*?-->/g, '');
		expect(html).toContain('aria-invalid="true"');
		expect(text(html)).toContain('Not imported. Full scale needs its unit, and 50 is a number alone.');
	});
	it('is a number to type where it gives none', () => {
		const html = drawn({ param: 'reference_node' });
		expect(html).toContain('data-testid="import-question-value"');
		expect(text(html)).not.toContain('undone');
	});
});
