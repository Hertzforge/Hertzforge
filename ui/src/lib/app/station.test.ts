import { describe, expect, it, vi } from 'vitest';
import { StationPerson } from './station.svelte';

function storage() {
	const held = new Map<string, string>();
	return { getItem: (k: string) => held.get(k) ?? null, setItem: (k: string, v: string) => void held.set(k, v) };
}

describe('who is at the station', () => {
	it('is asked once a session, and told to the service', async () => {
		const ask = vi.fn().mockResolvedValue({});
		const kept = storage();
		const who = new StationPerson(ask, kept);
		expect(who.asked).toBe(false);
		await who.answer('  Sam Rivera ');
		expect(who.words).toBe('Sam Rivera');
		expect(ask).toHaveBeenLastCalledWith('project.station', { name: 'Sam Rivera' });
		expect(new StationPerson(ask, kept).asked).toBe(true);
	});

	it('takes staying unnamed as an answer', async () => {
		const ask = vi.fn().mockResolvedValue({});
		const kept = storage();
		await new StationPerson(ask, kept).answer('');
		const again = new StationPerson(ask, kept);
		expect(again.asked).toBe(true);
		expect(again.words).toBe('Not named');
		expect(ask).toHaveBeenLastCalledWith('project.station', { name: '' });
	});

	it('works on beside a service that keeps no names, and tells nothing before it is answered', async () => {
		const ask = vi.fn().mockRejectedValue(new Error('unknown method'));
		const who = new StationPerson(ask, storage());
		await who.tell();
		expect(ask).not.toHaveBeenCalled();
		await expect(who.answer('Sam')).resolves.toBeUndefined();
		expect(who.name).toBe('Sam');
	});
});
