<script lang="ts">
	import EllipsisHorizontal from '$lib/components/icons/EllipsisHorizontal.svelte';
	import { getContext, type ComponentType } from 'svelte';
	import { toast } from 'svelte-sonner';

	import {
		WEBUI_NAME,
		banners,
		chatId,
		chatWorkspace,
		chatWorkspaceName,
		config,
		mobile,
		renamingChatId,
		settings,
		showArchivedChats,
		showArtifacts,
		showCallOverlay,
		showControls,
		showSidebar,
		temporaryChatEnabled,
		user
	} from '$lib/stores';

	import { slide } from 'svelte/transition';
	import { page } from '$app/stores';

	import ModelSelector from '../chat/ModelSelector.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import ChatMenu from '$lib/components/layout/Sidebar/ChatMenu.svelte';
	import UserMenu from '$lib/components/layout/Sidebar/UserMenu.svelte';
	import MenuLines from '../icons/MenuLines.svelte';
	import FolderOpen from '../icons/FolderOpen.svelte';
	import DocumentChartBar from '../icons/DocumentChartBar.svelte';

	import PencilSquare from '../icons/PencilSquare.svelte';
	import Share from '../icons/Share.svelte';
	import { refreshSidebar } from '$lib/chat/reconnect';
	import Banner from '../common/Banner.svelte';
	import ToolRunnerBand from './ToolRunnerBand.svelte';
	import ContextRing from './MessageInput/ContextRing.svelte';

	const i18n = getContext('i18n');

	export let initNewChat: Function;
	export let title: string = $WEBUI_NAME;
	export let shareEnabled: boolean = false;
	export let onVisibilityChange: (visibility: string) => void = () => {};

	export let chat;
	export let history;
	export let compacting = false;
	export let onCompact: (() => void) | null = null;
	export let selectedModels;
	export let showModelSelector = true;

	$: artifactsPanelOpen = $showControls && $showArtifacts;

	let showShareChatModal = false;
	// The modal loads when first opened and stays mounted, so it can animate closed.
	let ShareChatModal: ComponentType | null = null;
	$: if (showShareChatModal && !ShareChatModal) {
		import('$lib/components/chat/ShareChatModal.svelte').then((m) => (ShareChatModal = m.default));
	}

	const toggleArtifactsPanel = async () => {
		if (artifactsPanelOpen) {
			await showArtifacts.set(false);
			await showControls.set(false);
			return;
		}
		const stored = parseInt(localStorage.chatControlsSize);
		if (!stored || stored < 20 || stored > 45) {
			localStorage.chatControlsSize = '30';
		}
		await showCallOverlay.set(false);
		await showArtifacts.set(true);
		await showControls.set(true);
	};
</script>

