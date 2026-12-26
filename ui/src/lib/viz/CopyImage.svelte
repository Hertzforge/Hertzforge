<script lang="ts">
	/**
	 * Copy Image, the last control of every plot's toolbar: the plot as it stands put on the
	 * clipboard, or saved as a PNG where the clipboard takes no image, and which it did said on
	 * the button for a moment. The class name is the report's, which hides the button on paper.
	 */
	interface Props {
		/** Null when there is nothing drawn to copy. */
		copy: () => Promise<'copied' | 'saved' | null> | null;
		testid: string;
		/** What is copied, for the button's hover. */
		what?: string;
	}
	let { copy, testid, what = 'plot' }: Props = $props();

	let done = $state<'copied' | 'saved' | null>(null);
	async function go() {
		done = await copy();
		if (done) setTimeout(() => (done = null), 1500);
	}
</script>

<button type="button" class="btn ghost sm copyimg" data-testid={testid} title="Copy the {what} as an image" onclick={go}>{done === 'copied' ? 'Copied' : done === 'saved' ? 'Saved as PNG' : 'Copy Image'}</button>

<style>
	.copyimg {
		flex: none;
		font-size: var(--text-2xs, 11px);
	}
</style>
