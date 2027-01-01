<script lang="ts">
	/**
	 * A side or bottom pane: a header with its name, its menu and the arrow that folds it; an edge
	 * that sizes it; and, folded, a strip that keeps its name and opens it at a click. Every pane of
	 * the shell and its packages is this one (`docs/shell-layout.md`).
	 *
	 * What is in it stays drawn while it is folded, out of sight, so nothing typed or running there
	 * is lost and what is beside it is never drawn again.
	 */
	import { tick, type Snippet } from 'svelte';
	import MenuItem from '$lib/acquire/screen/MenuItem.svelte';
	import Popover from '$lib/acquire/screen/Popover.svelte';
	import Arrow from './Arrow.svelte';
	import { edge } from './edge';
	import { PANES, panes, type PaneId, type PaneSpec } from './panes.svelte';

	interface Props {
		id: PaneId;
		/** What is in it. */
		children: Snippet;
		/** Its menu's own rows (`MenuItem`), above Default Width and Fold; it is given what closes the menu. */
		menu?: Snippet<[() => void]>;
		/** A short count or a button or two between the name and the menu. */
		tools?: Snippet;
		/** What its strip says besides the name: a number, and the words a screen reader says for it. */
		mark?: { text: string; words: string } | null;
		/** What a screen reader calls the pane, when its name alone does not say. */
		label?: string;
		/** For a script that finds the pane by what it always was. */
		testid?: string;
		/** The part inside scrolls by itself. */
		fixed?: boolean;
		/** It takes the room there is, and is not sized. */
		fill?: boolean;
	}
	let { id, children, menu, tools, mark = null, label, testid, fixed = false, fill = false }: Props = $props();

	const spec: PaneSpec = $derived(PANES[id]);
	const folded = $derived(panes.folded(id));
	const across = $derived(spec.side !== 'bottom');
	const from = $derived(({ left: 'right', right: 'left', bottom: 'up' } as const)[spec.side]);
	const to = $derived(({ left: 'left', right: 'right', bottom: 'down' } as const)[spec.side]);

	let pane = $state<HTMLElement | null>(null);
	let wide = $state(0);
	let high = $state(0);
	const drawn = $derived(Math.round(across ? wide : high) || (panes.size(id) ?? spec.size));

	$effect(() => {
		const which = id;
		panes.drawn.add(which);
		return () => void panes.drawn.delete(which);
	});

	/** Fold or open it, and put the focus on the button that undoes that. */
	async function set(fold: boolean) {
		open = false;
		panes.set(id, fold);
		await tick();
		pane?.querySelector<HTMLElement>(`[data-testid="pane-${fold ? 'open' : 'fold'}-${id}"]`)?.focus();
	}

	let open = $state(false);
	let more = $state<HTMLElement | null>(null);
	const size = () => {
		const box = pane?.getBoundingClientRect();
		return (across ? box?.width : box?.height) ?? spec.size;
	};
</script>