{#if ShareChatModal}
	<svelte:component
		this={ShareChatModal}
		bind:show={showShareChatModal}
		chatId={$chatId}
		on:change={(e) => {
			onVisibilityChange(e.detail.visibility);
			refreshSidebar(true);
		}}
	/>
{/if}

<nav class="sticky top-0 z-30 w-full py-1.5 -mb-8 flex flex-col items-center drag-region">
	<div class="flex items-center w-full px-1.5">
		<div
			class=" bg-linear-to-b via-50% from-white via-white to-transparent dark:from-gray-900 dark:via-gray-900 dark:to-transparent pointer-events-none absolute inset-0 -bottom-7 z-[-1]"
		></div>

		<div class=" flex max-w-full w-full mx-auto px-1 pt-0.5 bg-transparent">
			<div class="flex items-center w-full max-w-full">
				<div
					class="{$showSidebar
						? 'md:hidden'
						: ''} mr-1 self-start flex flex-none items-center text-gray-600 dark:text-gray-400"
				>
					<button
						id="sidebar-toggle-button"
						class="btn-ghost"
						on:click={() => {
							showSidebar.set(!$showSidebar);
						}}
						aria-label={$i18n.t('Toggle Sidebar')}
					>
						<div class=" m-auto self-center">
							<MenuLines />
						</div>
					</button>
				</div>

				<div
					class="flex-1 overflow-hidden max-w-full py-0.5
			{$showSidebar ? 'ml-1' : ''}
			"
				>
					<div class="flex items-start gap-2">
						{#if showModelSelector}
							<div class="min-w-0">
								<ModelSelector bind:selectedModels showSetDefault={!shareEnabled} />
							</div>
						{/if}
						{#if $chatWorkspace}
							<span
								class="mt-1 flex min-w-0 shrink items-center gap-1 rounded-full bg-tint px-2 py-0.5 text-xs text-muted"
							>
								<FolderOpen className="size-3.5 shrink-0" strokeWidth="1.75" />
								<span class="max-w-48 truncate">{$chatWorkspaceName || $i18n.t('In a workspace')}</span>
							</span>
						{/if}
					</div>
				</div>

				<div class="self-start flex flex-none items-center gap-1 text-body">
					<div class="self-center flex">
						<ContextRing {history} {compacting} {onCompact} />
					</div>
					<div class="self-center">
						<ToolRunnerBand />
					</div>
					<!-- <div class="md:hidden flex self-center w-[1px] h-5 mx-2 bg-gray-300 dark:bg-gray-700" /> -->
					{#if shareEnabled && chat && (chat.id || $temporaryChatEnabled)}
						<!-- One flex item: the menu leaves an empty element after its button, which would take a gap of its own. -->
						<div class="flex">
							<ChatMenu
								chatId={chat.id}
								title={chat.chat.title}
								{chat}
								isMine={!chat.user_id || chat.user_id === $user?.id}
								pinnable={false}
								align="end"
								renameHandler={() => {
									showSidebar.set(true);
									renamingChatId.set(chat.id);
								}}
							>
								<button
									class="btn-ghost"
									id="chat-context-menu-button"
									aria-label={$i18n.t('Chat Menu')}
								>
									<!-- Nudged toward the share button: the light dots make an equal gap look wider. -->
									<div class=" m-auto self-center translate-x-px">
										<EllipsisHorizontal className="size-5" />
									</div>
								</button>
							</ChatMenu>
						</div>
					{/if}
					<!-- Only the owner can share; others clone the chat first. -->
					{#if shareEnabled && chat?.id && !$temporaryChatEnabled && (!chat.user_id || chat.user_id === $user?.id)}
						<Tooltip content={$i18n.t('Share chat')}>
							<button
								class="btn-ghost size-9 justify-center"
								id="chat-share-button"
								aria-label={$i18n.t('Share chat')}
								on:click={() => {
									showShareChatModal = true;
								}}
							>
								<Share className="size-[18px]" />
							</button>
						</Tooltip>
					{/if}

					<Tooltip content={artifactsPanelOpen ? $i18n.t('Hide artifacts') : $i18n.t('Show artifacts')}>
						<button
							class="btn-ghost {artifactsPanelOpen ? 'bg-tint' : ''}"
							on:click={toggleArtifactsPanel}
							aria-label={$i18n.t('Artifacts')}
							aria-pressed={artifactsPanelOpen}
							id="artifacts-toggle-button"
						>
							<DocumentChartBar className="size-5 shrink-0" />
							{#if !artifactsPanelOpen}
								<span class="text-xs whitespace-nowrap">{$i18n.t('Artifacts')}</span>
							{/if}
						</button>
					</Tooltip>

					<Tooltip content={$i18n.t('New Chat')}>
						<button
							id="new-chat-button"
							class="btn-ghost {$showSidebar ? 'md:hidden' : ''}"
							on:click={() => {
								initNewChat();
							}}
							aria-label={$i18n.t('New Chat')}
						>
							<div class=" m-auto self-center">
								<PencilSquare className=" size-5" strokeWidth="2" />
							</div>
						</button>
					</Tooltip>

					{#if $user !== undefined && $user !== null}
						<UserMenu
							className="max-w-[200px]!"
							role={$user?.role}
							on:show={(e) => {
								if (e.detail === 'archived-chat') {
									showArchivedChats.set(true);
								}
							}}
						>
							<button
								class="select-none flex rounded-xl p-1.5 w-full hover:bg-tint transition"
								aria-label={$i18n.t('User Menu')}
							>
								<div class=" self-center">
									<img
										src={$user?.profile_image_url}
										class="size-6 object-cover rounded-full"
										alt="User profile"
										draggable="false"
									/>
								</div>
							</button>
						</UserMenu>
					{/if}
				</div>
			</div>
		</div>
	</div>

	{#if !history.currentId && !$chatId && ($banners.length > 0 || ($config?.license_metadata?.type ?? null) === 'trial' || (($config?.license_metadata?.seats ?? null) !== null && $config?.user_count > $config?.license_metadata?.seats))}
		<div class=" w-full z-30 mt-5">
			<div class=" flex flex-col gap-1 w-full">
				{#if ($config?.license_metadata?.type ?? null) === 'trial'}
					<Banner
						banner={{
							type: 'info',
							title: 'Trial License',
							content: $i18n.t(
								'You are currently using a trial license. Please contact support to upgrade your license.'
							)
						}}
					/>
				{/if}

				{#if ($config?.license_metadata?.seats ?? null) !== null && $config?.user_count > $config?.license_metadata?.seats}
					<Banner
						banner={{
							type: 'error',
							title: 'License Error',
							content: $i18n.t(
								'Exceeded the number of seats in your license. Please contact support to increase the number of seats.'
							)
						}}
					/>
				{/if}

				{#each $banners.filter( (b) => (!b.expires_at || b.expires_at * 1000 > Date.now()) && (b.dismissible ? !JSON.parse(localStorage.getItem('dismissedBannerIds') ?? '[]').includes(b.id) : true) ) as banner}
					<Banner
						{banner}
						on:dismiss={(e) => {
							const bannerId = e.detail;

							localStorage.setItem(
								'dismissedBannerIds',
								JSON.stringify(
									[
										bannerId,
										...JSON.parse(localStorage.getItem('dismissedBannerIds') ?? '[]')
									].filter((id) => $banners.find((b) => b.id === id))
								)
							);
						}}
					/>
				{/each}
			</div>
		</div>
	{/if}
</nav>
