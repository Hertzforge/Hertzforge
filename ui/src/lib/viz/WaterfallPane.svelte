<script lang="ts" module>
	/** How each result's stage was left: a drag or a choice in it replaces the view, and the view belongs to the person, so the new one opens as they left it. */
	const poses = new Map<string, { position: number[]; target: number[]; up: number[] }>();
</script>

<script lang="ts">
	import { copyCanvas, OVER_STAGE, plotBackground } from './copyImage';
	import { chooseScale, scaleChoice, scaleKey } from './plotScales.svelte';
	/**
	 * Waterfall view, drawn with three.js: every record a polyline at its own depth, colored by
	 * level on the sequential colormap (viridis), the way the 3-D data view draws time
	 * histories, FRFs and PSDs.
	 *
	 * All records are one geometry and one draw call, whatever their number. The raw values go to
	 * the GPU once as attributes (abscissa, level, record); the vertex shader maps them onto the
	 * stage and takes log10 of a log axis, and the fragment shader looks the level up in the
	 * colormap, so orbiting and switching an axis between linear and log move no data. Only the
	 * segment index is rebuilt on a scale change, because a level at or below zero is a gap on a
	 * log axis. Frames are drawn on demand: a still scene costs nothing.
	 *
	 * Hovering reads the point under the cursor by drawing the curves once more, into a few pixels
	 * around it, with each vertex writing its own index as its color; one small draw however many
	 * points there are, where a search on the CPU would visit every segment.
	 *
	 * The same pane draws the stages: records standing at named stations (two
	 * densities paired at each channel, a specification's limits beside its target), drawn in
	 * their role's color where they are not the measurement, with translucent limit bands, the
	 * lines past an abort limit as rectangles, and a scalogram as a surface inside the walls of
	 * its cone of influence. `regions` stand across the whole stage on the floor and the back wall,
	 * as a spectrum's do behind its curves, and one that drags is moved by handles on the floor's
	 * front edge: one at each end moves that edge and one in the middle slides it, so the rest of
	 * the stage still turns the view.
	 */
	import { onDestroy, onMount, untrack } from 'svelte';
	import {
		BufferAttribute,
		BufferGeometry,
		CanvasTexture,
		Color,
		DoubleSide,
		DataTexture,
		GLSL3,
		LinearFilter,
		LineBasicMaterial,
		LineSegments,
		Mesh,
		MeshBasicMaterial,
		NoBlending,
		Points,
		PointsMaterial,
		RawShaderMaterial,
		RGBAFormat,
		Scene,
		Vector3,
		WebGLRenderer,
		WebGLRenderTarget,
		type Material
	} from 'three';
	import { TrackballControls } from './trackball';
	import { SQUARE, StageCamera, isSquare, lookAtFace, pointerRay, turnView } from './projection';
	import { cubeFaceUnder, drawViewCube, placeCubeLetters, triadScene, turnArrowPaths, turnArrowUnder } from './arrows';
	import { AXIS_HEX } from './pick';
	import { segmentWords } from './segments';
	import type { ParamValues } from '$lib/forms/params';
	import type { Role, WaterfallView } from '$lib/protocol/types';
	import { cssVar, theme } from '$lib/theme/theme.svelte';
	import { draggedSpan, framesText, previewFrames, wallGlyph, windowBands, type DragPart } from './frames';
	import { heldIn, heldWithin, previewCuts, settled, spanText } from './keptSpan';
	import type { Region } from '$lib/protocol/types';
	import { colormap, colormapGradient } from './colormap';
	import { formatCount, formatNumber, formatTick, withUnit, counted } from './format';
	import { ROLE_STYLES } from './roles';
	import { MARK_ALPHA, stackedAlpha, ZONE_ALPHA, ZONE_COLORS } from './runLook';
	import {
		STAGE,
		axisTicks,
		exceedTriangles,
		fraction,
		levelAt,
		levelRange,
		abscissaRange,
		rangedLevels,
		namedRecords,
		pickedPoint,
		recordOf,
		segmentIndex,
		clearBelow,
		underBar,
		shownLabels,
		type ScreenLabel,
		stageMap,
		onStage,
		regionHandles,
		cutVeil,
		regionMarks,
		handleStrokes,
		type HandlePart,
		stationOf,
		surfaceIndex,
		unfraction,
		wallTriangles,
		zoneEdge,
		EDGE_DASHES,
		zoneTriangles
	} from './waterfall';

	interface Props {
		view: WaterfallView;
		/** Run the view's operation again with these params: a quantity chosen here. */
		onparams?: (patch: ParamValues) => void;
		/** A draggable region released at new edges: its index in `view.regions`, and the edges. */
		onspan?: (region: number, x0: number, x1: number) => void;
		/** Regions drawn in place of the view's own: they change without the stage being built again. */
		regions?: Region[] | null;
		/** The result the view belongs to: its stage reopens as it was left within it. */
		scope?: string;
		/** What is plotted, as the choice of scales is kept: the kinds of the objects selected. */
		scaleOf?: string;
	}

	let { view, onparams, onspan, scope, scaleOf, regions = null }: Props = $props();
	/** The regions drawn: the caller's when it gives some, else the view's own. */
	const shownRegions = $derived(regions ?? view.regions ?? []);
	/** What the marked spans are, in words: nothing can be written in them here. */
	const marked = $derived(segmentWords(shownRegions, view.x.unit ?? ''));
	// read once: the pane is made again for each view it shows
	const saved = untrack(() => (scope ? poses.get(scope) : undefined));

	/** Side of the square read back around the cursor, in pixels: lines are one pixel wide. */
	const PICK = 9;

	/** The roles drawn in their own color, in the order of the shader's `uTones`; 'measured' is 0, by level. */
	const TONES: Role[] = ['reference', 'tolerance', 'abort', 'limit', 'drive', 'other'];

	/**
	 * The stage's marks, by what they mean: their color and how much they show through. The
	 * limit bands and the lines past abort are the flat plots' (`runLook`), so a stage reads as
	 * the 2-D plot of the same run or specification does.
	 */
	const MARKS = {
		warning: { color: ZONE_COLORS.warning, opacity: ZONE_ALPHA.warning, label: 'Past the alarm limit' },
		over: { color: ZONE_COLORS.over, opacity: ZONE_ALPHA.over, label: 'Past abort, above' },
		under: { color: ZONE_COLORS.under, opacity: ZONE_ALPHA.under, label: 'Past abort, below' },
		overHit: { color: ZONE_COLORS.over, opacity: MARK_ALPHA, label: 'Lines above the abort limit' },
		underHit: { color: ZONE_COLORS.under, opacity: MARK_ALPHA, label: 'Lines below the abort limit' },
		wall: { colorVar: '--text-3', opacity: 0.14, label: 'Cone of influence' }
	} as const;
	const markColor = (kind: MarkKind): string => ('color' in MARKS[kind] ? (MARKS[kind] as { color: string }).color : cssVar((MARKS[kind] as { colorVar: string }).colorVar));
	/** The limits' broken lines, as on a flat plot: how many dashes to the length of the stage, and the share of each that is drawn. */
	const DASHES = { tolerance: [70, 0.6], abort: [170, 0.45] } as const;
	type MarkKind = keyof typeof MARKS;

	type Facing = NonNullable<WaterfallView['facing']>;

	let canvasHost: HTMLDivElement;
	let overlay: HTMLDivElement;
	let toolbar = $state<HTMLElement>();

	let logX = $state(false);
	let logZ = $state(false);
	/** The scales are kept for what is plotted, the kinds of the objects selected, and not for the window. */
	const scalesAt = $derived(scaleKey(scaleOf ?? scope, view.x.unit ?? ''));
	function setLog(axis: 'x' | 'y', log: boolean) {
		if (axis === 'x') logX = log;
		else logZ = log;
		chooseScale(scalesAt, axis, log);
	}
	/** Looking straight down on the stage, where every level lands on one point: the level's ticks and title are not written. */
	let fromAbove = $state(false);
	let failure = $state<string | null>(null);
	/** The point under the cursor and where it stands on screen, or null. */
	let hover = $state<{ point: number; record: number; sx: number; sy: number } | null>(null);

	// The service says how each axis reads; the viewer may change it afterward.
	$effect.pre(() => {
		// what was chosen for this kind of object, in 3-D or on its 2-D plot; else the view's own
		const kept = scaleChoice(scalesAt);
		logX = kept.x ?? view.x.scale === 'log';
		logZ = kept.y ?? view.z.scale === 'log';
	});

	const recordCount = $derived(view.records.length);
	/** A stage of paths: every point at a depth of its own on the `y` axis (the sine stage's time). */
	const pathed = $derived(!!view.y_values && !!view.y_range);
	const yRange = $derived.by((): [number, number] => {
		const [a, b] = view.y_range ?? [0, 1];
		return a < b ? [a, b] : [a, a + 1];
	});
	const yTicks = $derived(pathed ? axisTicks(yRange, false).filter((t) => t >= yRange[0] && t <= yRange[1]) : []);
	/** A point's depth on the stage: along its path, or at its record's station. */
	function depthAt(point: number, record: number): number {
		if (pathed && view.y_values) return Math.min(1, Math.max(0, (view.y_values[point] - yRange[0]) / (yRange[1] - yRange[0]))) * STAGE.y;
		const station = view.depths ? view.depths[record] : record;
		return stationCount > 1 ? (station / (stationCount - 1)) * STAGE.y : 0;
	}
	/** The depth axis: the stations when the view names them, else one a record. */
	const stationCount = $derived(view.stations?.length ?? view.records.length);
	const depthLabels = $derived(view.stations ?? view.records);
	const pointCount = $derived(view.x_values.length);
	const xRange = $derived(abscissaRange(view.x_range, view.x_values, logX));
	const zRange = $derived(levelRange(rangedLevels(view.z_values, view.offsets, view.autoscale), logZ, view.z_range));
	const xTicks = $derived(axisTicks(xRange, logX).filter((t) => t >= xRange[0] && t <= xRange[1]));
	const zTicks = $derived(axisTicks(zRange, logZ).filter((t) => t >= zRange[0] * (1 - 1e-9) && t <= zRange[1] * (1 + 1e-9)));
	const named = $derived(namedRecords(stationCount));
	/** The marks this view has, for the key beside the legend. */
	const markKinds = $derived.by((): MarkKind[] => {
		const kinds = new Set<MarkKind>();
		for (const z of view.zones ?? []) kinds.add(z.kind === 'warning' ? 'warning' : z.side === 'upper' ? 'over' : 'under');
		for (const e of view.exceed ?? []) kinds.add(e.side === 'upper' ? 'overHit' : 'underHit');
		if (view.walls?.length) kinds.add('wall');
		return [...kinds];
	});
	/** The roles drawn in a color of their own, for the key. */
	const toneRoles = $derived(TONES.filter((r) => view.roles?.includes(r)));

	// three.js objects (not reactive)
	let renderer: WebGLRenderer | null = null;
	let scene: Scene;
	let camera: StageCamera;
	let controls: TrackballControls;
	/** The view cube: a click on a face looks straight at it, from the top a map of level over abscissa and record. */
	let orientation: ReturnType<typeof triadScene> | null = null;
	let triad: SVGSVGElement;
	let geometry: BufferGeometry;
	let curves: LineSegments | Mesh;
	const marks = new Map<MarkKind, Mesh>();
	/** The zones' limits as broken lines, one set a kind of zone. */
	let edgeLines: LineSegments[] = [];
	/** The regions' shading and edges, rebuilt on a scale change or as one is dragged. */
	let regionFaces: Mesh | null = null;
	let regionEdges: LineSegments | null = null;
	/** The veil over each span the stage leaves out, which dims the curves inside it. */
	let regionVeil: Mesh | null = null;
	/** The handles a draggable region is moved by, one set of points for each part. */
	let regionGrips: Points[] = [];
	/** A region being dragged, with its edges as they stand. */
	let draggingRegion: { k: number; x0: number; x1: number; part: DragPart } | null = null;
	/** How many frames the span being dragged would leave, or where a kept span stands, said over the stage; null when none is dragged. */
	let dragCount = $state<string | null>(null);
	let frame: LineSegments | null = null;
	let colorTexture: DataTexture;
	const materials: Material[] = [];
	const uniforms = {
		uX: { value: [0, 1] },
		uZ: { value: [0, 1] },
		uXLog: { value: 0 },
		uZLog: { value: 0 },
		uDepth: { value: 0 },
		uPath: { value: 0 },
		uMap: { value: null as DataTexture | null },
		uTones: { value: TONES.map(() => new Color()) }
	};
	let raf = 0;
	let dirty = true;
	let curveMaterial: RawShaderMaterial;
	let pickMaterial: RawShaderMaterial;
	let pickTarget: WebGLRenderTarget;
	const pickPixels = new Uint8Array(4 * PICK * PICK);
	/** A cursor position waiting to be picked at the next frame, in canvas pixels. */
	let pendingPick: [number, number] | null = null;
	let records = new Float32Array(0);
	let resizeObs: ResizeObserver | null = null;
	const centre = new Vector3(STAGE.x / 2, STAGE.y / 2, STAGE.z / 2);

	const vertexShader = /* glsl */ `
		#ifdef PICKING
		flat out uint vId;
		#endif
		in float ax;
		in float az;
		in float ay;
		in float arec;
		in float atone;
		flat out float vTone;
		uniform mat4 modelViewMatrix;
		uniform mat4 projectionMatrix;
		uniform vec2 uX;
		uniform vec2 uZ;
		uniform float uXLog;
		uniform float uZLog;
		uniform float uDepth;
		uniform float uPath;
		out float vLevel;
		out float vAlong;
		const vec3 S = vec3(${STAGE.x}, ${STAGE.y}, ${STAGE.z});
		void main() {
			float x = uXLog > 0.5 ? log2(ax) * 0.30102999566 : ax;
			float z = uZLog > 0.5 ? log2(az) * 0.30102999566 : az;
			float tx = (x - uX.x) / (uX.y - uX.x);
			float tz = clamp((z - uZ.x) / (uZ.y - uZ.x), 0.0, 1.0);
			float depth = uPath > 0.5 ? ay : (uDepth > 0.0 ? arec / uDepth : 0.0);
			vLevel = tz;
			vAlong = tx;
			vTone = atone;
			#ifdef PICKING
			vId = uint(gl_VertexID) + 1u;
			#endif
			gl_Position = projectionMatrix * modelViewMatrix * vec4(tx * S.x, depth * S.y, tz * S.z, 1.0);
		}`;

	// The colormap's stops are sRGB and the canvas is sRGB, so the looked-up color is written as is.
	const fragmentShader = /* glsl */ `
		precision highp float;
		uniform sampler2D uMap;
		uniform vec3 uTones[${TONES.length}];
		in float vLevel;
		in float vAlong;
		flat in float vTone;
		out vec4 outColor;
		void main() {
			int tone = int(vTone + 0.5);
			if (tone == ${TONES.indexOf('tolerance') + 1} && fract(vAlong * ${DASHES.tolerance[0].toFixed(1)}) > ${DASHES.tolerance[1]}) discard;
			if (tone == ${TONES.indexOf('abort') + 1} && fract(vAlong * ${DASHES.abort[0].toFixed(1)}) > ${DASHES.abort[1]}) discard;
			outColor = vec4(tone > 0 ? uTones[tone - 1] : texture(uMap, vec2(vLevel, 0.5)).rgb, 1.0);
		}`;

	// a vertex's index, plus one so that zero is "nothing here", in four bytes
	const pickFragmentShader = /* glsl */ `
		precision highp float;
		flat in uint vId;
		out vec4 outColor;
		void main() {
			outColor = vec4(uvec4(vId, vId >> 8u, vId >> 16u, vId >> 24u) & 255u) / 255.0;
		}`;

	function mapTexture(): DataTexture {
		const n = 256;
		const data = new Uint8Array(4 * n);
		const rgb: [number, number, number] = [0, 0, 0];
		for (let i = 0; i < n; i++) {
			colormap(i / (n - 1), rgb);
			data[4 * i] = Math.round(rgb[0] * 255);
			data[4 * i + 1] = Math.round(rgb[1] * 255);
			data[4 * i + 2] = Math.round(rgb[2] * 255);
			data[4 * i + 3] = 255;
		}
		const texture = new DataTexture(data, n, 1, RGBAFormat);
		texture.magFilter = LinearFilter;
		texture.minFilter = LinearFilter;
		texture.needsUpdate = true;
		return texture;
	}

	function span(range: [number, number], log: boolean): [number, number] {
		return log ? [Math.log10(range[0]), Math.log10(range[1])] : range;
	}

	function applyScales() {
		if (!renderer) return;
		uniforms.uX.value = span(xRange, logX);
		uniforms.uZ.value = span(zRange, logZ);
		uniforms.uXLog.value = logX ? 1 : 0;
		uniforms.uZLog.value = logZ ? 1 : 0;
		const index = view.surface ? surfaceIndex : segmentIndex;
		geometry.setIndex(new BufferAttribute(index(view.offsets, view.x_values, view.z_values, logX, logZ), 1));
		buildFrame();
		buildMarks();
		buildRegions();
		dirty = true;
	}

	/** The floor, the back wall and the left wall, with a grid line at every tick. */
	function buildFrame() {
		if (frame) {
			scene.remove(frame);
			frame.geometry.dispose();
		}
		const p: number[] = [];
		const seg = (a: number[], b: number[]) => p.push(...a, ...b);
		const { x: X, y: Y, z: Z } = STAGE;
		seg([0, 0, 0], [X, 0, 0]);
		seg([X, 0, 0], [X, Y, 0]);
		seg([X, Y, 0], [0, Y, 0]);
		seg([0, Y, 0], [0, 0, 0]);
		seg([0, Y, 0], [0, Y, Z]);
		seg([X, Y, 0], [X, Y, Z]);
		seg([0, Y, Z], [X, Y, Z]);
		for (const t of xTicks) {
			const f = fraction(t, xRange, logX) * X;
			seg([f, 0, 0], [f, Y, 0]);
			seg([f, Y, 0], [f, Y, Z]);
		}
		for (const t of zTicks) {
			const f = fraction(t, zRange, logZ) * Z;
			seg([0, Y, f], [X, Y, f]);
			seg([0, Y, f], [-0.012, Y, f]);
		}
		const g = new BufferGeometry();
		g.setAttribute('position', new BufferAttribute(new Float32Array(p), 3));
		frame = new LineSegments(g, frameMaterial);
		frame.renderOrder = -1;
		scene.add(frame);
	}

	let frameMaterial: LineBasicMaterial;

	/** Each region on the floor and the back wall, the one being dragged at its edges as they stand. */
	function buildRegions() {
		for (const old of [regionFaces, regionEdges, regionVeil, ...regionGrips]) {
			if (!old) continue;
			scene.remove(old);
			old.geometry.dispose();
			(old.material as PointsMaterial).map?.dispose();
			(old.material as Material).dispose();
		}
		regionFaces = regionEdges = regionVeil = null;
		regionGrips = [];
		// while a span of frames is dragged, the whole frames it would leave are drawn in place of the ones before
		let regions = shownRegions;
		const dragged = draggingRegion && shownRegions[draggingRegion.k];
		if (draggingRegion && dragged?.snap) {
			const kept = draggedSpan(dragged.snap, draggingRegion.part, dragged, draggingRegion.x0, draggingRegion.x1);
			dragCount = framesText(kept.count);
			regions = [...previewFrames(shownRegions, dragged.snap, kept), { ...dragged, x0: draggingRegion.x0, x1: draggingRegion.x1 }];
		} else if (draggingRegion && dragged?.within) {
			// a kept span dragged: the ends it would cut are drawn in place of the ones before, and it says where it stands
			dragCount = spanText(settled(dragged, draggingRegion.part, draggingRegion.x0, draggingRegion.x1), view.x.unit, dragged.drag?.only);
			regions = [...previewCuts(shownRegions, dragged.within, draggingRegion).filter((r) => r !== dragged), { ...dragged, x0: draggingRegion.x0, x1: draggingRegion.x1 }];
		} else if (draggingRegion && dragged?.between) {
			// a span dragged in its gap says where it stands; the regions are drawn as they are, it at its edges
			dragCount = spanText(settled(dragged, draggingRegion.part, draggingRegion.x0, draggingRegion.x1), view.x.unit, dragged.drag?.only);
		} else dragCount = null;
		if (!regions.length) return;
		const faces: number[] = [];
		const alphas: number[] = [];
		const edges: number[] = [];
		const veiled: number[] = [];
		const flat = (triangles: number[], alpha: number) => {
			faces.push(...triangles);
			for (let v = 0; v < triangles.length / 3; v++) alphas.push(alpha);
		};
		regions.forEach((r, k) => {
			const [x0, x1] = regions === shownRegions && draggingRegion?.k === k ? [draggingRegion.x0, draggingRegion.x1] : [r.x0, r.x1];
			const a = fraction(x0, xRange, logX) * STAGE.x;
			const b = fraction(x1, xRange, logX) * STAGE.x;
			const m = regionMarks(a, b);
			if (r.window?.length) {
				// a frame is shaded by its window, as the flat plot shades it, so overlapping frames
				// add, with a line where it starts and where it ends, across the floor and up the wall
				const bands = windowBands(r.window, a, b, STAGE.y, STAGE.z, STAGE.x);
				faces.push(...bands.faces);
				alphas.push(...bands.alphas);
				for (const x of [a, b]) {
					// a frame that ends a sample past the record still ends on the stage
					if (x < -FRAME_SLACK || x > STAGE.x + FRAME_SLACK) continue;
					const at = Math.max(0, Math.min(STAGE.x, x));
					edges.push(at, 0, 0, at, STAGE.y, 0, at, STAGE.y, 0, at, STAGE.y, STAGE.z);
				}
				// its window stands on the back wall, when the whole of it is on the stage
				if (a >= -FRAME_SLACK && b <= STAGE.x + FRAME_SLACK) {
					const g = wallGlyph(r.window, r.level ?? 0, r.rows ?? 1, Math.max(0, a), Math.min(STAGE.x, b), STAGE.y, STAGE.z);
					flat(g.faces, GLYPH_OPACITY);
					edges.push(...g.edges);
				}
				return;
			}
			// a span is its edges alone, as on the flat plot: shading it would wash out its frames
			if (r.kind !== 'span') flat(m.faces, REGION_OPACITY);
			// what is left out is dimmed where it stands, every record of it
			if (r.kind === 'cut') veiled.push(...cutVeil(a, b));
			edges.push(...m.edges);
		});
		const f = new BufferGeometry();
		f.setAttribute('position', new BufferAttribute(new Float32Array(faces), 3));
		// white with each corner's own opacity: the material's color tints it
		const colors = new Float32Array(alphas.length * 4).fill(1);
		alphas.forEach((alpha, v) => (colors[4 * v + 3] = alpha));
		f.setAttribute('color', new BufferAttribute(colors, 4));
		regionFaces = new Mesh(f, new MeshBasicMaterial({ color: new Color(cssVar('--blue-2')), vertexColors: true, transparent: true, side: DoubleSide, depthWrite: false }));
		regionFaces.renderOrder = 1;
		const e = new BufferGeometry();
		e.setAttribute('position', new BufferAttribute(new Float32Array(edges), 3));
		regionEdges = new LineSegments(e, new LineBasicMaterial({ color: new Color(cssVar('--blue-2')), transparent: true, opacity: 0.9, depthTest: false }));
		regionEdges.renderOrder = 2;
		scene.add(regionFaces, regionEdges);
		if (veiled.length) {
			const g = new BufferGeometry();
			g.setAttribute('position', new BufferAttribute(new Float32Array(veiled), 3));
			regionVeil = new Mesh(g, new MeshBasicMaterial({ color: new Color(cssVar('--bg-plot')), transparent: true, opacity: VEIL_OPACITY, side: DoubleSide, depthWrite: false }));
			// after the curves, so the ones behind a face of it are dimmed by it, and before the
			// span's edges and handles, which stay as bright as they were
			regionVeil.renderOrder = 1;
			scene.add(regionVeil);
		}
		const handles = onspan ? handlesNow() : [];
		for (const part of ['low', 'move', 'high'] as const) {
			const at = handles.filter((h) => h.part === part).flatMap((h) => h.at);
			if (!at.length) continue;
			const g = new BufferGeometry();
			g.setAttribute('position', new BufferAttribute(new Float32Array(at), 3));
			const grips = new Points(g, new PointsMaterial({ map: handleTexture(part), size: HANDLE_SIZE * renderer!.getPixelRatio(), sizeAttenuation: false, transparent: true, depthTest: false }));
			grips.renderOrder = 3;
			grips.frustumCulled = false;
			regionGrips.push(grips);
			scene.add(grips);
		}
		dirty = true;
	}

	/** Where the pointer meets the stage: the abscissa there, and the depth it met at. */
	function pointerOnStage(e: PointerEvent): { x: number; depth: number } | null {
		const box = canvasHost.getBoundingClientRect();
		const { origin, direction: dir } = pointerRay(camera, ((e.clientX - box.left) / box.width) * 2 - 1, -((e.clientY - box.top) / box.height) * 2 + 1);
		const hit = onStage([origin.x, origin.y, origin.z], [dir.x, dir.y, dir.z]);
		if (!hit) return null;
		return { x: unfraction(hit[0] / STAGE.x, xRange, logX), depth: hit[1] };
	}

	/**
	 * A press on a draggable region takes it from the camera: the middle slides it, an edge (when
	 * the span has two) moves that edge, and on release its new edges go to `onspan`.
	 */
	/** The view as it opened: from above for a coherence, else from the front right. */
	function resetView() {
		face(view.facing ?? 'perspective');
	}

	/** Whether the view looks squarely along an axis, when the quarter-turn arrows show. */
	let square = $state(false);
	const TURNS = [1, -1] as const;

	/**
	 * A press on a face of the view cube looks straight at that face, and one on a quarter-turn
	 * arrow over it (shown while the view is square) turns the view about the line of sight.
	 * Either goes no further: the camera does not start a drag on it and no region is grabbed.
	 */
	function pressCube(e: PointerEvent): boolean {
		if (e.button !== 0 || !triad || !orientation || !renderer) return false;
		const box = triad.getBoundingClientRect();
		const turn = isSquare(camera.position, controls.target) ? turnArrowUnder(box, e.clientX, e.clientY) : null;
		const face = turn ? null : cubeFaceUnder(orientation, box, camera.quaternion, e.clientX, e.clientY);
		if (!turn && !face) return false;
		e.stopPropagation();
		e.preventDefault();
		if (turn) turnView(camera, controls.target, turn);
		else if (face) lookAtFace(camera, controls.target, face.axis, face.sign);
		controls.update();
		dirty = true;
		return true;
	}

	function onPress(e: PointerEvent) {
		if (!pressCube(e)) onRegionPress(e);
	}

	function onRegionPress(e: PointerEvent) {
		if (!renderer || !onspan || e.button !== 0 || !shownRegions.length) return;
		const held = handleUnder(e);
		const at = held && pointerOnStage(e);
		if (!held || !at) return;
		const { k, part } = held;
		const r = shownRegions[k];
		e.preventDefault();
		e.stopPropagation();
		controls.enabled = false;
		hover = null;
		const start = at.x;
		draggingRegion = { k, x0: r.x0, x1: r.x1, part };
		const move = (m: PointerEvent) => {
			const now = pointerOnStage(m);
			if (!now || !draggingRegion) return;
			if (part === 'move' && logX) {
				// along a log axis a span slides by a ratio, and keeps its width on the stage
				const ratio = now.x / start;
				draggingRegion = { k, x0: r.x0 * ratio, x1: r.x1 * ratio, part };
			} else if (part === 'move') {
				const d = now.x - start;
				draggingRegion = { k, x0: r.x0 + d, x1: r.x1 + d, part };
			} else if (part === 'low') draggingRegion = { k, x0: Math.min(now.x, r.x1), x1: r.x1, part };
			else draggingRegion = { k, x0: r.x0, x1: Math.max(now.x, r.x0), part };
			// a kept span stays on its record, and a span with a gap in its gap
			const ends = heldIn(r);
			if (ends) draggingRegion = { k, part, ...heldWithin(ends, part, r, draggingRegion.x0, draggingRegion.x1, logX) };
			buildRegions();
		};
		const up = () => {
			window.removeEventListener('pointermove', move);
			window.removeEventListener('pointerup', up);
			controls.enabled = true;
			const done = draggingRegion;
			draggingRegion = null;
			dragCount = null;
			if (!done || (done.x0 === r.x0 && done.x1 === r.x1)) return buildRegions();
			// what was dragged to stays drawn until the answer's regions take its place
			const at = settled(r, part, done.x0, done.x1);
			onspan?.(k, at.x0, at.x1);
		};
		window.addEventListener('pointermove', move);
		window.addEventListener('pointerup', up);
	}

	/** How dark a region without a window is shaded, and a window's shape on the back wall. */
	const REGION_OPACITY = 0.16;
	const GLYPH_OPACITY = 0.3;
	/** How far a span left out is dimmed toward the plot's background. */
	const VEIL_OPACITY = 0.6;

	/** How near a handle, in pixels, a press takes it, and how wide one is drawn. */
	const HANDLE_PX = 14;
	const HANDLE_SIZE = 22;
	/** How far past the stage, in stage units, a frame's end still counts as on it. */
	const FRAME_SLACK = 1e-3 * STAGE.x;

	/** The handles of every draggable region, where they stand on the stage now. */
	function handlesNow(): { k: number; part: HandlePart; at: [number, number, number] }[] {
		const out: { k: number; part: HandlePart; at: [number, number, number] }[] = [];
		shownRegions.forEach((r, k) => {
			if (!r.drag) return;
			const [x0, x1] = draggingRegion?.k === k ? [draggingRegion.x0, draggingRegion.x1] : [r.x0, r.x1];
			for (const h of regionHandles(fraction(x0, xRange, logX) * STAGE.x, fraction(x1, xRange, logX) * STAGE.x, !!r.drag.high, r.drag.only)) {
				out.push({ k, ...h });
			}
		});
		return out;
	}

	/** The handle the pointer is on, the nearest within reach, or null: only a handle takes a press from the camera. */
	function handleUnder(e: PointerEvent): { k: number; part: HandlePart } | null {
		if (!onspan) return null;
		const box = canvasHost.getBoundingClientRect();
		let best: { k: number; part: HandlePart } | null = null;
		let least = HANDLE_PX;
		for (const h of handlesNow()) {
			probe.set(...h.at).project(camera);
			const d = Math.hypot(((probe.x + 1) / 2) * box.width - (e.clientX - box.left), ((1 - probe.y) / 2) * box.height - (e.clientY - box.top));
			if (d <= least) {
				least = d;
				best = { k: h.k, part: h.part };
			}
		}
		return best;
	}

	/**
	 * A handle's face, which says what dragging it does: an arrow pointing left on the low end, one
	 * pointing right on the high end, and three bars on the middle, which slides the whole span.
	 */
	function handleTexture(part: HandlePart): CanvasTexture {
		const size = 96;
		const canvas = document.createElement('canvas');
		canvas.width = canvas.height = size;
		const ctx = canvas.getContext('2d')!;
		ctx.beginPath();
		ctx.arc(size / 2, size / 2, size / 2 - 5, 0, 2 * Math.PI);
		ctx.fillStyle = cssVar('--blue-2');
		ctx.fill();
		ctx.lineWidth = 5;
		ctx.strokeStyle = '#ffffff';
		ctx.stroke();
		ctx.lineWidth = 9;
		ctx.lineCap = 'round';
		ctx.lineJoin = 'round';
		ctx.beginPath();
		for (const [x0, y0, x1, y1] of handleStrokes(part)) {
			ctx.moveTo(x0 * size, y0 * size);
			ctx.lineTo(x1 * size, y1 * size);
		}
		ctx.stroke();
		return new CanvasTexture(canvas);
	}

	/** The bands, the exceedances and the walls, one translucent mesh for each kind, rebuilt on a scale change. */
	function buildMarks() {
		const map = stageMap(xRange, logX, zRange, logZ, stationCount, pathed ? yRange : undefined);
		const found = new Map<MarkKind, number[]>();
		const into = (kind: MarkKind) => found.get(kind) ?? (found.set(kind, []), found.get(kind)!);
		for (const z of view.zones ?? []) zoneTriangles(z, map, into(z.kind === 'warning' ? 'warning' : z.side === 'upper' ? 'over' : 'under'));
		for (const e of view.exceed ?? []) exceedTriangles(e, map, into(e.side === 'upper' ? 'overHit' : 'underHit'));
		for (const w of view.walls ?? []) wallTriangles(w, map, into('wall'));
		for (const lines of edgeLines) {
			scene.remove(lines);
			lines.geometry.dispose();
			(lines.material as Material).dispose();
		}
		edgeLines = [];
		for (const kind of ['warning', 'over', 'under'] as const) {
			const positions: number[] = [];
			for (const z of view.zones ?? []) {
				const its = z.kind === 'warning' ? 'warning' : z.side === 'upper' ? 'over' : 'under';
				if (its === kind) zoneEdge(z, map, kind === 'warning' ? EDGE_DASHES.warning : EDGE_DASHES.abort, positions);
			}
			if (!positions.length) continue;
			const g = new BufferGeometry();
			g.setAttribute('position', new BufferAttribute(new Float32Array(positions), 3));
			const lines = new LineSegments(g, new LineBasicMaterial({ color: new Color(markColor(kind)) }));
			lines.renderOrder = 2;
			scene.add(lines);
			edgeLines.push(lines);
		}
		for (const [kind, mesh] of marks) {
			scene.remove(mesh);
			mesh.geometry.dispose();
			(mesh.material as Material).dispose();
			marks.delete(kind);
		}
		// the zones of many stations stand one behind another, but seen at a slant only some of them
		// overlap: each is shaded as if the square root of their count lay over one another, so
		// many stations' zones do not fill the stage, and each still shows
		const stations = Math.sqrt(new Set((view.zones ?? []).map((z) => z.station)).size);
		for (const [kind, positions] of found) {
			if (!positions.length) continue;
			const g = new BufferGeometry();
			g.setAttribute('position', new BufferAttribute(new Float32Array(positions), 3));
			const material = new MeshBasicMaterial({
				color: new Color(markColor(kind)),
				transparent: true,
				opacity: kind === 'warning' || kind === 'over' || kind === 'under' ? stackedAlpha(kind, stations) : MARKS[kind].opacity,
				side: DoubleSide,
				depthWrite: false
			});
			const mesh = new Mesh(g, material);
			mesh.renderOrder = 1;
			scene.add(mesh);
			marks.set(kind, mesh);
		}
	}

	function applyTheme() {
		if (!renderer) return;
		frameMaterial.color = new Color(cssVar('--line-2'));
		TONES.forEach((role, k) => uniforms.uTones.value[k].set(cssVar(ROLE_STYLES[role].colorVar)));
		for (const [kind, mesh] of marks) (mesh.material as MeshBasicMaterial).color.set(markColor(kind));
		// the handles' faces are painted in the theme's color: the regions are built again
		if (regionFaces) buildRegions();
		// the colormap starts further in on the dark theme: the shader's copy is made again
		if (uniforms.uMap.value) {
			uniforms.uMap.value.dispose();
			colorTexture = mapTexture();
			uniforms.uMap.value = colorTexture;
		}
		dirty = true;
	}

	/** The distance at which the whole stage fits the pane, in whichever direction is tighter. */
	function fitDistance(): number {
		const radius = 0.5 * Math.hypot(STAGE.x, STAGE.y, STAGE.z);
		const vertical = (camera.fov * Math.PI) / 360;
		const horizontal = Math.atan(Math.tan(vertical) * camera.aspect);
		return (radius / Math.sin(Math.min(vertical, horizontal))) * 1.12;
	}

	/** Look from `which` side at the whole stage: the opening views, and where Reset returns to. */
	function face(which: Facing) {
		if (!renderer) return;
		const d = fitDistance();
		controls.target.copy(centre);
		if (which === 'top') {
			camera.position.set(centre.x, centre.y - 0.0001, centre.z + d);
			camera.up.set(0, 1, 0);
		} else if (which === 'front') {
			camera.position.set(centre.x, centre.y - d, centre.z);
			camera.up.set(0, 0, 1);
		} else {
			camera.position.copy(centre).addScaledVector(new Vector3(0.62, -1.25, 0.72).normalize(), d);
			camera.up.set(0, 0, 1);
		}
		controls.update();
		dirty = true;
	}

	function init() {
		try {
			// the drawing is kept after each frame so a printed report can capture the canvas
			renderer = new WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance', preserveDrawingBuffer: true });
		} catch {
			failure = 'The waterfall needs WebGL, which is not available in this browser.';
			return;
		}
		renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
		renderer.setClearColor(0x000000, 0);
		canvasHost.appendChild(renderer.domElement);
		renderer.domElement.addEventListener('webglcontextlost', (e) => {
			e.preventDefault();
			failure = 'The graphics context was lost. Switch workspaces and back to rebuild the view.';
		});

		scene = new Scene();
		camera = new StageCamera(30, 1, 0.01, 100);

		geometry = new BufferGeometry();
		geometry.setAttribute('ax', new BufferAttribute(view.x_values, 1));
		geometry.setAttribute('az', new BufferAttribute(view.z_values, 1));
		records = recordOf(view.offsets, view.x_values.length);
		geometry.setAttribute('arec', new BufferAttribute(stationOf(view.offsets, view.x_values.length, view.depths), 1));
		// on a stage of paths each point carries its own depth, as a fraction of the y span
		const along = new Float32Array(view.x_values.length);
		if (pathed && view.y_values) {
			const span = yRange[1] - yRange[0];
			for (let i = 0; i < along.length; i++) along[i] = Math.min(1, Math.max(0, (view.y_values[i] - yRange[0]) / span));
		}
		geometry.setAttribute('ay', new BufferAttribute(along, 1));
		uniforms.uPath.value = pathed ? 1 : 0;
		const tones = new Float32Array(view.x_values.length);
		if (view.roles) {
			for (let i = 0; i < tones.length; i++) {
				const role = view.roles[records[i]];
				tones[i] = TONES.indexOf(role) + 1;
			}
		}
		geometry.setAttribute('atone', new BufferAttribute(tones, 1));
		colorTexture = mapTexture();
		uniforms.uMap.value = colorTexture;
		uniforms.uDepth.value = Math.max(0, stationCount - 1);
		curveMaterial = new RawShaderMaterial({ glslVersion: GLSL3, vertexShader, fragmentShader, uniforms, side: DoubleSide });
		materials.push(curveMaterial);
		curves = view.surface ? new Mesh(geometry, curveMaterial) : new LineSegments(geometry, curveMaterial);
		curves.frustumCulled = false;
		scene.add(curves);
		pickMaterial = new RawShaderMaterial({
			glslVersion: GLSL3,
			vertexShader,
			fragmentShader: pickFragmentShader,
			uniforms,
			defines: { PICKING: 1 },
			blending: NoBlending,
			side: DoubleSide
		});
		materials.push(pickMaterial);
		pickTarget = new WebGLRenderTarget(PICK, PICK);

		frameMaterial = new LineBasicMaterial({ transparent: true, opacity: 0.8 });
		materials.push(frameMaterial);

		controls = new TrackballControls(camera, renderer.domElement);
		controls.zoomSpeed = 0.9;
		controls.addEventListener('change', () => (dirty = true));

		applyTheme();
		applyScales();

		resizeObs = new ResizeObserver(resize);
		resizeObs.observe(canvasHost);
		resize();
		orientation = triadScene();
		resetView();
		if (saved) {
			camera.position.fromArray(saved.position);
			camera.up.fromArray(saved.up);
			controls.target.fromArray(saved.target);
			controls.update();
		}
		raf = requestAnimationFrame(loop);
	}

	function resize() {
		if (!renderer) return;
		const w = Math.max(1, canvasHost.clientWidth);
		const h = Math.max(1, canvasHost.clientHeight);
		renderer.setSize(w, h, false);
		renderer.domElement.style.width = '100%';
		renderer.domElement.style.height = '100%';
		// the stage keeps its share of the pane: a pane made narrower would cut its sides
		const before = fitDistance();
		camera.aspect = w / h;
		camera.updateProjectionMatrix();
		if (controls) {
			camera.position.sub(controls.target).multiplyScalar(fitDistance() / before).add(controls.target);
			controls.update();
		}
		dirty = true;
	}

	const probe = new Vector3();
	/** Pin each HTML label over its point on the stage, showing those `shownLabels` keeps. */
	function placeLabels() {
		if (!overlay) return;
		const w = canvasHost.clientWidth;
		const h = canvasHost.clientHeight;
		const els = [...overlay.querySelectorAll<HTMLElement>('[data-at]')];
		// each label is moved to its point first, so the box its text takes there can be read
		const points = els.map((el) => {
			const [x, y, z] = el.dataset.at!.split(',').map(Number);
			probe.set(x, y, z).project(camera);
			const sx = ((probe.x + 1) / 2) * w;
			const sy = ((1 - probe.y) / 2) * h;
			el.style.transform = `translate(${sx}px, ${sy}px)`;
			return { sx, sy, front: probe.z < 1 };
		});
		const edge = canvasHost.getBoundingClientRect().left + 4;
		const labels = els.map((el, i): ScreenLabel => {
			let r = el.getBoundingClientRect();
			// a long record name beside the stage's near corner would be cut by the pane's edge
			const cut = el.classList.contains('rec') ? edge - r.left : 0;
			if (cut > 0 && points[i].sx > 0) {
				el.style.transform = `translate(${points[i].sx + cut}px, ${points[i].sy}px)`;
				r = el.getBoundingClientRect();
			}
			const thinned = el.classList.contains('rec') ? 'rec' : el.classList.contains('z') ? 'z' : null;
			return { ...points[i], box: { left: r.left, top: r.top, right: r.right, bottom: r.bottom }, thinned };
		});
		const under = els.findIndex((el) => el.classList.contains('under'));
		const down = under < 0 ? 0 : clearBelow(labels[under].box, labels.filter((_, i) => els[i].classList.contains('x')).map((l) => l.box));
		if (down) els[under].style.transform = `translate(${points[under].sx}px, ${points[under].sy + down}px)`;
		const bar = toolbar?.getBoundingClientRect();
		const shown = shownLabels(labels).map((on, i) => on && !(bar && underBar(labels[i].box, bar)));
		els.forEach((el, i) => (el.style.visibility = shown[i] ? 'visible' : 'hidden'));
	}

	/** Draw the curves alone around (px, py) with the picking material and read back what is there. */
	function pick(px: number, py: number) {
		if (!renderer) return;
		const w = canvasHost.clientWidth;
		const h = canvasHost.clientHeight;
		const half = (PICK - 1) / 2;
		camera.setViewOffset(w, h, px - half, py - half, PICK, PICK);
		curves.material = pickMaterial;
		if (frame) frame.visible = false;
		for (const mesh of marks.values()) mesh.visible = false;
		renderer.setRenderTarget(pickTarget);
		renderer.clear();
		renderer.render(scene, camera);
		renderer.setRenderTarget(null);
		renderer.readRenderTargetPixels(pickTarget, 0, 0, PICK, PICK, pickPixels);
		curves.material = curveMaterial;
		if (frame) frame.visible = true;
		for (const mesh of marks.values()) mesh.visible = true;
		camera.clearViewOffset();
		const point = pickedPoint(pickPixels, PICK);
		if (point === null || point >= records.length) {
			hover = null;
			return;
		}
		const record = records[point];
		probe
			.set(
				fraction(view.x_values[point], xRange, logX) * STAGE.x,
				depthAt(point, record),
				Math.min(1, Math.max(0, fraction(view.z_values[point], zRange, logZ))) * STAGE.z
			)
			.project(camera);
		hover = { point, record, sx: ((probe.x + 1) / 2) * w, sy: ((1 - probe.y) / 2) * h };
	}

	function onPointerMove(e: PointerEvent) {
		// a handle under the pointer says it can be dragged
		canvasHost.style.cursor = draggingRegion ? 'grabbing' : handleUnder(e) ? 'grab' : '';
		// not while orbiting, when the point under the cursor changes every frame anyway
		if (e.buttons) {
			hover = null;
			return;
		}
		const box = canvasHost.getBoundingClientRect();
		pendingPick = [e.clientX - box.left, e.clientY - box.top];
	}

	function loop() {
		raf = requestAnimationFrame(loop);
		if (!renderer) return;
		const moved = controls.update();
		if (moved && hover) hover = null;
		if (pendingPick && !moved) {
			pick(...pendingPick);
			pendingPick = null;
		}
		if (!dirty && !moved) return;
		dirty = false;
		renderer.render(scene, camera);
		if (triad && orientation) {
			drawViewCube(renderer, orientation, triad, camera.quaternion);
			placeCubeLetters(triad, camera.quaternion);
		}
		const above = probe.copy(camera.position).sub(controls.target).normalize().z > SQUARE;
		if (above !== fromAbove) fromAbove = above;
		const nowSquare = isSquare(camera.position, controls.target);
		if (nowSquare !== square) square = nowSquare;
		placeLabels();
		// kept as it is drawn, not as the pane goes: the view that replaces it is made first
		if (scope) poses.set(scope, { position: camera.position.toArray(), target: controls.target.toArray(), up: camera.up.toArray() });
	}

	onMount(init);

	// the regions change without the stage being built again
	$effect(() => {
		void shownRegions;
		untrack(() => {
			if (renderer && !draggingRegion) buildRegions();
		});
	});

	$effect(() => {
		void logX;
		void logZ;
		void xRange;
		void zRange;
		applyScales();
	});

	$effect(() => {
		void theme.version;
		applyTheme();
	});

	// Labels are rendered by Svelte; place them once the DOM has them.
	$effect(() => {
		void xTicks;
		void zTicks;
		void named;
		queueMicrotask(() => {
			placeLabels();
		});
	});

	onDestroy(() => {
		cancelAnimationFrame(raf);
		resizeObs?.disconnect();
		if (!renderer) return;
		controls.dispose();
		orientation?.dispose();
		geometry.dispose();
		frame?.geometry.dispose();
		for (const grips of regionGrips) (grips.material as PointsMaterial).map?.dispose();
		for (const mesh of [...marks.values(), regionFaces, regionEdges, regionVeil, ...regionGrips]) {
			if (!mesh) continue;
			mesh.geometry.dispose();
			(mesh.material as Material).dispose();
		}
		colorTexture.dispose();
		pickTarget.dispose();
		for (const m of materials) m.dispose();
		renderer.dispose();
		renderer.forceContextLoss();
		renderer.domElement.remove();
		renderer = null;
	});

	function onKey(e: KeyboardEvent) {
		if (e.target instanceof HTMLInputElement || e.metaKey || e.ctrlKey || e.altKey) return;
		const k = e.key.toLowerCase();
		if (k === 'r') resetView();
		else if (k === 'x') setLog('x', !logX);
		else if (k === 'l') setLog('y', !logZ);
		else return;
		e.preventDefault();
	}

	function tickText(v: number): string {
		return formatTick(v);
	}

	const legendTicks = $derived.by(() => {
		const [lo, hi] = zRange;
		const mid = logZ ? Math.sqrt(lo * hi) : (lo + hi) / 2;
		return [lo, mid, hi].map((v) => formatNumber(v, 3));
	});

	const xAt = (t: number) => `${fraction(t, xRange, logX) * STAGE.x},${-0.035},0`;
	const zAt = (t: number) => levelAt(fraction(t, zRange, logZ)).join(',');
	/** The level's title stands just above the top of its axis, as a fraction of the level span. */
	const LEVEL_TITLE = 1.1;
	// the records are named at the low end of the abscissa, as the earlier toolset named them
	// (Brandon, 2026-11-14)
	const recordAt = (r: number) => `${-0.03},${stationCount > 1 ? (r / (stationCount - 1)) * STAGE.y : 0},0`;
	const yAt = (t: number) => `${-0.03},${((t - yRange[0]) / (yRange[1] - yRange[0])) * STAGE.y},0`;
	/** A path is named where it starts, a little above its first point. */
	const pathStart = (r: number) => {
		const p = view.offsets[r];
		if (p >= view.offsets[r + 1]) return null;
		const z = Math.min(1, Math.max(0, fraction(view.z_values[p], zRange, logZ))) * STAGE.z;
		return `${fraction(view.x_values[p], xRange, logX) * STAGE.x},${depthAt(p, r) - 0.03 * STAGE.y},${z + 0.04 * STAGE.z}`;
	};

	let copiedImage = $state<'copied' | 'saved' | null>(null);
	/** The view as it stands, as an image on the clipboard: drawn and copied in one task. */
	async function copyImage() {
		const drawer = renderer;
		if (!drawer) return;
		const pane = drawer.domElement.closest('[data-testid="view-waterfall"]');
		// the tick labels, titles, color legend, key and what the marked spans are, are page elements over the canvas: drawn into the copy too
		const over = pane ? { roots: [...pane.querySelectorAll(OVER_STAGE)], within: pane } : undefined;
		copiedImage = await copyCanvas(drawer.domElement, plotBackground(drawer.domElement), () => drawer.render(scene, camera), view.title, over);
		if (copiedImage) setTimeout(() => (copiedImage = null), 1500);
	}
