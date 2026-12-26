<script lang="ts">
	// Collapsible's header-and-content mode, without its tool-call code, for the sidebar folders.
	import { createEventDispatcher, onMount } from 'svelte';
	import { slide } from 'svelte/transition';
	import { quintOut } from 'svelte/easing';

	const dispatch = createEventDispatcher();

	export let open = false;
	export let className = '';
	export let buttonClassName =
		'w-fit text-muted hover:text-gray-700 dark:hover:text-gray-300 transition';
	export let hide = false;
	export let disabled = false;

	// Keep user-expanded state across parent re-renders.
	let userControlled = false;
	let localOpen = open;
	$: if (!userControlled) {
		localOpen = open;
	}
	// Only report changes: Svelte 5 attaches listeners before the first run.
	let mounted = false;
	onMount(() => {
		mounted = true;
	});
	const notify = (value: boolean) => mounted && dispatch('change', value);
	$: notify(localOpen);

	const toggleOpen = () => {
		if (disabled) return;
		userControlled = true;
		localOpen = !localOpen;
		open = localOpen;
	};
</script>

<div class={className}>
	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<!-- svelte-ignore a11y-click-events-have-key-events -->
	<div class="{buttonClassName} cursor-pointer" on:pointerup={toggleOpen}>
		<div>
			<div class="flex items-start justify-between">
				<slot />
			</div>
		</div>
	</div>

	{#if localOpen && !hide}
		<div transition:slide={{ duration: 300, easing: quintOut, axis: 'y' }}>
			<slot name="content" />
		</div>
	{/if}
</div>
