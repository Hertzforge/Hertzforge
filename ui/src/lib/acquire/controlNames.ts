/**
 * A channel's name beside its number. The control service names a run's controls, drives and
 * limits by the table's row ("Control 3"); a person knows them by the name in the table ("101Z+").
 * A label reads "3, 101Z+"; in a sentence the name is in parentheses, so a list of them still reads.
 */
import type { ChannelRow, SpectrumView, View } from '$lib/protocol/types';

export interface ChannelNames {
	/** "3, 101Z+", or "3" where the table has no name for it. */
	of: (channel: number) => string;
	/** A sentence with each control, drive, limit and channel it speaks of by number named too. */
	said: (text: string) => string;
	/** The service's views with their titles, their lines and their tables' controls named too. */
	views: (views: View[]) => View[];
}

const LIST = /\b(controls?|drives?|limits?|channels?) (\d+(?:(?:, | and |, and )\d+)*)(?!\.?\d)/gi;
/** What a view or a line is called for one control or limit. */
const TITLE = /^(?:Control|Control, channel|Reference|Limit|SRS|Phase|Error|Notch depth|Channel|Identification Gain|Identification Phase) (\d+)$/;
const COLUMN = /^(?:worst )?control$/i;

export function namesOf(rows: readonly Pick<ChannelRow, 'index' | 'description'>[]): ChannelNames {
	const names = new Map(rows.map((r) => [r.index, (r.description ?? '').trim()]).filter(([i, name]) => name && !new RegExp(`^(control|channel|drive|limit) ${i}$`, 'i').test(name as string)) as [number, string][]);
	const of = (channel: number) => (names.has(channel) ? `${channel}, ${names.get(channel)}` : String(channel));
	const titled = (text: string) => {
		const m = TITLE.exec(text);
		return m && names.has(Number(m[1])) ? `${text}, ${names.get(Number(m[1]))}` : text;
	};
	const cell = (v: unknown) => (/^\d+$/.test(String(v)) ? of(Number(v)) : v);
	// the same frame gives back the same views: a plot's holds step once a frame
	const done = new WeakMap<View[], View[]>();
	/** The channel a view is of, with its name: its own word for it, or its title's. */
	const calledOf = (v: SpectrumView & { channel?: number | null }) => {
		const channel = v.channel ?? Number(TITLE.exec(v.title)?.[1] ?? NaN);
		return names.has(channel) ? { called: of(channel) } : {};
	};
	const one = (v: View): View => {
		if (v.view === 'spectrum') return { ...v, ...calledOf(v), title: titled(v.title), series: (v as SpectrumView).series.map((s) => (titled(s.name) === s.name ? s : { ...s, name: titled(s.name) })) };
		if (v.view !== 'table') return v;
		const at = v.columns.map((c, i) => (COLUMN.test(c) ? i : -1)).filter((i) => i >= 0);
		return at.length ? ({ ...v, rows: v.rows.map((r) => r.map((x, i) => (at.includes(i) ? cell(x) : x))) } as View) : v;
	};
	return {
		of,
		said: (text) => text.replace(LIST, (_, kind: string, list: string) => `${kind} ${list.replace(/\d+/g, (n) => (names.has(Number(n)) ? `${n} (${names.get(Number(n))})` : n))}`),
		views: (views) => {
			if (!names.size || !views.length) return views;
			const had = done.get(views);
			if (had) return had;
			const out = views.map(one);
			done.set(views, out);
			return out;
		}
	};
}

/** No table to name them from: numbers as they come. */
export const NUMBERS: ChannelNames = namesOf([]);
