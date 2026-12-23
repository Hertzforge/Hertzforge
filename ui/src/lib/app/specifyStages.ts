/** What `project.derivation_stages` answers, read from its tables by their column headings. */
import type { View } from '$lib/protocol/types';

export interface Stage {
	name: string;
	/** In the service's words: Not started, In work, Done or Needs a person. */
	state: string;
	summary: string;
	/** The ids of the operations offered at it, in order. */
	operations: string[];
	/** How many findings wait at it. */
	waiting: number;
}

export interface Finding {
	stage: string;
	finding: string;
	action: string;
	/** Whether accepting it by name settles it. */
	accepts: boolean;
}

/** Who chose a value, in the word its chip shows. */
export type Chooser = 'PERSON' | 'DEFAULT' | 'AGENT' | 'APPROVED';

export interface Chosen {
	param: string;
	value: string;
	by: Chooser;
	/** The agent's name, or who approved what it chose. */
	name: string;
}

export interface Step {
	number: string;
	stage: string;
	done: string;
	operation: string;
	read: string;
	made: string;
	note: string;
	chosen: Chosen[];
}

export interface Stages {
	stages: Stage[];
	findings: Finding[];
	/** Empty for an event no derivation is started for. */
	steps: Step[];
}

/** The rows of a table that has all these columns, each by heading; none when no view does. */
function rowsWith(views: View[], ...columns: string[]): Record<string, string>[] {
	for (const view of views) {
		if (view.view !== 'table' || !columns.every((c) => view.columns.includes(c))) continue;
		return view.rows.map((row) => Object.fromEntries(view.columns.map((c, i) => [c, row[i]])));
	}
	return [];
}

export function readStages(views: View[]): Stages {
	const chosen = rowsWith(views, 'Step', 'Parameter', 'Chosen by');
	return {
		stages: rowsWith(views, 'Stage', 'State', 'Operations').map((r) => ({
			name: r.Stage,
			state: r.State,
			summary: r.Summary,
			operations: r.Operations.split(', ').filter(Boolean),
			waiting: Number(r.Waiting) || 0
		})),
		findings: rowsWith(views, 'Stage', 'Finding', 'Default action').map((r) => ({ stage: r.Stage, finding: r.Finding, action: r['Default action'], accepts: r['Can be accepted'] === 'Yes' })),
		steps: rowsWith(views, 'Step', 'Stage', 'Done').map((r) => ({
			number: r.Step,
			stage: r.Stage,
			done: r.Done,
			operation: r.Operation,
			read: r.Read,
			made: r.Made,
			note: r.Note,
			chosen: chosen.filter((c) => c.Step === r.Step).map((c) => ({ param: c.Parameter, value: c.Value, by: c['Chosen by'] as Chooser, name: c.Name }))
		}))
	};
}
