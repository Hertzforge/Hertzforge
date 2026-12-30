import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';

// The project pane, the package menu and the Run Log stand beside a package, open or folded, so the
// window's width no longer says what room its screens have. The workspace is a size container, and
// what is laid out by width there asks the container.
const LIB = resolve(__dirname, '..');
const files = (dir: string) => readdirSync(resolve(LIB, dir), { recursive: true }).map(String).filter((f) => /\.(svelte|css)$/.test(f)).map((f) => `${dir}/${f}`);

it('lays every screen of a package out by the room it has, not by the window', () => {
	const asks = ['acquire', 'workspaces', 'viz', 'model', 'project', 'forms', 'agent'].flatMap(files).filter((f) => /@media[^{]*(?:min|max)-width/.test(readFileSync(resolve(LIB, f), 'utf8')));
	expect(asks).toEqual([]);
});

it('gives the workspace, the Simulate frame and a display window that container', () => {
	const css = (file: string) => readFileSync(resolve(LIB, file), 'utf8');
	const rule = (file: string, selector: string) => new RegExp(`\\n\\t\\.${selector} \\{([^}]*)\\}`).exec(css(file))?.[1] ?? '';
	for (const [file, selector] of [['shell/Shell.svelte', 'ws'], ['shell/Shell.svelte', 'embedded'], ['shell/DisplayWindow.svelte', 'window']]) expect(rule(file, selector), selector).toMatch(/container: workspace \/ inline-size;/);
});
