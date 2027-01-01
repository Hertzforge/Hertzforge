<script lang="ts">
	/**
	 * A live spectrogram as a surface that turns: frequency across, time receding with the newest
	 * spectrum in front, and the level both the height and the color. A drag turns it, a drag with
	 * Shift moves it, the wheel zooms, and the arrow keys turn it a step. The view stays where it
	 * was put as new spectra come in.
	 */
	import type { SpectrogramView } from '$lib/protocol/types';
	import { cssVar, theme } from '$lib/theme/theme.svelte';
	import { onDestroy, onMount } from 'svelte';
	import { BufferAttribute, BufferGeometry, Color, DoubleSide, LinearSRGBColorSpace, LineBasicMaterial, LineSegments, Mesh, MeshBasicMaterial, Raycaster, Scene, Vector3, WebGLRenderer } from 'three';
	import { plotBackground } from './copyImage';
	import { formatNumber, formatTick } from './format';
	import { pointerRay, StageCamera } from './projection';
	import { fractionOf, levelFraction, SURFACE, surfaceMesh, type Across, type LevelScale } from './spectrogram';
	import { TrackballControls, tumble } from './trackball';
	import { axisTicks } from './waterfall';

	interface Props {
		view: SpectrogramView;
		across: Across;
		scale: LevelScale;
		grid: boolean;
		/** The level under the pointer, in words. */
		reading: string | null;
	}
	let { view, across, scale, grid, reading = $bindable(null) }: Props = $props();

	let host: HTMLDivElement;
	let failure = $state<string | null>(null);
	let turned = $state(false);

	let renderer: WebGLRenderer | null = null;
	let scene: Scene;
	let camera: StageCamera;
	let controls: TrackballControls;
	let surface: Mesh<BufferGeometry, MeshBasicMaterial>;
	let frame: LineSegments<BufferGeometry, LineBasicMaterial>;
	let watch: ResizeObserver | null = null;
	let raf = 0;
	let seen = 1;
	let stale = true;
	let pointer: { x: number; y: number } | null = null;
	let mesh: ReturnType<typeof surfaceMesh> | null = null;
	const centre = new Vector3();
	/** How far the frequency axis is stretched, so that the stage fills a wide pane. */
	let stretch = 1;

	interface Label {
		text: string;
		at: [number, number, number];
		kind: 'x' | 'y' | 'z' | 'title';
	}
	const levels = $derived.by(() => {
		if (!scale.log) return axisTicks([scale.low, scale.high], false);
		const [a, b] = [Math.ceil(Math.log10(scale.low) - 1e-9), Math.floor(Math.log10(scale.high) + 1e-9)];
		return Array.from({ length: Math.max(0, b - a + 1) }, (_, i) => 10 ** (a + i));
	});
	const hzTicks = $derived(axisTicks([across.low, across.high], across.log).filter((hz) => fractionOf(hz, across) >= -1e-9 && fractionOf(hz, across) <= 1 + 1e-9));
	const ageTicks = $derived(axisTicks([0, view.span_s], false).filter((s) => s >= 0 && s <= view.span_s * (1 + 1e-9)));
	const labels = $derived<Label[]>([
		...hzTicks.map((hz): Label => ({ text: formatTick(hz), at: [fractionOf(hz, across) * SURFACE.x, -0.05, 0], kind: 'x' })),
		{ text: `${view.x.label} (${view.x.unit ?? ''})`, at: [SURFACE.x / 2, -0.27, 0], kind: 'title' },
		...ageTicks.map((s): Label => ({ text: s === 0 ? 'Now' : `${formatTick(-s)} s`, at: [SURFACE.x + 0.05, (s / view.span_s) * SURFACE.y, 0], kind: 'y' })),
		...levels.map((v): Label => ({ text: `${formatTick(v)}${view.value.unit ? ` ${view.value.unit}` : ''}`, at: [-0.03, SURFACE.y, levelFraction(v, scale) * SURFACE.z], kind: 'z' }))
	]);
	let placed: { text: string; x: number; y: number; kind: Label['kind']; shown: boolean }[] = $state([]);

	/** Where the opening view looks from: the front, a little to the right and above. */
	const OPENING = new Vector3(0.3, -1.2, 0.95).normalize();

	function fit(): number {
		// the stage as it stands on screen in the opening view, with room for the labels around it
		const right = new Vector3(0, 0, 1).cross(OPENING).normalize();
		const up = OPENING.clone().cross(right);
		const half = new Vector3(SURFACE.x * stretch, SURFACE.y, SURFACE.z).multiplyScalar(0.5);
		const reach = (d: Vector3) => Math.abs(d.x) * half.x + Math.abs(d.y) * half.y + Math.abs(d.z) * half.z;
		const [w, h] = [Math.max(1, host.clientWidth), Math.max(1, host.clientHeight)];
		const tall = Math.max((reach(up) * h) / Math.max(40, h - 56), ((reach(right) / camera.aspect) * w) / Math.max(60, w - 130));
		return tall / Math.tan((camera.fov * Math.PI) / 360);
	}

	/** Back to the opening view. */
	export function reset() {
		if (!renderer) return;
		controls.target.copy(centre);
		camera.position.copy(centre).addScaledVector(OPENING, fit());
		camera.up.set(0, 0, 1);
		controls.update();
		turned = false;
		wake();
	}

	/** The surface as drawn with its labels, for an image. */
	export function imageCanvas(): HTMLCanvasElement | null {
		if (!renderer) return null;
		render();
		const from = renderer.domElement;
		const out = document.createElement('canvas');
		out.width = from.width;
		out.height = from.height;
		const ctx = out.getContext('2d');
		if (!ctx) return null;
		ctx.fillStyle = plotBackground(from);
		ctx.fillRect(0, 0, out.width, out.height);
		ctx.drawImage(from, 0, 0);
		const k = from.width / Math.max(1, host.clientWidth);
		ctx.setTransform(k, 0, 0, k, 0, 0);
		ctx.fillStyle = cssVar('--text-2');
		ctx.font = `11px ${cssVar('--font-ui')}`;
		ctx.textBaseline = 'middle';
		for (const l of placed) {
			if (!l.shown) continue;
			ctx.textAlign = l.kind === 'z' ? 'right' : l.kind === 'y' ? 'left' : 'center';
			ctx.fillText(l.text, l.x, l.y);
		}
		return out;
	}

	function wake() {
		if (!raf) raf = requestAnimationFrame(render);
	}

	function render() {
		cancelAnimationFrame(raf);
		raf = 0;
		if (!renderer) return;
		if (stale) build();
		controls.update();
		renderer.render(scene, camera);
		place();
		read();
	}

	function build() {
		stale = false;
		mesh = surfaceMesh(view, across, scale);
		const g = new BufferGeometry();
		g.setAttribute('position', new BufferAttribute(mesh.positions, 3));
		g.setAttribute('color', new BufferAttribute(mesh.colors, 3, true));
		g.setIndex(new BufferAttribute(mesh.index, 1));
		surface.geometry.dispose();
		surface.geometry = g;

		const { x: X, y: Y, z: Z } = SURFACE;
		const p: number[] = [0, 0, 0, X, 0, 0, X, 0, 0, X, Y, 0, X, Y, 0, 0, Y, 0, 0, Y, 0, 0, 0, 0, 0, Y, 0, 0, Y, Z];
		if (grid) {
			for (const hz of hzTicks) {
				const x = fractionOf(hz, across) * X;
				p.push(x, 0, 0, x, Y, 0, x, Y, 0, x, Y, Z);
			}
			for (const s of ageTicks) p.push(0, (s / view.span_s) * Y, 0, X, (s / view.span_s) * Y, 0);
			for (const v of levels) p.push(0, Y, levelFraction(v, scale) * Z, X, Y, levelFraction(v, scale) * Z);
		}
		const f = new BufferGeometry();
		f.setAttribute('position', new BufferAttribute(new Float32Array(p), 3));
		frame.geometry.dispose();
		frame.geometry = f;
		frame.material.color = new Color().setStyle(cssVar('--text-3'), LinearSRGBColorSpace);
	}

	const probe = new Vector3();
	function place() {
		const [w, h] = [host.clientWidth, host.clientHeight];
		const ends: Record<string, { x: number; y: number }> = {};
		placed = labels.map((l) => {
			probe.set(l.at[0] * stretch, l.at[1], l.at[2]).project(camera);
			const x = ((probe.x + 1) / 2) * w;
			const y = ((1 - probe.y) / 2) * h;
			// a label too near the last of its kind is left out
			const last = ends[l.kind];
			const near = last && Math.abs(last.x - x) < (l.kind === 'x' ? 34 : 24) && Math.abs(last.y - y) < 13;
			const shown = !near && x > 0 && x < w && y > 4 && y < h - 4;
			if (shown) ends[l.kind] = { x, y };
			return { text: l.text, x, y, kind: l.kind, shown };
		});
	}

	const caster = new Raycaster();
	function read() {
		let said: string | null = null;
		if (pointer && mesh) {
			const ray = pointerRay(camera, (pointer.x / host.clientWidth) * 2 - 1, 1 - (pointer.y / host.clientHeight) * 2);
			caster.set(ray.origin, ray.direction);
			const hit = caster.intersectObject(surface)[0];
			if (hit?.face) {
				const at = [hit.face.a, hit.face.b, hit.face.c].reduce((best, i) => (mesh!.levels[i] > mesh!.levels[best] ? i : best));
				const r = Math.floor(at / mesh.columns);
				const unit = view.value.unit ? ` ${view.value.unit}` : '';
				said = `${formatNumber(mesh.hz[at % mesh.columns], 4)} Hz, ${formatNumber(Math.max(0, view.end_s - view.times[r]), 3)} s ago: ${formatNumber(mesh.levels[at], 3)}${unit}`;
			}
		}
		reading = said;
	}

	function resize() {
		if (!renderer) return;
		const [w, h] = [Math.max(1, host.clientWidth), Math.max(1, host.clientHeight)];
		renderer.setSize(w, h, false);
		const before = seen;
		camera.aspect = w / h;
		stretch = Math.min(2.2, Math.max(0.8, camera.aspect * 0.85));
		surface.scale.x = frame.scale.x = stretch;
		centre.set((SURFACE.x * stretch) / 2, SURFACE.y / 2, SURFACE.z / 2);
		seen = fit();
		if (!turned) return reset();
		// a view that was turned keeps its direction and its share of the pane
		camera.position.sub(controls.target).multiplyScalar(seen / before);
		controls.target.copy(centre);
		camera.position.add(centre);
		wake();
	}

	onMount(() => {
		try {
			renderer = new WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
		} catch {
			failure = 'The 3D view needs WebGL, which is not available here. Draw it as a scrolling map or a waterfall.';
			return;
		}
		renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
		renderer.setClearColor(0x000000, 0);
		// the colors are the color map's own bytes, as the other two ways of drawing use them
		renderer.outputColorSpace = LinearSRGBColorSpace;
		host.prepend(renderer.domElement);
		renderer.domElement.addEventListener('webglcontextlost', (e) => {
			e.preventDefault();
			failure = 'The graphics were lost. Choose another way to draw it, then 3D again.';
		});
		scene = new Scene();
		camera = new StageCamera(30, 1, 0.01, 100);
		surface = new Mesh(new BufferGeometry(), new MeshBasicMaterial({ vertexColors: true, side: DoubleSide }));
		frame = new LineSegments(new BufferGeometry(), new LineBasicMaterial({ transparent: true, opacity: 0.35 }));
		surface.frustumCulled = frame.frustumCulled = false;
		scene.add(surface, frame);
		controls = new TrackballControls(camera, renderer.domElement);
		controls.zoomSpeed = 0.9;
		controls.addEventListener('change', () => {
			turned = true;
			wake();
		});
		watch = new ResizeObserver(resize);
		watch.observe(host);
		resize();
	});

	$effect(() => {
		void [view, across, scale, grid, theme.version];
		stale = true;
		wake();
	});

	onDestroy(() => {
		cancelAnimationFrame(raf);
		watch?.disconnect();
		if (!renderer) return;
		controls.dispose();
		for (const o of [surface, frame]) {
			o.geometry.dispose();
			o.material.dispose();
		}
		renderer.dispose();
		renderer.forceContextLoss();
		renderer.domElement.remove();
		renderer = null;
	});

	function onpointermove(e: PointerEvent) {
		const at = host.getBoundingClientRect();
		pointer = e.buttons ? null : { x: e.clientX - at.left, y: e.clientY - at.top };
		wake();
	}

	function onkeydown(e: KeyboardEvent) {
		const step = e.shiftKey ? 0.2 : 0.05;
		const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
		if (e.key === 'Home') reset();
		else if (move && renderer) {
			tumble(camera, controls.target, move[0], move[1]);
			turned = true;
			wake();
		} else return;
		e.preventDefault();
		e.stopPropagation();
	}
