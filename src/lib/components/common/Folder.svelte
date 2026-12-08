<script lang="ts">
	import { getContext, createEventDispatcher, onMount, onDestroy } from 'svelte';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	import ChevronDown from '../icons/ChevronDown.svelte';
	import ChevronRight from '../icons/ChevronRight.svelte';
	import Collapsible from './Collapsible.svelte';
	import Tooltip from './Tooltip.svelte';
	import Plus from '../icons/Plus.svelte';
	import DropLine from './DropLine.svelte';
	import { dropTarget } from '$lib/stores';

	export let open = true;

	export let id = '';
	export let name = '';
	export let collapsible = true;
	/** `strong` for top-level sections, `medium` for My/Others, `default` for time-range groups. */
	export let emphasis: 'default' | 'medium' | 'strong' = 'default';

	export let onAddLabel: string = '';
	export let onAdd: null | Function = null;

	export let dragAndDrop = true;
	/** Mark the top of this list as where a chat dropped on it, or on a section holding it, lands. */
	export let dropLine = false;

	export let className = '';

	let folderElement: HTMLDivElement;

	const onDragOver = (e) => {
		e.preventDefault();
		e.stopPropagation();
		dropTarget.set({ el: folderElement, name });
	};

	const onDrop = (e) => {
		e.preventDefault();
		e.stopPropagation();

		if (folderElement.contains(e.target)) {
			console.log('Dropped on the Button');

			if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
				// Iterate over all items in the DataTransferItemList use functional programming
				for (const item of Array.from(e.dataTransfer.items)) {
					// If dropped items aren't files, reject them
					if (item.kind === 'file') {
						const file = item.getAsFile();
						if (file && file.type === 'application/json') {
							console.log('Dropped file is a JSON file!');

							// Read the JSON file with FileReader
							const reader = new FileReader();
							reader.onload = async function (event) {
								try {
									const fileContent = JSON.parse(event.target.result);
									console.log('Parsed JSON Content: ', fileContent);
									open = true;
									dispatch('import', fileContent);
								} catch (error) {
									console.error('Error parsing JSON file:', error);
								}
							};

							// Start reading the file
							reader.readAsText(file);
						} else {
							console.error('Only JSON file types are supported.');
						}
					} else {
						open = true;

						const dataTransfer = e.dataTransfer.getData('text/plain');
						const data = JSON.parse(dataTransfer);

						console.log(data);
						dispatch('drop', data);
					}
				}
			}

			dropTarget.set(null);
		}
	};

	const onDragLeave = (e) => {
		e.preventDefault();
		e.stopPropagation();

		// dragenter on the new target runs first, so only clear when the pointer left for no target.
		if (!folderElement.contains(e.relatedTarget) && $dropTarget?.el === folderElement) {
			dropTarget.set(null);
		}
	};

	onMount(() => {
		if (!dragAndDrop) {
			return;
		}
		folderElement.addEventListener('dragenter', onDragOver);
		folderElement.addEventListener('dragover', onDragOver);
		folderElement.addEventListener('drop', onDrop);
		folderElement.addEventListener('dragleave', onDragLeave);
	});

	onDestroy(() => {
		if (!dragAndDrop) {
			return;
		}
		folderElement.addEventListener('dragover', onDragOver);
		folderElement.removeEventListener('dragenter', onDragOver);
		folderElement.removeEventListener('drop', onDrop);
		folderElement.removeEventListener('dragleave', onDragLeave);
	});
</script>

<div bind:this={folderElement} class="relative {className}">
	{#if $dropTarget?.el === folderElement}
		<div
			class="absolute top-0 left-0 w-full h-full rounded-lg bg-blue-500/10 ring-1 ring-inset ring-blue-500/60 z-50 pointer-events-none touch-none"
		></div>
	{/if}

	{#if collapsible}
		<Collapsible
			bind:open
			className="w-full "
			buttonClassName="w-full"
			on:change={(e) => {
				dispatch('change', e.detail);
			}}
		>
			<!-- svelte-ignore a11y-no-static-element-interactions -->
			<div
				class="w-full group rounded-md relative flex items-center justify-between hover:bg-tint transition {emphasis ===
				'strong'
					? 'text-gray-800 dark:text-gray-100'
					: emphasis === 'medium'
						? 'text-gray-700 dark:text-gray-200'
						: 'text-muted dark:text-gray-500'}"
			>
				<button
					class="w-full py-1.5 pl-2 flex items-center gap-1.5 {emphasis === 'strong'
						? 'text-sm font-semibold'
						: emphasis === 'medium'
							? 'text-xs font-semibold uppercase tracking-wide'
							: 'text-xs font-medium'}"
				>
					<div
						class={emphasis === 'strong'
							? 'text-gray-500 dark:text-gray-400'
							: emphasis === 'medium'
								? 'text-gray-400 dark:text-gray-500'
								: 'text-gray-300 dark:text-gray-600'}
					>
						{#if open}
							<ChevronDown className=" size-3" strokeWidth="2.5" />
						{:else}
							<ChevronRight className=" size-3" strokeWidth="2.5" />
						{/if}
					</div>

					<div class="translate-y-[0.5px]">
						{name}
					</div>
				</button>

				{#if $$slots.actions}
					<!-- svelte-ignore a11y-click-events-have-key-events -->
					<div
						class="absolute z-10 right-2 self-center flex items-center text-muted"
						on:pointerup|stopPropagation
						on:click|stopPropagation
					>
						<slot name="actions" />
					</div>
				{/if}

				{#if onAdd}
					<button
						class="absolute z-10 right-2 invisible group-hover:visible self-center flex items-center dark:text-gray-300"
						on:pointerup={(e) => {
							e.stopPropagation();
						}}
						on:click={(e) => {
							e.stopPropagation();
							onAdd();
						}}
					>
						<Tooltip content={onAddLabel}>
							<button
								class="p-0.5 dark:hover:bg-white/5 rounded-lg touch-auto"
								on:click={(e) => {}}
							>
								<Plus className=" size-3" strokeWidth="2.5" />
							</button>
						</Tooltip>
					</button>
				{/if}
			</div>

			<div slot="content" class="w-full">
				{#if dropLine && $dropTarget?.el.contains(folderElement)}
					<DropLine />
				{/if}
				<slot></slot>
			</div>
		</Collapsible>
	{:else}
		<slot></slot>
	{/if}
</div>
