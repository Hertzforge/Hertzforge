/** Where Explorer's tone can be steered: on the main screen, and not in the window on another monitor. */
import { render } from 'svelte/server';
import { expect, it } from 'vitest';
import ExplorerRunView from '$lib/acquire/explorer/ExplorerRunView.svelte';
import { ExplorerStore } from '$lib/acquire/explorer/explorerStore.svelte';
import { ExplorerViewsState } from '$lib/acquire/explorer/explorerViews.svelte';
import { AcquireState } from '$lib/acquire/store.svelte';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';

it('has no steering in the small window, and says where it is', () => {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
	const explorer = new ExplorerStore(new AcquireState(client, { session: null, local: null }), { local: null });
	const shown = (compact: boolean) => render(ExplorerRunView, { props: { explorer, views: new ExplorerViewsState(client, { setupTitle: () => null, showing: () => true, storage: null, session: null }), abortKeys: 'Ctrl .', compact } }).body;
	const words = 'The tone is steered on the main screen.';
	expect(shown(false)).toContain('data-testid="dock-card-steer"');
	expect(shown(false)).not.toContain(words);
	expect(shown(true)).toContain(words);
});
