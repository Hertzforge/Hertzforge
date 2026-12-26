<script lang="ts">
	/**
	 * A panel built from an operation descriptor: number, integer, enum, boolean and string
	 * parameters, with units, ranges and dataset-driven options. Values bind out; the parent
	 * decides when to run. Errors are words beside the field, never a color alone.
	 */
	import { tick } from 'svelte';
	import { clipped } from './clipped';
	import type { ParamDescriptor } from '$lib/protocol/types';
	import LevelField from './LevelField.svelte';
	import PairsField from './PairsField.svelte';
	import RowsField from './RowsField.svelte';
	import { columnsOf, comparedOf, levelHow, motionOf, neededWhen, readsApart, readShakers, SHAKER_COLUMNS, whyNone, writeShakers } from './told';
	import { holdsNothing, notItsUnit, optionsFor, otherUnit, parseQuantity, rangeHint, readNote, readNumber, shareOf, takesLines, validate, withUnit, type ParamValues } from './params';

	interface Props {
		params: ParamDescriptor[];
		values: ParamValues;
		/** Show errors only after the user has touched a field or tried to run. */
		showAllErrors?: boolean;
		layout?: 'stack' | 'row';
		disabled?: boolean;
		idPrefix?: string;
		/** data-testid on each field is `<testidPrefix>-<param name>`. */
		testidPrefix?: string;
		/** A form that applies as it goes: called when a changed field is left, or a choice made. */
		oncommit?: () => void;
		/** A field with `suggest`: its value asked for, the button beside it pressed; null when none came. */
		onsuggest?: (p: ParamDescriptor) => Promise<number | string | null>;
		/** Words under a field, by its name: why its value was suggested, or what the choice means. */
		notes?: Record<string, { lead?: string; text: string }>;
		/** What is wrong with a value beyond what its descriptor says, by the field's name. */
		problems?: Record<string, string>;
		/** What the service refused of the values as they stand, by the field it named: said whether or not the field was touched. */
		refusals?: Record<string, string>;
		/** The unit a bare number is read in, in words, by the field's name (`readIn`): such a field takes a unit typed after its number. */
		readAs?: Record<string, string>;
		/** A field of names and values, by its name, and the field that says who chose each: one row holds both. */
		choosers?: Record<string, string>;
		/** The fields the form cannot run without, marked by a word before it is tried. */
		required?: string[];
		/** What a field that is typed can be picked from, by its name; `many` for a list of them. */
		choices?: Record<string, { many: boolean; heading: string; options: { value: string; label: string }[] }>;
		/** The heading each option of a long list is under, by the field and then the option's value. */
		heads?: Record<string, Record<string, string>>;
		/** What is suggested for a field and not taken yet, in words, by its name; taken by the button beside it. */
		offers?: Record<string, string>;
		ontake?: (name: string) => void;
		/** A person worked in a field, by its name, whether or not its value came out another. */
		onedit?: (name: string) => void;
	}

	let {
		params,
		values = $bindable(),
		showAllErrors = false,
		layout = 'stack',
		disabled = false,
		idPrefix = 'pf',
		testidPrefix = 'param',
		oncommit,
		onsuggest,
		notes = {},
		problems = {},
		refusals = {},
		readAs = {},
		choosers = {},
		required = [],
		choices = {},
		heads = {},
		offers = {},
		ontake,
		onedit
	}: Props = $props();

	let suggesting = $state<string | null>(null);
	/** The value a field's request says, filled in, as if typed. */
	async function suggestFor(p: ParamDescriptor) {
		if (!onsuggest || suggesting) return;
		suggesting = p.name;
		try {
			const value = await onsuggest(p);
			if (value !== null) {
				delete drafts[p.name];
				values[p.name] = value;
				touched[p.name] = true;
				commit();
			}
		} finally {
			suggesting = null;
		}
	}

	/** The button that took a suggestion goes with it: its field has the focus. */
	async function toField(id: string) {
		await tick();
		const field = document.getElementById(id);
		(field?.matches('input, select, textarea') ? field : field?.querySelector<HTMLElement>('[aria-checked="true"], input:checked, button, input'))?.focus({ preventScroll: true });
	}

	/** The values last applied, so leaving a field that did not change applies nothing. */
	let applied = JSON.stringify(values);
	function commit() {
		if (!oncommit) return;
		const now = JSON.stringify(values);
		if (now === applied) return;
		applied = now;
		oncommit();
	}

	/** Text being typed into number fields, so "1." or "-" can sit there while editing. */
	let drafts = $state<Record<string, string>>({});
	let touched = $state<Record<string, boolean>>({});
	/** The closed choices whose words their own edge cuts off: those are said whole under the field. */
	let cut = $state<Record<string, boolean>>({});

	function errorFor(p: ParamDescriptor): string | null {
		// a unit that cannot be of this field is said while it is typed
		const wrong = takesUnit(p) ? notItsUnit(p, drafts[p.name] ?? values[p.name]) : null;
		if (wrong) return wrong;
		if (refusals[p.name]) return refusals[p.name];
		if (!showAllErrors && !touched[p.name]) return null;
		return (takesUnit(p) ? null : otherUnit(p, drafts[p.name])) ?? validate(p, values[p.name], takesUnit(p)) ?? problems[p.name] ?? null;
	}

	/** The unit a number is read in: said once a bare one is typed, for the unit already stands in the field. */
	function unitOf(p: ParamDescriptor): string {
		const said = readNote(p, readAs[p.name], values[p.name]);
		return p.type === 'number' && p.unit && said.startsWith('No unit typed') && drafts[p.name] === undefined && (holdsNothing(values[p.name]) || Object.is(values[p.name], p.default) || !!notes[p.name]?.lead?.startsWith('Kept')) ? '' : said;
	}

	/** The first field with a bare number typed: the unit of each stands beside it, so a form says it once. */
	const saysBare = $derived(params.find((p) => p.type === 'number' && readAs[p.name] && unitOf(p).startsWith('No unit typed'))?.name);
	function unitSaid(p: ParamDescriptor): string {
		const said = unitOf(p);
		return p.type === 'number' && p.unit && p.name !== saysBare && said.startsWith('No unit typed') ? '' : said;
	}

	/** A field's label; of a motion's level without the ways to give it, which the choice under it lists. */
	const labelOf = (p: ParamDescriptor): string => (motionOf(p) && p.default === '' ? p.label.replace(/ \(.*\)$/, '') : p.label);
	const takesUnit = (p: ParamDescriptor): boolean => p.type === 'number' && p.name in readAs;
	const read = (p: ParamDescriptor, text: string): number | string => (takesUnit(p) ? parseQuantity(text) : readNumber(p, text));

	function numberText(p: ParamDescriptor): string {
		const v = values[p.name];
		// text that is no quantity stays to be put right, until the value is set from elsewhere
		if (p.name in drafts && Object.is(read(p, drafts[p.name]), v)) return drafts[p.name];
		if (typeof v === 'string' && takesUnit(p)) return v;
		return typeof v === 'number' && Number.isFinite(v) ? String(v) : '';
	}

	function onNumberInput(p: ParamDescriptor, text: string) {
		drafts[p.name] = text;
		values[p.name] = read(p, text);
	}

	function onNumberBlur(p: ParamDescriptor) {
		touched[p.name] = true;
		if (!Number.isNaN(values[p.name])) delete drafts[p.name];
	}

	/** What was typed, picked or pressed in a field is a person's; opening its list of choices is not. */
	function worked(e: Event) {
		const at = e.target as HTMLElement;
		const name = at.closest<HTMLElement>('[data-param]')?.dataset.param;
		if (name && (e.type !== 'click' || at.closest('button:not(.suggest)'))) onedit?.(name);
	}

	function step(p: ParamDescriptor, dir: 1 | -1) {
		onedit?.(p.name);
		const s = p.step ?? (p.type === 'integer' ? 1 : 0.1);
		const written = takesUnit(p) ? withUnit(values[p.name]) : null;
		if (written) {
			// the range is in the field's own unit, so the service checks it
			values[p.name] = `${Number((written.number + dir * s).toPrecision(12))} ${written.unit}`;
			delete drafts[p.name];
			touched[p.name] = true;
			return;
		}
		const cur = typeof values[p.name] === 'number' && Number.isFinite(values[p.name] as number) ? (values[p.name] as number) : (p.min ?? 0);
		let next = Number((cur + dir * s).toPrecision(12));
		if (p.min !== undefined) next = Math.max(p.min, next);
		if (p.max !== undefined) next = Math.min(p.max, next);
		if (p.type === 'integer') next = Math.round(next);
		values[p.name] = next;
		delete drafts[p.name];
		touched[p.name] = true;
	}

	function onNumberKey(p: ParamDescriptor, e: KeyboardEvent) {
		if (e.key === 'ArrowUp') {
			e.preventDefault();
			step(p, 1);
		} else if (e.key === 'ArrowDown') {
			e.preventDefault();
			step(p, -1);
		}
	}

	/** The options of a list under their headings, in the order the headings come. */
	function under(p: ParamDescriptor): { heading: string; options: ReturnType<typeof optionsFor> }[] {
		const of = heads[p.name];
		const opts = optionsFor(p);
		if (!of) return [{ heading: '', options: opts }];
		const names = [...new Set(opts.map((o) => of[String(o.value)] ?? ''))];
		return names.map((heading) => ({ heading, options: opts.filter((o) => (of[String(o.value)] ?? '') === heading) }));
	}

	/** What parts one entry of a list from the next: a line of its own where each is one, and a comma alone where an entry has a space in it. */
	const apart = (p: ParamDescriptor): RegExp => (p.multiline ? /\s*\n\s*/ : choices[p.name].options.some((o) => /\s/.test(o.value)) ? /\s*[,;\n]\s*/ : /[,;\s]+/);
	/** One of the choices beside a typed list, put in it or taken out. */
	function pick(p: ParamDescriptor, value: string) {
		const held = String(values[p.name] ?? '').split(apart(p)).filter(Boolean);
		const next = held.includes(value) ? held.filter((each) => each !== value) : [...held, value];
		// in the order they are listed, and after them what was typed and is not listed
		const listed = choices[p.name].options.map((o) => o.value);
		values[p.name] = [...listed.filter((each) => next.includes(each)), ...next.filter((each) => !listed.includes(each))].join(p.multiline ? '\n' : ', ');
		touched[p.name] = true;
	}

	/** What stands under a field that a reader has to hear with it: the unit it reads, what is wrong, why it is empty and what is said of it. */
	const described = (p: ParamDescriptor, id: string, reads: string, err: string | null): string | undefined =>
		[reads && `${id}-reads`, notes[p.name] && `${id}-note`, p.type === 'enum' && !optionsFor(p).length && `${id}-none`, err && `${id}-err`].filter(Boolean).join(' ') || undefined;

	/** Longer than this, what a choice rests on is folded, so that it does not push the next field away. */
	const LONG = 280;

	/** Short option lists read better as a segmented control than a menu. */
	function segmented(p: ParamDescriptor): boolean {
		const opts = optionsFor(p);
		return opts.length > 0 && opts.length <= 3 && opts.every((o) => o.label.length <= 12);
	}
