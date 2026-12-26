import type { Shown, SpectrumView } from '$lib/protocol/types';
import { readMatrix, type SpecMatrix } from './specMatrix';

/** An object read as the matrix of its channels: its magnitudes and its phases on the same lines (`project.show`). Null for one that holds no such matrix. */
export async function askMatrix(request: <T>(method: string, params: Record<string, unknown>) => Promise<T>, name: string): Promise<SpecMatrix | null> {
	const ask = async (component: string) => (await request<Shown>('project.show', { objects: [name], records: {}, prefs: { flat: true, every_pair: true, component, limits: false } })).views.find((v): v is SpectrumView => v.view === 'spectrum');
	const [magnitude, phase] = await Promise.all([ask('magnitude'), ask('phase')]);
	return magnitude && phase ? readMatrix(magnitude, phase) : null;
}