<aside class="pane {spec.side}" class:folded class:fill bind:this={pane} bind:offsetWidth={wide} bind:offsetHeight={high} style:--size={panes.css(id)} style:--least="{spec.min}px" style:--gives={panes.gives(id)} aria-label={label ?? spec.title} data-pane={id} data-testid={testid ?? `pane-${id}`} data-folded={folded}>
	{#if folded}
		<button class="strip" data-testid="pane-open-{id}" aria-expanded="false" aria-label="Open {spec.title}{mark ? `, ${mark.words}` : ''}" title="Open {spec.title}{mark ? `: ${mark.words}` : ''}" onclick={() => set(false)}>
			<Arrow to={from} />
			{#if mark}<span class="mark num">{mark.text}</span>{/if}
			<span class="name">{spec.title}</span>
		</button>
	{:else}
		{#if !fill}<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions (a window splitter: focusable, and the arrow keys size it) -->
		<div
			class="edge"
			role="separator"
			tabindex="0"
			aria-label="Size {spec.title}"
			aria-orientation={across ? 'vertical' : 'horizontal'}
			aria-valuenow={drawn}
			aria-valuemin={spec.min}
			aria-valuemax={spec.max}
			title="Drag to size; double-click for the default size"
			data-testid="pane-edge-{id}"
			use:edge={{ across, forward: spec.side === 'left', from: size, to: (px) => panes.resize(id, px, size()), reset: () => panes.restore(id) }}
		></div>{/if}
		<div class="bar">
			<h2 class="eyebrow">{spec.title}</h2>
			{@render tools?.()}
			<button class="btn ghost icon sm" bind:this={more} data-testid="pane-menu-{id}" aria-haspopup="menu" aria-expanded={open} aria-label="{spec.title} menu" title="{spec.title} menu" onclick={() => (open = !open)}>
				<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><g fill="currentColor"><circle cx="3" cy="7" r="1.3" /><circle cx="7" cy="7" r="1.3" /><circle cx="11" cy="7" r="1.3" /></g></svg>
			</button>
			<button class="btn ghost icon sm" data-testid="pane-fold-{id}" aria-expanded="true" aria-label="Fold {spec.title}" title="Fold {spec.title}" onclick={() => set(true)}><Arrow {to} /></button>
		</div>
	{/if}
	<div class="in" class:fixed hidden={folded}>{@render children()}</div>
</aside>

{#if open}
	<Popover anchor={more} label="{spec.title} menu" menu align="end" testid="pane-menu-pop-{id}" onclose={() => (open = false)}>
		{#if menu}
			{@render menu(() => (open = false))}
			<hr class="ws-sep" />
		{/if}
		<MenuItem label={across ? 'Default Width' : 'Default Height'} disabled={panes.size(id) === null} reason="It is at its default now." onclick={() => ((open = false), panes.restore(id))} />
		<MenuItem label="Fold {spec.title}" onclick={() => void set(true)} />
	</Popover>
{/if}

<style>
	.pane {
		position: relative;
		display: flex;
		flex: none;
		flex-direction: column;
		box-sizing: border-box;
		min-width: 0;
		min-height: 0;
		background: var(--bg-1);
	}

	.left,
	.right {
		width: var(--size);
		height: 100%;
	}

	.left {
		border-right: 1px solid var(--line-1);
	}

	.right {
		border-left: 1px solid var(--line-1);
	}

	.bottom {
		height: var(--size);
		border-top: 1px solid var(--line-1);
	}

	.fill:not(.folded) {
		flex: 1;
		width: auto;
	}

	.left.folded,
	.right.folded {
		width: 30px;
	}

	.bottom.folded {
		height: auto;
	}

	.edge {
		position: absolute;
		z-index: 3;
		touch-action: none;
	}

	.left > .edge,
	.right > .edge {
		top: 0;
		bottom: 0;
		width: 6px;
		cursor: col-resize;
	}

	.left > .edge {
		right: -3px;
	}

	.right > .edge {
		left: -3px;
	}

	.bottom > .edge {
		top: -3px;
		left: 0;
		right: 0;
		height: 6px;
		cursor: row-resize;
	}

	.edge:hover,
	.edge:focus-visible {
		background: var(--blue-line);
		outline: none;
	}

	.bar {
		display: flex;
		flex: none;
		align-items: center;
		gap: 2px;
		height: 32px;
		padding: 0 6px 0 var(--sp-3);
	}

	.bottom > .bar {
		height: 26px;
	}

	.bar > .eyebrow {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.in {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
	}

	.in.fixed {
		display: flex;
		flex-direction: column;
		overflow: hidden;
	}

	.in[hidden] {
		display: none;
	}

	/* The whole strip opens the pane: it is thin, and there is nothing else on it to press. */
	.strip {
		display: flex;
		flex: 1;
		flex-direction: column;
		align-items: center;
		gap: 6px;
		width: 100%;
		padding: 10px 0 0;
		font: inherit;
		font-size: var(--text-xs);
		color: var(--text-2);
		background: transparent;
		border: 0;
		cursor: pointer;
	}

	.strip:hover {
		color: var(--text-1);
		background: var(--bg-2);
	}

	.strip:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}

	.left .name,
	.right .name {
		padding-top: 4px;
		writing-mode: vertical-rl;
	}

	.bottom .strip {
		flex-direction: row;
		height: 24px;
		padding: 0 var(--sp-3);
	}

	.mark {
		min-width: 16px;
		padding: 0 4px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		line-height: 15px;
		text-align: center;
		color: var(--text-1);
		border: 1px solid var(--line-3);
		border-radius: 8px;
	}
</style>
