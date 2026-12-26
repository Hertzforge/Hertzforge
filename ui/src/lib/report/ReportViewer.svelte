<script lang="ts">
	/**
	 * The exported report as a reader opens it: the page read-only, with a switch between the
	 * light and dark themes (the reader's own system theme to begin with, unless the file was
	 * written in one) that is remembered where the browser allows it.
	 */
	import { flushSync, onMount } from 'svelte';
	import type { ReportPageData } from '$lib/protocol/types';
	import { theme, type ThemePref } from '$lib/theme/theme.svelte';
	import { PAPER_PX } from './paper';
	import ReportPage from './ReportPage.svelte';

	interface Props {
		page: ReportPageData | null;
		error?: string | null;
		/** Draws what waits for a frame or a new size at once (`paper.drawsOnCall`). */
		drawNow?: (flush: () => void) => void;
	}

	let { page, error = null, drawNow }: Props = $props();

	/** The page as wide as paper, with its plots drawn at that width: what a browser prints. */
	let onPaper = $state(false);
	/** The theme the reader had before the page was put on paper, which is white. */
	let read: ThemePref | null = null;

	function toPaper() {
		if (onPaper) return;
		read = theme.pref;
		onPaper = true;
		theme.init('light');
		drawNow?.(flushSync);
	}

	function toScreen() {
		if (!onPaper) return;
		onPaper = false;
		theme.init(read);
		drawNow?.(flushSync);
	}

	/** How long the figures are given to draw before the print dialog: spectra and 3-D views draw a frame or two after mounting. */
	const SETTLE_MS = 1200;

	onMount(() => {
		const written = document.documentElement.getAttribute('data-theme');
		theme.init(written === 'light' || written === 'dark' ? written : null);
		if (page) document.title = page.title;
		// a page written to be printed (`report.print`, an issue) asks for the dialog itself
		if (page && document.querySelector('meta[name="hertzforge-print"]')) {
			// drawn at the paper's width from the start, with time to draw every figure in it
			toPaper();
			void document.fonts.ready.then(() => setTimeout(() => window.print(), SETTLE_MS));
		}
		// and one its reader prints from the browser's own menu, between the asking and the printing
		window.addEventListener('beforeprint', toPaper);
		window.addEventListener('afterprint', toScreen);
		return () => {
			window.removeEventListener('beforeprint', toPaper);
			window.removeEventListener('afterprint', toScreen);
		};
	});

	function flip() {
		theme.set(theme.resolved === 'dark' ? 'light' : 'dark');
	}
</script>

<svelte:head>
	{#if page?.css}
		<!-- the core's own stylesheet for the printed page: its margins and running heads -->
		{@html `<style>${page.css.replace(/<\/style/gi, '<\\/style')}</style>`}
	{/if}
</svelte:head>

<div class="viewer" class:paper={onPaper} style:--paper="{PAPER_PX}px">
	<button class="btn ghost sm flip" type="button" data-testid="report-theme" onclick={flip}>
		{theme.resolved === 'dark' ? 'Light mode' : 'Dark mode'}
	</button>
	{#if page}
		<ReportPage {page} />
	{:else}
		<p class="error" role="alert">{error ?? 'This page holds no report.'}</p>
	{/if}
</div>

<style>
	/* the shell locks the window to itself; a report is a document that scrolls */
	:global(html),
	:global(body) {
		height: auto;
		min-height: 100%;
		overflow: auto;
		background: var(--bg-0);
	}

	.viewer {
		position: relative;
		min-height: 100vh;
	}

	/* on paper itself the words run to its margins, which on Letter are a little further out */
	@media screen {
		.viewer.paper {
			width: var(--paper);
		}

		.viewer.paper :global(.page) {
			padding-inline: 0;
		}
	}

	.flip {
		position: fixed;
		top: var(--sp-2);
		right: var(--sp-3);
		z-index: 2;
		/* it stays put as the page goes by under it */
		background: var(--bg-1);
	}

	.error {
		padding: var(--sp-5);
		color: var(--text-2);
	}

	@media print {
		/* as tall as what is on it: a whole window more is a blank page after the last */
		.viewer,
		:global(html),
		:global(body) {
			min-height: 0;
			/* the paper's own white, where a browser is told to print backgrounds */
			background: none;
		}

		.flip {
			display: none;
		}

		/* paper has no cursor to read out and no button to copy a plot with */
		.viewer :global(.copyimg),
		.viewer :global(.xread),
		.viewer :global(.legend .val) {
			display: none;
		}
	}
</style>
