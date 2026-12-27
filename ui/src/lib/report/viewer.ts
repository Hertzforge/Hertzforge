/**
 * The exported report's page: the report the core wrote into this file as one protocol frame
 * (`report.views`, base64 in `#report-data`), drawn by `ReportViewer` with the shell's own viewers.
 * Built alone into one self-contained HTML file (`vite.report.config.ts`) that opens offline.
 */
import '@fontsource-variable/atkinson-hyperlegible-next';
import '@fontsource-variable/atkinson-hyperlegible-mono';
import '$lib/theme/tokens.css';
import '$lib/theme/base.css';
import { theme } from '$lib/theme/theme.svelte';
import { mount } from 'svelte';
import type { ReportPageBlock, ReportPageData } from '$lib/protocol/types';
import { drawsOnCall } from './paper';
import { readReport } from './read';
import ReportViewer from './ReportViewer.svelte';
import AnimationStage, { type AnimationSetup } from './AnimationStage.svelte';
import RecordStage, { type RecordSetup } from './RecordStage.svelte';
import FigureStage, { type FigureSetup } from './FigureStage.svelte';
import type { Shape3DView, View } from '$lib/protocol/types';

const target = document.getElementById('report');
if (target) {
	let page: ReportPageData | null = null;
	let error: string | null = null;
	try {
		page = readReport(document.getElementById('report-data')?.textContent ?? '');
	} catch (err) {
		error = (err as Error).message;
	}
	// an animation in place of a report (`hertzforge export-animation`): one 3-D view, playing
	const animation = (page as unknown as { animation?: { view: Shape3DView; setup: AnimationSetup } } | null)?.animation;
	// a recording in place of a report (`hertzforge record`): one 3-D view, drawn frame by frame
	const record = (page as unknown as { record?: { view: Shape3DView; setup: RecordSetup } } | null)?.record;
	// a figure in place of a report (`hertzforge figure`): one plot's views, drawn to a picture
	const figure = (page as unknown as { figure?: { views: View[]; setup: FigureSetup; grid?: ReportPageBlock['grid'] } } | null)?.figure;
	// a stage fills the window and does not scroll; a report scrolls (`AnimationStage`'s rule)
	if (animation || record || figure) {
		document.documentElement.classList.add('stage-page');
		// the theme the page was written in, which the color scales read as well as the style sheet:
		// without it a light picture had the dark theme's shorter colormap
		const written = document.documentElement.getAttribute('data-theme');
		theme.init(written === 'light' || written === 'dark' ? written : null);
	}
	if (animation) mount(AnimationStage, { target, props: { view: animation.view, setup: animation.setup } });
	else if (record) mount(RecordStage, { target, props: { view: record.view, setup: record.setup } });
	else if (figure) mount(FigureStage, { target, props: { views: figure.views, setup: figure.setup, grid: figure.grid } });
	else mount(ReportViewer, { target, props: { page, error, drawNow: drawsOnCall(window) } });
}
