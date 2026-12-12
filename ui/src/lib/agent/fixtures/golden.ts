/**
 * The protocol's golden answers, as the service's own tests hold them, and the request run's
 * `checks` the service builds from one (`seat_protected::checks_of`).
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const GOLDEN = fileURLToPath(new URL('../../../../../schema/golden/', import.meta.url));

/** The `result` of a golden response file. */
export function goldenResult(file: string): Record<string, unknown> {
	const doc = JSON.parse(readFileSync(GOLDEN + file, 'utf8')) as { result?: Record<string, unknown> };
	if (!doc.result) throw new Error(`${file} has no result`);
	return doc.result;
}

/** `seat_protected::checks_of`: `warnings`, `validation` and `checks` of a setup answer, those present and not null; null when none is. */
export function checksOf(answer: Record<string, unknown>): Record<string, unknown> | null {
	const m: Record<string, unknown> = {};
	for (const k of ['warnings', 'validation', 'checks']) if (answer[k] !== undefined && answer[k] !== null) m[k] = answer[k];
	return Object.keys(m).length ? m : null;
}

/** MIMO Random's golden setup answer with its first drive channel's feasibility verdict set to `exceeded`, as the service gives it after identification. */
export function mimoSetupExceeded(): Record<string, unknown> {
	const answer = structuredClone(goldenResult('response_mimo_random_setup.json'));
	const v = answer.validation as { feasibility: Record<string, unknown>[] };
	v.feasibility[0] = { ...v.feasibility[0], verdict: 'exceeded', predicted_vrms: 2.6, message: 'The predicted drive is above the channel ceiling.' };
	return answer;
}
