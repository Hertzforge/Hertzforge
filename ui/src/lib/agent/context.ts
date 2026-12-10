/**
 * The agent seat's feed for the screens under the Acquire workspace: given once by the
 * workspace, read by the run screens' headers. A screen with no feed given (a display window on
 * another monitor) shows no agent control, as with the seat off.
 */
import { getContext, setContext } from 'svelte';
import type { AgentSeatFeed } from './feed.svelte';

const KEY = Symbol('agent-seat-feed');

export function provideAgentSeatFeed(feed: AgentSeatFeed): void {
	setContext(KEY, feed);
}

export function agentSeatFeed(): AgentSeatFeed | null {
	return getContext<AgentSeatFeed | undefined>(KEY) ?? null;
}

/** The context key, for a test that renders a screen with a feed given. */
export const AGENT_SEAT_FEED_KEY = KEY;
