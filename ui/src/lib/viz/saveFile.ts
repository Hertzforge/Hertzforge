/**
 * A file the shell made itself (a plot's image, its lines as CSV) saved where the person chooses.
 * In the desktop app the app's save window asks where and the app writes the file there; in a
 * browser the file is downloaded. Says which happened.
 */

export interface SaveFilter {
	/** The kind of file, in the save window's list ("PNG image"). */
	name: string;
	/** Suffixes without the dot. */
	extensions: string[];
}

interface TauriCore {
	invoke<T>(command: string, args: Record<string, unknown>): Promise<T>;
}

function core(): TauriCore | null {
	return (globalThis as { __TAURI__?: { core?: TauriCore } }).__TAURI__?.core ?? null;
}

/** A name a file can take on any system: no path separators or reserved characters, not empty. */
export function safeFileName(name: string, fallback = 'plot'): string {
	const cleaned = name
		.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, '-')
		.replace(/\s+/g, ' ')
		.trim()
		.slice(0, 120);
	return cleaned.replace(/^[.\s-]+/, '') || fallback;
}

/** The file name `stem.suffix`, the stem made safe (`safeFileName`, `fallback` when nothing of it is left). */
export function fileName(stem: string, suffix: string, fallback: string): string {
	return `${safeFileName(stem, fallback)}.${suffix}`;
}

/**
 * Download `blob` in a browser as `name`, a name `safeFileName` or `fileName` made. The link's
 * address is let go a few seconds later, long enough for a recording of several megabytes to be
 * handed over.
 */
export function download(name: string, blob: Blob): void {
	const link = document.createElement('a');
	link.href = URL.createObjectURL(blob);
	link.download = name;
	link.click();
	setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}

/**
 * Save `data` as `name` (its suffix included). In the desktop app: 'saved', 'cancelled', or an
 * error with the app's words; in a browser: 'downloaded'.
 */
export async function saveFile(name: string, data: Blob | string, filter: SaveFilter, title = 'Save'): Promise<'saved' | 'cancelled' | 'downloaded'> {
	const blob = typeof data === 'string' ? new Blob([data], { type: 'text/plain;charset=utf-8' }) : data;
	const app = core();
	if (app) {
		const contents = Array.from(new Uint8Array(await blob.arrayBuffer()));
		const path = await app.invoke<string | null>('save_file', { title, name, filterName: filter.name, extensions: filter.extensions, contents }).catch((e: unknown) => {
			throw new Error(String(e));
		});
		return path ? 'saved' : 'cancelled';
	}
	download(name, blob);
	return 'downloaded';
}

/**
 * Print `html`, a page that asks for the print dialog itself (the dialog saves it as a PDF). In the
 * desktop app it opens in the system's browser, as the app's own view does not print; in a browser
 * it prints from a frame out of sight.
 */
export async function printPage(name: string, html: string): Promise<void> {
	const app = core();
	if (app) {
		await app.invoke('print_page', { name, html }).catch((e: unknown) => {
			throw new Error(String(e));
		});
		return;
	}
	const frame = document.createElement('iframe');
	frame.title = 'Printing';
	frame.setAttribute('sandbox', 'allow-scripts allow-modals');
	frame.style.cssText = 'position:fixed;left:-10000px;width:800px;height:1000px;border:0';
	frame.srcdoc = html;
	document.querySelectorAll('iframe[title="Printing"][data-page]').forEach((f) => f.remove());
	frame.dataset.page = name;
	document.body.append(frame);
}
