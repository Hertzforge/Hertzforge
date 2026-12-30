/** `values`, and how many times one of them has been read, for a test that holds a frame to the
 *  work it does. A time on a clock is the test machine's as much as the code's. */
export function counted<T extends Float32Array | Float64Array>(values: T): { array: T; reads: () => number } {
	let read = 0;
	const array = new Proxy(values, {
		get(of, key) {
			if (typeof key === 'string' && /^\d+$/.test(key)) read++;
			const got = Reflect.get(of, key, of);
			return typeof got === 'function' ? got.bind(of) : got;
		}
	});
	return { array, reads: () => read };
}
