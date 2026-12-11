<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { organizations, activeOrganizationId, WEBUI_NAME } from '$lib/stores';
	import {
		createWorkspace,
		deleteWorkspaceById,
		getWorkspaces,
		updateWorkspaceById
	} from '$lib/apis/workspaces';
	import { isOrgAdminRole } from '$lib/utils/catalog';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import AddButton from '$lib/components/common/AddButton.svelte';
	import Badge from '$lib/components/common/Badge.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';

	const i18n = getContext('i18n');

	// Private workspaces are made under the message box of a new chat; this tab
	// is where they are renamed and deleted, and where admins make shared ones.
	let workspaces: any[] | null = null;
	let showAdd = false;
	let name = '';
	let creating = false;
	let renaming: string | null = null;
	let renameValue = '';
	let deleting: any = null;
	let showDelete = false;

	const refresh = async () => {
		try {
			workspaces = await getWorkspaces(localStorage.token);
		} catch (error) {
			toast.error(`${error}`);
			workspaces = [];
		}
	};
	// Again when the active organization changes: the list is that organization's.
	$: $activeOrganizationId, refresh();

	$: org = ($organizations ?? []).find((o) => o.id === $activeOrganizationId);
	$: isPersonal = !org || org.kind === 'personal';
	$: isAdmin = !isPersonal && isOrgAdminRole(org);
	// Private ones first, as on the picker.
	$: items = [...(workspaces ?? [])].sort(
		(a, b) => Number(a.visibility === 'organization') - Number(b.visibility === 'organization')
	);

	const create = async () => {
		if (!name.trim() || creating) return;
		creating = true;
		try {
			await createWorkspace(localStorage.token, { name, visibility: 'organization' });
			name = '';
			showAdd = false;
			await refresh();
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			creating = false;
		}
	};

	const rename = async (workspace: any) => {
		if (!renameValue.trim()) return;
		try {
			await updateWorkspaceById(localStorage.token, workspace.id, { name: renameValue });
			renaming = null;
		} catch (error) {
			toast.error(`${error}`);
		}
		await refresh();
	};

	const remove = async () => {
		try {
			await deleteWorkspaceById(localStorage.token, deleting.id);
		} catch (error) {
			toast.error(`${error}`);
		}
		await refresh();
	};
</script>

<svelte:head>
	<title>{$i18n.t('Chat workspaces')} | {$WEBUI_NAME}</title>
</svelte:head>

<ConfirmDialog
	bind:show={showDelete}
	title={$i18n.t('Delete this workspace?')}
	message={$i18n.t(
		'Its files are deleted. Chats in it ({{CHATS}}) are archived and keep their messages, without the files. Scheduled tasks that use it ({{TASKS}}) have their scheduled runs turned off and no longer use a workspace.',
		{ CHATS: deleting?.chats ?? 0, TASKS: deleting?.tasks ?? 0 }
	) +
		(deleting?.visibility === 'organization'
			? ' ' + $i18n.t('The chats and tasks may belong to other members.')
			: '')}
	confirmLabel={$i18n.t('Delete')}
	on:confirm={remove}
/>

{#if workspaces !== null}
	<div class="flex flex-col gap-1 mb-1.5">
		<div class="flex justify-between items-center">
			<div class="flex md:self-center text-xl font-medium items-center">
				{$i18n.t('Chat workspaces')}
				<div class="flex self-center w-[1px] h-6 mx-2.5 bg-surface" />
				<span class="text-lg font-medium text-body">{items.length}</span>
			</div>
			{#if isAdmin}
				<AddButton label={$i18n.t('New shared workspace')} on:click={() => (showAdd = !showAdd)} />
			{/if}
		</div>
	</div>

	{#if showAdd}
		<form
			class="flex flex-col md:flex-row gap-2 mb-4 mt-2 p-3 rounded-xl bg-surface border border-line"
			on:submit|preventDefault={create}
		>
			<input
				class="flex-1 field-bare text-sm rounded-lg py-2 px-3"
				bind:value={name}
				maxlength="100"
				placeholder={$i18n.t('Workspace name')}
				aria-label={$i18n.t('Workspace name')}
				required
			/>
			<button class="btn-primary rounded-lg py-2" type="submit" disabled={creating}>
				{$i18n.t('Save')}
			</button>
		</form>
	{/if}

	<div class="my-2 mb-5 gap-2 grid grid-cols-1 lg:grid-cols-2 xl:grid-cols-3">
		{#each items as workspace (workspace.id)}
			<div
				class="flex space-x-4 cursor-default text-left w-full px-3 py-2 hover:bg-tint transition rounded-xl"
			>
				<div class="w-full">
					<div class="flex items-center justify-between -mt-1">
						{#if workspace.visibility === 'organization'}
							<Badge type="success" content={$i18n.t('Organization')} />
						{:else}
							<Badge type="muted" content={$i18n.t('Private')} />
						{/if}

						{#if workspace.can_manage}
							<div class="flex self-center gap-0.5 -mr-1 translate-y-1">
								<button
									class="text-xs px-2 py-1.5 rounded-xl hover:bg-tint"
									on:click={() => {
										renaming = renaming === workspace.id ? null : workspace.id;
										renameValue = workspace.name;
									}}
								>
									{$i18n.t('Rename')}
								</button>
								<button
									class="text-xs px-2 py-1.5 rounded-xl text-red-600 hover:bg-red-50 dark:hover:bg-red-950"
									on:click={() => {
										deleting = workspace;
										showDelete = true;
									}}
								>
									{$i18n.t('Delete')}
								</button>
							</div>
						{/if}
					</div>

					<div class="px-1 mb-1">
						<div class="font-semibold line-clamp-1 h-fit">{workspace.name}</div>
						<!-- Where its files are served, whichever chat wrote them. -->
						<div class="text-xs break-all font-mono text-muted">
							{WEBUI_API_BASE_URL}/workspaces/{workspace.address}/artifacts
						</div>
						<div class="mt-2 text-xs text-muted">
							{$i18n.t('{{COUNT}} chats', { COUNT: workspace.chats })} ·
							{$i18n.t('{{COUNT}} scheduled tasks', { COUNT: workspace.tasks })}
						</div>

						{#if renaming === workspace.id}
							<form class="mt-3 flex gap-2" on:submit|preventDefault={() => rename(workspace)}>
								<input
									class="field flex-1"
									bind:value={renameValue}
									maxlength="100"
									aria-label={$i18n.t('Workspace name')}
								/>
								<button class="text-xs px-2 py-1.5 rounded-lg" type="submit">{$i18n.t('Save')}</button>
								<button
									class="text-xs px-2 py-1.5 rounded-lg text-muted"
									type="button"
									on:click={() => (renaming = null)}>{$i18n.t('Cancel')}</button
								>
							</form>
						{/if}
					</div>
				</div>
			</div>
		{:else}
			<div class="col-span-full text-sm text-muted py-6 text-center">
				{$i18n.t('No workspaces yet.')}
			</div>
		{/each}
	</div>

	<div class="text-muted text-xs mt-1 mb-2">
		ⓘ {$i18n.t(
			'A workspace is a folder of files that is kept between chats. Chats and scheduled tasks started in it share its files. Choose one, or create a private one, under the message box of a new chat.'
		)}
		{#if !isPersonal}
			{$i18n.t(
				'A shared workspace is a folder of files that every member of the organization can start chats and scheduled tasks in. Organization admins create, rename and delete shared workspaces.'
			)}
		{/if}
	</div>
{:else}
	<div class="w-full h-full flex justify-center items-center">
		<Spinner />
	</div>
{/if}
