/**
 * Whether the shell runs on an Apple system, where Cmd stands for Ctrl in the keys the shell names
 * and reads. The platform string is read first; the user agent stands in where a browser leaves the
 * platform empty.
 */
export function isApple(platform: string | undefined, userAgent: string | undefined): boolean {
	return /Mac|iPhone|iPad/.test(platform || userAgent || '');
}

/** This browser's answer to `isApple`; false where there is no browser (the tests, the build). */
export const isMac = typeof navigator !== 'undefined' && isApple(navigator.platform, navigator.userAgent);
