<script lang="ts">
	import EllipsisHorizontalSolid from '$lib/components/icons/EllipsisHorizontalSolid.svelte';
	import { toast } from 'svelte-sonner';
	import { goto } from '$app/navigation';
	import {
		onMount,
		getContext,
		createEventDispatcher,
		tick,
		onDestroy,
		type ComponentType
	} from 'svelte';
	const i18n = getContext('i18n');

	const dispatch = createEventDispatcher();

	import {
		archiveChatById,
		cloneChatById,
		deleteChatById,
		getAllTags,
		updateChatById
	} from '$lib/apis/chats';
	import { putChatListRow } from '$lib/chat/listRow';
	import { chatId, chatTitle as _chatTitle, dropTarget, mobile, showSidebar, tags } from '$lib/stores';

	import ChatMenu from './ChatMenu.svelte';
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import DragGhost from '$lib/components/common/DragGhost.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Document from '$lib/components/icons/Document.svelte';

	export let className = '';

	export let id;
	export let title;
	export let ownerName = '';
	export let isMine = true;
	export let visibility = 'private';
	export let isPersonal = false;
	export let automationId: string | null = null;

	export let selected = false;
	// Shown in a Pinned list: dragging it elsewhere unpins it.
	export let pinned = false;

	let mouseOver = false;

	let confirmEdit = false;

	let chatTitle = title;

	const editChatTitle = async (id, title) => {
		if (title === '') {
			toast.error($i18n.t('Title cannot be an empty string.'));
		} else {
			putChatListRow(
				await updateChatById(localStorage.token, id, {
					title: title
				})
			);

			if (id === $chatId) {
				_chatTitle.set(title);
			}

			dispatch('change');
		}
	};

	const cloneChatHandler = async (id) => {
		const res = await cloneChatById(
			localStorage.token,
			id,
			$i18n.t('Clone of {{TITLE}}', {
				TITLE: title
			})
		).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			putChatListRow(res);
			goto(`/c/${res.id}`);
			dispatch('change');
		}
	};

	const deleteChatHandler = async (id) => {
		const res = await deleteChatById(localStorage.token, id).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			putChatListRow({ id, removed: true });
			// The server drops tags no other chat has.
			tags.set(await getAllTags(localStorage.token));
			if ($chatId === id) {
				// Before leaving, or the new chat skips its model and tools.
				await chatId.set('');
				await goto('/');
				await tick();
			}

			dispatch('change');
		}
	};

	const archiveChatHandler = async (id) => {
		putChatListRow(await archiveChatById(localStorage.token, id));
		tags.set(await getAllTags(localStorage.token));
		dispatch('change');
	};

	const focusEdit = async (node: HTMLInputElement) => {
		node.focus();
	};

	let itemElement;

	let dragged = false;
	let x = 0;
	let y = 0;

	const dragImage = new Image();
	dragImage.src =
		'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';

	const onDragStart = (event) => {
		event.stopPropagation();

		event.dataTransfer.setDragImage(dragImage, 0, 0);

		// Set the data to be transferred
		event.dataTransfer.setData(
			'text/plain',
			JSON.stringify({
				type: 'chat',
				id: id,
				fromPinned: pinned
			})
		);

		dragged = true;
		itemElement.style.opacity = '0.5'; // Optional: Visual cue to show it's being dragged
		// Firefox reports 0 for `drag` event coordinates, so track the pointer with dragover.
		document.addEventListener('dragover', onDrag, true);
	};

	const onDrag = (event) => {
		x = event.clientX;
		y = event.clientY;
	};

	const onDragEnd = (event) => {
		event.stopPropagation();

		itemElement.style.opacity = '1'; // Reset visual cue after drag
		dragged = false;
		dropTarget.set(null);
		document.removeEventListener('dragover', onDrag, true);
	};

	onMount(() => {
		if (itemElement) {
			// Event listener for when dragging starts
			itemElement.addEventListener('dragstart', onDragStart);
			// Event listener for when dragging ends
			itemElement.addEventListener('dragend', onDragEnd);
		}
	});

	onDestroy(() => {
		if (itemElement) {
			itemElement.removeEventListener('dragstart', onDragStart);
			document.removeEventListener('dragover', onDrag, true);
			itemElement.removeEventListener('dragend', onDragEnd);
		}
	});

	let showDeleteConfirm = false;
	let showShareChatModal = false;
	let showCloneToOrgModal = false;
	// Each modal loads when first opened and stays mounted, so it can animate closed.
	let ShareChatModal: ComponentType | null = null;
	let CloneToOrganizationModal: ComponentType | null = null;
	$: if (showShareChatModal && !ShareChatModal) {
		import('$lib/components/chat/ShareChatModal.svelte').then((m) => (ShareChatModal = m.default));
	}
	$: if (showCloneToOrgModal && !CloneToOrganizationModal) {
		import('$lib/components/chat/CloneToOrganizationModal.svelte').then(
			(m) => (CloneToOrganizationModal = m.default)
		);
	}

	const chatTitleInputKeydownHandler = (e) => {
		if (e.key === 'Enter') {
			e.preventDefault();
			editChatTitle(id, chatTitle);
			confirmEdit = false;
			chatTitle = '';
		} else if (e.key === 'Escape') {
			e.preventDefault();
			confirmEdit = false;
			chatTitle = '';
		}
	};