</script>

<!-- Enter in a field of a form that applies as it goes leaves the field, which applies it -->
<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<div class="form {layout}" onfocusout={commit} oninput={worked} onclick={(e) => (worked(e), (e.target as HTMLElement).closest('button') && commit())} onchange={(e) => (worked(e), (e.target as HTMLElement).tagName === 'SELECT' || (e.target as HTMLInputElement).type === 'checkbox' || (e.target as HTMLInputElement).type === 'radio' ? commit() : undefined)} onkeydown={(e) => oncommit && e.key === 'Enter' && !e.metaKey && !e.ctrlKey && (e.target as HTMLElement).tagName !== 'TEXTAREA' && (e.target as HTMLElement).blur()} role="group">
	{#each params.filter((each) => !Object.values(choosers).includes(each.name)) as p (p.name)}
		{@const id = `${idPrefix}-${p.name}`}
		{@const err = errorFor(p)}
		{@const hint = rangeHint(p)}
		{@const tid = `${testidPrefix}-${p.name}`}
		{@const shakers = p.name === 'shakers' && !!p.multiline && readShakers(String(values[p.name] ?? '')) !== null}
		{@const reads = readAs[p.name] && !shakers && !(motionOf(p) && levelHow(values[p.name]) !== 'level') ? unitSaid(p) : ''}
		<div class="param" data-param={p.name} class:invalid={!!err} class:boolean={p.type === 'boolean'}>
			{#if p.type === 'boolean'}
				<label class="switch" for={id}>
					<input
						{id}
						type="checkbox"
						data-testid={tid}
						role="switch"
						checked={values[p.name] === true}
						{disabled}
						onchange={(e) => ((values[p.name] = e.currentTarget.checked), (touched[p.name] = true))}
					/>
					<span class="track" aria-hidden="true"><span class="thumb"></span></span>
					<span class="label">{p.label}</span>
					<span class="state">{values[p.name] === true ? 'On' : 'Off'}</span>
				</label>
			{:else}
				<label class="label" for={id} id="{id}-label">
					<span>{labelOf(p)}{#if required.includes(p.name)}{' '}<span class="needed" data-testid="{tid}-required">needed</span>{/if}</span>
					{#if hint}<span class="hint num">{hint}</span>{/if}
				</label>
				{#if p.type === 'number' || p.type === 'integer'}
					<div class="numeric" style:--unit-length="{p.unit?.length ?? 0}ch">
						<input
							{id}
							class="field num"
							data-testid={tid}
							type="text"
							inputmode={p.type === 'integer' ? 'numeric' : takesUnit(p) ? 'text' : 'decimal'}
							autocomplete="off"
							spellcheck="false"
							value={numberText(p)}
							{disabled}
							aria-invalid={!!err}
								aria-required={required.includes(p.name) || undefined}
							aria-describedby={described(p, id, reads, err)}
							oninput={(e) => onNumberInput(p, e.currentTarget.value)}
							onblur={() => onNumberBlur(p)}
							onkeydown={(e) => onNumberKey(p, e)}
						/>
						{#if p.unit && !(takesUnit(p) && withUnit(values[p.name]))}<span class="unit">{p.unit}</span>{/if}
						<div class="steppers">
							<button type="button" tabindex="-1" aria-label="Increase {p.label}" {disabled} onclick={() => step(p, 1)}>
								<svg viewBox="0 0 10 6" width="8" height="5" aria-hidden="true"><path d="M1 5l4-4 4 4" fill="none" stroke="currentColor" stroke-width="1.4" /></svg>
							</button>
							<button type="button" tabindex="-1" aria-label="Decrease {p.label}" {disabled} onclick={() => step(p, -1)}>
								<svg viewBox="0 0 10 6" width="8" height="5" aria-hidden="true"><path d="M1 1l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.4" /></svg>
							</button>
						</div>
					</div>
				{:else if p.type === 'enum'}
					{@const opts = optionsFor(p)}
					{#if readsApart(p)}
						<div class="readings" role="radiogroup" aria-invalid={!!err || undefined} aria-labelledby="{id}-label" aria-describedby={described(p, id, reads, err)} {id} data-testid={tid}>
							{#each opts as o, k (k)}
								<label class="readingway" class:on={values[p.name] === o.value}>
									<input type="radio" name={id} data-testid="{tid}-{o.value}" checked={values[p.name] === o.value} {disabled} aria-describedby="{id}-help-{k}" onchange={() => ((values[p.name] = o.value), (touched[p.name] = true))} />
									<span><strong>{o.label}</strong>{#if o.value === p.default}{' '}<span class="needed">the program's default</span>{/if}<span class="says" id="{id}-help-{k}">{o.help}</span></span>
								</label>
							{/each}
						</div>
					{:else if segmented(p)}
						<div class="seg" role="radiogroup" aria-invalid={!!err || undefined} aria-labelledby="{id}-label" aria-describedby={described(p, id, reads, err)} {id} data-testid={tid}>
							{#each opts as o, k (k)}
								<button
									type="button"
									role="radio"
									data-testid="{tid}-{o.value}"
									aria-checked={values[p.name] === o.value}
									class:on={values[p.name] === o.value}
									{disabled}
									onclick={() => ((values[p.name] = o.value), (touched[p.name] = true))}>{o.label}</button
								>
							{/each}
						</div>
					{:else}
						{@const shown = opts.find((o) => o.value === values[p.name])?.label ?? ''}
						<select
							{id}
							data-testid={tid}
							class="field"
							use:clipped={{ shown, on: (is) => { if (!!cut[p.name] !== is) cut[p.name] = is; } }}
							{disabled}
							aria-invalid={!!err}
							aria-describedby={described(p, id, reads, err)}
								aria-required={required.includes(p.name) || undefined}
							title={shown || undefined}
							value={values[p.name]}
							onchange={(e) => {
								const raw = e.currentTarget.value;
								const match = opts.find((o) => String(o.value) === raw);
								values[p.name] = match ? match.value : raw;
								touched[p.name] = true;
							}}
						>
							{#if opts.length === 0}<option value="">No options</option>{/if}
							<!-- a choice the form leaves to the user (Project's direction when both ways can be made) -->
							{#if opts.length && !opts.some((o) => o.value === values[p.name])}<option value="" disabled>Choose one…</option>{/if}
							{#each under(p) as group (group.heading)}
								{#if group.heading}<optgroup label={group.heading}>{#each group.options as o, k (k)}<option value={o.value}>{o.label}</option>{/each}</optgroup>
								{:else}{#each group.options as o, k (k)}<option value={o.value}>{o.label}</option>{/each}{/if}
							{/each}
						</select>
						{#if cut[p.name]}<p class="note" data-testid="{tid}-whole">{shown}</p>{/if}
						{#if opts.length === 0}<p class="note" id="{id}-none" data-testid="{tid}-none">{whyNone(p)}</p>{/if}
					{/if}
					{#if opts.length && /^(string|number)$/.test(typeof values[p.name]) && values[p.name] !== '' && !opts.some((o) => String(o.value) === String(values[p.name]))}
						<p class="note" data-testid="{tid}-unlisted"><strong>Now {values[p.name]}</strong>, which is not one of these.</p>
					{/if}
				{:else if shakers}
					<RowsField {id} testid={tid} label={p.label} columns={SHAKER_COLUMNS} read={(text) => readShakers(text) ?? []} write={writeShakers} value={String(values[p.name] ?? '')} {disabled} invalid={!!err} describedby={described(p, id, reads, err)} onchange={(text) => (values[p.name] = text)} onleave={() => (touched[p.name] = true)} />
				{:else if columnsOf(p).length}
					<RowsField {id} testid={tid} label={p.label} columns={columnsOf(p)} offered={choices[p.name]?.options} value={String(values[p.name] ?? '')} {disabled} invalid={!!err} describedby={described(p, id, reads, err)} onchange={(text) => (values[p.name] = text)} onleave={() => (touched[p.name] = true)} />
				{:else if motionOf(p) && p.default === ''}
					<LevelField {id} testid={tid} label={labelOf(p)} value={String(values[p.name] ?? '')} {disabled} invalid={!!err} describedby={described(p, id, reads, err)} onchange={(text) => (values[p.name] = text)} />
				{:else if p.structured}
					<PairsField {id} testid={tid} label={p.label} structure={p.structured} value={String(values[p.name] ?? '')} by={choosers[p.name] ? String(values[choosers[p.name]] ?? '') : undefined} {disabled} invalid={!!err} describedby={described(p, id, reads, err)}
						onchange={(text, by) => {
							values[p.name] = text;
							if (choosers[p.name]) values[choosers[p.name]] = by;
						}}
						onleave={() => (touched[p.name] = true)} />
				{:else if takesLines(p, values[p.name])}
					<textarea
						{id}
						data-testid={tid}
						class="field lines"
						placeholder={p.name === 'dofs' && p.default === '' ? 'All' : undefined}
						rows={Math.min(12, Math.max(4, String(values[p.name] ?? '').split('\n').length + 1))}
						autocomplete="off"
						spellcheck="false"
						value={String(values[p.name] ?? '')}
						{disabled}
						aria-invalid={!!err}
								aria-required={required.includes(p.name) || undefined}
						aria-describedby={described(p, id, reads, err)}
						oninput={(e) => (values[p.name] = e.currentTarget.value)}
						onblur={() => (touched[p.name] = true)}
					></textarea>
				{:else}
					<input
						{id}
						data-testid={tid}
						class="field"
						type="text"
						autocomplete="off"
						placeholder={p.name === 'dofs' && p.default === '' ? 'All' : undefined}
						value={String(values[p.name] ?? '')}
						{disabled}
						aria-invalid={!!err}
								aria-required={required.includes(p.name) || undefined}
						aria-describedby={described(p, id, reads, err)}
						oninput={(e) => (values[p.name] = e.currentTarget.value)}
						onblur={() => (touched[p.name] = true)}
					/>
				{/if}
				{#if choices[p.name] && !columnsOf(p).length}
					{@const held = String(values[p.name] ?? '').split(apart(p))}
					<details class="picks" data-testid="{tid}-choices" open={choices[p.name].options.length <= 6}>
						<summary>{choices[p.name].heading} ({choices[p.name].options.length})</summary>
						<div role="group" aria-label="{p.label}: {choices[p.name].heading}">
							{#if choices[p.name].many && p.name !== 'finding' && choices[p.name].options.length > 1}<button type="button" class="pick" data-testid="{tid}-all" {disabled} onclick={() => choices[p.name].options.filter((o) => !held.includes(o.value)).forEach((o) => pick(p, o.value))}>All</button>{/if}
							{#each choices[p.name].options as o, k (k)}
								{@const on = choices[p.name].many ? held.includes(o.value) : values[p.name] === o.value}
								<button type="button" class="pick" class:on aria-pressed={on} {disabled} onclick={() => (choices[p.name].many ? pick(p, o.value) : ((values[p.name] = on ? '' : o.value), (touched[p.name] = true)))}><span aria-hidden="true">{on ? '✓' : ''}</span>{o.label}</button>
							{/each}
						</div>
					</details>
				{/if}
			{/if}
			{#if p.suggest && onsuggest && p.type !== 'boolean'}
				{@const [word, doing] = p.type === 'number' || p.type === 'integer' ? ['Detect', 'Detecting'] : ['Suggest', 'Suggesting']}
				<button type="button" class="btn ghost sm suggest" data-testid="{tid}-suggest" {disabled} aria-disabled={suggesting !== null} title="Fill in the value {word === 'Detect' ? 'detected' : 'suggested'} for what is picked" onclick={() => suggestFor(p)}>{suggesting === p.name ? doing : word}</button>
			{/if}
			{#if offers[p.name] !== undefined}
				<p class="offer" data-testid="{tid}-offer"><span><strong>Suggested:</strong> {offers[p.name]}</span> <button type="button" class="btn sm" aria-label="Use {offers[p.name]} for {p.label}" onclick={() => (delete drafts[p.name], ontake?.(p.name), void toField(id))}>Use this</button></p>
			{/if}
			{#if p.type === 'number' && shareOf(p, drafts[p.name]) !== null}<p class="note" data-testid="{tid}-share">Read as {shareOf(p, drafts[p.name])}.</p>{/if}
			{#if neededWhen(p) && !required.includes(p.name) && !err}<p class="note" data-testid="{tid}-needed-when"><strong>Needed when</strong> {neededWhen(p)}.</p>{/if}
			{#if reads}<p class="note" id="{id}-reads" data-testid="{tid}-reads">{reads}</p>{/if}
			{#if p.type === 'enum' && !readsApart(p)}
				{@const help = optionsFor(p).find((o) => o.value === values[p.name])?.help}
				{#if help && help.length <= LONG}<p class="note" data-testid="{tid}-help">{help}</p>
				{:else if help}<details class="note" data-testid="{tid}-help"><summary>What this rests on</summary>{help}</details>{/if}
			{/if}
			{#if notes[p.name]}
				<p class="note" id="{id}-note" data-testid="{tid}-note">{#if notes[p.name].lead}<strong>{notes[p.name].lead}</strong>{' '}{/if}{notes[p.name].text}</p>
			{/if}
			<div class="err" id="{id}-err" aria-live="polite">
				{#if err}
					<svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true"><path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /><path d="M7 5.4v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /></svg>
					{err}
				{/if}
			</div>
			<!-- after what is wrong with the choice, which is not to be looked for under a long comparison -->
			{#if comparedOf(p).length}
				{@const chosen = comparedOf(p).find((each) => each.value === values[p.name])}
				{#if chosen}<dl class="rests" data-testid="{tid}-rests">{#each chosen.facts as [head, words], f (f)}<dt>{head}</dt><dd>{words}</dd>{/each}</dl>{/if}
				<details class="compare" open={!chosen} data-testid="{tid}-compare">
					<summary>Compare the {comparedOf(p).length} ways</summary>
					<table>
						{#each comparedOf(p) as each, k (k)}
							<tbody>
								<tr><th colspan="2" scope="rowgroup">{each.label} <button type="button" class="btn sm" aria-pressed={each.value === values[p.name]} {disabled} onclick={() => ((values[p.name] = each.value), (touched[p.name] = true))}>{each.value === values[p.name] ? 'Chosen' : 'Choose'}</button></th></tr>
								{#each each.facts as [head, words], f (f)}<tr><th scope="row">{head}</th><td>{words}</td></tr>{/each}
							</tbody>
						{/each}
					</table>
				</details>
			{/if}
		</div>
	{/each}
</div>

<style>
	.note {
		margin: 0;
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.note strong {
		color: var(--text-2);
	}
	/* one thing a line, each to its end: a long one wraps */
	.lines {
		height: auto;
		padding-block: 6px;
		font-family: var(--font-mono);
		line-height: 1.45;
		resize: vertical;
	}
	.needed {
		padding: 0 4px;
		color: var(--text-1);
		border: 1px solid var(--line-3);
		border-radius: 3px;
		font-size: var(--text-2xs);
	}
	/* a few ways, each with its own words under its name, to the width there is */
	.readings {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.readingway {
		display: flex;
		align-items: flex-start;
		gap: 8px;
		padding: 8px;
		color: var(--text-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
		font-size: var(--text-xs);
		cursor: pointer;
	}
	.readingway.on {
		border-color: var(--line-3);
		background: var(--bg-2);
	}
	.readingway input {
		flex: none;
		height: 1lh;
		margin: 0;
	}
	.readingway > span {
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.readingway strong {
		color: var(--text-1);
	}
	.readingway .needed {
		display: inline-block;
		white-space: nowrap;
	}
	.says {
		display: block;
		margin-top: 2px;
	}
	.offer {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--sp-2);
		margin: 0;
		padding: 4px 6px;
		color: var(--text-1);
		border: 1px dashed var(--line-3);
		border-radius: var(--radius-md);
		font-size: var(--text-xs);
	}
	.offer .btn {
		flex: none;
	}
	.picks {
		color: var(--text-2);
		font-size: var(--text-xs);
	}
	.picks summary {
		cursor: pointer;
	}
	.picks div {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		margin-top: 4px;
	}
	.pick {
		display: flex;
		gap: 4px;
		padding: 2px 6px;
		color: var(--text-2);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: 4px;
		font: inherit;
	}
	/* a mark and a heavier word, and not a shade alone, say which are picked */
	.pick.on {
		color: var(--text-1);
		border-color: var(--text-2);
		font-weight: var(--weight-strong);
	}
	.suggest {
		align-self: flex-start;
		margin-top: 4px;
	}

	.form.stack {
		display: flex;
		flex-direction: column;
		/* wide enough that a field's message is not read as part of the next label */
		gap: var(--sp-2);
	}

	.form.row {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		gap: 0 var(--sp-4);
	}

	.form.row .param {
		min-width: 150px;
	}

	.param {
		display: flex;
		flex-direction: column;
		gap: 5px;
	}

	.label {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: var(--sp-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.rests,
	.compare {
		margin: 4px 0 0;
		color: var(--text-2);
		font-size: var(--text-xs);
	}
	.rests {
		display: grid;
		grid-template-columns: max-content minmax(0, 1fr);
		gap: 2px 8px;
	}
	.rests dt {
		font-weight: var(--weight-medium);
	}
	.rests dd {
		margin: 0;
	}
	.compare table {
		width: 100%;
		border-collapse: collapse;
	}
	.compare th {
		padding: 2px 8px 2px 0;
		font-weight: var(--weight-medium);
		text-align: left;
		vertical-align: top;
	}
	.compare td {
		padding: 2px 0;
	}
	.compare tbody tr:first-child th {
		padding-top: 8px;
		border-top: 1px solid var(--line-1);
		color: var(--text-1);
	}
	.hint {
		flex: none;
		white-space: nowrap;
		font-size: var(--text-2xs);
		font-weight: var(--weight-regular);
		color: var(--text-4);
	}

	.numeric {
		position: relative;
		display: flex;
		align-items: center;
	}

	.numeric .field {
		padding-right: max(52px, calc(34px + var(--unit-length, 0ch)));
		text-align: right;
	}

	.numeric .unit {
		position: absolute;
		right: 24px;
		font-size: var(--text-xs);
		color: var(--text-3);
		pointer-events: none;
	}

	.steppers {
		position: absolute;
		right: 3px;
		top: 3px;
		bottom: 3px;
		display: flex;
		flex-direction: column;
		width: 16px;
	}

	.steppers button {
		flex: 1;
		display: grid;
		place-items: center;
		padding: 0;
		color: var(--text-3);
		background: transparent;
		border: 0;
		border-radius: 3px;
	}

	.steppers button:hover:not(:disabled) {
		color: var(--text-1);
		background: var(--bg-4);
	}

	.seg {
		display: flex;
		padding: 2px;
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.seg[aria-invalid='true'] {
		border-color: var(--amber-2);
		box-shadow: 0 0 0 1px var(--amber-line);
	}

	.seg button {
		flex: 1;
		height: 24px;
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

	.switch {
		/* its hidden input is placed in it: placed in the page, it would scroll the whole window to take focus */
		position: relative;
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		height: var(--control-height);
		margin-top: 18px;
		cursor: pointer;
		font-size: var(--text-sm);
	}

	.form.stack .switch {
		margin-top: 4px;
	}

	.switch input {
		position: absolute;
		opacity: 0;
		width: 1px;
		height: 1px;
	}

	.track {
		position: relative;
		flex: none;
		width: 28px;
		height: 16px;
		background: var(--bg-4);
		border: 1px solid var(--line-3);
		border-radius: 9px;
		transition: background var(--dur-fast) var(--ease);
	}

	.thumb {
		position: absolute;
		top: 2px;
		left: 2px;
		width: 10px;
		height: 10px;
		background: var(--text-2);
		border-radius: 50%;
		transition: transform var(--dur-fast) var(--ease);
	}

	.switch input:checked + .track {
		background: var(--blue-2);
		border-color: var(--blue-2);
	}

	.switch input:checked + .track .thumb {
		transform: translateX(12px);
		background: var(--text-on-accent);
	}

	.switch input:focus-visible + .track {
		outline: 2px solid var(--focus);
		outline-offset: 2px;
	}

	.switch .label {
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.switch .state {
		margin-left: auto;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.err {
		display: flex;
		align-items: center;
		gap: 4px;
		min-height: 16px;
		font-size: var(--text-2xs);
		color: var(--amber-2);
	}
	/* the sign keeps its size beside many lines, at the first of them */
	.err svg {
		flex: none;
		align-self: flex-start;
		margin-top: 3px;
	}
</style>
