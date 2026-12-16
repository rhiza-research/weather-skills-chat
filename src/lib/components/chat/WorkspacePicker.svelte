<script lang="ts">
	import { getContext } from 'svelte';
	import { DropdownMenu } from 'bits-ui';
	import { toast } from 'svelte-sonner';
	import { activeOrganizationId } from '$lib/stores';
	import { createWorkspace, getWorkspaces } from '$lib/apis/workspaces';
	import { flyAndScale } from '$lib/utils/transitions';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';

	const i18n = getContext('i18n');

	// The workspace the new chat starts in; '' for none.
	export let value = '';

	let workspaces: any[] = [];
	let show = false;
	let name = '';
	let creating = false;

	const load = async () => {
		// A chat in a workspace writes to it, so ones the user can only read are left out.
		workspaces = ((await getWorkspaces(localStorage.token).catch(() => [])) ?? []).filter(
			(w) => w.access !== 'read'
		);
		// The choice does not carry over to another organization.
		if (value && !workspaces.some((w) => w.id === value)) value = '';
	};
	// Again when the active organization changes: the list is that organization's.
	$: $activeOrganizationId, load();

	$: mine = workspaces.filter((w) => w.access === 'owner');
	$: shared = workspaces.filter((w) => w.access !== 'owner');
	$: selected = workspaces.find((w) => w.id === value);

	// A workspace made here is its maker's alone until they share it on the Workspaces tab.
	const create = async () => {
		if (!name.trim() || creating) return;
		creating = true;
		try {
			const created = await createWorkspace(localStorage.token, { name });
			workspaces = [created, ...workspaces];
			value = created.id;
			name = '';
			show = false;
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			creating = false;
		}
	};
</script>

<!-- A button in the chat bar's row, styled as the buttons beside it. -->
<Dropdown bind:show>
	<div
		class="px-1.5 @xl:px-2.5 py-1.5 flex gap-1.5 items-center text-sm rounded-full font-medium transition-colors duration-300 shrink-0 border border-transparent text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800"
		aria-label={$i18n.t('Workspace')}
	>
		<FolderOpen className="size-5" strokeWidth="1.75" />
		<span class="hidden @sm:block max-w-48 truncate translate-y-[0.5px]">
			{selected?.name ?? $i18n.t('No workspace')}
		</span>
		<ChevronDown className="size-3 shrink-0" strokeWidth="2.5" />
	</div>

	<div slot="content">
		<DropdownMenu.Content
			class="w-full min-w-56 max-w-[420px] rounded-xl px-1 py-1 border border-line z-50 bg-panel dark:text-white shadow-lg"
			sideOffset={6}
			side="bottom"
			align="start"
			transition={flyAndScale}
		>
			<DropdownMenu.Item class="menu-item" on:click={() => (value = '')}>
				<div>
					{$i18n.t('No workspace')}
					<div class="text-xs text-muted">{$i18n.t('Files stay with this chat')}</div>
				</div>
				{#if !value}<Check className="ml-auto size-3.5 shrink-0" />{/if}
			</DropdownMenu.Item>
			{#if mine.length > 0}
				<div class="px-3 pt-2 pb-1 text-xs text-muted">{$i18n.t('My workspaces')}</div>
				{#each mine as workspace (workspace.id)}
					<DropdownMenu.Item class="menu-item" on:click={() => (value = workspace.id)}>
						<div class="line-clamp-1">{workspace.name}</div>
						{#if workspace.id === value}<Check className="ml-auto size-3.5 shrink-0" />{/if}
					</DropdownMenu.Item>
				{/each}
			{/if}
			{#if shared.length > 0}
				<div class="px-3 pt-2 pb-1 text-xs text-muted">
					{$i18n.t('Workspaces shared with me')}
				</div>
				{#each shared as workspace (workspace.id)}
					<DropdownMenu.Item class="menu-item" on:click={() => (value = workspace.id)}>
						<div class="line-clamp-1">{workspace.name}</div>
						{#if workspace.id === value}<Check className="ml-auto size-3.5 shrink-0" />{/if}
					</DropdownMenu.Item>
				{/each}
			{/if}
			<hr class="border-line my-0.5" />
			<!-- The name is typed here, in the list, and Enter creates the workspace. -->
			<form class="flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm" on:submit|preventDefault={create}>
				<Plus className="size-3.5 shrink-0" strokeWidth="2.5" />
				<input
					class="field-bare min-w-0 flex-1 text-sm"
					bind:value={name}
					maxlength="100"
					autocomplete="off"
					placeholder={$i18n.t('Create a workspace')}
					aria-label={$i18n.t('Create a workspace')}
				/>
				{#if name.trim()}
					<button
						type="submit"
						class="shrink-0 text-muted hover:text-strong disabled:opacity-40"
						aria-label={$i18n.t('Create')}
						title={$i18n.t('Create')}
						disabled={creating}
					>
						<Check className="size-3.5" />
					</button>
				{/if}
			</form>
		</DropdownMenu.Content>
	</div>
</Dropdown>
