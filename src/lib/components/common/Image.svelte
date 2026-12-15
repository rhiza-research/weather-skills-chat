<script lang="ts">
	import type { ComponentType } from 'svelte';
	import { WEBUI_BASE_URL } from '$lib/constants';

	export let src = '';
	export let alt = '';
	// What full screen shows and downloads, when src is a smaller copy.
	export let fullSrc = '';

	export let className = ' w-full outline-hidden focus:outline-hidden';
	export let imageClassName = 'rounded-lg';

	let _src = '';
	$: _src = src.startsWith('/') ? `${WEBUI_BASE_URL}${src}` : src;

	let showImagePreview = false;
	// The viewer (with panzoom) loads on first open and stays mounted, so it can animate closed.
	let ImagePreview: ComponentType | null = null;
	$: if (showImagePreview && !ImagePreview) {
		import('./ImagePreview.svelte').then((m) => (ImagePreview = m.default));
	}
</script>

<button
	class={className}
	on:click={(e) => {
		// A pointer click keeps no focus, so closing the viewer with Escape shows no ring.
		if (e.detail) e.currentTarget.blur();
		showImagePreview = true;
	}}
	type="button"
>
	<img src={_src} {alt} class={imageClassName} draggable="false" data-cy="image" />
</button>

{#if ImagePreview}
	<svelte:component
		this={ImagePreview}
		bind:show={showImagePreview}
		src={fullSrc || _src}
		placeholder={fullSrc ? _src : ''}
		{alt}
	/>
{/if}
