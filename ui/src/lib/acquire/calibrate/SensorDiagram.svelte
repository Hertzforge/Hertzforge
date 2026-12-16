<script lang="ts">
	/**
	 * The sensor calibration's diagrams: how the two gauges sit on the shaker for each mounting,
	 * and the connections a person makes (connect, swap the cables, remount). Each part is named in
	 * words and told apart by its shape and line, never by colour: the reference gauge is hatched,
	 * the test sensor plain, the reference's cable dashed and the test sensor's solid.
	 */
	import type { Arrangement } from '$lib/protocol/calibrateSensor';

	interface Props {
		kind: 'mounting' | 'connect' | 'swap' | 'remount';
		arrangement: Arrangement;
		/** The inputs the reference and the test sensor were first connected to, and the drive output. */
		referenceInput?: string;
		testInput?: string;
		output?: string;
		/** The mount about to be made, counted from 1. */
		mount?: number;
	}
	let { kind, arrangement, referenceInput = 'reference input', testInput = 'test input', output = 'drive output', mount = 2 }: Props = $props();

	type Label = { x: number; y: number; anchor: 'start' | 'middle' | 'end'; leader: string | null };
	/** Where each gauge sits on the stack (x, y, width, height) and where its name goes; no leader crosses a gauge. */
	const placed = $derived.by((): { ref: number[]; test: number[]; block: number[] | null; refLabel: Label; testLabel: Label } => {
		if (arrangement === 'stacked_on_reference')
			return {
				ref: [130, 98, 50, 40],
				test: [137, 68, 36, 30],
				block: null,
				refLabel: { x: 266, y: 122, anchor: 'start', leader: 'M180 118 H262' },
				testLabel: { x: 266, y: 87, anchor: 'start', leader: 'M173 83 H262' }
			};
		if (arrangement === 'stacked_on_block')
			return {
				ref: [108, 80, 38, 30],
				test: [166, 84, 34, 26],
				block: [96, 110, 118, 28],
				refLabel: { x: 127, y: 72, anchor: 'middle', leader: null },
				testLabel: { x: 266, y: 101, anchor: 'start', leader: 'M200 97 H262' }
			};
		return {
			ref: [100, 98, 44, 40],
			test: [176, 108, 34, 30],
			block: null,
			refLabel: { x: 122, y: 90, anchor: 'middle', leader: null },
			testLabel: { x: 266, y: 127, anchor: 'start', leader: 'M210 123 H262' }
		};
	});
	const swapped = $derived(kind === 'swap');
	const titleText = $derived(
		kind === 'mounting'
			? 'The two gauges on the shaker'
			: kind === 'connect'
				? 'The reference and the test sensor connected to the station'
				: kind === 'swap'
					? 'The two cables exchanged at the chassis'
					: `The test sensor remounted for mount ${mount}`
	);
</script>

