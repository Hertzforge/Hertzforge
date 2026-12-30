<script lang="ts">
	/**
	 * The Specify workspace, in Analysis's three columns: the service life with its events and their
	 * sources, the seven stages of the event's derivation with the form of the operation chosen at
	 * the current one, and the reading: what is selected or was just run, the record so far, and what
	 * the life will issue. The service says where the derivation stands and what each stage offers
	 * (`project.derivation_stages`). Every state and tag is a word, never a color alone.
	 */
	import About from '$lib/forms/About.svelte';
	import { asSentence, opened } from '$lib/forms/told';
	import { onDestroy, tick, untrack } from 'svelte';
	import { SvelteSet } from 'svelte/reactivity';
	import { isMac } from '$lib/platform';
	import type { AppState } from '$lib/app/state.svelte';
	import { HAND_CHOOSERS } from '$lib/app/stepByHand';
	import ImportNotes from '$lib/project/ImportNotes.svelte';
	import ImportQuestion from '$lib/project/ImportQuestion.svelte';
	import { asksNothing, bringsUp, broughtSaid, byKind, clears, comparisonLacks, didSaid, grouped, staleOf, whatOf, type Chosen, type Finding, type Step, type Accepted, type Answer, type SheetLine } from '$lib/app/specifyStages';
	import { clockSaid, emptySaid, momentSaid, plainly, newestFirst, timeSaid, timesSaid } from '$lib/app/specifyForm';
	import { MODULE_TITLES } from '$lib/acquire/setupFiles/setupFile';
	import TestLinks from '$lib/project/TestLinks.svelte';
	import { clipped } from '$lib/forms/clipped';
	import ParamForm from '$lib/forms/ParamForm.svelte';
	import type { LifeEvent, ReadingView, View } from '$lib/protocol/types';
	import Icon from '$lib/shell/Icon.svelte';
	import PaneGuard from '$lib/shell/PaneGuard.svelte';
	import { CLASS_PATTERNS, markWords } from '$lib/viz/apartLook';
	import { withoutTwice } from '$lib/viz/pairs';
	import SpecMatrix from '$lib/viz/SpecMatrix.svelte';
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';
	import { unitsSaid } from '$lib/app/unitNames';
	import { afterRun, homeOf } from './focusHome';
	import { shownForms } from './readingLayout';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const s = $derived(app.specify);
	/** The derivation shown, in the words of its chooser, and whether the chooser's edge cuts them off. */
	/** The revision an open derivation is working on, where it follows one that was issued. */
	const inWork = $derived(s.toIssue.length === 1 && s.toIssue[0].revision && s.toIssue[0].revision !== 'A' ? s.toIssue[0] : null);
	const recordShown = $derived(s.record ? (inWork ? `${s.record.name.replace(/(?: Revision [A-Z]+)? Derivation(?: \(\d+\))?$/, '')}, revision ${inWork.revision} in work` : `${s.record.name}, ${s.recordSaid(s.record.name) ?? 'open'}`) : '');
	let recordCut = $state(false);
	let environmentCut = $state(false);
	const a = $derived(app.analyze);

	const KINDS: Record<LifeEvent['kind'] | 'sine', string> = { sine: 'swept sine', random: 'random', random_and_tones: 'random + tones', shock: 'shock', replication: 'replication' };
	const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

	// where the derivation stands is asked again when the project changes or another event is picked
	$effect(() => {
		void app.project.summary;
		void app.catalog;
		void s.environment?.name;
		void s.event?.name;
		void s.record?.name;
		untrack(() => void s.refresh());
	});
	// a cleanup reads no prop
	const held = untrack(() => app.specify);
	onDestroy(() => held.leave());

	/** The entry of the environments that makes one: no object has a line break in its name. */
	const NEW_ENVIRONMENT = '\nnew';
	function pickEnvironment(list: HTMLSelectElement) {
		if (list.value !== NEW_ENVIRONMENT) return s.pickEnvironment(list.value);
		// the list stays on the environment on show until the new one is made
		list.value = s.environment?.name ?? '';
		s.openAtSources('project.new_environment');
	}

	/** What a person titled the environment, where the service lists it. */
	const title = $derived(s.environment?.title ?? '');
	const sources = $derived(s.events.reduce((n, e) => n + e.sources.length, 0));
	const stage = $derived(s.stages[s.stage] ?? null);
	const selected = $derived(app.project.selection.objects);
	/** The object selected as a matrix of its channels, in place of the stack of curves Analysis draws. */
	const matrix = $derived(selected.length === 1 && s.matrix?.name === selected[0] ? s.matrix.held : null);
	/** Curves Analysis stands in depth are drawn flat here, where a pattern tells each apart. */
	const drawnFlat = $derived(!!s.flat && !!a.shown?.views.some((v) => v.view === 'waterfall'));
	/** How reading it stands, where the object selected is one. */
	const matrixRead = $derived(selected.length === 1 && s.matrixRead?.name === selected[0] ? s.matrixRead.state : null);
	const selectedViews = $derived(a.shown ? (drawnFlat ? s.flat! : shownForms(a.shown.views, a.prefs.flat)).filter((v) => !(matrix || matrixRead === 'reading') || v.view === 'table' || v.view === 'reading') : []);
	$effect(() => {
		void app.project.summary;
		void app.project.selection;
		void app.units;
		untrack(() => void s.readSelected());
	});

	// what was just run or picked is drawn at the top of the reading: it is brought into sight, and said
	let reading = $state<HTMLElement | null>(null);
	let said = $state('');
	async function bring(testid: string, words: string) {
		said = words;
		await tick();
		// the column alone is scrolled: `scrollIntoView` would move the whole window with it
		const panel = reading?.querySelector<HTMLElement>(`[data-testid="${testid}"]`);
		if (reading && panel) reading.scrollTop = Math.max(0, panel.offsetTop - 16);
	}
	$effect(() => {
		if (s.flow) void bring('flow', s.flow.preview ? 'What Run All Stages would do is shown.' : 'What Run All Stages did is shown.');
	});
	$effect(() => {
		if (s.result) void bring('specify-result', `${s.result.title}: its result is shown.`);
	});
	// a list of counts is of the choices in the form: another choice asks for it again
	$effect(() => {
		if (s.listOld?.asks && !s.running) untrack(() => void s.listAgain());
	});
	// a selection is brought into sight once, not again each time the project under it changes
	let brought = '';
	$effect(() => {
		const key = selected.length && !s.selectionAway ? JSON.stringify([selected, app.project.selection.records]) : '';
		if (key === brought || (key && !a.shown?.title)) return;
		brought = key;
		if (key) void bring('specify-views', `${a.shown!.title} is shown.`);
	});

	// another form is read from its top, not from where the last one was scrolled to
	$effect(() => {
		void [s.opId, s.stage];
		// under the stages, where they are left alone: the form keeps its place, and a stage pressed stays in sight
		if (form && !untrack(() => (s.again && !s.inUse) || low)) form.scrollTop = 0;
	});
	// a step opened to do again shows from the words that say so, however far the form was scrolled
	$effect(() => {
		if (!s.again || s.inUse) return;
		void tick().then(() => {
			const note = form?.querySelector<HTMLElement>('[data-testid="again"]');
			if (form && note) form.scrollTop += note.getBoundingClientRect().top - form.getBoundingClientRect().top - 8;
		});
	});
	let form = $state<HTMLElement | null>(null);
	let tall = $state(900);
	/** A low window: the stages scroll away with the form under them, which then has the whole column. */
	const low = $derived(tall < 760);

	/** The stages are one stop of the Tab key: the arrow keys go from one to the next, and Enter opens it. */
	let stageAt = $state<number | null>(null);
	function onStageKey(e: KeyboardEvent, i: number) {
		const last = s.stages.length - 1;
		const to = { ArrowDown: Math.min(last, i + 1), ArrowUp: Math.max(0, i - 1), Home: 0, End: last }[e.key];
		if (to === undefined) return;
		e.preventDefault();
		(e.currentTarget as HTMLElement).closest('ol')?.querySelectorAll('button')[to]?.focus();
	}
	/** A step's row in the record brought into sight, and the focus put on it, so that where it went is seen. */
	async function showStep(number: string) {
		await tick();
		const row = reading?.querySelector<HTMLElement>(`[data-step="${number}"]`);
		if (!reading || !row) return;
		reading.scrollTop += row.getBoundingClientRect().top - reading.getBoundingClientRect().top - 48;
		row.focus({ preventScroll: true });
	}
	/** The stale steps of a stage, by number. */
	const staleAt = (stage: string) => s.steps.filter((step) => step.stage === stage && s.stale.has(step.number)).map((step) => step.number);
	/** Where a stage stands, in words: what is stale in it, and what blocks the issue. */
	const stands = (stale: string[], blocks: number, state: string) => [stale.length ? `${stale.length > 1 ? 'Steps' : 'Step'} ${stale.join(', ')} stale` : '', blocks > stale.length ? `blocked by ${blocks}` : ''].filter(Boolean).join(', ').replace(/^b/, 'B') || state;
	/** How many open findings of a stage block an issue. */
	const blocking = (stage: string) => s.allFindings.filter((f) => f.stage === stage && f.matters === 'Blocks issue').length;
	const sentence = asSentence;
	/** How a revision differs from the one before, in the service's words. */
	const against = (change: { before: string; words: string }) => `Against revision ${change.before}: ${sentence(change.words)}`;
	/** A finding's words without the digest that ends its name, which tells two alike apart and is no reading. */
	const words = (name: string) => sentence(name.replace(/ (\([0-9a-f]{8}\)|\[[0-9a-f]{8}\])$/, ''));
	/** The findings accepted: those whose acceptance stands, and those nobody's does. */
	const accepted = $derived({ stand: s.accepted.filter((each) => each.people.some((one) => !one.void)), void: s.accepted.filter((each) => each.people.every((one) => one.void)) });
	const ACCEPTS = 'Accept changes no data: the finding is recorded as known, with your name and reason, and stops nothing more.';
	const LEAVES = 'Leave changes no data: the record is used as it was measured, and the finding is settled as looked at.';
	/** Why Accept is not on a finding: nobody can, or it is not offered because another press settles it. */
	const notAccepted = (each: Finding) => `${/^(accept is )?not offered\b/i.test(each.whyNot) ? '' : 'Nobody can accept this. '}${sentence(each.whyNot)}`;
	/** What a finding would do, unless its own words say it. */
	const whatItDoes = (each: Finding) => (each.effect && !each.said.toLowerCase().includes(each.effect.toLowerCase().replace(/[.!?]$/, '')) ? each.effect : '');

	// who is at the station signs what is done here, unless another name is typed
	$effect(() => {
		void app.person.name;
		untrack(() => s.signAs());
	});

	/** The channels of what the form reads, for the fields that name one, and the steps of the revision a next one follows. */
	$effect(() => {
		void [s.opId, s.picked, s.values.source, s.values.data, s.values.limit, s.values.specification, s.values.function, app.project.summary];
		untrack(() => void s.readRecords());
		untrack(() => void s.readEvents());
	});
	/** What the earlier steps hold for the form on show, in the units on show. */
	$effect(() => {
		void [s.opId, s.again, s.picked, s.values.source, s.values.data, s.values.limit, s.values.specification, s.values.afresh, s.record?.name, app.project.summary, app.units];
		untrack(() => void s.readKept());
	});
	$effect(() => {
		void s.values.revises;
		untrack(() => void s.readFollowed());
	});

	/** Those of the findings that ask nothing of anyone: the issue does not count them as open. */
	const blocksAmong = $derived(s.allFindings.filter((f) => f.matters === 'Blocks issue').length);
	const notesAmong = $derived(s.allFindings.filter((f) => f.matters === 'Note').length);
	/** The groups of the list of findings: the stage on show first, and at the issue what blocks it before all. */
	const groups = $derived.by(() => {
		const at = (name: string) => s.allFindings.filter((f) => f.stage === name);
		const blocks = atIssue ? s.allFindings.filter((f) => f.matters === 'Blocks issue') : [];
		const here = at(stage?.name ?? '').filter((f) => !blocks.includes(f));
		// by the findings too, so that one of a stage not listed is still shown
		const rest = [...new Set([...s.stages.map((each) => each.name), ...s.allFindings.map((f) => f.stage)])].filter((name) => name !== stage?.name).map((name) => ({ heading: name || 'Of the derivation', findings: at(name).filter((f) => !blocks.includes(f)) }));
		return [{ heading: 'What blocks the issue', findings: blocks }, { heading: `${stage?.name}, the stage on show`, findings: here }, ...rest].filter((each) => each.findings.length);
	});
	/** The list of findings brought into sight, and the focus put on its heading. */
	async function showFindings() {
		await tick();
		const list = reading?.querySelector<HTMLElement>('[data-testid="findings"]');
		if (!reading || !list) return;
		reading.scrollTop += list.getBoundingClientRect().top - reading.getBoundingClientRect().top - 8;
		list.querySelector<HTMLElement>('h3')?.focus({ preventScroll: true });
	}
	/** The kinds of finding a person has open, which stay open as their members are settled one by one. */
	const openKinds = new SvelteSet<string>();
	const keepOpen = (kind: string, open: boolean) => void (open ? openKinds.add(kind) : openKinds.delete(kind));
	/** What of a finding is in view to take the focus: its row, or the kind it is folded in. */
	const inView = (row: HTMLElement | undefined) => row?.closest('details:not([open])')?.querySelector<HTMLElement>('summary') ?? row;
	/** A finding's row, by the finding. */
	const rowOf = (id: string) => [...(reading?.querySelectorAll<HTMLElement>('[data-finding]') ?? [])].find((row) => row.dataset.finding === id);
	/** Open the words of an acceptance in sight, with the focus on the first that is not filled. */
	function inSight(form: HTMLElement) {
		if (!reading) return;
		const past = form.getBoundingClientRect().bottom - reading.getBoundingClientRect().bottom;
		if (past > 0) reading.scrollTop += past + 12;
	}
	// what the record will say is written under the fields as they are filled, and pushes the button down
	$effect(() => {
		void [s.by, s.why, s.every];
		if (s.accepting) void tick().then(() => { const form = reading?.querySelector<HTMLElement>('form.accept'); if (form) inSight(form); });
	});
	async function openAccept(each: Finding, action = '', answer: Answer | null = null, every = false) {
		if (answer) s.startAnswer(each, answer);
		else if (action) await s.applyAction(each, action);
		else s.startAccept(each, '', every);
		await tick();
		if (action === 'name_another_pair') return toPair();
		const words = rowOf(each.id)?.querySelector<HTMLElement>('form');
		if (!words || !reading) return void (action && afterSettling(each));
		inSight(words);
		[...words.querySelectorAll<HTMLInputElement>('input.field')].find((field) => !field.value)?.focus({ preventScroll: true });
	}
	/** To the field of the form that names two channels with one signal, a row of it open to type in. */
	async function toPair() {
		const field = form?.querySelector<HTMLElement>('[data-testid="param-shared"]');
		if (!field) return toForm();
		if (!field.querySelector('input')) field.querySelector<HTMLElement>('[data-testid="param-shared-add"]')?.click();
		await tick();
		field.querySelector<HTMLElement>('input')?.focus();
	}
	async function closeAccept(each: Finding) {
		s.startAccept(null);
		await tick();
		rowOf(each.id)?.querySelector<HTMLElement>('[data-testid="finding-accept"]')?.focus({ preventScroll: true });
	}
	/** Where in the list a finding stood that was just settled: the one now there takes the focus once the list is read again. */
	let settledAt = $state<number | null>(null);
	function afterSettling(each: Finding) {
		const rows = groups.flatMap((group) => group.findings);
		settledAt = Math.max(0, rows.findIndex((f) => f.id === each.id));
	}
	async function acceptNow(each: Finding) {
		const rows = groups.flatMap((group) => group.findings);
		const at = Math.max(0, rows.findIndex((f) => f.id === each.id));
		if (await s.accept()) settledAt = at;
		else {
			await tick();
			[...(rowOf(each.id)?.querySelectorAll<HTMLInputElement>('form input.field') ?? [])].find((field) => !field.value.trim())?.focus({ preventScroll: true });
		}
	}
	$effect(() => {
		if (settledAt === null || s.settling) return;
		const at = settledAt;
		settledAt = null;
		void tick().then(() => {
			// a press elsewhere meanwhile keeps the focus it took
			if (document.activeElement && document.activeElement !== document.body) return;
			const rows = [...(reading?.querySelectorAll<HTMLElement>('[data-finding]') ?? [])];
			(inView(rows[Math.min(at, rows.length - 1)]) ?? reading?.querySelector<HTMLElement>('[data-testid="findings-done"]') ?? form?.querySelector<HTMLElement>('[data-testid="form-title"]'))?.focus({ preventScroll: true });
		});
	});

	let foot = $state<HTMLElement | null>(null);
	/** A form was run: where it closes once the stages are read again, the button pressed goes with it, and the next form or what it answered takes the focus. */
	let homing = $state<'' | 'form' | 'result'>('');
	$effect(() => {
		if (!homing || s.settling) return;
		const to = homing;
		homing = '';
		void tick().then(() => (to === 'form' ? focusForm() : focusTitle('specify-result')));
	});
	const lost = () => !document.activeElement || document.activeElement === document.body || !document.activeElement.isConnected;
	const formTitle = () => form?.querySelector<HTMLElement>('[data-testid="form-title"]') ?? null;
	/** The focus on the first field of the form, unless a press elsewhere has it. */
	function focusForm() {
		if (lost()) (form?.querySelector<HTMLElement>('.param :is(input, select, textarea, button)') ?? formTitle())?.focus();
	}
	/** The button that started what runs, and whether it is to have the focus back once that has ended. */
	let started: HTMLElement | null = null;
	let back = $state(false);
	function goBack(from: HTMLElement | null = started) {
		started = from;
		back = true;
	}
	$effect(() => {
		if (!back || s.settling || s.suggesting) return;
		back = false;
		void tick().then(() => lost() && homeOf(started, formTitle())?.focus({ preventScroll: true }));
	});
	/** The button pressed, as what it runs begins. */
	const begin = (e: { currentTarget: EventTarget | null }) => (started = e.currentTarget as HTMLElement);
	/** Work out what the data suggests: its button keeps the focus, and has it back from what is pressed of the answer. */
	const suggestButton = () => foot?.querySelector<HTMLElement>('[data-testid="specify-suggest"]') ?? null;
	function runAll(e: MouseEvent, preview = false) {
		if (s.running) return;
		begin(e);
		void s.runAll(preview);
		goBack();
	}
	/** A panel of the reading closed: its button is gone, and the reading has the focus. */
	async function closed(close: () => void) {
		close();
		await tick();
		if (lost()) reading?.focus({ preventScroll: true });
	}

	/** Whether what stands over the buttons is unfolded: folded where the window leaves the form little room, until a person says. */
	let unfolded = $state(typeof innerHeight === 'number' && innerHeight > 1000);
	/** The question over the buttons answered with no: the form stays as it is, with the focus back on Apply. */
	function leaveAsk() {
		s.runError = null;
		goBack(foot?.querySelector<HTMLElement>('[data-testid="specify-apply"]') ?? null);
	}
	/** Run or preview the form, and leave the focus where the person goes on from. */
	async function runForm(preview = false) {
		if (!s.running && !s.suggesting) started = foot?.querySelector<HTMLElement>(`[data-testid="specify-${preview ? 'preview' : 'apply'}"]`) ?? null;
		await s.run(preview);
		await tick();
		homing = s.stopped || s.runError ? '' : afterRun({ stage: s.stage, open: !!s.event, preview });
		// asked whether to go on: each answer is a press away by keys, and a second Enter on Apply leaves it as it is
		const asked = s.asksVoid || s.replacing ? foot?.parentElement?.querySelector<HTMLElement>('[data-testid="specify-error"] .acts .ghost') : null;
		if (asked) return asked.focus({ preventScroll: true });
		const wrong = (s.stopped || s.refusedAt) && (form?.querySelector<HTMLElement>('.param.invalid :is(input, select, textarea, button)') ?? form?.querySelector<HTMLElement>('[aria-invalid="true"], [data-testid="issue-knowing"]'));
		// what is named under the form stands clear of those words
		const whole = wrong ? wrong.closest<HTMLElement>('.param') : null;
		// a field with a long comparison under it is found by its control, not by its middle
		if (wrong) (wrong.focus({ preventScroll: true }), (whole && whole.offsetHeight < 260 ? whole : wrong).scrollIntoView?.({ block: 'center' }));
		else if (s.runError && s.readsSeveral && !s.picked.length) form?.querySelector<HTMLElement>('[data-testid="reads"] input')?.focus();
		// what was cancelled gives the focus back to its button
		else if (!back && !homing && lost()) (form?.querySelector<HTMLElement>('[data-testid="form-title"]') ?? foot?.querySelector<HTMLElement>('button'))?.focus({ preventScroll: true });
	}
	/** A button that opened a form is gone with what it stood in: the form's title takes the focus, with the first fields in sight under it. */
	async function toForm(field = '') {
		await tick();
		const at = field && form?.querySelector<HTMLElement>(`[data-param="${field}"] :is(input, select, textarea, [role="radio"])`);
		if (at) return at.scrollIntoView({ block: 'center' }), at.focus({ preventScroll: true });
		const title = formTitle();
		title?.focus({ preventScroll: true });
		title?.scrollIntoView({ block: 'start' });
	}
	/** Open the form of `op` from a button that stands elsewhere, and go to it. */
	function openForm(op: string, field = '') {
		s.openAtSources(op);
		void toForm(field);
	}
	/** Open the operation picked in the list. In a low window the list goes to the top of the column, so that the first fields are in sight under it. */
	async function chosen(list: HTMLSelectElement) {
		s.openOp(list.value);
		await tick();
		if (low) list.closest('label')?.scrollIntoView?.({ block: 'start' });
	}
	/** The tests one can be sent to, opened under its buttons and brought into view, or folded again. */
	async function openTests(object: string, button: HTMLElement) {
		testsOf = testsOf === object ? null : object;
		await tick();
		if (testsOf) button.closest('p')?.nextElementSibling?.scrollIntoView({ block: 'nearest' });
	}
	/** To the derivation a finding is of, and once it is read to the first thing open in it. */
	async function toDerivation(name: string) {
		s.openDerivation(name);
		await tick();
		settledAt = 0;
	}
	/** The notes of a result past the first few, which are folded: twenty of one limit push the rest of the page out of sight. */
	const FEW_NOTES = 5;
	const many = (view: View): view is ReadingView => view.view === 'reading' && view.title === 'Notes' && view.rows.length > FEW_NOTES + 2;
	const fewOf = (view: View): View => (many(view) ? { ...view, rows: counted(view).slice(0, FEW_NOTES) } : view);
	/** The notes, each with how many there are of its kind, for a part of them to say it is a part. */
	const counted = (view: ReadingView) => view.rows.map((row) => ({ ...row, of: view.rows.filter((each) => each.label === row.label && each.status === row.status).length }));
	/** The verdict of a result before what it is drawn from. */
	const verdictFirst = (views: View[]) => [...views.filter((v) => v.view === 'reading'), ...views.filter((v) => v.view !== 'reading')];
	/** A report selected has its own screen, and nothing of it is drawn here. */
	let pickedAt = $state('');
	const where = $derived(JSON.stringify([s.environment?.name, s.event?.name, s.record?.name, s.stage]));
	$effect(() => {
		void app.project.selection;
		pickedAt = untrack(() => where);
	});
	const aReport = $derived(selected.length === 1 && !!app.project.summary?.objects.some((o) => o.name === selected[0] && o.kind === 'report'));
	/** It is said where it was picked, and not at another derivation or stage. */
	const reportPicked = $derived(aReport && pickedAt === where ? selected[0] : null);

	/** The project has changed since the stages were read: what they said may no longer hold. */
	const rereading = $derived(s.settling && !s.running);
	/** The revisions issued from the event on show. */
	/** The objects issued as a revision, of every event. */
	const issuedObjects = $derived(s.planned.flatMap((each) => each.issued.map((one) => one.object)));
	/** What a step made, in the words its row of the record has; '' where it made nothing. */
	const madeSaid = (step: Step) => (step.made ? ` ${didSaid(step, issuedObjects).verb} ${step.made}` : '');
	/** What becomes of what a step made when the step is taken out: what was issued stays, and so does what another step made as well. */
	function removal(step: Step): string {
		if (!step.makes.length) return step.made ? ` ${step.made} leaves the project, and what rests on it is stale.` : '';
		const issued = new Set(s.planned.flatMap((each) => each.issued.map((one) => one.object)));
		const twice = (name: string) => s.steps.some((each) => each.number !== step.number && each.makes.includes(name));
		const goes = step.makes.filter((name) => !issued.has(name) && !twice(name));
		const verb = (names: string[], word: string) => `${names.join(' and ')} ${word}${names.length === 1 ? 's' : ''}`;
		const [kept, shared] = [step.makes.filter((name) => issued.has(name)), step.makes.filter((name) => !issued.has(name) && twice(name))];
		const stays = [kept.length ? ` ${verb(kept, 'stay')}: ${kept.length === 1 ? 'it was' : 'they were'} issued.` : '', shared.length ? ` ${verb(shared, 'stay')}: another step made ${shared.length === 1 ? 'it' : 'them'} too.` : ''].join('');
		return `${goes.length ? ` ${goes.join(' and ')} ${goes.length === 1 ? 'leaves' : 'leave'} the project, and what rests on ${goes.length === 1 ? 'it' : 'them'} is stale.` : ''}${stays}${stays && !goes.length ? ' What rests on it is stale.' : ''}`;
	}
	const issuedHere = $derived(s.planned.find((each) => each.event === s.event?.name)?.issued ?? []);
	const atIssue = $derived(!!stage?.operations.includes('project.issue_derivation'));

	/** The words of who chose a step's values, each once, people first. */
	function choosers(step: Step): Chosen['by'][] {
		return (['PERSON', 'APPROVED', 'AGENT', 'DEFAULT'] as const).filter((by) => step.chosen.some((c) => c.by === by));
	}

	/** Whether a key pressed there is typing, where Undo is the field's own. */
	const typing = (at: EventTarget | null) => at instanceof HTMLElement && (at.isContentEditable || at.tagName === 'TEXTAREA' || (at instanceof HTMLInputElement && !['checkbox', 'radio', 'button', 'range'].includes(at.type)));
	/** Undo, bring up to date or take out a step, and leave the focus on what it answered. */
	async function press(act: Promise<boolean>) {
		started = document.activeElement as HTMLElement | null;
		if (!(await act)) return goBack();
		await tick();
		focusTitle('specify-result');
	}
	/** The focus on the heading of a panel of the reading, unless a press elsewhere has it. */
	function focusTitle(testid: string) {
		if (!lost()) return;
		reading?.querySelector<HTMLElement>(`[data-testid="${testid}"] h3`)?.focus({ preventScroll: true });
	}
	async function openWithdraw(finding: string) {
		s.startWithdraw(finding);
		await tick();
		const words = reading?.querySelector<HTMLElement>('[data-testid="withdraw-form"]');
		if (words) inSight(words);
		words?.querySelector<HTMLInputElement>('input')?.focus({ preventScroll: true });
	}
	// what the sheet lists is read where it is signed, again after each change of the project
	$effect(() => {
		if (atIssue && s.record && !s.settling) void s.readLines();
	});
	async function openLine(form: string) {
		s.openLine(form);
		await tick();
		const open = reading?.querySelector<HTMLElement>('[data-testid="line-form"]');
		if (open) inSight(open);
		open?.querySelector<HTMLElement>('input, textarea')?.focus({ preventScroll: true });
	}
	async function closeLine() {
		s.openLine(null);
		await tick();
		reading?.querySelector<HTMLElement>('[data-testid="line-add"]')?.focus({ preventScroll: true });
	}
	async function settleLine() {
		if (await s.settleLine()) void closeLine();
	}
	async function closeWithdraw(i: number) {
		s.startWithdraw(null);
		await tick();
		reading?.querySelectorAll<HTMLElement>('[data-testid="withdraw"]')[i]?.focus({ preventScroll: true });
	}
	async function withdrawNow() {
		if (await s.withdraw()) {
			await tick();
			focusTitle('specify-result');
		} else {
			await tick();
			const missing = !s.by.trim() ? '[data-testid="withdraw-by"]' : !s.withdrawsOf ? '[data-testid="withdraw-whose"] input' : '';
			if (missing) reading?.querySelector<HTMLElement>(missing)?.focus({ preventScroll: true });
		}
	}
	async function askRemove(number: string | null) {
		const was = s.removing;
		s.removing = number;
		s.notDone = null;
		await tick();
		const ask = reading?.querySelector<HTMLElement>('[data-testid="remove-ask"]');
		if (ask) inSight(ask);
		reading?.querySelector<HTMLElement>(number === null ? `[data-testid="step-remove-${was}"]` : '[data-testid="remove-step"]')?.focus({ preventScroll: true });
	}

	function onKey(e: KeyboardEvent) {
		if (e.key.toLowerCase() === 'z' && (e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && !typing(e.target) && !document.querySelector('dialog[open], [aria-modal="true"]')) {
			if (!s.canUndo) return;
			e.preventDefault();
			void press(s.undoLast());
		}
		if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
			e.preventDefault();
			void runForm();
		}
	}

	/** What the sources ticked are to the form: one form for every matrix ticked, where it reads matrices one by one. */
	const legend = $derived(s.readsMatrices && !s.readsHistories ? 'Matrices read, all by this one form' : 'Sources read');
	/** The issued specification whose tests are listed. */
	let testsOf = $state<string | null>(null);

	/** What stands where the steps and the plan go until they are read: there may be some. */
	const unread = $derived(!s.event || (s.stages.length && !(s.settling && !s.running && !s.steps.length)) ? null : s.stagesError ? 'could not be read' : 'being read');
