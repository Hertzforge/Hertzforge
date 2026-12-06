import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { isApple } from './platform';

describe('the platform the shell names keys for', () => {
	it('reads the platform, and the user agent where the platform is empty', () => {
		expect(isApple('MacIntel', '')).toBe(true);
		expect(isApple('iPad', '')).toBe(true);
		expect(isApple('', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)')).toBe(true);
		expect(isApple(undefined, 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)')).toBe(true);
		expect(isApple('Win32', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBe(false);
		expect(isApple('Linux x86_64', '')).toBe(false);
		expect(isApple('', '')).toBe(false);
	});

	it('is read in one place by every file that names or reads a key by platform', () => {
		const files = [
			'shell/TopBar.svelte',
			'shell/DisplayWindow.svelte',
			'project/ProjectTree.svelte',
			'project/files.ts',
			'workspaces/ActionTable.svelte',
			'runlog/RunLogPanel.svelte'
		];
		const own = files.filter((f) => {
			const text = readFileSync(new URL(f, import.meta.url), 'utf8');
			return /navigator\.(platform|userAgent)/.test(text) || !text.includes("import { isMac } from '$lib/platform'");
		});
		expect(own).toEqual([]);
	});
});