</script>

<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
	class="stage"
	role="img"
	tabindex="0"
	data-testid="spectrogram-3d"
	aria-label="{view.title}, the last {formatNumber(view.span_s, 4)} seconds in 3D. {reading ?? 'The arrow keys turn it and Home resets it.'}"
	bind:this={host}
	{onpointermove}
	onpointerleave={() => {
		pointer = null;
		wake();
	}}
	{onkeydown}
>
	{#each placed as l, i (i)}
		{#if l.shown}<span class="label {l.kind}" style:transform="translate({l.x}px, {l.y}px)"><span>{l.text}</span></span>{/if}
	{/each}
	{#if turned}<button type="button" class="reset" data-testid="spectrogram-3d-reset" onclick={reset}>Reset View</button>{/if}
	{#if failure}<p class="failure">{failure}</p>{/if}
</div>

<style>
	.stage {
		position: relative;
		flex: 1 1 0;
		min-height: 60px;
		overflow: hidden;
		cursor: grab;
	}

	.stage:active {
		cursor: grabbing;
	}

	.stage:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}

	.stage :global(canvas) {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
	}

	.label {
		position: absolute;
		left: 0;
		top: 0;
		font-size: 11px;
		line-height: 1;
		color: var(--text-2);
		white-space: nowrap;
		pointer-events: none;
	}

	.label > span {
		position: absolute;
		transform: translate(-50%, -50%);
	}

	.label.y > span {
		transform: translate(0, -50%);
	}

	.label.z > span {
		transform: translate(-100%, -50%);
	}

	.reset {
		position: absolute;
		top: 4px;
		right: 6px;
		padding: 2px 8px;
		font-size: 11px;
		color: var(--text-1);
		background: var(--bg-1);
		border: 1px solid var(--line-2);
		border-radius: 4px;
		cursor: pointer;
	}

	.failure {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		margin: 0;
		padding: 0 16px;
		text-align: center;
		color: var(--text-2);
	}
</style>
