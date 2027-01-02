/**
 * What the single-shaker screens send holds only members the protocol describes: the service
 * refuses any other, so a field kept for the screen alone must not reach the wire. Each screen's
 * new test, and the protocol's own example opened and sent again, are looked at member by member.
 */
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { defaultSetup, fromConfig, toConfig } from './setup';
import { defaultShockSetup, fromShockConfig, toShockConfig } from './shock/shockSetup';
import { defaultSineSetup, fromSineConfig, toSineConfig } from './sine/sineSetup';
import { defaultSrsSetup, fromSrsConfig, toSrsConfig } from './srs/srsSetup';
import { defaultTwrSetup, fromTwrConfig, toTwrConfig } from './twr/twrSetup';

type Json = Record<string, unknown>;
const SCHEMA = '../../../../schema/';
const read = (file: string) => JSON.parse(readFileSync(new URL(SCHEMA + file, import.meta.url), 'utf8'));
const defs = read('protocol.schema.json').$defs as Record<string, Json>;

/** The members the schema gives at `s`, lists and alternatives seen through; `open` takes any. */
function described(s: Json, at: string, out: Set<string>, open: Set<string>): void {
	if (typeof s.$ref === 'string') described(defs[s.$ref.split('/').pop()!], at, out, open);
	for (const k of ['oneOf', 'anyOf', 'allOf']) for (const x of (s[k] as Json[] | undefined) ?? []) described(x, at, out, open);
	for (const k of ['then', 'else', 'items']) if (s[k]) described(s[k] as Json, at, out, open);
	if ([s.type].flat().includes('object') && s.additionalProperties !== false) open.add(at);
	for (const [k, x] of Object.entries((s.properties as Record<string, Json> | undefined) ?? {})) {
		out.add(`${at}.${k}`);
		described(x, `${at}.${k}`, out, open);
	}
}

function sent(v: unknown, at: string, out: Set<string>, open: Set<string>): void {
	if (Array.isArray(v)) for (const x of v) sent(x, at, out, open);
	else if (v !== null && typeof v === 'object' && !open.has(at))
		for (const [k, x] of Object.entries(v)) {
			out.add(`${at}.${k}`);
			sent(x, `${at}.${k}`, out, open);
		}
}

describe('what a screen sends', () => {
	it.each([
		['random', 'randomConfig', () => toConfig(defaultSetup()), (c: never) => toConfig(fromConfig(c))],
		['sine', 'sineConfig', () => toSineConfig(defaultSineSetup(), null), (c: never) => toSineConfig(fromSineConfig(c), null)],
		['shock', 'shockConfig', () => toShockConfig(defaultShockSetup(), null), (c: never) => toShockConfig(fromShockConfig(c), null)],
		['srs', 'srsConfig', () => toSrsConfig(defaultSrsSetup(), null), (c: never) => toSrsConfig(fromSrsConfig(c), null)],
		['twr', 'twrConfig', () => toTwrConfig(defaultTwrSetup(), null), (c: never) => toTwrConfig(fromTwrConfig(c), null)]
	] as const)('is what the protocol describes: %s', (module, def, fresh, again) => {
		const taken = new Set<string>();
		const open = new Set<string>();
		described(defs[def], '', taken, open);
		const example = read(`golden/request_${module}_configure.json`).params.config as never;
		const out = new Set<string>();
		for (const c of [fresh(), again(example)]) sent(JSON.parse(JSON.stringify(c)), '', out, open);
		expect(out.size).toBeGreaterThan(20);
		expect([...out].filter((p) => !taken.has(p))).toEqual([]);
	});
});