</script>

{#if ShareChatModal}
	<svelte:component this={ShareChatModal} bind:show={showShareChatModal} chatId={id} />
{/if}
{#if CloneToOrganizationModal}
	<svelte:component
		this={CloneToOrganizationModal}
		bind:show={showCloneToOrgModal}
		chatId={id}
		{title}
	/>
{/if}

<DeleteConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete chat?')}
	on:confirm={() => {
		deleteChatHandler(id);
	}}
>
	<div class="text-sm text-muted flex-1 line-clamp-3">
		{$i18n.t('This will delete')} <span class="  font-semibold">{title}</span>.
	</div>
</DeleteConfirmDialog>

{#if dragged && x && y}
	<DragGhost {x} {y}>
		<div class=" bg-black/80 backdrop-blur-2xl px-2 py-1 rounded-lg w-fit max-w-40">
			<div class="flex items-center gap-1">
				<Document className=" size-[18px]" strokeWidth="2" />
				<div class=" text-xs text-white line-clamp-1">
					{title}
				</div>
			</div>
			{#if $dropTarget}
				<div class="text-[11px] text-white/70 line-clamp-1">
					{$i18n.t('Move to {{name}}', { name: $dropTarget.name })}
				</div>
			{/if}
		</div>
	</DragGhost>
{/if}

<div
	bind:this={itemElement}
	class=" w-full {className} relative group"
	draggable={isMine && !confirmEdit}
>
	{#if confirmEdit}
		<div
			class=" w-full flex justify-between rounded-xl px-3 py-1.5 {id === $chatId ||
			confirmEdit
				? 'bg-gray-200 dark:bg-gray-900'
				: selected
					? 'bg-gray-100 dark:bg-gray-950'
					: 'group-hover:bg-gray-100 dark:group-hover:bg-gray-950'}  whitespace-nowrap text-ellipsis"
		>
			<input
				use:focusEdit
				bind:value={chatTitle}
				id="chat-title-input-{id}"
				class="field-bare mr-10"
				on:keydown={chatTitleInputKeydownHandler}
			/>
		</div>
	{:else}
		<a
			class=" w-full flex justify-between rounded-xl px-3 py-1.5 {id === $chatId ||
			confirmEdit
				? 'bg-gray-200 dark:bg-gray-900'
				: selected
					? 'bg-gray-100 dark:bg-gray-950'
					: ' group-hover:bg-gray-100 dark:group-hover:bg-gray-950'}  whitespace-nowrap text-ellipsis"
			href="/c/{id}"
			on:click={() => {
				dispatch('select');

				if ($mobile) {
					showSidebar.set(false);
				}
			}}
			on:mouseenter={(e) => {
				mouseOver = true;
			}}
			on:mouseleave={(e) => {
				mouseOver = false;
			}}
			on:focus={(e) => {}}
			draggable="false"
		>
			<div class=" flex self-center flex-1 w-full min-w-0 items-start gap-1">
				{#if $$slots.status}
					<div class="self-center shrink-0 flex w-2 mr-1"><slot name="status" /></div>
				{/if}
				{#if !isMine}
					<svg
						xmlns="http://www.w3.org/2000/svg"
						viewBox="0 0 16 16"
						fill="currentColor"
						class="size-3 shrink-0 mt-1 text-muted"
						aria-label={$i18n.t("You can't edit this chat")}
					>
						<title>{$i18n.t("You can't edit this chat")}</title>
						<path
							fill-rule="evenodd"
							d="M8 1a3.5 3.5 0 0 0-3.5 3.5V7A1.5 1.5 0 0 0 3 8.5v5A1.5 1.5 0 0 0 4.5 15h7a1.5 1.5 0 0 0 1.5-1.5v-5A1.5 1.5 0 0 0 11.5 7V4.5A3.5 3.5 0 0 0 8 1Zm2 6V4.5a2 2 0 1 0-4 0V7h4Z"
							clip-rule="evenodd"
						/>
					</svg>
				{/if}
				<div
					dir="auto"
					class="text-left self-center overflow-hidden w-full min-w-0 {ownerName && !isMine
						? 'h-[32px]'
						: 'h-[20px]'}"
				>
					<Tooltip
						content={title}
						className="w-full min-w-0"
						placement="top-start"
						tippyOptions={{ delay: [250, 0], showOnCreate: true }}
					>
						<div class="truncate">{title}</div>
					</Tooltip>
					{#if ownerName && !isMine}
						<div class="text-xs text-muted truncate">{ownerName}</div>
					{/if}
				</div>
			</div>
		</a>
	{/if}

	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<div
		class="
        {id === $chatId || confirmEdit
			? 'from-gray-200 dark:from-gray-900'
			: selected
				? 'from-gray-100 dark:from-gray-950'
				: 'invisible group-hover:visible from-gray-100 dark:from-gray-950'}
            absolute {className === 'pr-2'
			? 'right-[8px]'
			: 'right-0'}  top-[4px] py-1 pr-0.5 mr-1.5 pl-5 bg-linear-to-l from-80%

              to-transparent"
		on:mouseenter={(e) => {
			mouseOver = true;
		}}
		on:mouseleave={(e) => {
			mouseOver = false;
		}}
	>
		{#if confirmEdit}
			<div
				class="flex self-center items-center space-x-1.5 z-10 translate-y-[0.5px] -translate-x-[0.5px]"
			>
				<Tooltip content={$i18n.t('Confirm')}>
					<button
						class=" self-center dark:hover:text-white transition"
						on:click={() => {
							editChatTitle(id, chatTitle);
							confirmEdit = false;
							chatTitle = '';
						}}
					>
						<Check className=" size-3.5" strokeWidth="2.5" />
					</button>
				</Tooltip>

				<Tooltip content={$i18n.t('Cancel')}>
					<button
						class=" self-center dark:hover:text-white transition"
						on:click={() => {
							confirmEdit = false;
							chatTitle = '';
						}}
					>
						<XMark strokeWidth="2.5" />
					</button>
				</Tooltip>
			</div>
		{:else}
			<div class="flex self-center space-x-1 z-10">
				<ChatMenu
					chatId={id}
					{isMine}
					{visibility}
					{isPersonal}
					schedulable={!automationId}
					cloneChatHandler={() => {
						cloneChatHandler(id);
					}}
					shareHandler={() => {
						showShareChatModal = true;
					}}
					cloneToOrgHandler={() => {
						showCloneToOrgModal = true;
					}}
					archiveChatHandler={() => {
						archiveChatHandler(id);
					}}
					renameHandler={async () => {
						chatTitle = title;
						confirmEdit = true;

						await tick();
						const input = document.getElementById(`chat-title-input-${id}`);
						if (input) {
							input.focus();
						}
					}}
					deleteHandler={() => {
						showDeleteConfirm = true;
					}}
					onClose={() => {
						dispatch('unselect');
					}}
					on:change={async () => {
						dispatch('change');
					}}
					on:tag={(e) => {
						dispatch('tag', e.detail);
					}}
				>
					<button
						aria-label={$i18n.t('Chat Menu')}
						class=" self-center dark:hover:text-white transition"
						on:click={() => {
							dispatch('select');
						}}
					>
						<EllipsisHorizontalSolid className="size-4" />
					</button>
				</ChatMenu>

				{#if id === $chatId}
					<!-- Shortcut support using "delete-chat-button" id -->
					<button
						id="delete-chat-button"
						class="hidden"
						on:click={() => {
							showDeleteConfirm = true;
						}}
					>
						<EllipsisHorizontalSolid className="size-4" />
					</button>
				{/if}
			</div>
		{/if}
	</div>
</div>
