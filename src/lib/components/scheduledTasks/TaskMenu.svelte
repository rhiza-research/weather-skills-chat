<script lang="ts">
	import { DropdownMenu } from 'bits-ui';
	import { getContext } from 'svelte';
	import { flyAndScale } from '$lib/utils/transitions';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArrowUturnLeft from '$lib/components/icons/ArrowUturnLeft.svelte';
	import Play from '$lib/components/icons/Play.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';

	const i18n = getContext('i18n');

	export let onRemove: () => void;
	export let onRun: () => void;
	export let onEdit: () => void;

	let show = false;

	const itemClass =
		'flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-md';
</script>

<Dropdown bind:show>
	<Tooltip content={$i18n.t('More')}>
		<slot />
	</Tooltip>

	<div slot="content">
		<DropdownMenu.Content
			class="menu-panel max-w-[200px]"
			sideOffset={-2}
			side="bottom"
			align="start"
			transition={flyAndScale}
		>
			<DropdownMenu.Item class="menu-item" on:click={onRemove}>
				<ArrowUturnLeft strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Remove from sidebar')}</div>
			</DropdownMenu.Item>
			<DropdownMenu.Item class="menu-item" on:click={onRun}>
				<Play strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Run now')}</div>
			</DropdownMenu.Item>
			<DropdownMenu.Item class="menu-item" on:click={onEdit}>
				<Pencil strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Edit')}</div>
			</DropdownMenu.Item>
		</DropdownMenu.Content>
	</div>
</Dropdown>
