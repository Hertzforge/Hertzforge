/** The fastest of `runs` calls of `frame`, in ms, for a test that holds code to a frame's budget.
 *  A test machine that pauses for a moment lengthens some of the calls, so one call or an average
 *  fails by chance; code that is too slow is too slow in every call. */
export function fastest(runs: number, frame: (run: number) => void): number {
	let best = Infinity;
	for (let i = 0; i < runs; i++) {
		const t0 = performance.now();
		frame(i);
		best = Math.min(best, performance.now() - t0);
	}
	return best;
}
