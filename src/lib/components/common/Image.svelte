<script lang="ts">
	import type { ComponentType } from 'svelte';
	import { WEBUI_BASE_URL } from '$lib/constants';

	export let src = '';
	export let alt = '';
	// What full screen shows and downloads, when src is a smaller copy.
	export let fullSrc = '';
	// With a known size the image keeps its box until it loads, so it can load as it comes into view.
	export let width: number | undefined = undefined;
	export let height: number | undefined = undefined;
	// One already loaded in this tab shows at once; one that loads fades in over its box.
	let image: HTMLImageElement;
	let loaded = false;
	$: if (image?.complete) loaded = true;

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
	class="{className} rounded-lg transition-[background-color] delay-200"
	class:bg-surface={width && !loaded}
	on:click={(e) => {
		// A pointer click keeps no focus, so closing the viewer with Escape shows no ring.
		if (e.detail) e.currentTarget.blur();
		showImagePreview = true;
	}}
	type="button"
>
	<img
		bind:this={image}
		src={_src}
		{alt}
		{width}
		{height}
		loading={width ? 'lazy' : undefined}
		class="{imageClassName} transition-opacity duration-200"
		class:opacity-0={width && !loaded}
		on:load={() => (loaded = true)}
		draggable="false"
		data-cy="image"
	/>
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
