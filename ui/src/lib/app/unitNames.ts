/**
 * The systems of units in words a person picks by. The service names each by its units
 * (`in-slinch-lbf-s (g)`), which says neither which it is nor what acceleration is read in.
 */
const SYSTEMS: Record<string, string> = { 'm-kg-N-s': 'SI', 'mm-kg-N-s': 'SI in mm', 'in-slinch-lbf-s': 'US', 'ft-slug-lbf-s': 'US in ft' };
const IN_G = / \(g\)$/;

/** The name of a system, "US, acceleration in g"; one that is not known by the name it has. */
export function unitsSaid(name: string): string {
	const system = SYSTEMS[name.replace(IN_G, '')];
	return system ? `${system}${IN_G.test(name) ? ', acceleration in g' : ''}` : name;
}

/** The same with the units it is made of; a mass in pounds, as the inch and foot systems show one. */
export const unitsLong = (name: string): string => (unitsSaid(name) === name ? name : `${unitsSaid(name)}: ${name.replace(IN_G, '').replace(/slinch|slug/, 'lb').split('-').join(', ')}`);
