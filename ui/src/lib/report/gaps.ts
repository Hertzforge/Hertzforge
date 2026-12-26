/** What the service writes where a text cites a figure the report has not got, or a value nothing recorded. */
const GAP = /\[no (?:figure|table) starts [^\]]*\]|\[no value for [^\]]*\]/g;
const MARK = '\u0000';
const SENTENCE_END = /(?<=[.!?])\s+(?=[A-Z(<\u0000])/;

/** Whether every tag `html` opens it closes, so it can be taken out of its paragraph. */
function whole(html: string): boolean {
	const open: string[] = [];
	for (const [, close, tag] of html.matchAll(/<(\/?)([a-z]+)[^>]*>/g)) {
		if (tag === 'br') continue;
		if (!close) open.push(tag);
		else if (open.pop() !== tag) return false;
	}
	return !open.length;
}

/** A text as it is read rather than edited: each sentence of a paragraph that cites a missing figure or value is
 *  left out, and a paragraph left empty with it. Editing keeps them, for the person to see what to fill. */
export function withoutGaps(html: string): string {
	return html.replace(/<p>([\s\S]*?)<\/p>/g, (paragraph, inside: string) => {
		const marked = inside.replace(GAP, MARK);
		if (marked === inside) return paragraph;
		const kept = marked.split(SENTENCE_END).filter((sentence) => !(sentence.includes(MARK) && whole(sentence)));
		return kept.length ? `<p>${kept.join(' ').replaceAll(MARK, 'not recorded')}</p>` : '';
	});
}
