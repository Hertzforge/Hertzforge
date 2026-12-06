import { readFileSync } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { download, fileName, safeFileName, saveFile } from './saveFile';

describe('file names', () => {
	it('drops the characters a path gives a meaning to', () => {
		expect(safeFileName('Control: run 3/4')).toBe('Control- run 3-4');
		expect(safeFileName('  a   b  ')).toBe('a b');
		expect(safeFileName('../secret')).toBe('secret');
		expect(safeFileName('', 'plot')).toBe('plot');
	});
});

describe('a download in a browser', () => {
	afterEach(() => {
		vi.unstubAllGlobals();
		vi.useRealTimers();
	});

	it('names the file by one rule, whatever made it', () => {
		expect(fileName('Mode 3: 12.5 Hz', 'png', 'figure')).toBe('Mode 3- 12.5 Hz.png');
		expect(fileName('Plate / survey', 'webm', 'animation')).toBe('Plate - survey.webm');
		expect(fileName('Ünterseite', 'png', 'figure')).toBe('Ünterseite.png');
		expect(fileName('', 'png', 'figure')).toBe('figure.png');
		expect(fileName('a'.repeat(200), 'mp4', 'animation')).toBe(`${'a'.repeat(120)}.mp4`);
	});

	it('clicks one link with the name, and lets its address go after', () => {
		vi.useFakeTimers();
		const link = { href: '', download: '', click: vi.fn() };
		const revoke = vi.fn();
		vi.stubGlobal('document', { createElement: vi.fn(() => link) });
		vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:1'), revokeObjectURL: revoke });
		download('Mode 3- 12.5 Hz.png', new Blob(['x']));
		expect([link.href, link.download, link.click.mock.calls.length]).toEqual(['blob:1', 'Mode 3- 12.5 Hz.png', 1]);
		vi.advanceTimersByTime(5000);
		expect(revoke).toHaveBeenCalledWith('blob:1');
	});

	it('is the only download the plot image, its copy and a recorded animation make', () => {
		const own = ['copyImage.ts', 'Shape3DPane.svelte'].filter((f) => {
			const text = readFileSync(new URL(f, import.meta.url), 'utf8');
			return text.includes("createElement('a')") || /\.replace\(\/\[\^\\w/.test(text) || !/download\(fileName\(/.test(text);
		});
		expect(own).toEqual([]);
	});
});

describe('saving in the desktop app', () => {
	afterEach(() => {
		delete (globalThis as { __TAURI__?: unknown }).__TAURI__;
	});

	it('hands the app the name, the file type and the bytes, and says whether it was saved', async () => {
		const invoke = vi.fn().mockResolvedValueOnce('/Users/me/Control.csv').mockResolvedValueOnce(null);
		(globalThis as { __TAURI__?: unknown }).__TAURI__ = { core: { invoke } };
		expect(await saveFile('Control.csv', 'a,b\n', { name: 'CSV', extensions: ['csv'] }, 'Save CSV')).toBe('saved');
		expect(invoke).toHaveBeenCalledWith('save_file', { title: 'Save CSV', name: 'Control.csv', filterName: 'CSV', extensions: ['csv'], contents: [97, 44, 98, 10] });
		expect(await saveFile('Control.csv', 'x', { name: 'CSV', extensions: ['csv'] })).toBe('cancelled');
	});

	it('passes on the app\'s words when it cannot write', async () => {
		(globalThis as { __TAURI__?: unknown }).__TAURI__ = { core: { invoke: vi.fn().mockRejectedValue('/locked/Control.csv: Permission denied') } };
		await expect(saveFile('Control.csv', 'x', { name: 'CSV', extensions: ['csv'] })).rejects.toThrow('Permission denied');
	});
});
