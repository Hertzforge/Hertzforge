<script lang="ts">
	/** What the policy lets tailoring change, who may allow it, and the limits that always hold: the control service's words. */
	import type { SeriesPolicyWords } from '$lib/protocol/series';
	import type { Mark } from '../mimo/mimoModel';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';

	interface Props {
		policy: SeriesPolicyWords;
	}
	let { policy }: Props = $props();
	const MARKS: Record<SeriesPolicyWords['changes'][number]['allowed'], Mark> = { without_person: 'pass', with_person: 'warn', not_allowed: 'fail' };
</script>

<table class="aq-table" data-testid="series-policy">
	<tbody>
		{#each policy.changes as c (c.name)}
			<tr data-state={c.allowed}><td>{c.name}</td><td><MimoModelMark mark={MARKS[c.allowed]} word={c.who} />{#each c.within as w, i (i)}<div>{w}</div>{/each}</td></tr>
		{/each}
		<tr data-testid="policy-always"><td>Always</td><td>{#each policy.always as w, i (i)}<div>{w}</div>{/each}</td></tr>
	</tbody>
</table>

<style>
	td {
		vertical-align: top;
		padding-block: 5px;
	}

	td:first-child {
		width: 170px;
		color: var(--text-2);
	}
</style>
