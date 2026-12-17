<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import { toast } from 'svelte-sonner';

	import {
		workspaceSharing,
		type WorkspaceAccess,
		type WorkspaceSharing
	} from '$lib/apis/workspaces';
	import { WEBUI_BASE_URL } from '$lib/constants';
	import Modal from '$lib/components/common/Modal.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import UsersSolid from '$lib/components/icons/UsersSolid.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import XMarkSolid from '$lib/components/icons/XMarkSolid.svelte';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	// The Share chat dialog's people section, with a level of access on each row.
	export let show = false;
	export let workspace: { id: string; name: string } | null = null;

	const EVERYONE = 'everyone';

	type Member = WorkspaceSharing['members'][number];

	let sharing: WorkspaceSharing | null = null;

	// People: what is typed, the entry picked from the matches (a member, or
	// everyone in the organization), and the access they get.
	let search = '';
	let picked: Member | typeof EVERYONE | null = null;
	let level: WorkspaceAccess = 'read';

	$: if (!show) {
		sharing = null;
		search = '';
		picked = null;
		level = 'read';
	}
	$: if (show && workspace) load(workspace.id);

	$: everyoneLabel = $i18n.t('Everyone in {{NAME}}', { NAME: sharing?.organization_name ?? '' });
	$: members = sharing?.members ?? [];
	$: people = members.filter((m) => m.user_id in (sharing?.user_access ?? {}));
	$: everyone = !!sharing?.organization_access;
	$: query = search.trim().toLowerCase();
	$: matchEveryone = !picked && !everyone && everyoneLabel.toLowerCase().includes(query);
	$: matches = picked
		? []
		: members.filter(
				(m) =>
					!(m.user_id in (sharing?.user_access ?? {})) &&
					`${m.name ?? ''} ${m.email ?? ''}`.toLowerCase().includes(query)
			);

	// The pictures member lists already trust; anything else shows the default.
	const avatarSrc = (url: string | null) =>
		url?.startsWith(WEBUI_BASE_URL) ||
		url?.startsWith('https://www.gravatar.com/avatar/') ||
		url?.startsWith('data:')
			? url
			: '/user.png';

	const load = async (id: string) => {
		try {
			sharing = await workspaceSharing(localStorage.token, id);
		} catch (error) {
			toast.error(`${error}`);
		}
	};

	const change = async (next: Parameters<typeof workspaceSharing>[2]) => {
		if (!workspace) return;
		try {
			sharing = await workspaceSharing(localStorage.token, workspace.id, next);
			dispatch('change');
		} catch (error) {
			toast.error(`${error}`);
		}
	};

	const pick = (entry: Member | typeof EVERYONE) => {
		picked = entry;
		search =
			entry === EVERYONE
				? everyoneLabel
				: entry.name && entry.email
					? `${entry.name} (${entry.email})`
					: entry.name || entry.email || '';
	};

	// The selects hand over their value as a string.
	const setPerson = (userId: string, access: string | null) => {
		const { [userId]: _, ...rest } = sharing?.user_access ?? {};
		return change({
			user_access: access ? { ...rest, [userId]: access as WorkspaceAccess } : rest
		});
	};

	const setEveryone = (access: string) =>
		change({ organization_access: access as WorkspaceAccess | 'none' });

	const addPicked = async () => {
		if (!picked) return;
		await (picked === EVERYONE ? setEveryone(level) : setPerson(picked.user_id, level));
		picked = null;
		search = '';
	};
</script>