</script>

<svelte:window onkeydown={onKey} bind:innerHeight={tall} />

{#snippet tag(source: LifeEvent['sources'][number])}
	<span class="tag of-{source.class}" data-testid="source-class">{(source.tag ?? source.class).toUpperCase()}<svg width="35" height="6" aria-hidden="true"><line x1="0" x2="35" y1="3" y2="3" stroke-dasharray={CLASS_PATTERNS[source.class].dash.join(' ') || undefined} /></svg></span>
	{#if source.label === 'SIM'}<span class="tag sim" data-testid="source-sim" title="Simulated data, not hardware">SIM</span>{:else if !source.label}<span class="unstated" data-testid="source-unstated" title="Whether it was measured or simulated is not stated">origin not stated</span>{/if}
{/snippet}

{#snippet finding(each: Finding)}
	{@const step = s.stepOf(each)}
	{@const field = s.fieldOf(each)}
	{@const stale = staleOf(each)}
	<li class="finding" data-testid="finding" data-finding={each.id} tabindex="-1">
		<span class="chip" class:blocks={each.matters === 'Blocks issue'} data-testid="finding-matters">{each.matters}</span>
		<span title={each.finding}>{words(each.said)}</span> {whatItDoes(each)}
		{#if s.openRecord}<p><span class="does">What clears it:</span> {sentence(clears(each, s.takesAccept(each)))}</p>{/if}
		{#if stale}
			<ul class="steps" data-testid="stale-steps">
				{#each [stale.step, ...new Set(stale.rests.map((one) => one.by).filter(Boolean))] as number, i (i)}
					{@const one = s.steps.find((o) => o.number === number)}
					<li><button class="link" onclick={() => showStep(number)}>Step {number}</button>{#if one}, {one.stage}: {one.done}{madeSaid(one)}{/if}{i ? '. This replaced what it rests on' : ' (stale)'}</li>
				{/each}
			</ul>
		{:else if each.steps.length > 1}
			<ul class="steps" data-testid="finding-steps">
				{#each s.stepsOf(each) as one, i (i)}
					<li><button class="link" onclick={() => showStep(one.number)}>Step {one.number}{one.step ? `, ${one.step.stage}: ${one.step.done}${madeSaid(one.step)}` : ''}</button>{#if s.openRecord && one.again && !each.actions.length}{' '}<button class="btn sm" onclick={() => (s.doAgain(each, one.number), void toForm())}>Do Step {one.number} Again</button>{/if}</li>
				{/each}
			</ul>
		{/if}
		{#if stale && s.stale.has(stale.step)}
			{@const why = s.steps.find((one) => one.number === stale.step)?.notAgain}
			{#if why}<p data-testid="not-again">Step {stale.step} cannot be done again here. {sentence(why)} {each.accepts ? 'Accept the finding with your reason, or start' : 'Start'} the next revision without it.</p>{/if}
		{/if}
		{#if s.openRecord && !each.accepts && each.whyNot && !s.approves(each)}<p class="muted" data-testid="finding-why-not">{notAccepted(each)}</p>{/if}
		{#if s.openRecord}
			<div class="acts">
				{#each each.offers as answer, i (i)}<button class="btn sm" data-testid="finding-answer" disabled={s.settling} onclick={() => void openAccept(each, '', answer)}>{answer.label}</button>{/each}
				{#each each.opens as named, i (i)}<button class="btn sm" data-testid="finding-opens" onclick={() => (s.openNamed(named), void toForm())}>Open {named.label}</button>{/each}
				{#if s.lacksSource(each)}<button class="btn sm" data-testid="finding-import" disabled={!app.analysis.isOpen} onclick={() => void app.project.fileAct('import')}>Import a File</button>{/if}
				{#each s.actionsFor(each) as act (act.value)}<button class="btn sm" disabled={s.settling} title={act.value === 'keep' ? LEAVES : undefined} onclick={() => void openAccept(each, act.value)}>{act.label}</button>{/each}
				{#if step && !asksNothing(each) && !s.derivationOf(each) && !each.actions.length && (stale || each.steps.length < 2)}<button class="btn sm" onclick={() => (s.doAgain(each), void toForm(field?.name))}>Do Step {step.number} Again{field ? `, at "${field.label}"` : ''}</button>{/if}
				{#if bringsUp(each) && s.toRun.length}<button class="btn sm" data-testid="finding-bring-up" disabled={s.settling || !!s.byHandFirst.length} onclick={() => void press(s.bringUpToDate())}>Bring Everything Up to Date: Runs {s.runsAgain.replace('step', 'Step')} Again</button>{/if}
				{#if s.approves(each)}<button class="btn sm" data-testid="finding-approve" onclick={() => s.openIssue()}>Open Issue Revision to Approve</button>{/if}
				{#if s.takesAccept(each) && s.accepting !== each.id}<button class="btn sm" data-testid="finding-accept" title={ACCEPTS} onclick={() => void openAccept(each)}>Accept</button>{/if}
				{#if s.derivationOf(each)}{@const other = s.derivationOf(each)!}<button class="btn sm" data-testid="finding-derivation" onclick={() => void toDerivation(other)}>Open {other}</button>{/if}
				{#if !stale && each.steps.length === 1}<button class="link" data-testid="finding-step" onclick={() => showStep(each.steps[0])}>Show Step {each.steps[0]}</button>{/if}
			</div>
			{#if s.accepting === each.id}
				{@const alike = s.alike(each).length}
				{@const answer = s.answering}
				{@const word = answer ? answer.label : s.acting ? (s.actionsFor(each).find((act) => act.value === s.acting)?.label ?? 'Leave') : 'Accept'}
				<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
				<form class="accept" data-testid="accept-form" aria-label="{word} this finding" onsubmit={(e) => (e.preventDefault(), void acceptNow(each))} onkeydown={(e) => e.key === 'Escape' && (e.stopPropagation(), void closeAccept(each))}>
					{#if !answer}<p>{s.acting ? LEAVES : ACCEPTS}</p>{/if}
					<label>{answer ? 'Chosen by' : s.acting ? 'Left by' : 'Accepted by'}<input class="field" autocomplete="off" aria-label={answer ? 'Chosen by' : s.acting ? 'Left by' : 'Accepted by'} data-testid="accept-by" bind:value={s.by} /></label>
					{#if s.answerSaysWhy}<label>{answer ? 'Why (may be blank)' : 'Why'}<input class="field" autocomplete="off" aria-label="Why" data-testid="accept-why" bind:value={s.why} /></label>{/if}
					{#if alike > 1 && !answer}<label class="tickrow"><input type="checkbox" data-testid="accept-every" bind:checked={s.every} /> <span>All {alike} findings of this kind, each recorded with this name and reason</span></label>{/if}
					{#if s.by.trim() && s.why.trim() && !answer}<p data-testid="accept-shown">The record will say: {s.acting ? 'left' : 'accepted'} by <strong>{s.by.trim()}</strong>: {s.why.trim()}</p>{/if}
					{#if s.findingError}<p class="error" role="alert">{sentence(s.findingError)}</p>{/if}
					<div class="acts">
						<button class="btn primary sm" type="submit" disabled={s.settling}>{s.running ? 'Recording' : answer ? word : `${word}${s.every && alike > 1 ? ` All ${alike}` : ' It'}`}</button>
						<button class="btn ghost sm" type="button" onclick={() => void closeAccept(each)}>Cancel</button>
					</div>
				</form>
			{/if}
		{:else if !stale && each.steps.length === 1}
			<button class="link" data-testid="finding-step" onclick={() => showStep(each.steps[0])}>Show Step {each.steps[0]}</button>
		{/if}
	</li>
{/snippet}

{#snippet sheet()}
	<section class="panel" data-testid="sheet">
		<header><h3>{issuedHere.length === 1 ? 'Specification Sheet' : 'Specification Sheets'}</h3></header>
		{#each s.named(s.event?.name ?? '', issuedHere) as each, i (i)}
			<p class="sheetrow"><span>{each.label}</span><button class="btn sm" data-testid="make-sheet-here" aria-label="Make the sheet of {each.specification}, revision {each.revision}" disabled={!!s.sheetBusy || !app.analysis.isOpen} onclick={() => void s.makeSheet(each.object)}>{s.sheetBusy === each.object ? 'Making the Sheet' : 'Make Specification Sheet'}</button> <button class="btn sm" aria-expanded={testsOf === each.object} data-testid="tests-of" aria-label="Tests for {each.specification}, revision {each.revision}" onclick={(e) => void openTests(each.object, e.currentTarget)}>Tests for It</button>{#if s.canCompare} <button class="btn sm" data-testid="compare-revision" aria-label="Compare {each.specification}, revision {each.revision}, with another revision" onclick={() => (s.compare(each.object), void toForm())}>Compare</button>{/if}</p>
			{#if testsOf === each.object}<div class="testlinks"><TestLinks {app} name={each.object} /></div>{/if}
		{/each}
		<p class="muted">One page of the specification alone. It opens in Report, to save as a web page or print.</p>
		{#if s.sheetError}<p class="error" role="alert" data-testid="sheet-error">{sentence(s.sheetError)}</p>{/if}
	</section>
{/snippet}

{#snippet progress()}
	{#if (s.running || s.suggesting) && s.progress}
		{@const share = s.progress.total > 0 ? Math.min(1, s.progress.done / s.progress.total) : null}
		<div class="oprogress" data-testid="specify-progress">
			<progress aria-label="Progress" max="1" value={share ?? undefined}></progress>
			<span>{share === null ? 'Working' : `${Math.round(share * 100)}%`}{#if s.progress.doing}{' '}{s.progress.doing}{/if}</span>
			<button class="btn sm" data-testid="specify-cancel" onclick={() => (void s.cancel(), goBack())} disabled={s.cancelling} title={s.running ? 'Stop it: the project is left as it was' : 'Stop working out the suggestion: the form is left as it was'}>{s.cancelling ? 'Canceling' : 'Cancel'}</button>
		</div>
	{/if}
{/snippet}

{#snippet acceptance(one: Accepted['people'][number])}<span class="does">By {one.name}</span>, {momentSaid(one.at)}{one.text ? `: ${one.text}` : ', with no reason given.'}{#if one.void}<br /><strong data-testid="acceptance-void">{sentence(one.void)}</strong> It is not counted.{/if}{/snippet}

{#snippet madeMatrix()}
		{#if s.made}<div class="matrix" data-testid="result-matrix">
			{#if s.madeAll.length > 1}<label class="choose"><span>Matrix drawn, of the {s.madeAll.length} made</span><select class="field" data-testid="result-matrix-picker" value={s.made.name} onchange={(e) => void s.drawMade(e.currentTarget.value)}>{#each s.madeAll as name, i (i)}<option value={name}>{name}</option>{/each}</select></label>{/if}
			{#key s.made}<PaneGuard><SpecMatrix matrix={s.made.held} /></PaneGuard>{/key}</div>{/if}
{/snippet}

{#snippet viewsOf(testid: string, title: string, views: View[], read: string[], uncut: boolean)}
	{@const list = withoutTwice(testid === 'specify-result' && !uncut ? verdictFirst(views) : views).map(newestFirst).map(timesSaid).map((view) => (uncut ? view : plainly(view)))}
	{@const verdict = list.findLastIndex((v) => v.view === 'reading')}
	{#if testid === 'specify-result' && verdict < 0}{@render madeMatrix()}{/if}
	{#each list as view, i (i)}
		{#if view.view === 'table' && !view.rows.length}
			<p class="muted" data-testid="view-empty">{emptySaid(view.title)}</p>
		{:else}
		<div class="view" class:drawn={view.view !== 'table' && view.view !== 'reading'} class:curves={view.view === 'spectrum'}>
			<PaneGuard of={view}><ViewRenderer view={uncut ? view : fewOf(view)} fit {uncut} layout="strip" showTitle={(view.view === 'spectrum' && view.title !== title) || view.view === 'table' || (view.view === 'heatmap' && !!view.title) || (view.view === 'reading' && !!view.title && view.title !== title)} minHeight={240} scope={testid} sourceOf={(series, of) => s.markOf(series, read, of.title)} onrows={view.view === 'table' && view.more ? (start, n) => a.moreRows(view.more!, start, n) : undefined} /></PaneGuard>
			{#if !uncut && many(view)}
				{@const rest = counted(view).slice(FEW_NOTES)}
				<details data-testid="more-notes"><summary>{rest.length} more notes</summary><PaneGuard of={view}><ViewRenderer view={{ ...view, rows: rest }} fit layout="strip" showTitle={false} /></PaneGuard></details>
			{/if}
		</div>
		{/if}
		{#if testid === 'specify-result' && i === verdict}{@render madeMatrix()}{/if}
	{/each}
	{#if testid === 'specify-result' && comparisonLacks(views)}<p class="muted" data-testid="comparison-lacks">{comparisonLacks(views)}</p>{/if}
{/snippet}

{#snippet drawn(testid: string, title: string, views: View[], read: string[], close: () => void, error: string | null = null, uncut = false)}
	<section class="panel views" data-testid={testid}>
		<header>
			<h3 tabindex="-1">{title}</h3>
			{#if testid === 'specify-views' && read.length === 1}
				{@const mark = s.markOf({ name: read[0] })}
				{@const words = mark ? markWords(mark) : app.project.summary?.objects.find((o) => o.name === read[0])?.source === 'SIM' ? 'simulated' : ''}
				{#if words}<span class="meta" data-testid="selected-mark">{words}</span>{/if}
			{/if}
			{#if error}<p class="error" role="alert">{error}</p>{/if}
			<button class="btn ghost icon sm" aria-label="Close" title="Close" data-testid="{testid}-close" onclick={() => void closed(close)}><Icon name="close" size={13} /></button>
		</header>
		{#if testid === 'specify-views' && matrix}{#key s.matrix}<PaneGuard><SpecMatrix {matrix} /></PaneGuard>{/key}
		{:else if testid === 'specify-views' && matrixRead === 'reading'}<p class="muted" role="status">Reading the matrix.</p>
		{:else if testid === 'specify-views' && matrixRead === 'failed'}<p class="muted" role="status">The matrix could not be read, so its records are drawn as a stack. Select it again to read it again.</p>{/if}
		{#if testid === 'specify-result' && s.result?.units && app.units.name && s.result.units !== app.units.name}<p class="note" data-testid="result-units">Shown in {unitsSaid(s.result.units)}, the units it was run in.</p>{/if}
		{#if testid === 'specify-result' && s.result?.module && s.result.issued}
			{@const { module, issued } = s.result}
			{@const why = app.testFrom.whyNot(module)}
			<p><button class="btn primary sm" data-testid="open-module" aria-disabled={!!why} onclick={() => app.testFrom.open(issued, module)}>Open {MODULE_TITLES[module]} With This</button> <span class="muted">{why ?? 'Its setup opens with this specification ready to take.'}</span></p>
		{/if}
		{#if testid === 'specify-result' && s.bandsShown}
			<div data-testid="bands-shown">
				<p><strong>Suggested Routes</strong>, each band in Hz</p>
				<ul class="openlist">{#each s.bandsShown.split('\n') as line, i (i)}<li class="num">{line}</li>{/each}</ul>
				<p><button class="btn sm" data-testid="take-bands" onclick={() => (s.takeBands(), void toForm('bands'))}>Use These Bands</button> <span class="muted">They go in the form, where each can be changed. Why each is suggested is in the table Suggested.</span></p>
			</div>
		{/if}
		{#if testid === 'specify-result' && s.resultOld && !s.listOld}<p class="note" role="status" data-testid="result-old"><strong>The project has changed since this was run.</strong>{s.op && title.startsWith(s.op.title) ? (title === s.op.title ? ' Apply runs it again.' : ' Preview runs it again.') : ''}</p>{/if}
		{#if testid === 'specify-result' && s.listOld}
			<p class="note" role="status" data-testid="list-old">{#if s.listOld.asks && s.running}Listing again for the choices in the form now.{:else}<strong>For the values before your last change.</strong> <button class="btn sm" disabled={s.running} onclick={() => void runForm(true)}>Preview Again</button>{/if}</p>
		{/if}
		{#if !(testid === 'specify-result' && s.listOld?.asks)}{@render viewsOf(testid, title, views, read, uncut)}{/if}
	</section>
{/snippet}

{#snippet stagesOf()}
	{#if s.stages.length}
		<ol class="stages" data-testid="stages" aria-busy={rereading}>
			{#each s.stages as each, i (i)}
				{@const blocks = blocking(each.name)}
				{@const stale = staleAt(each.name)}
				{@const changed = i === 0 ? s.changedFiles.length : 0}
				<li>
					<button class="stage" class:on={i === s.stage} class:done={each.state === 'Done'} class:attention={blocks > 0 || changed > 0} aria-current={i === s.stage ? 'step' : undefined} data-testid="stage-{i + 1}" title={each.summary || undefined} tabindex={i === (stageAt ?? s.stage) ? 0 : -1} onfocus={() => (stageAt = i)} onblur={() => (stageAt = null)} onkeydown={(e) => onStageKey(e, i)} onclick={() => s.pickStage(i)}>
						<span class="number" aria-hidden="true">{changed ? '!' : each.state === 'Done' ? '✓' : blocks ? '!' : i + 1}</span>
						<span class="name">{each.name}</span>
						<span class="state">{rereading ? 'Reading' : [changed ? `${count(changed, 'file')} changed on disk` : '', changed && !stale.length && !blocks ? '' : stands(stale, blocks, each.state)].filter(Boolean).join('. ')}</span>
					</button>
				</li>
			{/each}
		</ol>
		{#if s.openRecord}
			<div class="runall">
				<button class="btn sm" data-testid="run-all" disabled={!app.analysis.isOpen} aria-disabled={s.running} title="Run each stage left with the values its own Suggest gives, as far as the rules go. Accepting and issuing stay yours" onclick={(e) => runAll(e)}>{s.runningAll ? 'Running' : 'Run All Stages'}</button>
				<button class="btn ghost sm" data-testid="run-all-preview" disabled={!app.analysis.isOpen} aria-disabled={s.running} title="List what would be run, without running it" onclick={(e) => runAll(e, true)}>What Would Run</button>
				{#if s.canUndo}<button class="btn ghost sm" data-testid="undo-last" aria-keyshortcuts="{isMac ? 'Meta' : 'Control'}+Z" disabled={s.settling || !app.analysis.isOpen} title="Take back {s.undoes}: the project is as it was before it, and the record keeps that it was undone ({isMac ? 'Cmd' : 'Ctrl'} Z)" onclick={() => void press(s.undoLast())}>{s.undoLabel}</button>{/if}
			</div>
			{#if s.toRun.length}
				{@const cannot = s.byHandFirst}
				<section class="uptodate" data-testid="bring-up">
					<button class="btn sm" data-testid="bring-up-to-date" disabled={s.settling || !!cannot.length || !app.analysis.isOpen} title="Run each step that rests on something changed since, and every step after it, on its own recorded values" onclick={() => void press(s.bringUpToDate())}>Bring Up to Date: Runs {s.runsAgain.replace('step', 'Step')} Again</button>
					<details><summary>Which {s.toRun.length === 1 ? 'step' : 'steps'}</summary><ul class="openlist">{#each s.toRun as each, i (i)}<li>Step {each.step}, {each.operation}{each.why ? `. It is not run by itself: ${each.why}` : ''}</li>{/each}</ul></details>
					{#if cannot.length}<p class="muted" data-testid="bring-up-not">Step {cannot.map((each) => each.step).join(', ')} needs a person: {sentence(cannot[0].why)}</p>{/if}
				</section>
			{/if}
			{#if s.doing}<p class="note" role="status" data-testid="doing">{s.doing}.</p>{/if}
			{#if s.notDone && !s.withdrawing && !s.removing}<p class="error" role="alert" data-testid="not-done">{sentence(s.notDone)}</p>{/if}
			{#if s.flowError}<p class="error" role="alert" data-testid="run-all-error">{s.flowError}</p>{/if}
		{:else if s.record && s.operations.length}
			<div class="runall">
				<span class="meta">Issued as revision {s.record.derives?.revision}: it takes no more steps.{s.record.derives?.superseded_by ? ` Superseded by revision ${s.record.derives.superseded_by}.` : ''}</span>
				<button class="btn sm" data-testid="next-revision" onclick={() => openForm('project.start_derivation')}>Start Next Revision</button>
			</div>
		{/if}
	{/if}
{/snippet}

<div class="specify" data-testid="specify">
	<aside class="col" aria-label="The environment">
		<header class="colhead">
			<h2 class="eyebrow">Environment</h2>
			{#if s.environment}<span class="meta" data-testid="environment-count">{count(s.events.length, 'event')} · {count(sources, 'source')}</span>{/if}
		</header>
		{#if s.environment}
			<div class="lifename">
				<select class="field" aria-label="Environment" data-testid="environment-picker" title={s.environment.name} use:clipped={{ shown: s.environment.name, on: (is) => (environmentCut = is) }} value={s.environment.name} onchange={(e) => pickEnvironment(e.currentTarget)}>
					{#each s.environments as life (life.name)}<option value={life.name}>{life.name}</option>{/each}
					<option value={NEW_ENVIRONMENT}>New Environment</option>
				</select>
				{#if s.environments.length > 1}<span class="meta">{s.environments.findIndex((o) => o.name === s.environment?.name) + 1} of {s.environments.length}</span>{/if}
			</div>
			{#if environmentCut}<p class="meta recordwhole" data-testid="environment-whole">{s.environment.name}</p>{/if}
			{#if title}<p class="muted lifetitle" data-testid="environment-title">{title}</p>{/if}
			{#if s.environment.rests_on}{@const on = s.environment.rests_on}<p class="muted lifetitle" data-testid="environment-rests">Rests on the environment {on.environment}, the component {on.component} and the map {on.map}</p>{/if}
		{/if}
		<div class="scroll events">
			<ImportQuestion project={app.project} />
			<ImportNotes project={app.project} />
			{#if !app.project.summary}
				<p class="muted">Waiting for the analysis service.</p>
			{:else if !s.environment}
				<p class="muted" data-testid="environment-none">The project has no environment. Create one to hold the events the article sees and where each was measured.</p>
			{:else if !s.events.length}
				<p class="muted">No events yet. Add the first one.</p>
			{/if}
			{#each s.events as event, i (i)}
				{@const on = event.name === s.event?.name}
				<section class="event" class:on data-testid="event">
					<button class="eventhead" aria-pressed={on} data-testid="event-{event.name}" onclick={() => s.pickEvent(event.name)}>
						<span class="name">{event.name}</span>
						<span class="meta">{KINDS[event.kind]}{s.channels(event) > 1 ? ` · ${s.channels(event)} channels` : ''} · <span class="lasts" title="{event.duration_s} s">{event.occurrences > 1 ? `${event.occurrences} × ` : ''}{timeSaid(event.duration_s).replace(/ \(.*$/, '')}</span></span>
					</button>
					{#each event.sources as source, k (k)}
						<button class="source" class:picked={app.project.selection.objects.includes(source.object)} data-testid="source-{source.object}" title="Show {source.object}" onclick={() => { if (!on) s.pickEvent(event.name); s.showObject(source.object); }}>
							{@render tag(source)}
							<span class="name">{source.object}</span>
							{#if s.missing(source.object)}<span class="unstated" data-testid="source-missing" title="The event lists it, and no object of the project has this name">Not in the project</span>{/if}
							{#if source.unit}<span class="meta" data-testid="source-unit" title="The article or vehicle it was measured on">Unit {source.unit}</span>{/if}
							{#if source.reached}<span class="meta reached" data-testid="source-reached" title="It was not measured here: a map gave it, by this route in each band">{sentence(source.reached)}</span>{/if}
						</button>
						{#if s.canSetOrigin(source.object)}<button class="link setorigin" data-testid="set-origin" aria-label="{source.label ? 'Edit' : 'State'} the origin of {source.object}" title="It does not say itself whether it was measured or simulated" onclick={() => (s.setOrigin(event.name, source.object), void toForm())}>{source.label ? 'Edit Origin' : 'State Origin'}</button>{/if}
					{/each}
				</section>
			{/each}
		</div>
		<footer class="colfoot">
			{#if s.environment}
				<button class="btn sm" data-testid="add-event" onclick={() => openForm('project.add_environment_event')}>Add Event</button>
				<button class="btn sm" data-testid="add-source" disabled={!s.event} title={s.event ? undefined : 'Add an event first'} onclick={() => openForm('project.add_environment_source')}>Add Source</button>
				<button class="btn ghost sm" data-testid="from-run" disabled={!s.event} title={s.event ? 'Import a run, or any file, and name what it holds as a source of the event' : 'Add an event first'} onclick={() => void s.fromRun()}>From a Run</button>
			{:else}
				<button class="btn sm" data-testid="new-environment" disabled={!app.project.summary} onclick={() => openForm('project.new_environment', 'name')}>Create Environment</button>
			{/if}
		</footer>
	</aside>

	<aside class="col derivation" aria-label="The derivation">
		<header class="colhead">
			<h2 class="eyebrow">Derivation</h2>
			{#if s.records.length > 1}
				<select class="field sm records" aria-label="Derivation" data-testid="record-picker" title={recordShown} use:clipped={{ shown: recordShown, on: (is) => (recordCut = is) }} value={s.record?.name} onchange={(e) => s.pickRecord(e.currentTarget.value)}>
					{#each s.records as record (record.name)}<option value={record.name}>{record.name === s.record?.name ? recordShown : `${record.name}, ${s.recordSaid(record.name) ?? 'open'}`}</option>{/each}
				</select>
			{:else if s.event}
				<span class="meta" data-testid="record-shown">{s.record ? recordShown : `${s.event.name}, not started`}</span>
			{/if}
		</header>
		{#if recordCut && s.records.length > 1}<p class="meta recordwhole" data-testid="record-whole">{recordShown}</p>{/if}
		{#if !low}{@render stagesOf()}{/if}
		<div class="scroll" bind:this={form}>
			{#if low}<div class="within">{@render stagesOf()}</div>{/if}
			{#if s.stagesError}<p class="error" role="alert">{sentence(s.stagesError)}</p>{:else if s.event && !s.stages.length}<p class="muted" role="status" data-testid="stages-reading">Reading where the derivation stands.</p>{/if}
			<section class="form" aria-label="The operation at this stage">
				{#if stage?.summary}<p class="muted" data-testid="stage-summary">{stage.summary}</p>{/if}
				{#if s.stage === 0 && s.alikeChannels.length}
					<section class="suggested" data-testid="alike-channels">
						<h4>One Channel Under Two Names?</h4>
						{#each s.alikeChannels as each, i (i)}
							<ul class="openlist">{#each each.pairs as pair, k (k)}<li>{pair.its} in {each.source}, and {pair.known} in {pair.as}</li>{/each}</ul>
							<p><button class="btn sm" aria-label="Say they are the same, in {each.source}" onclick={() => s.openSame(each.source)}>Say They Are the Same</button></p>
						{/each}
					</section>
				{/if}
				{#if (s.stage === 0 || atIssue) && s.changedFiles.length}
					<section class="suggested" data-testid="changed-files">
						<h4>{count(s.changedFiles.length, 'file')} changed on disk since {s.changedFiles.length === 1 ? 'it was' : 'they were'} imported</h4>
						{#each s.changedFiles as each, i (i)}<p>{each.source}: <span class="path">{each.file}</span>. {sentence(each.todo)} <button class="btn sm" aria-label="Import {each.file} again" disabled={!!app.project.busy || s.running} onclick={() => void app.project.importFile(each.file)}>Import It Again</button></p>{/each}
					</section>
				{/if}
				{#if atIssue && s.broughtIn.length}
					<section class="suggested" data-testid="brought-in">
						<h4>An import by an agent waits for a person</h4>
						{#each s.broughtIn as each, i (i)}
							<p>{broughtSaid(each)} <button class="btn sm" aria-label="Confirm the import from {each.file}" onclick={() => s.confirmImport(each)}>Confirm Import</button></p>
							{#if each.names.length > 1}<details><summary>Which objects</summary><p class="muted">{each.names.join(', ')}</p></details>{/if}
						{/each}
					</section>
				{/if}
				{#if s.blockers.length}
					{@const elsewhere = s.blockers.filter((each) => each.stage !== stage?.name).length}
					<section class="suggested" data-testid="issue-blockers">
						<h4>This cannot be issued yet: {count(s.blockers.length, 'finding')} {s.blockers.length === 1 ? 'blocks' : 'block'} it{elsewhere === s.blockers.length ? ', at another stage' : elsewhere ? `, ${elsewhere} of them at another stage` : ''}</h4>
						<button class="btn sm" onclick={() => void showFindings()}>Show What Blocks It</button>
					</section>
				{:else if s.findings.length}
					<p class="note" data-testid="stage-findings">{count(s.findings.length, 'finding')} open at this stage. <button class="link" onclick={() => void showFindings()}>Show {s.findings.length === 1 ? 'It' : 'Them'}</button></p>
				{/if}
				{#if s.operations.length > 1}
					<label class="choose">
						<span>Operation</span>
						<select class="field" data-testid="operation-picker" value={s.op ? s.opId : ''} onchange={(e) => void chosen(e.currentTarget)}>
							{#if !s.op}<option value="" disabled>{s.settling ? 'Reading what is offered' : 'Choose one'}</option>{/if}
							{#if s.op && !s.operations.some((o) => o.id === s.opId)}<option value={s.opId}>{s.op.title}</option>{/if}
							{#each grouped(s.operations, s.opensOn) as group (group.heading)}<optgroup label={group.heading}>{#each group.operations as op (op.id)}<option value={op.id}>{op.title}</option>{/each}</optgroup>{/each}
						</select>
					</label>
				{/if}
				{#if s.op}
					{#key s.op.id}
						<div class="formhead">
							<h3 data-testid="form-title" tabindex="-1">{s.op.title}</h3>
							<button class="btn ghost sm" data-testid="specify-defaults" title="Reset every field to its default" onclick={() => s.reset()}>Defaults</button>
						</div>
						{#if s.restored}<p class="note" data-testid="restored">What you typed here before is still in the form. <button class="link" onclick={() => (s.reset(), void toForm())}>Start Over</button></p>{/if}
						{#if !s.byHand && s.op.summary}<About summary={s.op.summary} />{/if}
						{#if s.leftFor}<p class="note" data-testid="renaming">Two channels were given one name. Type the new name of this one, and {s.leftFor} opens again as you left it. <button class="btn sm" onclick={() => s.backToForm()}>Back to {s.leftFor}</button></p>{/if}
						{#if s.renamed}<p class="note" role="status" data-testid="renamed">{s.renamed}</p>{/if}
						{#if s.issuedAlready}<p class="note" data-testid="issued-already">{s.issuedAlready}</p>{/if}
						{#if s.willIssue}
							{@const { picked, ends, byChoice } = s.willIssue}
							{@const later = picked?.after.map((one) => `step ${one.step} made ${one.name}`).join(' and ')}
							<p class="note" data-testid="will-issue-product">
								{#if !picked}{ends.length ? `The derivation ends in ${ends.length} specifications: ${ends.map((one) => `${one.name} (step ${one.step})`).join(', ')}. Pick the one to issue.` : 'No step has made a specification yet, so there is nothing to issue.'}
								{:else}<strong>{later && !byChoice ? 'Picked' : 'Will be issued'}: {picked.name}</strong>{#if later}. This is not the last: {later} after it. {byChoice ? 'It is issued by choice, and the record and the sheet will say so.' : 'To issue it all the same, turn on "Issue an earlier specification by choice".'}{:else if picked.step}, made by step {picked.step}: what the derivation ends in.{:else}. No step of this derivation made it.{/if}{/if}
							</p>
						{/if}
						{#if s.again}
							<p class="note" data-testid="again">{s.restored ? `Step ${s.again.number} was run from this form.` : s.inUse ? `These are the values in use, from step ${s.again.number}.` : `These are the values step ${s.again.number} was run with.`} A value a person chose is marked under its field, and stays a person's when this is run.{#if s.gone.length}{' '}The event no longer has {s.gone.join(', ')}, which the step read.{/if}{#each s.replaced as [on, now], i (i)}{' '}It reads {now} now, which was made in place of {on}.{/each}</p>
						{/if}
						{#if s.byHand}<p class="note" data-testid="by-hand">{s.byHand}</p>{/if}
						{#if s.unrecorded}<p class="note" data-testid="unrecorded">{s.unrecorded} <button class="btn sm" onclick={() => (s.startNext(), void toForm())}>{s.record ? 'Start Next Revision' : 'Start a Derivation'}</button></p>{/if}
						{#if s.readsSeveral}
							<fieldset class="reads" data-testid="reads">
								<legend>{legend}</legend>
								{#if s.combinesEvents && s.pickedByApp}<p class="muted">The events named below are combined, each with its own matrices, and these are not read. Tick or clear one to read it as well.</p>{:else if s.pickedByApp}<p class="muted" data-testid="reads-default"><strong>DEFAULT.</strong> Picked by the app and not by you.</p>{/if}
								{#each s.readable as source, i (i)}
									<label><input type="checkbox" aria-label="Read {source.object}, {source.tag ?? source.class}" checked={s.picked.includes(source.object)} onchange={() => s.togglePicked(source.object)} /> <span class="name">{source.object} {@render tag(source)}</span></label>
								{:else}
									<p class="muted">{s.settling && !s.running ? 'Reading what the last step made.' : s.readsMatrices ? 'The event has no matrix yet. Reduce Data makes one, with Cross-spectral matrix chosen as its spectrum.' : 'The event has no source this reads.'}</p>
								{/each}
							</fieldset>
						{/if}
						{#if s.cheaper?.said}<p class="muted" data-testid="cheaper">{s.cheaper.said}{#if s.couldBeCheaper}{' '}<button class="link" onclick={() => (s.takeCheaper(), void toForm())}>Use the Quicker Values</button>{/if}</p>{/if}
						{#if s.nothingToAdd}<p><button class="btn sm" data-testid="import-first" onclick={() => void s.fromRun()}>Import a File</button></p>{/if}
						<PaneGuard of={s.formParams}><ParamForm required={s.required} choices={s.choices} heads={s.heads} offers={Object.fromEntries((s.offers ?? []).filter((each) => s.changes(each)).map((each) => [each.name, each.shown]))} ontake={(name) => s.take(name)} onedit={(name) => s.edit(name)} params={s.formParams} bind:values={s.values} notes={s.notes} problems={s.problems} refusals={s.refusals} readAs={s.readAs} showAllErrors={s.tried} choosers={s.byHand ? HAND_CHOOSERS : undefined} idPrefix="specify-{s.op.id.replace('.', '-')}" /></PaneGuard>
						{#if s.addable.length}
							<fieldset class="reads" data-testid="adding">
								<legend>Add in the same step: {s.adding.length} of {s.addable.length}</legend>
								<p class="muted">Each one ticked is a source of its own, with what is stated above.</p>
								<div class="alladding">
									{#each s.addable as name, i (i)}
										<label><input type="checkbox" aria-label="Add {name} as well" checked={s.adding.includes(name)} onchange={() => s.toggleAdding(name)} /> <span class="name">{name}</span></label>
									{/each}
								</div>
							</fieldset>
						{/if}
						{#if s.kept}
							{@const { steps, out } = s.kept}
							<fieldset class="reads" data-testid="steps-kept">
								<legend>Steps kept: {steps.length - out.size} of {steps.length}</legend>
								<p class="muted">What rests on a step left out is stale in the new revision until it is done again.</p>
								{#each steps as one, i (i)}
									<label><input type="checkbox" aria-label="Keep step {one.number}, {one.done}" checked={!out.has(one.number)} onchange={(e) => s.keepStep(one.number, e.currentTarget.checked)} /> <span class="name">Step {one.number}, {one.stage}: {one.done}{madeSaid(one)}</span></label>
								{/each}
							</fieldset>
						{/if}
						{#if s.openAtIssue.length}
							<fieldset class="reads" data-testid="issue-open">
								<legend>{count(s.openAtIssue.length, 'finding')} still open, and the sheet prints {s.openAtIssue.length === 1 ? 'it' : 'them'}</legend>
								<p><button class="btn sm" type="button" onclick={() => void showFindings()}>Show {s.openAtIssue.length === 1 ? 'It' : 'Them'} in the List</button></p>
								<label class="tickrow"><input type="checkbox" data-testid="issue-knowing" aria-invalid={s.tried && !s.knowing} bind:checked={s.knowing} /> <span>Issue with {s.openAtIssue.length === 1 ? 'this finding' : `these ${s.openAtIssue.length} findings`} open</span></label>
							</fieldset>
						{/if}
					{/key}
				{/if}
				{#if atIssue && issuedHere.length}{@render sheet()}{/if}
			</section>
		</div>
		{#if s.op}
			{#if s.understood}
				<section class="understood" aria-label="Values as understood" data-testid="understood">
					<details open={unfolded} ontoggle={(e) => (unfolded = e.currentTarget.open)}><summary>Values as understood</summary>
					<dl>{#each s.understood.rows as row, i (i)}<div><dt>{row.label}</dt><dd>{row.value}{row.unit ? ` ${row.unit}` : ''}</dd></div>{/each}</dl>
					<p class="muted">{s.understood.preview ? 'Apply runs with these.' : 'It was run with these.'}</p></details>
				</section>
			{/if}
			{#if s.suggesting || s.offers}
				<section class="understood" aria-label="Suggested values" data-testid="suggestions">
					{#if s.suggesting}<p role="status">Working out what the data suggests. This can take a while on long records.</p>
					{:else if !s.offers?.length}<p role="status">The data suggests nothing for this form.</p>
					{:else}
						{@const differ = s.offers.filter((each) => s.changes(each))}
						{#snippet reasons()}
							<ul class="openlist">{#each s.offers as each, k (k)}<li><strong>{each.label}{each.value === null ? '' : `: ${each.shown}`}</strong>{each.value === null ? '' : !s.changes(each) ? ', as in the form' : `, in place of ${each.now}`}.{each.reason ? ` ${sentence(each.reason)}` : ''}{#if each.places?.length}<ul class="openlist" data-testid="places">{#each each.places as place, p (p)}<li>{place}</li>{/each}</ul>{/if}</li>{/each}</ul>{/snippet}
						{#if differ.length}<details open={unfolded} ontoggle={(e) => (unfolded = e.currentTarget.open)}><summary><span role="status">Suggested: {differ.map((each) => `${each.label} ${each.shown}`).join('; ')}</span></summary>{@render reasons()}</details>
						{:else}<h4 role="status">Nothing to change in the form</h4>{@render reasons()}{/if}
						<div class="acts">
							{#if s.offersSee}<button class="btn ghost sm" data-testid="offers-see" onclick={() => (s.openSeen(), void toForm())}>Open {s.seeTitle()}</button>{/if}
							{#if differ.length}<button class="btn sm" data-testid="take-suggested" onclick={() => (s.take(), goBack(suggestButton()))}>Use {differ.length === 1 ? 'This' : `These ${differ.length}`}</button>{/if}
							<button class="btn ghost sm" onclick={() => ((s.offers = null), goBack(suggestButton()))}>{differ.length ? 'Keep What Is in the Form' : 'Close'}</button>
						</div>
					{/if}
				</section>
			{/if}
			{#if s.runError && s.refusedAt !== ''}
				<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
			<div class="error foot" role="alert" data-testid="specify-error" onkeydown={(e) => e.key === 'Escape' && (s.asksVoid || s.replacing) && (e.stopPropagation(), leaveAsk())}>
					{#if s.refusedBefore}<strong>Said of the values before your last change.</strong>{' '}{/if}{s.refusedAt ?? sentence(s.runError)}
					{#if s.asksVoid}
						<div class="acts" data-testid="void-signatures">
							<button class="btn sm" onclick={() => (void s.run(false, true), goBack(foot?.querySelector<HTMLElement>('[data-testid="specify-apply"]') ?? null))}>Go On: the Signatures No Longer Stand</button>
							<button class="btn ghost sm" onclick={leaveAsk}>Leave It as It Is</button>
						</div>
					{/if}
					{#if s.replacing}
						<div class="acts" data-testid="replace-step">
							<button class="btn sm" onclick={() => (void s.replaceStep(), goBack(foot?.querySelector<HTMLElement>('[data-testid="specify-apply"]') ?? null))}>Run It Again and Replace Step {s.replacing}</button>
							<button class="btn ghost sm" onclick={leaveAsk}>Leave It as It Is</button>
						</div>
					{/if}
					{#if s.toRename}
						{@const twin = s.toRename}
						<div class="acts">{#each twin.records as record, i (i)}{#if i}<button class="btn sm" data-testid="rename-record-{record}" onclick={() => s.openRename(twin.object, record, twin.dof)}>Rename Record {record}</button>{/if}{/each}</div>
					{/if}
				</div>
			{/if}
			{@render progress()}
			{#if s.waiting && !s.stopped}<p class="muted nopreview" data-testid="specify-waiting">{s.waiting}</p>{/if}
			{#if s.stopped}<p class="error foot" role="alert" data-testid="specify-stopped">{s.stopped}</p>{/if}
			{#if s.stillMaking}<p class="muted nopreview" role="status" data-testid="still-making">{s.stillMaking} is still running. The sources picked here are as they were before it; what it makes takes their place when it ends, unless you pick others.</p>{/if}
			{#if s.waitsForStages}<p class="muted nopreview" role="status" data-testid="waits-for-stages">Reading the stages: the sources this form opens with may change.</p>{/if}
			{#if s.previewFirst}<p class="muted nopreview" data-testid="preview-first">Preview it first: it gives the rigid misfit at the gauges. Apply runs it after.</p>{/if}
			<footer class="colfoot" bind:this={foot}>
				<!-- a button disabled as it is pressed drops the focus: while it runs it says so and does nothing -->
				{#if s.canPreview}<button class="btn" data-testid="specify-preview" disabled={s.reading} aria-disabled={s.running || s.waitsForStages} title="Show what Apply would do, without changing the project" onclick={() => void runForm(true)}>Preview</button>{/if}
				<button class="btn primary" data-testid="specify-apply" disabled={s.notYet || s.previewFirst || !!s.issuedAlready || !app.analysis.isOpen} aria-disabled={s.running || s.waitsForStages} onclick={() => void runForm()}>{#if s.running && !s.doing && !s.runningAll}Applying{:else}<Icon name="play" size={13} /> Apply{/if}</button>
				<!-- a longer word on the button leaves no room beside it, and nothing can be applied then -->
				<span class="keys" hidden={s.running || s.suggesting}><kbd>{isMac ? 'Cmd' : 'Ctrl'}</kbd><kbd>Enter</kbd></span>
				{#if s.canSuggest}<button class="btn ghost" data-testid="specify-suggest" disabled={s.reading} aria-disabled={s.suggesting} title="Work out the values the data suggests, to use or not" onclick={(e) => { if (s.suggesting) return; if (!s.running) begin(e); void s.suggest(); }}>{s.suggesting ? 'Suggesting' : 'Suggest'}</button>{/if}
			</footer>
		{/if}
	</aside>

	<main class="reading" aria-label="The reading" tabindex="-1" bind:this={reading}>
		<p class="said" aria-live="polite" data-testid="said">{said}</p>
		{#if s.flow}
			{@const flow = s.flow}
			<PaneGuard of={flow}><section class="panel views" data-testid="flow">
				<header>
					<h3>{flow.preview ? 'Run All Stages, Preview' : 'Run All Stages'}</h3>
					<button class="btn ghost icon sm" aria-label="Close" title="Close" data-testid="flow-close" onclick={() => void closed(() => s.closeFlow())}><Icon name="close" size={13} /></button>
				</header>
				<p data-testid="flow-sentence">{flow.sentence}</p>
				<ol class="findings flow">
					{#each flow.ran as each, i (i)}
						<li data-testid="flow-ran"><span class="chip">{flow.preview ? 'Would run' : 'Ran'}</span> <strong>{each.stage}</strong>: {each.done}{#if each.made}{' made '}{each.made}{/if}.{#if each.because}<p class="muted">{each.because}</p>{/if}</li>
					{/each}
					<li data-testid="flow-stopped"><span class="chip blocks">{flow.preview ? 'Would stop' : 'Stopped'}</span> <strong>{flow.stopped}</strong>: {flow.why}{#if !s.flowFindings.length}<p><span class="does">A person supplies:</span> {flow.supplies}</p>{/if}</li>
				</ol>
				{#if s.flowFindings.length}
					<ul class="findings">
						{#each s.flowFindings as each, i (i)}
							{#if each.open}<li>{words(each.finding.said)} <button class="link" onclick={() => void showFindings()}>Show It in the List</button></li>
							{:else}<li class="finding" data-testid="flow-would-find"><span class="chip blocks">{each.finding.matters}</span> {words(each.finding.said)}<p><span class="does">What clears it:</span> {sentence(each.finding.action)}</p></li>{/if}
						{/each}
					</ul>
				{/if}
				{#each flow.preview ? new Set(s.changedFiles.map((each) => each.source)) : [] as name, i (i)}<p data-testid="flow-changed">{name} has changed on disk since it was imported, and what would run reads it as it was. Import it again at Sources to use what the file holds now.</p>{/each}
				{#if flow.unread}<p class="muted">Not read: {flow.unread}</p>{/if}
			</section></PaneGuard>
		{/if}
		<!-- an each and not an if: what is drawn holds its own result while it goes, and never reads one that is gone -->
		{#each s.result ? [s.result] : [] as shown, i (i)}{@render drawn('specify-result', shown.title, shown.views, shown.read ?? [], () => (s.result = null), null, shown.uncut)}{/each}
		{#if reportPicked}
			<section class="panel" data-testid="report-picked"><p>{reportPicked} is a report, which opens in its own screen. <button class="btn sm" onclick={() => (void app.report.show(reportPicked), app.go('report'))}>Open in Report</button></p></section>
		{:else if !s.selectionAway && !aReport && (selectedViews.length || matrix || matrixRead === 'reading' || a.showError)}{@render drawn('specify-views', a.shown?.title ?? '', selectedViews, selected, () => app.project.clearSelection(), a.showError)}{/if}

		{#if atIssue && (s.toIssue.length || s.tolerance.length)}
			{@const alone = [...new Set(s.tolerance.map((each) => each.specification))].filter((name) => !s.toIssue.some((each) => each.specification === name))}
			<section class="panel" data-testid="to-issue">
				<header><h3>What Will Be Issued</h3></header>
				{#snippet bands(specification: string)}
					{@const held = s.tolerance.filter((each) => each.specification === specification)}
					{#if held.length}
						<ul class="openlist">{#each held as each, k (k)}<li>{each.band} {each.about}. {#if each.by === 'Default'}<strong>DEFAULT.</strong> Nobody chose it.{:else if each.by === 'A source'}From a source.{:else}Chosen by {each.by === 'Person' ? 'a person who gave no name' : each.by}.{/if}</li>{/each}</ul>
						{#if s.canSetTolerance}<p><button class="btn sm" data-testid="set-tolerance" aria-label="Set the tolerance of {specification}" onclick={() => (s.setTolerance(specification), void toForm())}>Set Tolerance</button></p>{/if}
					{/if}
				{/snippet}
				{#if s.toIssue.length > 1}<p class="note" data-testid="one-of-them">The derivation ends in {s.toIssue.length} specifications, and one issue takes one of them: the one named under Specification in Issue Specification.</p>{/if}
				{#each s.toIssue as each, i (i)}<p><strong>{each.name || each.specification}</strong>{each.revision ? `, revision ${each.revision}` : ''}{each.name && each.name !== each.specification ? `, from ${each.specification}` : ''}.{each.level ? ` Overall level: ${sentence(each.level)}` : ''}{each.duration ? ` Time on test: ${sentence(each.duration)}` : ''}</p>{#if each.against}<p>{sentence(each.against)}</p>{/if}{@render bands(each.specification)}{/each}
				{#each alone as name, i (i)}<p><strong>{name}</strong></p>{@render bands(name)}{/each}
			</section>
		{/if}
		{#if s.allFindings.length}
			<PaneGuard of={s.allFindings}><section class="panel" data-testid="findings">
				<header>
					<h3 tabindex="-1">{s.openRecord ? 'Open Findings' : 'Findings Left Open at the Issue'}</h3>
					<span class="meta">{count(s.allFindings.length, 'finding')}{s.openRecord && blocksAmong ? `, ${blocksAmong} to settle before the issue` : ''}{notesAmong ? `, ${notesAmong} to know only` : ''}</span>
				</header>
				{#if s.settledSaid}<p class="note" role="status" data-testid="settled-said">{s.settledSaid}</p>{/if}
				{#if s.findingError && !s.accepting}<p class="error" role="alert">{sentence(s.findingError)}</p>{/if}
				{#each groups as group, g (g)}
					<h4>{group.heading}</h4>
					<ul class="findings">
						{#each byKind(group.findings) as [first, ...more] (first.id)}
							{@const kind = JSON.stringify([first.stage, first.matters, whatOf(first)])}
							{#if first.ofKind && more.length}
								{@const all = [first, ...more]}
								<li class="finding kind">
									<details data-testid="finding-kind" open={openKinds.has(kind) || all.some((f) => f.id === s.accepting)} ontoggle={(e) => keepOpen(kind, e.currentTarget.open)}>
										<summary><span class="chip" class:blocks={first.matters === 'Blocks issue'}>{first.matters}</span> <strong>{whatOf(first)}:</strong> {first.ofKind}</summary>
										<ul class="findings">{#each all as one (one.id)}{@render finding(one)}{/each}</ul>
									</details>
									{#if s.openRecord && s.accepting !== first.id && s.alike(first).length === all.length && all.every((f) => s.takesAccept(f))}
										<div class="acts"><button class="btn sm" data-testid="kind-accept" title={ACCEPTS} onclick={() => void openAccept(first, '', null, true)}>Accept All {all.length}</button></div>
									{/if}
								</li>
							{:else}{@render finding(first)}{/if}
							{#if more.length && !first.ofKind}
								<li class="more"><details data-testid="more-alike" open={openKinds.has(kind) || more.some((f) => f.id === s.accepting)} ontoggle={(e) => keepOpen(kind, e.currentTarget.open)}><summary>{more.length} more of this kind</summary><ul class="findings">{#each more as one (one.id)}{@render finding(one)}{/each}</ul></details></li>
							{/if}
						{/each}
					</ul>
				{/each}
			</section></PaneGuard>
		{:else if s.settledSaid && s.openRecord}
			<section class="panel" data-testid="findings"><p tabindex="-1" role="status" data-testid="findings-done">{s.settledSaid} {s.settling ? 'Reading what is left.' : 'Nothing is open in this derivation now.'}</p></section>
		{/if}

		{#if s.accepted.length}
			<PaneGuard of={s.accepted}><section class="panel" data-testid="accepted">
				<header>
					<h3>Accepted Findings</h3>
					<span class="meta">who accepted each, and why</span>
				</header>
				{#snippet entry(each: Accepted, i: number)}
						{@const stands = each.people.filter((one) => !one.void)}
						<li class="finding"><span class="chip">{stands.length ? 'ACCEPTED' : 'VOID'}</span> {words(each.shown)}
							{#if each.people.length > 1}<ul class="openlist" data-testid="accepted-by">{#each each.people as one, k (k)}<li>{@render acceptance(one)}</li>{/each}</ul>{:else}<p>{@render acceptance(each.people[0])}</p>{/if}
							{#if !stands.length}<!-- nothing that stands is left to withdraw -->{:else if s.canWithdraw && s.withdrawing !== each.finding}<div class="acts"><button class="btn sm" data-testid="withdraw" aria-label="Withdraw the acceptance of {words(each.shown)}" title="The finding is open again, and the record keeps both acts" disabled={s.settling} onclick={() => void openWithdraw(each.finding)}>Withdraw</button></div>
							{:else if s.canWithdraw}
								<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
								<form class="accept" data-testid="withdraw-form" aria-label="Withdraw this acceptance" onsubmit={(e) => (e.preventDefault(), void withdrawNow())} onkeydown={(e) => e.key === 'Escape' && (e.stopPropagation(), void closeWithdraw(i))}>
									{#if stands.length > 1}
										<p>The finding is open again once nobody's acceptance of it is left, and the record keeps that it was accepted and that this was withdrawn.</p>
										<fieldset class="reads whose" data-testid="withdraw-whose">
											<legend>Whose acceptance is withdrawn</legend>
											{#each stands as one, k (k)}<label class="tickrow"><input type="radio" name="withdraw-whose" value={one.name} checked={s.withdrawsOf === one.name} onchange={() => s.withdrawOf(one.name)} /> <span class="name">{one.name}</span></label>{/each}
										</fieldset>
									{:else}<p>The finding is open again, and the record keeps that it was accepted and that this was withdrawn.</p>{/if}
									<label>Withdrawn by<input class="field" autocomplete="off" aria-label="Withdrawn by" data-testid="withdraw-by" bind:value={s.by} /></label>
									<label>Why (may be blank)<input class="field" autocomplete="off" aria-label="Why" data-testid="withdraw-why" bind:value={s.why} /></label>
									{#if s.notDone}<p class="error" role="alert">{sentence(s.notDone)}</p>{/if}
									<div class="acts"><button class="btn primary sm" type="submit" disabled={s.settling}>{s.running ? 'Withdrawing' : 'Withdraw It'}</button><button class="btn ghost sm" type="button" onclick={() => void closeWithdraw(i)}>Cancel</button></div>
								</form>
							{/if}
						</li>
				{/snippet}
				{#if accepted.stand.length}<ul class="findings">{#each accepted.stand as each, i (i)}{@render entry(each, i)}{/each}</ul>{:else}<p class="muted">None counts now.</p>{/if}
				{#if accepted.void.length}<details data-testid="accepted-void"><summary>{count(accepted.void.length, 'acceptance')} no longer counted, from earlier revisions or of what has changed since</summary><ul class="findings">{#each accepted.void as each, i (i)}{@render entry(each, i)}{/each}</ul></details>{/if}
			</section></PaneGuard>
		{/if}

		{#if atIssue && (s.sheetLines || s.linesError)}
			{@const lines = s.sheetLines ?? []}
			{@const found = lines.filter((each) => !each.addedBy)}
			{@const added = lines.filter((each) => each.addedBy)}
			{@const known = lines.filter((each) => each.known).length}
			<PaneGuard of={s.sheetLines}><section class="panel" data-testid="sheet-lines">
				<header>
					<h3>Assumptions and Known Differences</h3>
					<span class="meta">{count(lines.length - known, 'assumption')}, {count(known, 'known difference')}</span>
				</header>
				<p class="muted">{s.openRecord ? 'The sheet will list these, and the signature covers them.' : 'The sheet lists these, and the signature covers them.'}</p>
				{#if s.linesError}<p class="error" role="alert">The list could not be read: {sentence(s.linesError)}</p>{/if}
				{#snippet entry(each: SheetLine)}
					<li class="finding"><span class="chip">{each.known ? 'Known difference' : 'Assumption'}</span> {words(each.says)}
						{#if each.records}<span class="meta">Of {count(Number(each.records), 'record')}.</span>{/if}
						{#if each.addedBy}<p>Added by {each.addedBy.startsWith('Agent ') ? `an agent, ${each.addedBy.slice(6)}` : each.addedBy}, {each.at}.</p>{/if}
						{#if s.canAddLine && each.number}
							{#if s.lineForm === each.number}{@render form()}
							{:else}<div class="acts"><button class="btn sm" data-testid="line-take-back" aria-label="Take back the line: {words(each.says)}" title="The line leaves the list, and the record keeps both acts" disabled={s.settling} onclick={() => void openLine(each.number)}>Take Back</button></div>{/if}
						{/if}
					</li>
				{/snippet}
				{#snippet form()}
					{@const adds = s.lineForm === 'add'}
					<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
					<form class="accept" data-testid="line-form" aria-label={adds ? 'Add a line to the list' : 'Take back this line'} onsubmit={(e) => (e.preventDefault(), void settleLine())} onkeydown={(e) => e.key === 'Escape' && (e.stopPropagation(), void closeLine())}>
						{#if adds}
							<label>Line, one sentence<textarea class="field" rows="2" data-testid="line-says" bind:value={s.lineSays}></textarea></label>
							<fieldset class="reads whose">
								<legend>It is</legend>
								<label class="tickrow"><input type="radio" name="line-kind" checked={!s.lineKnown} onchange={() => (s.lineKnown = false)} /> An assumption</label>
								<label class="tickrow"><input type="radio" name="line-kind" data-testid="line-known" checked={s.lineKnown} onchange={() => (s.lineKnown = true)} /> A known difference</label>
							</fieldset>
						{/if}
						<label>{adds ? 'Added by' : 'Taken back by'}<input class="field" autocomplete="off" data-testid="line-by" bind:value={s.by} /></label>
						{#if s.notDone}<p class="error" role="alert">{sentence(s.notDone)}</p>{/if}
						<div class="acts"><button class="btn primary sm" type="submit" data-testid="line-settle" disabled={s.settling}>{adds ? 'Add It' : 'Take It Back'}</button><button class="btn ghost sm" type="button" onclick={() => void closeLine()}>Cancel</button></div>
					</form>
				{/snippet}
				{#if found.length}
					<details class="findings" data-testid="lines-found" open={found.length <= 6}>
						<summary>{count(found.length, 'line')} the findings say</summary>
						<ul class="findings">{#each found as each, i (i)}{@render entry(each)}{/each}</ul>
					</details>
				{/if}
				{#if added.length}<h4>Added by Hand</h4><ul class="findings" data-testid="lines-added">{#each added as each, i (i)}{@render entry(each)}{/each}</ul>{/if}
				{#if !lines.length && !s.linesError}<p class="muted">The list is empty.</p>{/if}
				{#if s.canAddLine}{#if s.lineForm === 'add'}<div class="findings">{@render form()}</div>{:else}<div class="acts"><button class="btn sm" data-testid="line-add" disabled={s.settling} onclick={() => void openLine('add')}>Add a Line</button></div>{/if}{/if}
			</section></PaneGuard>
		{/if}

		{#if s.superseded.length}
			<section class="panel" data-testid="superseded">
				<details>
					<summary>{count(s.superseded.length, 'finding')} of steps that were replaced since</summary>
					<p class="muted">Kept for the record. They hold no issue and ask for nothing.</p>
					<ul class="findings">
						{#each s.superseded as each, i (i)}<li class="finding"><span class="chip">Superseded</span> {words(each.said)}<p>{#each each.steps as number, k (k)}<button class="link" onclick={() => showStep(number)}>Step {number}</button>{' '}{/each}{#if each.by}replaced by <button class="link" onclick={() => showStep(each.by)}>step {each.by}</button>{/if}</p></li>{/each}
					</ul>
				</details>
			</section>
		{/if}

		{#if s.event}
			{#if s.record?.derives?.revision && issuedHere.length && !atIssue}{@render sheet()}{/if}
			<PaneGuard of={s.steps}><section class="panel" data-testid="record">
				<header>
					<h3>Record</h3>
					<span class="meta">every step, what it made, and who chose it</span>
				</header>
				{#if s.steps.length}
					<table>
						<thead><tr><th>Step</th><th>Stage</th><th>What was done</th><th>Chosen by</th></tr></thead>
						<tbody>
							{#each s.steps as step, i (i)}
								{@const stale = s.stale.get(step.number)}
								{@const did = didSaid(step, issuedObjects)}
								<tr data-testid="record-step" data-step={step.number} tabindex="-1">
									<td class="mono">{step.number}{#if stale}<br /><span class="chip blocks" data-testid="step-stale">! STALE</span>{/if}</td>
									<td>{step.stage}</td>
									<td>
										{step.done}{#if step.made}{` ${did.verb} `}{#each step.makes as made, k (k)}<button class="link" class:then={k < step.makes.length - 1 || !!did.read} onclick={() => s.showObject(made)}>{made}</button>{' '}{/each}{/if}{#if did.read}{step.made ? 'from' : ', from'} {did.read}{/if}
										{#if stale}<p>{#each stale.rests as rest, k (k)}It rests on {rest.on}, which {#if rest.by}<button class="link" onclick={() => showStep(rest.by)}>step {rest.by}</button> replaced{:else}was replaced{/if}{rest.now === rest.on ? '' : ` with ${rest.now}`}.{' '}{/each}</p>{/if}
										{#each step.facts as each, k (k)}<p data-testid="step-fact"><span class="does">{each.fact}:</span> {sentence(each.said)}</p>{/each}
										{#if step.byHand}<p class="muted" data-testid="step-by-hand">◇ Recorded by hand{step.notAgain ? `. It cannot be done again: ${step.notAgain.replace(/^It was recorded by hand, and /, '')}` : ''}</p>{/if}
										{#if step.note}
											{@const [note, more] = opened(step.note)}
											<p class="muted unbroken">{note}</p>
											{#if more}<details data-testid="step-note-more"><summary>More about this step</summary><p class="muted unbroken">{more}</p></details>{/if}
										{/if}
										{#if s.removing === step.number && s.canRemove}
											<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
											<div class="ask" role="group" aria-label="Remove step {step.number}" data-testid="remove-ask" onkeydown={(e) => e.key === 'Escape' && (e.stopPropagation(), void askRemove(null))}>
												<p>Remove step {step.number}?{removal(step)} The record keeps the step and who removed it.</p>
												{#if s.notDone}<p class="error" role="alert">{sentence(s.notDone)}</p>{/if}
												<div class="acts"><button class="btn sm" data-testid="remove-step" disabled={s.settling} onclick={() => void press(s.removeStep())}>Remove Step {step.number}</button><button class="btn ghost sm" onclick={() => void askRemove(null)}>Keep It</button></div>
											</div>
										{/if}
										{#if step.chosen.length}
											<details>
												<summary>{count(step.chosen.length, 'value')}</summary>
												<ul class="values">
													{#each step.chosen as each, k (k)}
														<li><span class="chip {each.by.toLowerCase()}">{each.by}</span> {each.param}: <span class="mono">{s.valueWords(step, each)}</span>{#if each.name}<span class="meta">, {each.name}</span>{/if}</li>
													{/each}
												</ul>
											</details>
										{/if}
									</td>
									<td class="by">{#each choosers(step) as by (by)}<span class="chip {by.toLowerCase()}" data-testid="chosen-{by.toLowerCase()}">{by}</span>{' '}{/each}<div class="again">{#if s.canDoAgain(step.number)}<button class="btn sm" data-testid="step-again-{step.number}" title="Open the form of this step on the values it was run with" onclick={() => (s.doStepAgain(step.number), void toForm())}>Do Again</button>{/if}{#if s.canRemove}{' '}<button class="btn ghost sm" data-testid="step-remove-{step.number}" aria-label="Remove step {step.number}" title="Take this step out. The record keeps that it was there" disabled={s.settling} onclick={() => void askRemove(step.number)}>Remove</button>{/if}</div></td>
								</tr>
							{/each}
						</tbody>
					</table>
				{:else}
					<p class="muted">{unread ? (s.stagesError ? 'The record could not be read.' : 'Reading the record.') : s.record ? 'No step yet. Each operation applied at a stage is written here with what it read, what it made and who chose each value.' : 'No derivation is started for this event.'}</p>
				{/if}
				{#if s.noLonger.length}
					<details class="about" data-testid="no-longer">
						<summary>{s.noLonger.length} {s.noLonger.length === 1 ? 'entry' : 'entries'} no longer in the record</summary>
						<ul class="findings">{#each s.noLonger as each, i (i)}<li><span class="chip">{each.became}</span> {each.was ? `Step ${each.was}, ` : ''}{words(each.what)}<span class="meta">{each.by ? ` By ${each.by}` : ''}{each.at ? `, ${clockSaid(each.at)}` : ''}</span></li>{/each}</ul>
					</details>
				{/if}
			</section></PaneGuard>

			<PaneGuard of={s.planned}><section class="panel" data-testid="will-issue">
				<header><h3>What This Environment Issues</h3>{#if s.canCompare}<button class="btn sm" data-testid="compare-revisions" title="Two issued revisions on one axis, and the difference between them" onclick={() => (s.compare(), void toForm())}>Compare Revisions</button>{/if}</header>
				<table class="plan">
					<thead><tr><th>Event</th><th>Specified as</th><th>In the life</th><th>Status</th><th>Issued</th><th>Needs</th></tr></thead>
					<tbody>
						{#each s.events as event, i (i)}
							{@const plan = s.planned.find((each) => each.event === event.name)}
							<tr class:on={event.name === s.event.name} aria-current={event.name === s.event.name ? 'true' : undefined}>
								<td class="nowrap" data-label="Event">{event.name}</td>
								<td data-label="Specified as">{event.form}</td>
								<td class="nowrap" data-label="In the life"><span title="{event.total_s} s">{timeSaid(event.total_s)}</span></td>
								<td data-label="Status">{plan?.status ?? unread ?? ''}</td>
								<td data-label="Issued"><div>
									{#each s.named(event.name, plan?.issued ?? []) as each, k (k)}
										<p class="issue" data-testid="issued-revision">{each.label}</p>
									{:else}{unread ?? 'nothing yet'}{/each}
									{#if event.change?.words}<p>{against(event.change)}</p>{/if}
								</div></td>
								<td data-label="Needs">{(plan?.needs ?? event.needs) || (unread ?? 'nothing')}</td>
							</tr>
						{/each}
					</tbody>
				</table>
				<p class="muted">A source that is a table or a model's prediction keeps its tag here and in the record, so the reader can see what was measured.</p>
			</section></PaneGuard>
		{:else if (!selectedViews.length || s.selectionAway) && !s.result}
			<p class="muted">What the environment issues, and the record of how, are shown here once it has an event.</p>
		{/if}
	</main>
</div>

<style>
	.specify {
		display: grid;
		/* the form takes more of a wide window: at 1920 it is half as wide again as at 1100 */
		grid-template-columns: clamp(232px, 19vw, 316px) clamp(288px, 26vw, 480px) minmax(0, 1fr);
		height: 100%;
		min-height: 0;
	}

	.col {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
		background: var(--bg-1);
		border-right: 1px solid var(--line-1);
		font-size: var(--text-sm);
	}
	.colhead {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--sp-2);
		padding: var(--sp-3) var(--sp-4) var(--sp-2);
	}
	.meta {
		color: var(--text-3);
		font-size: var(--text-xs);
		font-weight: 400;
	}
	.recordwhole {
		margin: 0;
		padding: 0 var(--sp-4) var(--sp-2);
	}
	.records {
		width: auto;
		min-width: 0;
	}
	.understood {
		flex: 0 1 auto;
		min-height: 1.9em;
		max-height: 30%;
		overflow-y: auto;
		padding: var(--sp-2) var(--sp-4);
		border-top: 1px solid var(--line-1);
		font-size: var(--text-xs);
	}
	.understood h4,
	.understood p {
		margin: 0;
	}
	.understood dl {
		display: grid;
		gap: 4px;
		margin: var(--sp-1) 0;
	}
	/* a value beside its label where both fit on a line; under it, at full width, where they do not */
	.understood dl > div {
		display: flex;
		flex-wrap: wrap;
		gap: 0 var(--sp-3);
	}
	.understood dt {
		min-width: 55%;
		color: var(--text-2);
	}
	.understood dd {
		min-width: 0;
		margin: 0;
		overflow-wrap: break-word;
	}
	.lifename {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		padding: 0 var(--sp-4) var(--sp-2);
		white-space: nowrap;
	}
	h3 {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}
	.scroll {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 0 var(--sp-3) var(--sp-3);
	}
	/* the form has its room first: what stands over the buttons gives way, and scrolls in itself */
	.derivation > .scroll {
		flex: 1 0 min(200px, 34%);
	}
	/* the stages inside the form's own scroll keep the edges they have above it */
	.within {
		margin: 0 calc(-1 * var(--sp-3));
	}
	.understood summary {
		color: var(--text-2);
		font-weight: var(--weight-strong);
		cursor: pointer;
	}
	.reading:focus {
		outline: none;
	}
	.colfoot {
		flex: none;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-3);
		border-top: 1px solid var(--line-1);
	}
	.keys {
		white-space: nowrap;
	}
	.formhead {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
	}
	.formhead h3 {
		flex: 1;
		min-width: 0;
	}
	.muted {
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.name {
		min-width: 0;
		overflow-wrap: anywhere;
	}

	/* a source's name and the unit it was measured on go to the next line rather than be cut */
	.source {
		flex-wrap: wrap;
	}
	.reads .tag {
		margin-left: 2px;
		vertical-align: middle;
	}
	.unstated {
		flex: none;
		color: var(--text-2);
		font-size: var(--text-2xs);
		font-style: italic;
	}

	.event {
		margin-bottom: 6px;
		overflow: hidden;
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}
	.event.on {
		border-color: var(--blue-line);
		box-shadow: 0 0 0 2px var(--blue-weak);
	}
	.eventhead,
	.source {
		display: flex;
		align-items: center;
		gap: 7px;
		width: 100%;
		padding: 6px 8px;
		color: var(--text-1);
		background: none;
		border: 0;
		text-align: left;
	}
	.eventhead {
		flex-wrap: wrap;
		font-weight: var(--weight-strong);
	}
	.eventhead .meta {
		margin-left: auto;
	}
	/* a line breaks between what is said of an event, and never in its time */
	.eventhead .lasts {
		white-space: nowrap;
	}
	.event.on .eventhead {
		background: var(--blue-weak);
	}
	.source {
		padding: 4px 8px 4px 24px;
		color: var(--text-2);
		border-top: 1px solid var(--line-1);
	}
	.eventhead:hover,
	.source:hover,
	.stage:hover {
		background: var(--bg-3);
	}
	/* under the source it is of, whose own row is one button */
	.setorigin {
		margin: 0 8px 5px 24px;
		font-size: var(--text-2xs);
	}
	.source.picked {
		color: var(--text-1);
		background: var(--bg-4);
		font-weight: var(--weight-medium);
	}

	.tag,
	.chip {
		flex: none;
		display: inline-block;
		padding: 3px 5px;
		color: var(--text-2);
		background: var(--bg-3);
		border: 1px solid var(--line-3);
		border-radius: 3px;
		font-size: 9.5px;
		font-weight: var(--weight-strong);
		letter-spacing: 0.05em;
		line-height: 1;
		white-space: nowrap;
	}
	.tag.of-model,
	.chip.person,
	.chip.approved {
		color: var(--blue-1);
		background: var(--blue-weak);
		border-color: var(--blue-line);
	}
	.tag svg {
		margin-left: 5px;
		vertical-align: middle;
	}
	.tag line {
		stroke: currentColor;
		stroke-width: 1.6;
	}
	.tag.sim,
	.chip.agent {
		color: var(--amber-1);
		border-color: var(--amber-line);
	}
	.tag.sim {
		background: repeating-linear-gradient(135deg, var(--amber-weak) 0 4px, transparent 4px 8px);
	}

	.stages {
		flex: none;
		margin: 0;
		padding: 0 var(--sp-3) var(--sp-3);
		border-bottom: 1px solid var(--line-1);
		list-style: none;
	}
	.stage {
		display: flex;
		align-items: center;
		gap: 9px;
		width: 100%;
		padding: 5px 7px;
		color: var(--text-2);
		background: none;
		border: 1px solid transparent;
		border-radius: var(--radius-md);
		text-align: left;
	}
	.stage.on {
		color: var(--text-1);
		background: var(--bg-2);
		border-color: var(--blue-line);
		font-weight: var(--weight-strong);
	}
	.number {
		flex: none;
		display: grid;
		place-items: center;
		width: 20px;
		height: 20px;
		color: var(--text-3);
		border: 1.4px solid var(--line-3);
		border-radius: 50%;
		font-family: var(--font-mono);
		font-size: 10.5px;
	}
	.stage.on .number {
		color: var(--blue-2);
		border-color: var(--blue-2);
	}
	.stage.done .number {
		color: var(--bg-1);
		background: var(--text-2);
		border-color: var(--text-2);
	}
	.state {
		margin-left: auto;
		color: var(--text-3);
		font-size: 10.5px;
		font-weight: 400;
		white-space: nowrap;
	}
	.stage.attention .state {
		color: var(--amber-1);
		font-weight: var(--weight-strong);
	}

	.uptodate {
		flex: none;
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 4px var(--sp-2);
		padding: var(--sp-2) var(--sp-3);
		border-bottom: 1px solid var(--line-1);
		font-size: var(--text-xs);
	}
	.uptodate p {
		flex-basis: 100%;
		margin: 0;
	}
	.ask {
		margin: 6px 0;
		padding: 6px 8px;
		border: 1px solid var(--line-3);
		border-radius: var(--radius-md);
	}
	.runall {
		display: flex;
		flex: none;
		flex-wrap: wrap;
		gap: 4px;
		padding: var(--sp-2) var(--sp-3);
		border-bottom: 1px solid var(--line-1);
	}
	/* names the step it takes back, which may be longer than the column is wide */
	.runall [data-testid='undo-last'] {
		max-width: 100%;
		height: auto;
		min-height: 24px;
		white-space: normal;
		text-align: left;
	}
	.flow li + li {
		margin-top: 8px;
	}
	.flow p {
		margin: 3px 0 0;
	}
	.form {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-3) 4px 0;
	}
	.matrix {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: var(--sp-2);
		margin-top: var(--sp-3);
	}
	.choose {
		display: flex;
		flex-direction: column;
		gap: 4px;
		color: var(--text-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
	}
	/* a digest has no place to break, and would push the columns after it out of the panel */
	.unbroken {
		overflow-wrap: anywhere;
	}
	.note {
		padding: 6px 8px;
		color: var(--text-2);
		border-left: 2px solid var(--line-3);
		font-size: var(--text-xs);
	}
	.path {
		overflow-wrap: anywhere;
	}
	.suggested {
		padding: 7px 9px;
		color: var(--text-2);
		background: var(--amber-weak);
		border: 1px dashed var(--amber-line);
		border-radius: var(--radius-md);
		font-size: var(--text-xs);
	}
	.values {
		margin: 4px 0 0;
		padding: 0;
		list-style: none;
	}
	.finding + .finding {
		margin-top: 10px;
	}
	/* the members of a kind, inside the line that counts them */
	.kind .findings {
		margin: 8px 0 0 12px;
	}
	.finding p {
		margin: 3px 0 0;
	}
	.findings {
		margin: 0 0 var(--sp-3);
		padding: 0;
		font-size: var(--text-xs);
		list-style: none;
		/* a finding names every channel it is of: a long name breaks before it is cut */
		overflow-wrap: anywhere;
	}
	h4 {
		margin: 0 0 4px;
		color: var(--text-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
	}
	.chip.blocks {
		color: var(--amber-1);
		background: var(--amber-weak);
		border-color: var(--amber-line);
	}
	.acts {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		margin-top: 5px;
	}
	.accept {
		display: flex;
		flex-direction: column;
		gap: 5px;
		margin-top: 6px;
	}
	.accept label {
		display: flex;
		flex-direction: column;
		gap: 3px;
		max-width: 420px;
	}
	.issue {
		margin: 0;
	}
	.does {
		color: var(--text-1);
		font-weight: var(--weight-medium);
	}
	.reads {
		display: flex;
		flex-direction: column;
		gap: 5px;
		min-width: 0;
		margin: 0;
		padding: 0;
		border: 0;
	}
	.alladding {
		display: flex;
		flex-direction: column;
		gap: 5px;
		max-height: 12rem;
		overflow-y: auto;
	}
	.reads legend {
		padding: 0 0 4px;
		color: var(--text-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
	}
	.reads label {
		display: flex;
		align-items: flex-start;
		gap: 6px;
	}
	/* the box beside the first line of its words, in the middle of it */
	.reads label input {
		flex: none;
		height: 1lh;
		margin-block: 0;
	}
	tr:focus {
		outline: 2px solid var(--blue-2);
		outline-offset: -2px;
	}
	td p {
		margin: 3px 0 0;
	}
	.steps {
		margin: 4px 0 0;
		padding: 0;
		list-style: none;
	}
	.steps li + li {
		margin-top: 3px;
	}
	.error {
		padding: 6px 8px;
		color: var(--amber-2);
		background: var(--amber-weak);
		border-left: 2px solid var(--amber-2);
		border-radius: var(--radius-sm);
		font-size: var(--text-xs);
	}
	/* said over Apply, and never so long that the form behind it has no room */
	.error.foot {
		flex: none;
		max-height: 30%;
		overflow-y: auto;
	}
	/* under the line that parts the form from its footer, and of the footer: not a hint of the field above */
	.nopreview {
		flex: none;
		margin: 0;
		padding: 8px var(--sp-4) 0;
		border-top: 1px solid var(--line-1);
	}
	.lifetitle {
		padding: 0 var(--sp-4) var(--sp-2);
	}
	.runall .meta {
		flex: 1;
	}
	.tickrow,
	.accept .tickrow {
		display: flex;
		flex-flow: row nowrap;
		gap: 6px;
		align-items: baseline;
		max-width: none;
	}
	/* a name beside its button, on one line with it */
	.whose .tickrow {
		align-items: flex-start;
	}
	.reads.whose {
		gap: 8px;
	}
	.about {
		margin: 2px 0 8px;
		font-size: var(--text-xs);
	}
	.openlist {
		margin: 0;
		padding-left: 16px;
	}
	.openlist + p {
		margin: 8px 0 12px;
	}
	.openlist li + li {
		margin-top: 4px;
	}
	.more {
		margin: 4px 0 10px 12px;
	}
	.finding:focus,
	h3:focus {
		outline: 2px solid var(--blue-2);
		outline-offset: 2px;
		scroll-margin-top: 8px;
	}
	.again {
		margin-bottom: 4px;
		white-space: nowrap;
	}
	.link {
		/* a link of several lines starts where the text beside it does */
		text-align: left;
		padding: 0;
		color: var(--blue-1);
		background: none;
		border: 0;
		font: inherit;
		text-decoration: underline;
	}

	/* the name over its button: beside it, a long one is a column of single words */
	.sheetrow {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		align-items: flex-start;
		margin: 0 0 10px;
	}
	.sheetrow > span {
		flex: 1 0 100%;
	}
	.nopreview ~ .colfoot {
		border-top: 0;
	}
	/* Read out, not seen. */
	.said {
		position: absolute;
		width: 1px;
		height: 1px;
		margin: 0;
		overflow: hidden;
		clip-path: inset(50%);
	}
	.oprogress {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-2) var(--sp-3);
		font-size: var(--text-xs);
		color: var(--text-2);
	}
	.oprogress progress {
		flex: 1;
		min-width: 0;
		height: 6px;
		accent-color: var(--accent);
	}
	/* here the links stand with their specification, and not at the foot of a tree */
	.testlinks :global(.tests) {
		position: static;
		max-height: none;
	}
	.view :global(.strip dt) {
		overflow: visible;
		white-space: normal;
	}
	.stage:focus-visible {
		outline: 2px solid var(--blue-2);
		outline-offset: -1px;
	}
	.reading {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
		min-height: 0;
		overflow-y: auto;
		padding: var(--sp-4) var(--sp-5) var(--sp-6);
	}
	.panel {
		flex: none;
		min-width: 0;
		padding: var(--sp-3) var(--sp-4);
		overflow-x: auto;
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
	}
	.panel > header {
		display: flex;
		align-items: center;
		gap: var(--sp-3);
		margin-bottom: var(--sp-2);
	}
	.views > header .btn {
		margin-left: auto;
	}
	.view + .view,
	.view + p,
	p + .view {
		margin-top: var(--sp-3);
	}
	.view.drawn {
		display: flex;
		flex-direction: column;
		height: 380px;
	}
	/* its legend and its title take the lines they need, under a plot of one height */
	.view.curves {
		height: auto;
		min-height: 380px;
	}
	.view.drawn > :global(*) {
		flex: 1;
		min-height: 0;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: var(--text-xs);
	}
	th {
		padding: 5px 6px;
		color: var(--text-3);
		border-bottom: 1px solid var(--line-2);
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.04em;
		text-align: left;
		text-transform: uppercase;
	}
	td {
		padding: 5px 6px;
		overflow-wrap: anywhere;
		border-bottom: 1px solid var(--line-1);
		vertical-align: top;
	}
	tr.on td {
		background: var(--blue-weak);
		font-weight: var(--weight-medium);
	}
	/* nothing in the record is cut: its words wrap, and a name breaks within a line as words do */
	td {
		overflow-wrap: break-word;
	}
	td .link {
		display: inline;
		text-align: left;
		white-space: normal;
	}
	/* the comma after a name is the name's own, so a name of two lines does not leave it on a third */
	td .link.then::after {
		content: ',';
		display: inline-block;
	}
	.by .chip {
		margin: 0 0 3px;
	}
	.nowrap {
		white-space: nowrap;
	}
	details summary {
		color: var(--text-3);
		cursor: pointer;
	}
	.values li {
		padding: 2px 0;
	}

	/* a low window: the stages take a line each and no more, so that the form has the room */
	@media (max-height: 860px) {
		.stages {
			padding-bottom: var(--sp-1);
		}
		.stage {
			padding-block: 1px;
		}
		.number {
			width: 17px;
			height: 17px;
		}
		.runall,
		.colfoot {
			padding-block: 6px;
		}
		.colhead {
			padding-block: var(--sp-2) 4px;
		}
	}

	@media (max-width: 1240px) {
		.specify {
			grid-template-columns: 232px 300px minmax(0, 1fr);
		}
		/* Preview, Apply and Suggest on one line */
		.keys {
			display: none;
		}
		.colfoot {
			padding-inline: var(--sp-2);
			gap: 2px;
		}
		.colfoot .btn.sm {
			padding-inline: 5px;
		}
		.eventhead .meta {
			margin-left: 0;
		}
		.source {
			padding-left: 8px;
		}
		/* a name that goes to a line below stays nearer its own box than the next one's */
		.reads {
			gap: 18px;
		}
		/* six columns of words leave a word to a line here: each event is stacked, its headings beside */
		.plan thead {
			display: none;
		}
		.plan tbody,
		.plan tr {
			display: block;
		}
		.plan tr {
			padding: var(--sp-1) 0;
			border-bottom: 1px solid var(--line-1);
		}
		.plan td {
			display: grid;
			grid-template-columns: 96px minmax(0, 1fr);
			gap: var(--sp-2);
			padding-block: 2px;
			border: 0;
		}
		.plan td::before {
			color: var(--text-2);
			font-weight: var(--weight-regular);
			content: attr(data-label);
		}
	}
</style>
