/**
 * What a component's cleanup reads. While Svelte 5.56 takes a component down it answers a read with
 * the values from before the change, and works a derived value out again to do so, which leaves that
 * value depending on what it depended on before: a change made next is then missed. A plot whose
 * cleanup read `view` left a Mixed Mode setup checked, shown as ready and applied without the tones
 * just added. So a cleanup reads plain variables, and never a prop or a derived value.
 */
import { describe, expect, it } from 'vitest';

const sources = import.meta.glob('/src/**/*.svelte', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;

/** A store handed down whole, one for the life of the screen: reading it works nothing out again. */
const FIXED = ['/src/lib/acquire/mimo/MimoPredict.svelte: mimo'];

/** The text from the bracket at `i` to the one that closes it. */
function bracketed(text: string, i: number): string {
	let depth = 0;
	for (let j = i; j < text.length; j++) {
		if ('({['.includes(text[j])) depth++;
		else if (')}]'.includes(text[j]) && --depth === 0) return text.slice(i, j + 1);
	}
	return text.slice(i);
}

/** The names of a component's props and of its derived values. */
function reactive(code: string): string[] {
	const names = [...code.matchAll(/\b(?:const|let)\s+(\w+)[^=\n]*=\s*\$derived\b/g)].map((m) => m[1]);
	const props = /\blet\s+(\{[\s\S]*?\})\s*(?::[^=]*(?:=>[^=]*)*)?=\s*\$props\(/.exec(code)?.[1];
	if (props) for (const part of props.slice(1, -1).split(/,(?![^({[]*[)}\]])/)) {
		const name = /^\s*(?:\w+\s*:\s*)?(?:\.\.\.)?(\w+)/.exec(part.replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, ''))?.[1];
		if (name) names.push(name);
	}
	return names;
}

function cleanups(code: string): string[] {
	const out = [...code.matchAll(/\bonDestroy\(/g)].map((m) => bracketed(code, m.index + m[0].length - 1));
	for (const m of code.matchAll(/\breturn \(\) => /g)) {
		const at = m.index + m[0].length;
		out.push(code[at] === '{' ? bracketed(code, at) : code.slice(at, code.indexOf('\n', at)));
	}
	return out;
}

/** The props and derived values a component's cleanups read. */
function read(source: string): string[] {
	const code = [...source.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join('\n');
	const text = cleanups(code).join('\n').replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, '').replace(/'[^'\n]*'/g, "''");
	return reactive(code).filter((n) => new RegExp(`(?<![\\w.$])${n}\\b(?!\\s*:)`).test(text));
}

describe('what a component reads while it is taken down', () => {
	it('finds a prop and a derived value, and leaves a plain variable alone', () => {
		const component = (body: string) => `<script lang="ts">\n\tlet { view, height = 3 }: { view: View; height?: number } = $props();\n\tconst link = $derived(view.link);\n\tlet kept = '';\n\t${body}\n</script>`;
		expect(read(component('onDestroy(() => {\n\t\tif (view.link) clear(view.link);\n\t});'))).toEqual(['view']);
		expect(read(component('$effect(() => {\n\t\treturn () => clear(link, height);\n\t});')).sort()).toEqual(['height', 'link']);
		expect(read(component('onDestroy(() => clear(kept)); // view'))).toEqual([]);
	});

	it('is never a prop or a derived value, in any component', () => {
		const all = Object.entries(sources);
		expect(all.length).toBeGreaterThan(100);
		expect(all.flatMap(([path, source]) => read(source).map((name) => `${path}: ${name}`))).toEqual(FIXED);
	});
});