{#snippet stack(remount: boolean)}
	<!-- the shaker, its table and the motion -->
	<rect x="96" y="150" width="118" height="38" rx="4" class="body" />
	<text x="155" y="173" class="lbl" text-anchor="middle">Shaker</text>
	<rect x="70" y="138" width="170" height="12" rx="2" class="table" />
	<path d="M48 106 v54 M42 114 l6 -8 l6 8 M42 152 l6 8 l6 -8" class="line" />
	<text x="48" y="100" class="lbl sm" text-anchor="middle">Motion</text>
	{#if placed.block}
		{@const b = placed.block}
		<rect x={b[0]} y={b[1]} width={b[2]} height={b[3]} class="block" />
		<text x={b[0] + b[2] / 2} y={b[1] + b[3] / 2 + 4} class="lbl sm" text-anchor="middle">Block</text>
	{/if}
	{@const r = placed.ref}
	{@const t = placed.test}
	<rect x={r[0]} y={r[1]} width={r[2]} height={r[3]} rx="3" class="gauge" fill="url(#hatch-{kind})" />
	<rect x={t[0]} y={t[1]} width={t[2]} height={t[3]} rx="3" class="gauge plain" />
	{#if placed.refLabel.leader}<path d={placed.refLabel.leader} class="leader" />{/if}
	<text x={placed.refLabel.x} y={placed.refLabel.y} class="lbl" text-anchor={placed.refLabel.anchor}>Reference</text>
	{#if placed.testLabel.leader}<path d={placed.testLabel.leader} class="leader" />{/if}
	<text x={placed.testLabel.x} y={placed.testLabel.y} class="lbl" text-anchor={placed.testLabel.anchor}>Test sensor</text>
	{#if remount}
		<!-- a turning arrow over the test sensor, and what to do under its name -->
		<path d="M{t[0]} {t[1] - 4} a {t[2] / 2} 10 0 0 1 {t[2]} 0" class="line" />
		<path d="M{t[0] + t[2] - 7} {t[1] - 8} l7 4 l2 -8" class="line" />
		<text x={placed.testLabel.x} y={placed.testLabel.y + 14} class="lbl xs" text-anchor={placed.testLabel.anchor}>Unscrew, turn,</text>
		<text x={placed.testLabel.x} y={placed.testLabel.y + 25} class="lbl xs" text-anchor={placed.testLabel.anchor}>retorque</text>
	{/if}
{/snippet}

<figure class="diagram" data-testid="sensor-diagram-{kind}" data-arrangement={arrangement}>
	<svg viewBox="0 0 360 200" role="img" aria-label={titleText}>
		<defs>
			<pattern id="hatch-{kind}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
				<line x1="0" y1="0" x2="0" y2="6" class="hatch" />
			</pattern>
		</defs>
		{#if kind === 'mounting' || kind === 'remount'}
			{@render stack(kind === 'remount')}
		{:else}
			<!-- the two gauges, the chassis and its two inputs, and the drive out to the amplifier -->
			<rect x="20" y="40" width="54" height="34" rx="3" class="gauge" fill="url(#hatch-{kind})" />
			<text x="47" y="88" class="lbl sm" text-anchor="middle">Reference</text>
			<rect x="24" y="118" width="46" height="30" rx="3" class="gauge plain" />
			<text x="47" y="162" class="lbl sm" text-anchor="middle">Test sensor</text>
			<rect x="220" y="28" width="120" height="140" rx="6" class="body" />
			<text x="280" y="22" class="lbl" text-anchor="middle">Chassis</text>
			<circle cx="232" cy="62" r="6" class="port" />
			<text x="244" y="58" class="lbl sm">{referenceInput}</text>
			<text x="244" y="70" class="lbl xs">{swapped ? 'now the test sensor' : 'reference'}</text>
			<circle cx="232" cy="132" r="6" class="port" />
			<text x="244" y="128" class="lbl sm">{testInput}</text>
			<text x="244" y="140" class="lbl xs">{swapped ? 'now the reference' : 'test sensor'}</text>
			{#if swapped}
				<path d="M74 57 C 150 57, 150 132, 226 132" class="cable ref" data-cable="reference" />
				<path d="M70 133 C 150 133, 150 62, 226 62" class="cable" data-cable="test" />
			{:else}
				<path d="M74 57 C 150 57, 150 62, 226 62" class="cable ref" data-cable="reference" />
				<path d="M70 133 C 150 133, 150 132, 226 132" class="cable" data-cable="test" />
			{/if}
			<path d="M300 168 v14" class="line" />
			<text x="340" y="194" class="lbl sm" text-anchor="end">{output} to the amplifier</text>
			<g class="key" transform="translate(20 190)">
				<path d="M0 0 h18" class="cable ref" /><text x="22" y="4" class="lbl xs">reference cable</text>
			</g>
		{/if}
	</svg>
	<figcaption class="aq-small aq-muted">{titleText}.</figcaption>
</figure>

<style>
	.diagram {
		margin: 0;
		max-width: 420px;
	}

	svg {
		display: block;
		width: 100%;
		height: auto;
	}

	.body {
		fill: var(--bg-2);
		stroke: var(--text-3);
		stroke-width: 1.2;
	}

	.table,
	.block {
		fill: var(--bg-3, var(--bg-2));
		stroke: var(--text-2);
		stroke-width: 1.2;
	}

	.gauge {
		stroke: var(--text-1);
		stroke-width: 1.6;
	}

	.gauge.plain {
		fill: var(--bg-1);
	}

	.hatch {
		stroke: var(--text-2);
		stroke-width: 1.6;
	}

	.port {
		fill: var(--bg-1);
		stroke: var(--text-1);
		stroke-width: 1.4;
	}

	.line,
	.leader {
		fill: none;
		stroke: var(--text-2);
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
	}

	.leader {
		stroke-width: 1;
		stroke: var(--text-3);
	}

	.cable {
		fill: none;
		stroke: var(--text-1);
		stroke-width: 2;
	}

	.cable.ref {
		stroke-dasharray: 7 4;
	}

	.lbl {
		fill: var(--text-1);
		font-size: 12px;
	}

	.lbl.sm {
		font-size: 11px;
	}

	.lbl.xs {
		font-size: 10px;
		fill: var(--text-2);
	}
</style>