<Modal size="sm" className="bg-white dark:bg-gray-900 rounded-2xl w-[34rem]!" bind:show>
	<div>
		<div class="flex justify-between dark:text-gray-300 px-5 pt-4 pb-2">
			<h2 class="modal-title line-clamp-1">
				{$i18n.t('Share workspace')}{workspace ? `: ${workspace.name}` : ''}
			</h2>
			<button
				class="self-center"
				aria-label={$i18n.t('Close')}
				on:click={() => {
					show = false;
				}}
			>
				<XMarkSolid className="size-5" />
			</button>
		</div>
		{#if sharing}
			<div class="flex flex-col gap-5 px-5 pb-5 pt-2 dark:text-gray-200">
				<section aria-labelledby="share-workspace-people-title">
					<h3 id="share-workspace-people-title" class="sub-title">
						{$i18n.t('People with access')}
					</h3>

					<form class="flex items-center gap-2" on:submit|preventDefault={addPicked}>
						<!-- The matches show while the search has focus or text in it. -->
						<div class="group relative flex-1">
							<!-- The picked entry keeps its picture, as in the matches. -->
							{#if picked}
								<span
									class="pointer-events-none absolute top-1/2 left-3 flex -translate-y-1/2"
									aria-hidden="true"
								>
									{#if picked !== EVERYONE}
										<img
											src={avatarSrc(picked.profile_image_url)}
											alt=""
											class="size-5 shrink-0 rounded-full object-cover"
										/>
									{:else if sharing.organization_logo}
										<img
											src={sharing.organization_logo}
											alt=""
											class="size-5 shrink-0 rounded-full object-cover"
										/>
									{:else}
										<span class="flex size-5 shrink-0 items-center justify-center text-muted">
											<UsersSolid className="size-4" />
										</span>
									{/if}
								</span>
							{/if}
							<input
								class="field-outline focus:border-gray-500 {picked ? 'pl-10' : ''}"
								type="search"
								autocomplete="off"
								placeholder={$i18n.t('Search people in {{NAME}}', {
									NAME: sharing.organization_name
								})}
								aria-label={$i18n.t('Search people in {{NAME}}', {
									NAME: sharing.organization_name
								})}
								bind:value={search}
								on:input={() => {
									picked = null;
								}}
								on:keydown={(e) => {
									if (e.key === 'Enter' && !picked && (matchEveryone || matches.length)) {
										e.preventDefault();
										pick(matchEveryone ? EVERYONE : matches[0]);
									}
								}}
							/>
							{#if matchEveryone || matches.length}
								<ul
									class="menu-panel absolute top-full right-0 left-0 mt-1 max-h-48 flex-col overflow-y-auto {search.trim()
										? 'flex'
										: 'hidden group-focus-within:flex'}"
								>
									{#if matchEveryone}
										<li>
											<button
												type="button"
												class="menu-item w-full text-left"
												on:click={() => pick(EVERYONE)}
											>
												<!-- The organization's logo, or the team icon when it has none. -->
												{#if sharing.organization_logo}
													<img
														src={sharing.organization_logo}
														alt=""
														class="size-5 shrink-0 rounded-full object-cover"
													/>
												{:else}
													<span class="flex size-5 shrink-0 items-center justify-center text-muted">
														<UsersSolid className="size-4" />
													</span>
												{/if}
												<span class="truncate">{everyoneLabel}</span>
											</button>
										</li>
									{/if}
									{#each matches as member (member.user_id)}
										<li>
											<button
												type="button"
												class="menu-item w-full text-left"
												on:click={() => pick(member)}
											>
												<img
													src={avatarSrc(member.profile_image_url)}
													alt=""
													class="size-5 shrink-0 rounded-full object-cover"
												/>
												<span class="truncate">
													{member.name || member.email}
													{#if member.name && member.email}
														<span class="text-xs text-muted">{member.email}</span>
													{/if}
												</span>
											</button>
										</li>
									{/each}
								</ul>
							{/if}
						</div>
						<select
							class="field-outline w-28 shrink-0 focus:border-gray-500"
							aria-label={$i18n.t('Access')}
							bind:value={level}
						>
							<option value="read">{$i18n.t('Read')}</option>
							<option value="write">{$i18n.t('Write')}</option>
							<option value="manage">{$i18n.t('Manage')}</option>
						</select>
						<button
							type="submit"
							class="btn-ghost disabled:opacity-40"
							aria-label={$i18n.t('Add')}
							title={$i18n.t('Add')}
							disabled={!picked}
						>
							<Check className="size-4" />
						</button>
					</form>

					{#if everyone || people.length}
						<ul class="mt-2 flex flex-col gap-1.5">
							{#if everyone}
								<li
									class="flex items-center justify-between gap-3 rounded-lg border border-line-strong px-3 py-1.5 text-sm"
								>
									<span class="flex min-w-0 items-center gap-2">
										<!-- The organization's logo, or the team icon when it has none. -->
										{#if sharing.organization_logo}
											<img
												src={sharing.organization_logo}
												alt=""
												class="size-5 shrink-0 rounded-full object-cover"
											/>
										{:else}
											<span class="flex size-5 shrink-0 items-center justify-center text-muted">
												<UsersSolid className="size-4" />
											</span>
										{/if}
										<span class="truncate">{everyoneLabel}</span>
									</span>
									<div class="flex shrink-0 items-center gap-1">
										<select
											class="field-bare w-24 cursor-pointer pr-6 text-right text-sm"
											aria-label={$i18n.t('Access')}
											value={sharing.organization_access}
											on:change={(e) => setEveryone(e.currentTarget.value)}
										>
											<option value="read">{$i18n.t('Read')}</option>
											<option value="write">{$i18n.t('Write')}</option>
											<option value="manage">{$i18n.t('Manage')}</option>
										</select>
										<button
											type="button"
											class="btn-ghost p-1.5"
											aria-label={$i18n.t('Remove')}
											title={$i18n.t('Remove')}
											on:click={() => setEveryone('none')}
										>
											<XMark className="size-4" />
										</button>
									</div>
								</li>
							{/if}
							{#each people as member (member.user_id)}
								<li
									class="flex items-center justify-between gap-3 rounded-lg border border-line-strong px-3 py-1.5 text-sm"
								>
									<span class="flex min-w-0 items-center gap-2">
										<img
											src={avatarSrc(member.profile_image_url)}
											alt=""
											class="size-5 shrink-0 rounded-full object-cover"
										/>
										<span class="truncate">
											{member.name || member.email}
											{#if member.name && member.email}
												<span class="text-xs text-muted">{member.email}</span>
											{/if}
										</span>
									</span>
									<div class="flex shrink-0 items-center gap-1">
										<select
											class="field-bare w-24 cursor-pointer pr-6 text-right text-sm"
											aria-label={$i18n.t('Access')}
											value={sharing.user_access[member.user_id]}
											on:change={(e) => setPerson(member.user_id, e.currentTarget.value)}
										>
											<option value="read">{$i18n.t('Read')}</option>
											<option value="write">{$i18n.t('Write')}</option>
											<option value="manage">{$i18n.t('Manage')}</option>
										</select>
										<button
											type="button"
											class="btn-ghost p-1.5"
											aria-label={$i18n.t('Remove')}
											title={$i18n.t('Remove')}
											on:click={() => setPerson(member.user_id, null)}
										>
											<XMark className="size-4" />
										</button>
									</div>
								</li>
							{/each}
						</ul>
					{/if}
				</section>

				<div class="text-xs text-muted">
					{$i18n.t(
						"Read: open the workspace's files. Write: also start chats and scheduled tasks in it and upload files. Manage: also change who it is shared with. Only its owner can rename or delete it."
					)}
				</div>
			</div>
		{/if}
	</div>
</Modal>
