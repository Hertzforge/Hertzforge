<script lang="ts">
	/**
	 * A person's word that nobody has touched the setup since the model was measured. It is given
	 * with a signature or a release, with its reason, and the next of either drops it unless it is
	 * given again.
	 */
	interface Props {
		/** The reason, or null while the word is not given. */
		value: string | null;
		id: string;
		/** What leaving it unstated leads to, under the terms that hold. */
		means: string;
	}
	let { value = $bindable(), id, means }: Props = $props();
</script>

<div class="untouched">
	<label class="aq-switch">
		<input type="checkbox" checked={value !== null} onchange={(e) => (value = e.currentTarget.checked ? '' : null)} data-testid="{id}-untouched" />
		<span class="track"><span class="thumb"></span></span>
		<span>Nobody has touched the setup since the model was measured</span>
		<span class="word">{value !== null ? 'Stated' : 'Not stated'}</span>
	</label>
	<p class="aq-small">Your word, kept until the next signature or release, which gives it again or drops it.</p>
	{#if value === null}<p class="means" data-testid="{id}-untouched-means">{means}</p>{/if}
	{#if value !== null}
		<label class="aq-small" for="{id}-why">How you know</label>
		<input id="{id}-why" class="field" bind:value data-testid="{id}-untouched-reason" autocomplete="off" />
	{/if}
</div>

<style>
	.untouched {
		display: grid;
		gap: 4px;
		margin-top: var(--sp-3);
	}

	.means {
		margin: 0;
		font-size: var(--text-sm);
		font-weight: var(--weight-medium);
		color: var(--text-1);
	}

	p.aq-small,
	label.aq-small {
		color: var(--text-2);
	}
</style>
