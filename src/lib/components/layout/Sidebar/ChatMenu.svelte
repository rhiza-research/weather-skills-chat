<script lang="ts">
	import { DropdownMenu } from 'bits-ui';
	import { flyAndScale } from '$lib/utils/transitions';
	import { getContext, createEventDispatcher, tick, type ComponentType } from 'svelte';

	import fileSaver from 'file-saver';
	const { saveAs } = fileSaver;

	const dispatch = createEventDispatcher();

	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Tags from '$lib/components/chat/Tags.svelte';
	import Share from '$lib/components/icons/Share.svelte';
	import ArchiveBox from '$lib/components/icons/ArchiveBox.svelte';
	import DocumentDuplicate from '$lib/components/icons/DocumentDuplicate.svelte';
	import Pin from '$lib/components/icons/Pin.svelte';
	import PinSlash from '$lib/components/icons/PinSlash.svelte';
	import {
		archiveChatById,
		cloneChatById,
		deleteChatById,
		getAllTags,
		getChatById,
		toggleChatPinnedStatusById,
		updateChatVisibilityById
	} from '$lib/apis/chats';
	import { goto } from '$app/navigation';
	import {
		activeOrganizationId,
		chatId as activeChatId,
		organizations,
		pinnedChats,
		tags,
		theme
	} from '$lib/stores';
	import { putChatListRow } from '$lib/chat/listRow';
	import { toast } from 'svelte-sonner';
	import { copyToClipboard, createMessagesList } from '$lib/utils';
	import { downloadChatAsPDF } from '$lib/apis/utils';
	import Download from '$lib/components/icons/Download.svelte';

	const i18n = getContext('i18n');

	export let renameHandler: Function;
	export let onClose: Function = () => {};

	export let chatId = '';
	export let title = '';
	// An unsaved (temporary) chat, which only offers Download and Copy.
	export let chat = null;
	export let pinnable = true;
	export let align: 'start' | 'end' = 'start';
	export let isMine = true;
	export let visibility = 'private';
	export let isPersonal = false;
	// A scheduled-task run's chat is not scheduled again.
	export let schedulable = true;

	let show = false;
	$: saved = !!chatId && chatId !== 'local';
	$: pinned = ($pinnedChats ?? []).some((chat) => chat.id === chatId);

	const pinHandler = async () => {
		// A pinned chat stays in its folder, so the folder needs no reload.
		putChatListRow(await toggleChatPinnedStatusById(localStorage.token, chatId));
		dispatch('change');
	};

	const loadChat = async () => (saved ? await getChatById(localStorage.token, chatId) : chat);

	const cloneChat = async () => {
		const res = await cloneChatById(
			localStorage.token,
			chatId,
			$i18n.t('Clone of {{TITLE}}', { TITLE: title })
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

	const archiveChat = async () => {
		putChatListRow(await archiveChatById(localStorage.token, chatId));
		tags.set(await getAllTags(localStorage.token));
		dispatch('change');
	};

	const deleteChat = async () => {
		const res = await deleteChatById(localStorage.token, chatId).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		if (res) {
			putChatListRow({ id: chatId, removed: true });
			// The server drops tags no other chat has.
			tags.set(await getAllTags(localStorage.token));
			if ($activeChatId === chatId) {
				// Before leaving, or the new chat skips its model and tools.
				await activeChatId.set('');
				await goto('/');
				await tick();
			}
			dispatch('change');
		}
	};

	const setVisibility = async (visibility: string) => {
		try {
			putChatListRow(await updateChatVisibilityById(localStorage.token, chatId, visibility));
			toast.success(
				$i18n.t(visibility === 'organization' ? 'Shared with organization' : 'Moved to private')
			);
			dispatch('change', { visibility });
		} catch (error) {
			toast.error(`${error}`);
		}
	};

	let showDeleteConfirm = false;
	export const confirmDelete = () => (showDeleteConfirm = true);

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

	const getChatAsText = async (chat) => {
		const history = chat.chat.history;
		const messages = createMessagesList(history, history.currentId);
		const chatText = messages.reduce((a, message, i, arr) => {
			return `${a}### ${message.role.toUpperCase()}\n${message.content}\n\n`;
		}, '');

		return chatText.trim();
	};

	const downloadTxt = async () => {
		const chat = await loadChat();
		if (!chat) {
			return;
		}

		const chatText = await getChatAsText(chat);
		let blob = new Blob([chatText], {
			type: 'text/plain'
		});

		saveAs(blob, `chat-${chat.chat.title}.txt`);
	};

	const downloadPdf = async () => {
		const chat = await loadChat();

		const containerElement = document.getElementById('messages-container');

		if (containerElement) {
			try {
				const [{ default: html2canvas }, { jsPDF }] = await Promise.all([
					import('html2canvas-pro'),
					import('jspdf')
				]);
				const isDarkMode = $theme.includes('dark'); // Check theme mode

				// Define a fixed virtual screen size
				const virtualWidth = 1024; // Fixed width (adjust as needed)
				const virtualHeight = 1400; // Fixed height (adjust as needed)

				// Clone the container to avoid layout shifts
				const clonedElement = containerElement.cloneNode(true);
				clonedElement.style.width = `${virtualWidth}px`; // Apply fixed width
				clonedElement.style.height = 'auto'; // Allow content to expand

				document.body.appendChild(clonedElement); // Temporarily add to DOM

				// Render to canvas with predefined width
				const canvas = await html2canvas(clonedElement, {
					backgroundColor: isDarkMode ? '#000' : '#fff',
					useCORS: true,
					scale: 2, // Keep at 1x to avoid unexpected enlargements
					width: virtualWidth, // Set fixed virtual screen width
					windowWidth: virtualWidth, // Ensure consistent rendering
					windowHeight: virtualHeight
				});

				document.body.removeChild(clonedElement); // Clean up temp element

				const imgData = canvas.toDataURL('image/png');

				// A4 page settings
				const pdf = new jsPDF('p', 'mm', 'a4');
				const imgWidth = 210; // A4 width in mm
				const pageHeight = 297; // A4 height in mm

				// Maintain aspect ratio
				const imgHeight = (canvas.height * imgWidth) / canvas.width;
				let heightLeft = imgHeight;
				let position = 0;

				// Set page background for dark mode
				if (isDarkMode) {
					pdf.setFillColor(0, 0, 0);
					pdf.rect(0, 0, imgWidth, pageHeight, 'F'); // Apply black bg
				}

				pdf.addImage(imgData, 'PNG', 0, position, imgWidth, imgHeight);
				heightLeft -= pageHeight;

				// Handle additional pages
				while (heightLeft > 0) {
					position -= pageHeight;
					pdf.addPage();

					if (isDarkMode) {
						pdf.setFillColor(0, 0, 0);
						pdf.rect(0, 0, imgWidth, pageHeight, 'F');
					}

					pdf.addImage(imgData, 'PNG', 0, position, imgWidth, imgHeight);
					heightLeft -= pageHeight;
				}

				pdf.save(`chat-${chat.chat.title}.pdf`);
			} catch (error) {
				console.error('Error generating PDF', error);
			}
		}
	};

	const downloadJSONExport = async () => {
		const chat = await loadChat();

		if (chat) {
			let blob = new Blob([JSON.stringify([chat])], {
				type: 'application/json'
			});
			saveAs(blob, `chat-export-${Date.now()}.json`);
		}
	};
</script>

{#if ShareChatModal}
	<svelte:component this={ShareChatModal} bind:show={showShareChatModal} {chatId} />
{/if}
{#if CloneToOrganizationModal}
	<svelte:component this={CloneToOrganizationModal} bind:show={showCloneToOrgModal} {chatId} {title} />
{/if}

<ConfirmDialog bind:show={showDeleteConfirm} title={$i18n.t('Delete chat?')} on:confirm={deleteChat}>
	<div class="text-sm text-muted flex-1 line-clamp-3">
		{$i18n.t('This will delete')} <span class="  font-semibold">{title}</span>.
	</div>
</ConfirmDialog>

<Dropdown
	bind:show
	on:change={(e) => {
		if (e.detail === false) {
			onClose();
		}
	}}
>
	<Tooltip content={$i18n.t('More')}>
		<slot />
	</Tooltip>

	<div slot="content">
		<DropdownMenu.Content
			class="menu-panel max-w-[280px]"
			sideOffset={align === 'end' ? 8 : -2}
			side="bottom"
			{align}
			transition={flyAndScale}
		>
			{#if saved}
			{#if pinnable}
			<DropdownMenu.Item
				class="menu-item"
				on:click={() => {
					pinHandler();
				}}
			>
				{#if pinned}
					<PinSlash strokeWidth="2" />
					<div class="flex items-center">{$i18n.t('Unpin')}</div>
				{:else}
					<Pin strokeWidth="2" />
					<div class="flex items-center">{$i18n.t('Pin')}</div>
				{/if}
			</DropdownMenu.Item>
			{/if}

			{#if isMine}
			<DropdownMenu.Item
				class="menu-item"
				on:click={() => {
					renameHandler();
				}}
			>
				<Pencil strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Rename')}</div>
			</DropdownMenu.Item>
			{/if}

			<DropdownMenu.Item
				class="menu-item"
				on:click={cloneChat}
			>
				<DocumentDuplicate strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Clone')}</div>
			</DropdownMenu.Item>

			{#if isMine}
			<DropdownMenu.Item
				class="menu-item"
				on:click={archiveChat}
			>
				<ArchiveBox strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Archive')}</div>
			</DropdownMenu.Item>
			{/if}

			{#if isMine}
			<DropdownMenu.Item
				class="menu-item"
				id="chat-share-button"
				on:click={() => {
					showShareChatModal = true;
				}}
			>
				<Share />
				<div class="flex items-center">{$i18n.t('Share via link')}</div>
			</DropdownMenu.Item>

			{#if !isPersonal}
				<DropdownMenu.Item
					class="menu-item"
					on:click={() =>
						setVisibility(visibility === 'organization' ? 'private' : 'organization')}
				>
					<Share />
					<div class="flex items-center">
						{visibility === 'organization'
							? $i18n.t('Make private')
							: $i18n.t('Share chat with this organization')}
					</div>
				</DropdownMenu.Item>
			{/if}
			{/if}

			{#if isMine && ($organizations ?? []).some((org) => org.id !== $activeOrganizationId)}
				<DropdownMenu.Item
					class="menu-item"
					on:click={() => {
						showCloneToOrgModal = true;
					}}
				>
					<DocumentDuplicate strokeWidth="2" />
					<div class="flex items-center">{$i18n.t('Clone chat to another organization')}</div>
				</DropdownMenu.Item>
			{/if}

			{#if schedulable}
				<DropdownMenu.Item
					class="menu-item"
					on:click={() => {
						goto(`/scheduled-tasks/new?from=${chatId}`);
					}}
				>
					<DocumentDuplicate strokeWidth="2" />
					<div class="flex items-center">{$i18n.t('Schedule this chat…')}</div>
				</DropdownMenu.Item>
			{/if}
			{/if}

			<DropdownMenu.Sub>
				<DropdownMenu.SubTrigger
					class="menu-item"
				>
					<Download strokeWidth="2" />

					<div class="flex items-center">{$i18n.t('Download')}</div>
				</DropdownMenu.SubTrigger>
				<DropdownMenu.SubContent
					class="menu-panel"
					transition={flyAndScale}
					sideOffset={8}
				>
					<DropdownMenu.Item
						class="menu-item"
						on:click={() => {
							downloadJSONExport();
						}}
					>
						<div class="flex items-center line-clamp-1">{$i18n.t('Export chat (.json)')}</div>
					</DropdownMenu.Item>
					<DropdownMenu.Item
						class="menu-item"
						on:click={() => {
							downloadTxt();
						}}
					>
						<div class="flex items-center line-clamp-1">{$i18n.t('Plain text (.txt)')}</div>
					</DropdownMenu.Item>

					<DropdownMenu.Item
						class="menu-item"
						on:click={() => {
							downloadPdf();
						}}
					>
						<div class="flex items-center line-clamp-1">{$i18n.t('PDF document (.pdf)')}</div>
					</DropdownMenu.Item>
				</DropdownMenu.SubContent>
			</DropdownMenu.Sub>

			<DropdownMenu.Item
				class="menu-item"
				on:click={async () => {
					if (await copyToClipboard(await getChatAsText(await loadChat()))) {
						toast.success($i18n.t('Copied to clipboard'));
					}
				}}
			>
				<Clipboard className="size-4" strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Copy')}</div>
			</DropdownMenu.Item>

			{#if saved && isMine}
			<DropdownMenu.Item
				class="menu-item"
				on:click={confirmDelete}
			>
				<GarbageBin strokeWidth="2" />
				<div class="flex items-center">{$i18n.t('Delete')}</div>
			</DropdownMenu.Item>
			{/if}

			{#if saved}
			<hr class="border-line my-0.5" />

			<div class="flex">
				<Tags
					{chatId}
					on:add={(e) => {
						dispatch('tag', {
							type: 'add',
							name: e.detail.name
						});

						show = false;
					}}
					on:delete={(e) => {
						dispatch('tag', {
							type: 'delete',
							name: e.detail.name
						});

						show = false;
					}}
					on:close={() => {
						show = false;
						onClose();
					}}
				/>
			</div>
			{/if}
		</DropdownMenu.Content>
	</div>
</Dropdown>