</script>

<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
	class="waterfall"
	data-testid="view-waterfall"
	tabindex="0"
	role="group"
	aria-label="{view.title}. {counted(recordCount, 'record')}. R resets the view, a click on a face of the cube looks straight at it, X and L switch the abscissa and the level between linear and log."
	onkeydown={onKey}
>
	<div class="stage">
	<!-- svelte-ignore a11y_no_static_element_interactions (hovering only reads; the keyboard has the view's own keys) -->
	<div
		class="canvas"
		data-testid="waterfall-canvas"
		bind:this={canvasHost}
		onpointerdowncapture={onPress}
		onpointermove={onPointerMove}
		onpointerleave={() => ((pendingPick = null), (hover = null))}
	></div>

	{#if hover}
		<div class="marker" style:transform="translate({hover.sx}px, {hover.sy}px)" aria-hidden="true"></div>
		<div class="readout num" data-testid="waterfall-readout" style:transform="translate({hover.sx + 12}px, {hover.sy - 30}px)">
			<span class="rname">{view.records[hover.record]}</span>
			<span>{formatNumber(view.x_values[hover.point], 5)}{view.x.unit ? ` ${view.x.unit}` : ''}</span>
			<span>{formatNumber(view.z_values[hover.point], 4)}{view.z.unit ? ` ${view.z.unit}` : ''}</span>
			{#if pathed && view.y && view.y_values}<span>{formatNumber(view.y_values[hover.point], 4)}{view.y.unit ? ` ${view.y.unit}` : ''}</span>{/if}
		</div>
	{/if}

	<div class="overlay" bind:this={overlay} aria-hidden="true">
		{#each xTicks as t (t)}
			<span class="tick x num" data-at={xAt(t)}>{tickText(t)}</span>
		{/each}
		{#if !fromAbove}
			<!-- seen from above, every level lands on one point -->
			{#each zTicks as t (t)}
				<span class="tick z num" data-at={zAt(t)}>{tickText(t)}</span>
			{/each}
			<span class="title level" data-testid="waterfall-level-title" data-at={levelAt(LEVEL_TITLE).join(',')}>{withUnit(view.z.label, view.z.unit)}</span>
		{/if}
		{#if pathed}
			{#each yTicks as t (t)}
				<span class="tick rec low num" data-at={yAt(t)}>{tickText(t)}</span>
			{/each}
			{#each view.records as label, r (r)}
				{@const at = pathStart(r)}
				{#if at}<span class="tick rec" data-at={at}>{label}</span>{/if}
			{/each}
			{#if view.y}<span class="tick rec low" data-at="{-0.03},{STAGE.y * 1.08},0">{withUnit(view.y.label, view.y.unit)}</span>{/if}
		{:else}
			{#each named as r (r)}
				<span class="tick rec low" data-at={recordAt(r)}>{depthLabels[r]}</span>
			{/each}
		{/if}
		{#each shownRegions as r, i (i)}
			<!-- a frame with its window, and a span with handles, say what they are by how they are drawn; segments, of which there can be many, are listed over the stage -->
			{#if r.label && !r.window && !r.drag && !(r.kind === 'segment' && marked.length)}<span class="tick region" data-at="{((fraction(r.x0, xRange, logX) + fraction(r.x1, xRange, logX)) / 2) * STAGE.x},{STAGE.y},{STAGE.z * 1.04}">{r.label}</span>{/if}
		{/each}
		<span class="title under" data-at="{STAGE.x / 2},-0.11,0">{withUnit(view.x.label, view.x.unit)}</span>
	</div>

	{#if dragCount}
		<div class="dragcount num" data-testid="waterfall-drag-count">{dragCount}</div>
	{/if}

	{#if failure}
		<div class="failure" role="alert">{failure}</div>
	{/if}

	<div class="top">
		<div class="toolbar" bind:this={toolbar} role="toolbar" aria-label="Waterfall display">
			<button class="btn ghost sm copyimg" data-testid="waterfall-copy-image" onclick={copyImage} title="Copy the 3-D view as an image">{copiedImage === 'copied' ? 'Copied' : copiedImage === 'saved' ? 'Saved as PNG' : 'Copy Image'}</button>
			<button class="btn icon sm" data-testid="waterfall-reset" onclick={resetView} title="Reset view (R)" aria-label="Reset view">
				<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M3 8a5 5 0 105-5H5.5M5.5 1.2V5H9.3" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
			</button>
			<div class="seg" role="radiogroup" aria-label="{view.x.label} scale">
				<span class="lbl">{view.x.label}</span>
				<button role="radio" data-testid="waterfall-x-linear" aria-checked={!logX} class:on={!logX} onclick={() => setLog('x', false)} title="Linear (X)">Lin</button>
				<button role="radio" data-testid="waterfall-x-log" aria-checked={logX} class:on={logX} onclick={() => setLog('x', true)} title="Log (X)">Log</button>
			</div>
			<div class="seg" role="radiogroup" aria-label="{view.z.label} scale">
				<span class="lbl">{view.z.label}</span>
				<button role="radio" data-testid="waterfall-z-linear" aria-checked={!logZ} class:on={!logZ} onclick={() => setLog('y', false)} title="Linear (L)">Lin</button>
				<button role="radio" data-testid="waterfall-z-log" aria-checked={logZ} class:on={logZ} onclick={() => setLog('y', true)} title="Log (L)">Log</button>
			</div>
			{#if view.quantities && onparams}
				<div class="seg" role="radiogroup" aria-label="Quantity">
					<span class="lbl">Quantity</span>
					{#each view.quantities as q (q.value)}
						<button
							role="radio"
							data-testid="waterfall-quantity"
							aria-checked={q.value === view.quantity}
							class:on={q.value === view.quantity}
							onclick={() => q.value !== view.quantity && onparams({ quantity: q.value, page: 1 })}
							title="{counted(q.records, 'record')}">{q.label}</button
						>
					{/each}
				</div>
			{/if}
		</div>
		{#if marked.length === 1}
			<p class="marked" data-testid="waterfall-marked">{marked[0]}</p>
		{:else if marked.length}
			<details class="marked" data-testid="waterfall-marked">
				<summary>{marked.length} findings marked</summary>
				<ul>{#each marked as words, i (i)}<li>{words}</li>{/each}</ul>
			</details>
		{/if}
		{#if view.note}<div class="note">{onparams ? view.note : view.note.replace(/ Choose (it|one) under Quantity\.$/, '')}</div>{/if}
	</div>

	<div class="bottom">
		<div class="legend" aria-label="Color legend">
			<div class="ltitle">{withUnit(view.z.label, view.z.unit)}{logZ ? ', log' : ''}</div>
			<div class="bar" style:background={colormapGradient()}></div>
			<div class="ticks num">
				{#each legendTicks as t, i (i)}<span>{t}</span>{/each}
			</div>
		</div>
		<div class="corner">
			<svg class="triad" bind:this={triad} viewBox="0 0 48 48" width="64" height="64" aria-hidden="true" data-testid="waterfall-triad">
				<!-- the letters and the quarter-turn arrows only: the cube and the axes' arrows are drawn into the canvas behind them (`drawViewCube`): X the abscissa, Y the records, Z the level -->
				<text class="x" x="45" y="27" fill={AXIS_HEX[0]}>X</text>
				<text class="y" x="24" y="6" fill={AXIS_HEX[1]}>Y</text>
				<text class="z" x="33" y="36" fill={AXIS_HEX[2]}>Z</text>
				{#if square}
					<!-- the quarter turns about the line of sight: clockwise at the top right, counterclockwise at the top left (`turnArrowUnder` takes the press) -->
					{#each TURNS as turn (turn)}
						{@const paths = turnArrowPaths(turn)}
						<g class="turn" data-testid="waterfall-turn-{turn > 0 ? 'clockwise' : 'counterclockwise'}"><path class="band" d={paths.band} /><path class="head" d={paths.head} /></g>
					{/each}
				{/if}
			</svg>
		<div class="stats num" aria-live="off">
			{#if view.page}<span data-testid="waterfall-page">Page {view.page.number} of {view.page.count}, {counted(view.page.records, 'record')}</span>{/if}
			{#if view.stations && !view.surface}<span>{formatCount(stationCount)} stations</span>{/if}
			<span>{counted(recordCount, 'record')}</span>
			<span>{counted(pointCount, 'point')}</span>
		</div>
		</div>
	</div>
	</div>
	<!-- under the stage and not over it: several names wrap, and would lie on the axes -->
	{#if markKinds.length || toneRoles.length}
		<ul class="key" aria-label="Key" data-testid="waterfall-key">
			{#each toneRoles as role (role)}
				<li><span class="line {role}" style:border-color="var({ROLE_STYLES[role].colorVar})"></span>{role === 'reference' ? 'Reference' : role === 'tolerance' ? 'Alarm limits, dashed' : role === 'abort' ? 'Abort limits, dotted' : role}</li>
			{/each}
			<!-- the limits the zones start at, which the view sends only as the zones' edges -->
			{#if view.zones?.some((z) => z.kind === 'warning') && !toneRoles.includes('tolerance')}
				<li><span class="line tolerance" style:border-color={ZONE_COLORS.warning}></span>Alarm limits, dashed</li>
			{/if}
			{#if view.zones?.some((z) => z.kind !== 'warning') && !toneRoles.includes('abort')}
				<li><span class="line abort" style:border-color={ZONE_COLORS.over}></span>Abort limits, dotted</li>
			{/if}
			{#each markKinds as kind (kind)}
				<li><span class="swatch" style:background={markColor(kind)} style:opacity={Math.max(0.45, MARKS[kind].opacity)}></span>{MARKS[kind].label}</li>
			{/each}
		</ul>
	{/if}
</div>

<style>
	.marked {
		pointer-events: auto;
		min-width: 0;
		max-width: 62%;
		margin: 0 0 0 auto;
		max-height: 180px;
		overflow: auto;
		padding: 4px 8px;
		font-size: var(--text-xs, 11px);
		color: var(--text-2);
		background: var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-sm);
	}
	.marked ul {
		margin: 4px 0 0;
		padding: 0;
		list-style: none;
	}
	.copyimg {
		flex: none;
		font-size: var(--text-2xs, 11px);
	}

	.waterfall {
		position: relative;
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 320px;
		background:
			radial-gradient(ellipse at 50% 35%, var(--bg-3), transparent 70%),
			var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
		overflow: hidden;
	}

	.stage {
		position: relative;
		flex: 1 1 0;
		min-height: 0;
	}

	.waterfall:focus-visible {
		outline-offset: -2px;
	}

	.canvas,
	.overlay {
		position: absolute;
		inset: 0;
	}

	.canvas :global(canvas) {
		display: block;
		touch-action: none;
	}

	.overlay {
		pointer-events: none;
		overflow: hidden;
	}

	.tick,
	.title {
		position: absolute;
		left: 0;
		top: 0;
		white-space: nowrap;
		font-size: var(--text-2xs);
		color: var(--text-2);
		text-shadow:
			0 0 3px var(--bg-plot),
			0 0 2px var(--bg-plot);
		will-change: transform;
	}

	.tick.x {
		translate: -50% 2px;
	}

	/* at the low end of the abscissa, as the record names are: a level ends at its point */
	.tick.z {
		translate: calc(-100% - 4px) -50%;
	}

	.title.level {
		translate: -50% -100%;
	}

	.corner {
		display: flex;
		flex-direction: column;
		align-items: flex-end;
		gap: 2px;
	}

	.triad .turn .band {
		fill: none;
		stroke: var(--text-2);
		stroke-width: 1.6;
	}

	.triad .turn .head {
		fill: var(--text-2);
	}

	.triad text {
		font-family: var(--font-mono);
		font-size: 6.5px;
		font-weight: 600;
		text-anchor: middle;
	}

	.tick.region {
		translate: -50% -100%;
		color: var(--blue-1);
	}

	.tick.rec {
		translate: 4px -50%;
		color: var(--text-3);
	}

	/* at the low end of the abscissa a label ends at its point, clear of the stage */
	.tick.rec.low {
		translate: calc(-100% - 4px) -50%;
	}

	.title {
		translate: -50% 0;
		color: var(--text-1);
		font-size: var(--text-xs);
	}

	.top,
	.bottom {
		position: absolute;
		left: var(--sp-2);
		right: var(--sp-3);
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: var(--sp-2) var(--sp-4);
		pointer-events: none;
	}

	.top {
		top: var(--sp-2);
		align-items: flex-start;
	}

	.bottom {
		bottom: var(--sp-2);
		left: var(--sp-3);
		align-items: flex-end;
	}

	.toolbar {
		pointer-events: auto;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
		padding: 4px;
		background: color-mix(in srgb, var(--bg-1) 88%, transparent);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
		backdrop-filter: blur(6px);
	}

	.seg {
		display: inline-flex;
		flex-wrap: wrap;
		max-width: 100%;
		align-items: center;
		padding: 2px;
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.seg .lbl {
		padding: 0 var(--sp-2) 0 var(--sp-1);
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.seg button {
		height: 20px;
		padding: 0 var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
		background: transparent;
		border: 0;
		border-radius: 4px;
	}

	.seg button.on {
		color: var(--text-1);
		background: var(--bg-4);
		box-shadow: inset 0 0 0 1px var(--line-3);
	}

	.note {
		margin-top: 4px;
		padding: 2px 6px;
		font-size: var(--text-xs);
		color: var(--text-3);
		/* it lies over the scene, as the toolbar does, so it is read on the same backing */
		background: color-mix(in srgb, var(--bg-1) 88%, transparent);
		border-radius: var(--radius-md);
	}

	.legend {
		width: 200px;
		padding-bottom: 2px;
	}

	.ltitle {
		margin-bottom: 4px;
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.bar {
		height: 9px;
		border-radius: 2px;
		box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.25);
	}

	.ticks {
		display: flex;
		justify-content: space-between;
		margin-top: 3px;
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.key {
		display: flex;
		flex-wrap: wrap;
		gap: 2px var(--sp-3);
		margin: 0;
		padding: var(--sp-2) var(--sp-3);
		border-top: 1px solid var(--line-1);
		list-style: none;
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.key li {
		display: inline-flex;
		align-items: center;
		gap: 5px;
	}

	.key .line {
		width: 18px;
		border-top: 2px solid;
	}

	.key .line.tolerance {
		border-top-style: dashed;
	}

	.key .line.abort {
		border-top-style: dotted;
	}

	.key .swatch {
		width: 10px;
		height: 10px;
		border-radius: 2px;
	}

	.stats {
		display: flex;
		gap: var(--sp-3);
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	.marker {
		position: absolute;
		top: -4px;
		left: -4px;
		width: 8px;
		height: 8px;
		border: 1.5px solid var(--text-1);
		border-radius: 50%;
		pointer-events: none;
	}

	.readout {
		position: absolute;
		top: 0;
		left: 0;
		display: flex;
		flex-direction: column;
		gap: 1px;
		padding: 4px 6px;
		font-size: var(--text-2xs);
		color: var(--text-1);
		white-space: nowrap;
		background: color-mix(in srgb, var(--bg-1) 90%, transparent);
		border: 1px solid var(--line-2);
		border-radius: 4px;
		pointer-events: none;
	}

	.rname {
		color: var(--text-2);
	}

	.failure {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		padding: var(--sp-6);
		color: var(--text-2);
		text-align: center;
	}

	/* how many frames a drag would leave, or where a kept span stands, said over the stage while it is dragged */
	.dragcount {
		position: absolute;
		top: 52px;
		left: 50%;
		translate: -50% 0;
		padding: 2px 8px;
		font-size: var(--text-xs);
		white-space: nowrap;
		color: var(--text-1);
		background: color-mix(in srgb, var(--bg-1) 90%, transparent);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm, 4px);
		pointer-events: none;
	}
</style>
