<script lang="ts">
	import XMarkSolid from '$lib/components/icons/XMarkSolid.svelte';
	import { createEventDispatcher, getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import localizedFormat from 'dayjs/plugin/localizedFormat';

	import {
		chatSharing,
		copyChatShareLink,
		deleteChatShareLink,
		shareLinkUrl,
		type ChatSharing,
		type ShareLink
	} from '$lib/apis/chats';
	import { avatarSrc, copyToClipboard } from '$lib/utils';
	import MemberPicker, { EVERYONE } from '$lib/components/common/MemberPicker.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import AddButton from '$lib/components/common/AddButton.svelte';
	import GlobeAltSolid from '$lib/components/icons/GlobeAltSolid.svelte';
	import UsersSolid from '$lib/components/icons/UsersSolid.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();
	dayjs.extend(localizedFormat);

	export let show = false;
	export let chatId: string;

	const DEFAULT_DAYS = 7;
	const MAX_DAYS = 365;

	type Member = ChatSharing['members'][number];

	let sharing: ChatSharing | null = null;

	// People: what is typed, and the entry picked from the matches: a member,
	// or everyone in the organization.
	let search = '';
	let picked: Member | typeof EVERYONE | null = null;

	// Public links: the row that makes one, and its expiry.
	let adding = false;
	let days: number = DEFAULT_DAYS;
	// The link being created, shown greyed out above the others until it exists.
	let pending: ShareLink | null = null;

	let showDeleteConfirm = false;
	let deleteId = '';

	$: if (!show) {
		sharing = null;
		search = '';
		picked = null;
		adding = false;
		days = DEFAULT_DAYS;
	}
	$: if (show && chatId) load();

	$: everyoneLabel = $i18n.t('Everyone in {{NAME}}', { NAME: sharing?.organization_name ?? '' });
	$: members = sharing?.members ?? [];
	$: people = members.filter((m) => sharing?.user_ids.includes(m.user_id));
	$: everyone = sharing?.visibility === 'organization';
	$: validDays = Number.isInteger(days) && days >= 1 && days <= MAX_DAYS;
	$: links = pending ? [pending, ...(sharing?.links ?? [])] : (sharing?.links ?? []);

	const load = async () => {
		try {
			sharing = await chatSharing(localStorage.token, chatId);
		} catch (error) {
			toast.error(`${error}`);
		}
	};

	const change = async (next: { visibility?: string; user_ids?: string[] }) => {
		try {
			sharing = await chatSharing(localStorage.token, chatId, next);
			dispatch('change', sharing);
		} catch (error) {
			toast.error(`${error}`);
		}
	};

	const addPicked = async () => {
		if (!picked || !sharing) return;
		await change(
			picked === EVERYONE
				? { visibility: 'organization' }
				: { user_ids: [...sharing.user_ids, picked.user_id] }
		);
		picked = null;
		search = '';
	};

	const removePerson = (userId: string) =>
		change({ user_ids: (sharing?.user_ids ?? []).filter((id) => id !== userId) });

	const addLink = async () => {
		if (!validDays || pending) return;
		pending = {
			id: '',
			created_at: dayjs().unix(),
			expires_at: dayjs().add(days, 'day').unix()
		};
		try {
			await copyChatShareLink(localStorage.token, chatId, days);
			toast.success($i18n.t('Copied shared chat URL to clipboard!'));
			await load();
		} catch (error) {
			toast.error(`${error}`);
		}
		pending = null;
		adding = false;
	};

	const copyLink = async (id: string) => {
		if (await copyToClipboard(shareLinkUrl(id))) {
			toast.success($i18n.t('Copied shared chat URL to clipboard!'));
		}
	};

	const deleteLink = async (id: string) => {
		try {
			await deleteChatShareLink(localStorage.token, chatId, id);
			if (sharing) sharing.links = sharing.links.filter((link) => link.id !== id);
		} catch (error) {
			toast.error(`${error}`);
		}
	};
</script>

<ConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete share link?')}
	message={$i18n.t('Anyone who has this link will no longer be able to open it.')}
	confirmLabel={$i18n.t('Delete')}
	on:confirm={() => deleteLink(deleteId)}
/>

<!-- A little wider than "sm", so a link's created and expiry dates fit on one line. -->
<Modal size="sm" className="bg-white dark:bg-gray-900 rounded-2xl w-[34rem]!" bind:show>
	<div>
		<div class="flex justify-between dark:text-gray-300 px-5 pt-4 pb-2">
			<h2 class="modal-title">{$i18n.t('Share chat')}</h2>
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
				{#if sharing.in_workspace}
					<div class="text-xs text-muted">
						{$i18n.t("Everyone who can read this chat can see all of its workspace's files.")}
					</div>
				{/if}
				{#if !sharing.personal}
					<section aria-labelledby="share-people-title">
						<h3 id="share-people-title" class="sub-title">
							{$i18n.t('People with read access')}
						</h3>

						<form class="flex items-center gap-2" on:submit|preventDefault={addPicked}>
							<MemberPicker
								bind:picked
								bind:search
								members={members.filter((m) => !people.includes(m))}
								everyone={everyone ? null : { label: everyoneLabel, logo: sharing.organization_logo }}
								placeholder={$i18n.t('Search people in {{NAME}}', { NAME: sharing.organization_name })}
							/>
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
										<button
											type="button"
											class="btn-ghost p-1.5"
											aria-label={$i18n.t('Remove')}
											title={$i18n.t('Remove')}
											on:click={() => change({ visibility: 'private' })}
										>
											<XMark className="size-4" />
										</button>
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
										<button
											type="button"
											class="btn-ghost p-1.5"
											aria-label={$i18n.t('Remove')}
											title={$i18n.t('Remove')}
											on:click={() => removePerson(member.user_id)}
										>
											<XMark className="size-4" />
										</button>
									</li>
								{/each}
							</ul>
						{/if}
					</section>
				{/if}

				<section aria-labelledby="share-links-title">
					<div class="flex items-center justify-between">
						<h3 id="share-links-title" class="sub-title mb-0">
							{$i18n.t('Public snapshots')}
						</h3>
						<!-- The same add button as the workspace pages; it opens and closes the row. -->
						<AddButton
							label={$i18n.t('Share')}
							on:click={() => {
								adding = !adding;
							}}
						/>
					</div>

					{#if adding}
						<form class="mt-2" on:submit|preventDefault={addLink}>
							<div class="flex items-center gap-2">
								<label class="flex flex-1 items-center gap-2 text-sm">
									{$i18n.t('Expires after')}
									<input
										class="field-outline w-16 px-2 focus:border-gray-500"
										type="number"
										min="1"
										max={MAX_DAYS}
										step="1"
										required
										aria-label={$i18n.t('Expires after (days)')}
										bind:value={days}
									/>
									<span class="text-muted">{$i18n.t('days')}</span>
								</label>
								<button
									type="submit"
									id="share-link-commit"
									class="btn-ghost disabled:opacity-40"
									aria-label={$i18n.t('Add')}
									title={$i18n.t('Add')}
									disabled={!validDays || !!pending}
								>
									<Check className="size-4" />
								</button>
							</div>
							<div class="mt-1 mb-3 text-xs text-muted">
								{validDays
									? $i18n.t(
											'Anyone with this link will be able to see this chat and its files until {{DATE}}.',
											{ DATE: dayjs().add(days, 'day').format('LL') }
										)
									: $i18n.t('Choose between 1 and {{MAX}} days.', { MAX: MAX_DAYS })}
							</div>
						</form>
					{/if}

					{#if links.length}
						<ul class="mt-2 flex flex-col gap-1.5">
							{#each links as link (link.id)}
								<li
									class="flex items-center justify-between gap-3 rounded-lg border border-line-strong px-3 py-1.5 text-sm"
									class:opacity-50={!link.id}
									aria-busy={!link.id}
								>
									<div class="flex min-w-0 items-center gap-2">
										<span class="flex size-5 shrink-0 items-center justify-center text-muted">
											<GlobeAltSolid className="size-4" />
										</span>
										<div class="flex flex-col">
											<span>
												{$i18n.t('Created on {{DATE}}', {
													DATE: dayjs.unix(link.created_at).format('lll')
												})}
											</span>
											<span class="text-xs text-muted">
												{link.expires_at
													? $i18n.t('Expires {{DATE}}', {
															DATE: dayjs.unix(link.expires_at).format('lll')
														})
													: $i18n.t('Never expires')}
											</span>
										</div>
									</div>
									{#if link.id}
										<div class="flex items-center gap-1">
											<button
												type="button"
												class="flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-line-strong px-3 py-1.5 text-sm font-medium text-strong transition hover:bg-tint"
												on:click={() => copyLink(link.id)}
											>
												<!-- The same pill as the add buttons, so it reads as a button. -->
												<Clipboard className="size-3.5" />
												{$i18n.t('Copy link')}
											</button>
											<button
												type="button"
												class="btn-ghost p-1.5"
												aria-label={$i18n.t('Delete link')}
												title={$i18n.t('Delete link')}
												on:click={() => {
													deleteId = link.id;
													showDeleteConfirm = true;
												}}
											>
												<GarbageBin />
											</button>
										</div>
									{:else}
										<div class="p-1.5" role="status" aria-label={$i18n.t('Loading...')}>
											<Spinner className="size-4" />
										</div>
									{/if}
								</li>
							{/each}
						</ul>
					{/if}
				</section>
			</div>
		{/if}
	</div>
</Modal>
