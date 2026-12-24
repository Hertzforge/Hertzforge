<script lang="ts">
	/** What the policy lets tailoring change, within what bounds, and who may allow it. */
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import { ALLOWED_WORDS, obj, policyRows, str } from './seriesWords';

	interface Props {
		policy: Record<string, unknown>;
	}
	let { policy }: Props = $props();
	const rows = $derived(policyRows(policy));
</script>

<table class="aq-table" data-testid="series-policy">
	<thead><tr><th>May Be Changed</th><th>Within</th><th>Allowed</th></tr></thead>
	<tbody>
		{#each rows as r (r.name)}
			<tr data-state={r.state}>
				<td>{r.name}</td>
				<td>{#each r.within as w, i (i)}<div>{w}</div>{:else}-{/each}</td>
				<td><MimoModelMark mark={ALLOWED_WORDS[r.state].mark} word={ALLOWED_WORDS[r.state].word} /></td>
			</tr>
		{/each}
	</tbody>
</table>
<p class="aq-small">Everything else stays as issued. {str(obj(policy).by)}, {str(obj(policy).at)}: {str(obj(policy).basis)}.</p>

<style>
	td {
		vertical-align: top;
		padding-block: 6px;
	}

	td:nth-child(2) {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	p {
		margin-top: var(--sp-2);
		color: var(--text-2);
	}
</style>
