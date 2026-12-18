<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { organizations, activeOrganizationId, WEBUI_NAME } from '$lib/stores';
	import {
		createWorkspace,
		deleteWorkspaceById,
		getWorkspaces,
		transferWorkspace,
		updateWorkspaceById,
		workspaceSharing
	} from '$lib/apis/workspaces';
	import { workspaceArtifactsBase } from '$lib/apis/artifacts';
	import { copyToClipboard } from '$lib/utils';
	import AddButton from '$lib/components/common/AddButton.svelte';
	import Badge from '$lib/components/common/Badge.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import MemberPicker from '$lib/components/common/MemberPicker.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import DocumentDuplicate from '$lib/components/icons/DocumentDuplicate.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import PencilLine from '$lib/components/icons/PencilLine.svelte';
	import Share from '$lib/components/icons/Share.svelte';
	import ShareWorkspaceModal from '$lib/components/workspace/ShareWorkspaceModal.svelte';

	const i18n = getContext('i18n');

	// The workspaces the user owns, which they rename, delete and share here,
	// and the ones shared with them, which they share too if they manage one.
	let workspaces: any[] | null = null;
	let showAdd = false;
	let name = '';
	let creating = false;
	let renaming: string | null = null;
	let renameValue = '';
	let deleting: any = null;
	let showDelete = false;
	// Before deleting, the owner may transfer it to someone it is shared with.
	let heirs: any[] = [];
	let picked: any = null;
	let search = '';
	let showTransfer = false;
	let sharing: any = null;
	let showShare = false;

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
	// A personal organization has nobody to share with.
	$: isPersonal = !org || org.kind === 'personal';
	$: sections = [
		{
			title: $i18n.t('My workspaces'),
			items: (workspaces ?? []).filter((w) => w.access === 'owner')
		},
		{
			title: $i18n.t('Workspaces shared with me'),
			items: (workspaces ?? []).filter((w) => w.access !== 'owner')
		}
	];

	const create = async () => {
		if (!name.trim() || creating) return;
		creating = true;
		try {
			await createWorkspace(localStorage.token, { name });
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

	const copyLink = async (workspace: any) => {
		// Its files' folder: a listing in a browser, and the base scripts add paths to.
		const files = `${workspaceArtifactsBase(workspace.address)}/files/`;
		const url = new URL(files, window.location.origin).href;
		if (await copyToClipboard(url)) toast.success($i18n.t('Copied link to clipboard'));
	};

	const askDelete = async (workspace: any) => {
		deleting = workspace;
		heirs = [];
		if (workspace.organization_access || workspace.people) {
			try {
				const s = await workspaceSharing(localStorage.token, workspace.id);
				heirs = s.members.filter((m) => s.organization_access || m.user_id in s.user_access);
			} catch (error) {
				toast.error(`${error}`);
				return;
			}
		}
		picked = null;
		search = '';
		if (heirs.length) showTransfer = true;
		else showDelete = true;
	};

	const transfer = async (heir: any) => {
		showTransfer = false;
		try {
			await transferWorkspace(localStorage.token, deleting.id, heir.user_id);
			toast.success(
				$i18n.t('Transferred the workspace to {{NAME}}', { NAME: heir.name || heir.email })
			);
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
	<title>{$i18n.t('Workspaces')} | {$WEBUI_NAME}</title>
</svelte:head>

<ConfirmDialog
	bind:show={showTransfer}
	title={$i18n.t('Transfer or delete this workspace?')}
	confirmLabel={$i18n.t('Delete')}
	on:confirm={() => (showDelete = true)}
>
	<!-- Enter picks a person here, not the dialog's Delete. -->
	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<div
		class="text-sm text-muted flex-1"
		on:keydown={(e) => e.key === 'Enter' && e.stopPropagation()}
	>
		{$i18n.t('Transfer it to someone it is shared with, or delete it.')}
		<form class="mt-2 flex flex-col gap-2" on:submit|preventDefault={() => transfer(picked)}>
			<MemberPicker
				bind:picked
				bind:search
				members={heirs}
				placeholder={$i18n.t('Search people in {{NAME}}', { NAME: org?.name ?? '' })}
			/>
			{#if picked}
				<button type="submit" class="btn-secondary">
					{$i18n.t('Transfer to {{NAME}}', { NAME: picked.name || picked.email })}
				</button>
			{/if}
		</form>
	</div>
</ConfirmDialog>

<ConfirmDialog
	bind:show={showDelete}
	title={$i18n.t('Delete this workspace?')}
	message={$i18n.t(
		'Deleting this workspace permanently deletes its files. Its chats ({{CHATS}}) are archived and keep their messages but not the files, and its scheduled tasks ({{TASKS}}) are turned off.',
		{ CHATS: deleting?.chats ?? 0, TASKS: deleting?.tasks ?? 0 }
	) +
		(deleting?.organization_access || deleting?.people
			? ' ' +
				$i18n.t(
					'It is deleted for everyone it is shared with, whatever their access, and some of these chats and tasks may be theirs.'
				)
			: '')}
	confirmLabel={$i18n.t('Delete')}
	on:confirm={remove}
/>

<ShareWorkspaceModal bind:show={showShare} workspace={sharing} on:change={refresh} />

{#if workspaces !== null}
	<div class="flex flex-col gap-1 mb-1.5">
		<div class="flex justify-between items-center">
			<div class="flex md:self-center text-xl font-medium items-center">
				{$i18n.t('Workspaces')}
				<div class="flex self-center w-[1px] h-6 mx-2.5 bg-surface" />
				<span class="text-lg font-medium text-body">{workspaces.length}</span>
			</div>
			<AddButton label={$i18n.t('New workspace')} on:click={() => (showAdd = !showAdd)} />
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

	{#each sections as section}
		{#if section.items.length > 0}
			<div class="sub-title mt-4">{section.title}</div>
			<div class="mb-5 gap-2 grid grid-cols-1 lg:grid-cols-2 xl:grid-cols-3">
				{#each section.items as workspace (workspace.id)}
					<div
						class="flex space-x-4 cursor-default text-left w-full px-3 py-2 hover:bg-tint transition rounded-xl"
					>
						<div class="w-full">
							<!-- As tall with no buttons as with them, so the cards' names line up. -->
							<div class="flex items-center justify-between -mt-1 min-h-7">
								<!-- Mine: who it is shared with. Someone else's: what I may do with it. -->
								{#if workspace.access === 'manage'}
									<Badge type="warning" content={$i18n.t('Manage')} />
								{:else if workspace.access === 'write'}
									<Badge type="success" content={$i18n.t('Write')} />
								{:else if workspace.access === 'read'}
									<Badge type="info" content={$i18n.t('Read')} />
								{:else if workspace.organization_access}
									<Badge type="success" content={$i18n.t('Organization')} />
								{:else if workspace.people}
									<Badge type="info" content={$i18n.t('Shared')} />
								{:else}
									<Badge type="muted" content={$i18n.t('Private')} />
								{/if}

								{#if workspace.access === 'owner' || workspace.access === 'manage'}
									<div class="flex self-center gap-0.5 -mr-1 translate-y-1">
										{#if !isPersonal}
											<Tooltip content={$i18n.t('Share')}>
												<button
													class="btn-ghost"
													type="button"
													aria-label={$i18n.t('Share')}
													on:click={() => {
														sharing = workspace;
														showShare = true;
													}}
												>
													<Share />
												</button>
											</Tooltip>
										{/if}
										{#if workspace.access === 'owner'}
											<Tooltip content={$i18n.t('Rename')}>
												<button
													class="btn-ghost"
													type="button"
													aria-label={$i18n.t('Rename')}
													on:click={() => {
														renaming = renaming === workspace.id ? null : workspace.id;
														renameValue = workspace.name;
													}}
												>
													<PencilLine className="size-4" />
												</button>
											</Tooltip>
											<Tooltip content={$i18n.t('Delete')}>
												<button
													class="btn-ghost"
													type="button"
													aria-label={$i18n.t('Delete')}
													on:click={() => askDelete(workspace)}
												>
													<GarbageBin />
												</button>
											</Tooltip>
										{/if}
									</div>
								{/if}
							</div>

							<div class="px-1 mb-1">
								<div class="flex items-center gap-1">
									<div class="font-semibold line-clamp-1 h-fit">{workspace.name}</div>
									<!-- Where its files are served, whichever chat wrote them. -->
									<Tooltip content={$i18n.t('Copy API link')}>
										<button
											type="button"
											class="shrink-0 rounded-xl p-1 text-muted transition hover:bg-tint hover:text-strong"
											aria-label={$i18n.t('Copy API link')}
											on:click={() => copyLink(workspace)}
										>
											<DocumentDuplicate className="size-3.5" />
										</button>
									</Tooltip>
								</div>
								<div class="mt-2 text-xs text-muted">
									{$i18n.t('{{COUNT}} chats', { COUNT: workspace.chats })} ·
									{$i18n.t('{{COUNT}} scheduled tasks', { COUNT: workspace.tasks })}
									{#if workspace.access !== 'owner' && workspace.owner_name}
										· {$i18n.t('Owner')}: {workspace.owner_name}
									{/if}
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
				{/each}
			</div>
		{/if}
	{/each}
	{#if workspaces.length === 0}
		<div class="text-sm text-muted py-6 text-center">{$i18n.t('No workspaces yet.')}</div>
	{/if}

	<div class="text-muted text-xs mt-1 mb-2">
		ⓘ {$i18n.t(
			'A workspace is a folder of files that is kept between chats. Chats and scheduled tasks started in it share its files. Choose one, or create one, in the message box of a new chat.'
		)}
		{#if !isPersonal}
			{$i18n.t(
				"A workspace is its owner's alone until they share it, with named people or with everyone in the organization. People with read access can open its files; people with write access can also start chats and scheduled tasks in it; people with manage access can also change who it is shared with."
			)}
		{/if}
	</div>
{:else}
	<div class="w-full h-full flex justify-center items-center">
		<Spinner />
	</div>
{/if}
