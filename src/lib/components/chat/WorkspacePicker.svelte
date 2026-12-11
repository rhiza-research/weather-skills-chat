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
	let naming = false;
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

	const pick = (id: string) => {
		value = id;
		naming = false;
	};

	// A workspace made here is its maker's alone until they share it on the Chat workspaces tab.
	const create = async () => {
		if (!name.trim() || creating) return;
		creating = true;
		try {
			const created = await createWorkspace(localStorage.token, { name });
			workspaces = [created, ...workspaces];
			value = created.id;
			naming = false;
			name = '';
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			creating = false;
		}
	};
</script>

<div class="flex flex-wrap items-center gap-2 text-xs text-muted">
	<Dropdown bind:show>
		<div
			class="flex items-center gap-1.5 rounded-full px-2 py-1 transition hover:bg-tint hover:text-strong"
		>
			<FolderOpen className="size-3.5" />
			<span class="shrink-0">{$i18n.t('Workspace')}</span>
			<span class="truncate max-w-64 {selected ? 'text-strong font-medium' : ''}">
				{selected?.name ?? $i18n.t('None: this chat keeps its own files')}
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
				<DropdownMenu.Item class="menu-item" on:click={() => pick('')}>
					<div class="line-clamp-1">{$i18n.t('None: this chat keeps its own files')}</div>
					{#if !value}<Check className="ml-auto size-3.5 shrink-0" />{/if}
				</DropdownMenu.Item>
				{#if mine.length > 0}
					<div class="px-3 pt-2 pb-1 text-xs text-muted">{$i18n.t('My workspaces')}</div>
					{#each mine as workspace (workspace.id)}
						<DropdownMenu.Item class="menu-item" on:click={() => pick(workspace.id)}>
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
						<DropdownMenu.Item class="menu-item" on:click={() => pick(workspace.id)}>
							<div class="line-clamp-1">{workspace.name}</div>
							{#if workspace.id === value}<Check className="ml-auto size-3.5 shrink-0" />{/if}
						</DropdownMenu.Item>
					{/each}
				{/if}
				<hr class="border-line my-0.5" />
				<DropdownMenu.Item class="menu-item" on:click={() => (naming = true)}>
					<Plus className="size-3.5" strokeWidth="2.5" />
					<div class="line-clamp-1">{$i18n.t('New workspace')}…</div>
				</DropdownMenu.Item>
			</DropdownMenu.Content>
		</div>
	</Dropdown>

	{#if naming}
		<form class="flex items-center gap-1.5" on:submit|preventDefault={create}>
			<input
				class="field w-48 min-w-0 py-1 text-xs"
				bind:value={name}
				maxlength="100"
				placeholder={$i18n.t('Workspace name')}
				aria-label={$i18n.t('Workspace name')}
			/>
			<button class="btn-secondary" type="submit" disabled={!name.trim() || creating}>
				{$i18n.t('Create')}
			</button>
			<button class="btn-ghost px-2 py-1 text-xs" type="button" on:click={() => (naming = false)}>
				{$i18n.t('Cancel')}
			</button>
		</form>
	{/if}
</div>
