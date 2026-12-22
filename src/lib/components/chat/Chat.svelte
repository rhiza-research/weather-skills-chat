<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import { PaneGroup, Pane, PaneResizer } from 'paneforge';

	import { getContext, onDestroy, onMount, tick } from 'svelte';
	const i18n: Writable<i18nType> = getContext('i18n');

	import { goto } from '$app/navigation';
	import { page } from '$app/stores';

	import { derived, get, type Unsubscriber, type Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { WEBUI_BASE_URL } from '$lib/constants';

	import {
		chatId,
		chats,
		config,
		type Model,
		models,
		settings,
		showSidebar,
		WEBUI_NAME,
		banners,
		user,
		socket,
		showControls,
		showCallOverlay,
		temporaryChatEnabled,
		mobile,
		chatTitle,
		showArtifacts,
		chatWorkspace,
		chatWorkspaceAddress,
		chatWorkspaceRenamable,
		chatWorkspaceName,
		artifactCopy,
		tools,
		toolServers,
		activeOrganizationId,
		organizations,
		preferencesReady
	} from '$lib/stores';
	import {
		copyToClipboard,
		getMessageContentParts,
		createMessagesList,
		extractSentencesForAudio,
		splitStream,
		sleep,
		removeDetails,
		getPromptVariables,
		getTimeRange
	} from '$lib/utils';
	import { chatScrollFor, onChatTailRequest, rememberChatScroll } from '$lib/chat/scroll';
	import { MAX_QUEUED_SENDS, readQueuedSends, writeQueuedSends } from '$lib/chat/queuedSend';
	import { convertMessagesToHistory } from '$lib/utils/history';
	import { startupModels } from '$lib/utils/startupModels';
	import {
		GENERATION_HEARTBEAT_ACTION,
		GENERATION_LOST_MESSAGE,
		SEND_WITHOUT_SOCKET_MESSAGE,
		clearSpinningToolCalls,
		formatGenerationRequestError,
		isReplyRunning
	} from '$lib/utils/generationLiveness';
	import { isUsageLimitMessage } from '$lib/utils/usage';
	import { compactionExpiresAt, runningCompaction } from '$lib/utils/compaction';
	import {
		CHAT_CONFLICT_MESSAGE,
		isChatBusy,
		isChatConflict,
		recoverEditConflict,
		recoverSendConflict,
		writeErrorMessage
	} from '$lib/chat/conflict';

	import {
		cloneChatById,
		compactChat,
		createNewChat,
		applyChatHistoryPatch,
		getChatById,
		startToolRunner
	} from '$lib/apis/chats';
	import {
		artifactCopyState,
		beginLive,
		documentForOpen,
		isLive,
		endLive,
		liveMessageIdFor,
		isTranscriptEvent,
		onDocument,
		onOpenTranscript,
		onTurnLost,
		putChat,
		holdHistory,
		holdPendingTurn,
		moveTurnToEnd,
		refetchChat,
		refreshArtifacts,
		revisionOf,
		settleLoadedTurn,
		setViewingLeaf,
		viewingLeafFor
	} from '$lib/chat/cache';
	import { generateOpenAIChatCompletion } from '$lib/apis/openai';
	import { switchOrganization } from '$lib/utils/organizationContext';
	import { createOpenAITextStream } from '$lib/apis/streaming';
	import { getAndUpdateUserLocation, getUserById } from '$lib/apis/users';
	import { getWorkspaceById } from '$lib/apis/workspaces';
	import {
		generateQueries,
		chatAction,
		generateMoACompletion,
		stopTask,
		getTaskIdsByChatId
	} from '$lib/apis';
	import { getToolSummary } from '$lib/apis/tools';
	import {
		copyFileIntoChatArtifacts,
		fileFromDataUrl
	} from '$lib/apis/artifacts';
	import { defaultEnabledToolIds } from '$lib/utils/toolDisplay';
	import { revealApp } from '$lib/utils/splash';
	import {
		answerEventPrompt as answerPrompt,
		eventPrompts,
		nextEventPrompt,
		type EventPrompt
	} from '$lib/utils/eventPrompts';
	import { chatInputWorthSaving, parseChatInput, type ChatInput } from '$lib/chat/chatInput';

	import Banner from '../common/Banner.svelte';
	import MessageInput from '$lib/components/chat/MessageInput.svelte';
	import Navbar from '$lib/components/chat/Navbar.svelte';
	import ChatControls from './ChatControls.svelte';
	import EventConfirmDialog from '../common/ConfirmDialog.svelte';
	import Placeholder from './Placeholder.svelte';
	import NotificationToast from '../NotificationToast.svelte';
	import Spinner from '../common/Spinner.svelte';

	export let chatIdProp = '';

	let loading = false;
	let loadingChatId = null; // guards against re-entrant chat loads
	let messagesComponent = null;
	let messagesLoad = null;

	$: if (
		($settings?.landingPageMode === 'chat' ||
			chatNotes.length > 0 ||
			createMessagesList(history, history.currentId).length > 0) &&
		!messagesComponent &&
		!messagesLoad
	) {
		messagesLoad = import('./Messages.svelte').then((module) => {
			messagesComponent = module.default;
		});
	}

	const eventTarget = new EventTarget();
	let controlPane;
	let chatPaneEl: HTMLElement;
	// paneforge points the resizer's aria-controls at an id it never renders
	$: if (chatPaneEl) chatPaneEl.id = 'chat-pane';
	let controlPaneComponent;

	let autoScroll = true;
	let holdingReadPosition = false;
	let newMessagesBelow = false;
	let heardBelowId = '';
	let processing = '';
	let messagesContainerElement: HTMLDivElement;
	let pinningScroll = false;
	let scrollStopTimer = 0;
	/** Chat id whose transcript is actually on screen. Scroll saves go here, not to a chat that is still loading. */
	let scrollChatId = '';
	/** Re-apply a saved position while the transcript is still growing, until the user scrolls. */
	let settleScroll = false;
	let paintKey = 0;

	let navbarElement;

	let showEventConfirmation = false;
	let eventConfirmationTitle = '';
	let eventConfirmationMessage = '';
	let eventConfirmationInput = false;
	let eventConfirmationInputPlaceholder = '';
	let eventConfirmationInputValue = '';
	let eventConfirmationConfirmLabel = '';
	let eventConfirmationChoices: { label: string; value: string }[] = [];
	/** The prompt in the dialog. Prompts for other chats wait until that chat is open. */
	let eventPrompt: EventPrompt | null = null;


	const showEventPrompt = async (next: EventPrompt | null) => {
		eventPrompt = next;
		showEventConfirmation = false;
		if (!next) return;
		// Let the dialog close before it opens for the next prompt.
		await tick();
		if (eventPrompt !== next) return;
		const data = next.data;
		eventConfirmationInput = data.input;
		eventConfirmationTitle = data.title ?? '';
		eventConfirmationMessage = data.message ?? '';
		eventConfirmationInputPlaceholder = data.placeholder ?? '';
		eventConfirmationInputValue = data.value ?? '';
		eventConfirmationConfirmLabel = data.confirm_label ?? '';
		eventConfirmationChoices = Array.isArray(data.choices) ? data.choices : [];
		showEventConfirmation = true;
	};

	// A store subscription, not `$:`: opening a chat sets chatId from a later
	// reactive statement, which would not re-run an earlier one, so a popup
	// waiting for that chat would not show.
	const stopEventPromptWatch = derived([eventPrompts, chatId], ([list, id]) =>
		nextEventPrompt(list, id)
	).subscribe((next) => {
		if (next !== eventPrompt) showEventPrompt(next);
	});

	const answerEventPrompt = (value) => {
		const answered = eventPrompt;
		if (!answered) return;
		// A file read's wider answers stay on for this chat's later messages.
		const path = answered.data?.path;
		if (path && value === 'all_files') readArtifactsEnabled = true;
		if (path && value === 'this_file' && !readArtifactPaths.includes(path)) {
			readArtifactPaths = [...readArtifactPaths, path];
		}
		answerPrompt(answered, value);
	};

	let chatIdUnsubscriber: Unsubscriber | undefined;
	let artifactsBumpTimer: ReturnType<typeof setTimeout> | null = null;

	let selectedModels = [''];
	let atSelectedModel: Model | undefined;
	let selectedModelIds = [];
	$: selectedModelIds = atSelectedModel !== undefined ? [atSelectedModel.id] : selectedModels;

	let selectedToolIds = [];
	let imageGenerationEnabled = false;
	let webSearchEnabled = false;
	let codeInterpreterEnabled = false;
	let readArtifactsEnabled = false;
	let readArtifactPaths: string[] = [];
	// Built-in tool groups the user turned off or on; missing means on.
	let builtinFeatures: Record<string, boolean> = {};

	let chat = null;
	// What the model is told about this chat, such as the files it started with.
	$: chatNotes = ((chat?.id === $chatId && chat?.chat?.chatNotes) || []) as string[];
	// A workspace's files change from its other chats and runs, so list them
	// again each time one of its chats is opened.
	$: chatWorkspace.set((chat?.id === $chatId && chat?.workspace_id) || null);
	$: if ($chatWorkspace) refreshArtifacts(localStorage.token, $chatId).catch(console.error);
	// Named when the viewer can work in the workspace; a reader of a shared
	// chat in a private workspace cannot.
	const nameWorkspace = async (id: string | null) => {
		chatWorkspaceName.set('');
		chatWorkspaceAddress.set(null);
		chatWorkspaceRenamable.set(false);
		if (!id) return;
		const workspace = await getWorkspaceById(localStorage.token, id).catch(() => null);
		if (id !== $chatWorkspace) return;
		chatWorkspaceName.set(workspace?.name ?? '');
		chatWorkspaceAddress.set(workspace?.address || null);
		chatWorkspaceRenamable.set(workspace?.access === 'owner');
	};
	$: nameWorkspace($chatWorkspace);
	$: if (!$chatWorkspace) {
		chatWorkspaceRenamable.set(chat?.id === $chatId && !!$user?.id && chat?.user_id === $user.id);
	}
	let chatOwnerName = '';
	let cloning = false;
	$: chatWritable =
		!chat || !chat.user_id || !$user?.id || chat.user_id === $user.id || $user?.role === 'admin';

	let history = {
		messages: {},
		currentId: null
	};

	// A compaction running on this branch pauses sending until it finishes or
	// times out; the timer re-checks at the timeout.
	let compactionNow = Date.now();
	let compactionTimer: ReturnType<typeof setTimeout> | null = null;
	const recheckCompactionAt = (compaction) => {
		if (compactionTimer) clearTimeout(compactionTimer);
		compactionTimer = compaction
			? setTimeout(
					() => (compactionNow = Date.now()),
					compactionExpiresAt(compaction) - Date.now() + 50
				)
			: null;
	};
	$: compactionShown = runningCompaction(history, compactionNow);
	$: compacting = compactionShown !== null;
	$: recheckCompactionAt(compactionShown);

	const compactCurrentChat = async (messageId = history.currentId) => {
		const id = $chatId;
		if (!id || id === 'local' || !messageId) return;
		try {
			// Progress and the outcome arrive as chat:compaction events.
			return await compactChat(localStorage.token, id, messageId);
		} catch (error) {
			toast.error(typeof error === 'string' ? error : $i18n.t('Compaction failed.'));
		}
	};

	let taskIds = null;
	let stopRequested = false;

	// Messages the user sent while a reply was still running, oldest first; one
	// is sent each time a reply is done.
	let queuedSends: string[] = [];
	// The message another tab already sent the queue after; wait for the next turn.
	let queueWaitsAfter: string | null = null;

	// Chat Input
	let prompt = '';
	let chatFiles = [];
	let files = [];
	let params = {};

	let artifactPanelGeneration = 0;
	let chatAlive = true;

	// A chat started with another chat's artifacts gets its files in the
	// background; until they are in, the panel says so and sending is blocked.
	let artifactCopyTimer: ReturnType<typeof setTimeout> | undefined;
	const watchArtifactCopy = async (id: string) => {
		clearTimeout(artifactCopyTimer);
		let state: 'copying' | 'failed' | 'done';
		try {
			state = await artifactCopyState(localStorage.token, id);
		} catch {
			state = 'done';
		}
		if (!chatAlive || get(chatId) !== id) return;
		const wasCopying = get(artifactCopy)?.chatId === id && get(artifactCopy)?.state === 'copying';
		if (state !== 'copying' && wasCopying) {
			// Keep "copy in progress" up until the new list is in, so every file shows at once.
			await refreshArtifacts(localStorage.token, id).catch(console.error);
			if (!chatAlive || get(chatId) !== id) return;
		}
		artifactCopy.set(state === 'done' ? null : { chatId: id, state });
		if (state === 'copying') {
			artifactCopyTimer = setTimeout(() => watchArtifactCopy(id), 2000);
		}
	};
	let stopControlsWatch: Unsubscriber = () => {};

	const openArtifactsPanel = async (forChatId: string | null = null) => {
		const generation = artifactPanelGeneration;
		const stillHere = () =>
			generation === artifactPanelGeneration && (!forChatId || get(chatId) === forChatId);
		if (!stillHere()) return;
		const stored = parseInt(localStorage.chatControlsSize);
		if (!stored || stored < 20 || stored > 45) {
			localStorage.chatControlsSize = '30';
		}
		await showCallOverlay.set(false);
		if (!stillHere()) return;
		await showArtifacts.set(true);
		await showControls.set(true);
		if (!stillHere()) {
			showArtifacts.set(false);
			showControls.set(false);
			return;
		}
		await tick();
		if (!stillHere()) return;
		controlPaneComponent?.openPane?.();
		await tick();
		if (!stillHere()) return;
		controlPaneComponent?.openPane?.();
	};

	// Kept across reloads, like the sidebar; only a change on a loaded chat counts.
	const rememberArtifactsPanel = (open: boolean) => {
		if (get(chatId) && !loading) localStorage.artifactsPanel = open;
	};
	$: rememberArtifactsPanel($showControls && $showArtifacts);

	let pendingArtifactFiles: File[] = [];

	const copyPendingArtifacts = async (destChatId, fileItems = []) => {
		if (!destChatId || destChatId === 'local' || !pendingArtifactFiles.length) {
			pendingArtifactFiles = [];
			return;
		}
		const byName = new Map(pendingArtifactFiles.map((file) => [file.name, file]));
		const failed = [];
		for (const item of fileItems) {
			const file =
				item?.sourceFile instanceof File
					? item.sourceFile
					: item?.name
						? byName.get(item.name)
						: null;
			if (!file) continue;
			try {
				const path = await copyFileIntoChatArtifacts(localStorage.token, destChatId, file);
				if (path) item.sandboxPath = path;
				else failed.push(file.name);
			} catch (e) {
				console.error('Failed to copy chat-bar file into artifacts', e);
				failed.push(file.name);
			}
		}
		for (const file of pendingArtifactFiles) {
			const already = fileItems.some(
				(item) => item?.sandboxPath && (item.name === file.name || item.sandboxPath === file.name)
			);
			if (already) continue;
			try {
				await copyFileIntoChatArtifacts(localStorage.token, destChatId, file);
			} catch (e) {
				console.error('Failed to copy chat-bar file into artifacts', e);
				failed.push(file.name);
			}
		}
		pendingArtifactFiles = [];
		if (failed.length) {
			toast.error(
				$i18n.t('Failed to copy {{names}} into chat files.', {
					names: failed.join(', ')
				})
			);
		}
	};

	const applyChatInput = (input: ChatInput) => {
		prompt = input.prompt;
		files = input.files;
		selectedToolIds = input.selectedToolIds;
		webSearchEnabled = input.webSearchEnabled;
		imageGenerationEnabled = input.imageGenerationEnabled;
		codeInterpreterEnabled = input.codeInterpreterEnabled;
		readArtifactsEnabled = input.readArtifactsEnabled;
		readArtifactPaths = input.readArtifactPaths;
		builtinFeatures = input.builtinFeatures;
	};

	const loadChatForProp = async (id: string) => {
		if (!id || loadingChatId === id) {
			return;
		}
		loadingChatId = id;
		loading = true;
		stopRequested = false;
		chatId.set(id);
		showCallOverlay.set(false);

		queuedSends = readQueuedSends(id);
		queueWaitsAfter = null;
		// Before the chat bar mounts again, so it starts with this chat's draft and switches.
		applyChatInput(parseChatInput(localStorage.getItem(`chat-input-${id}`)));

		try {
			const ok = await loadChat(id);
			// A newer navigation superseded this load.
			if (loadingChatId !== id) {
				return;
			}
			if (!ok) {
				loading = false;
				loadingChatId = null;
				revealApp();
				await goto('/');
				return;
			}

			loading = false;
			await tick();
			void watchArtifactCopy(id);
			if (chatAlive && get(chatId) === id && localStorage.artifactsPanel !== 'false') {
				await openArtifactsPanel(id);
			}
			revealApp();

			document.getElementById('chat-input')?.focus();
		} catch (e) {
			console.error(e);
			if (loadingChatId === id) {
				loading = false;
				loadingChatId = null;
			}
			revealApp();
		}
	};

	$: if (chatIdProp) {
		loadChatForProp(chatIdProp);
	} else {
		loadingChatId = null;
	}

	$: if (selectedModels && chatIdProp !== '') {
		saveSessionSelectedModels();
	}

	const saveSessionSelectedModels = () => {
		if (selectedModels.length === 0 || (selectedModels.length === 1 && selectedModels[0] === '')) {
			return;
		}
		sessionStorage.selectedModels = JSON.stringify(selectedModels);
		console.log('saveSessionSelectedModels', selectedModels, sessionStorage.selectedModels);
	};

	let toolsLoad = null;

	$: if (atSelectedModel || selectedModels.some((id) => id)) {
		setToolIds();
	}

	const setToolIds = async () => {
		if (!$tools) {
			if (!toolsLoad) {
				toolsLoad = getToolSummary(localStorage.token).finally(() => {
					toolsLoad = null;
				});
			}
			tools.set(await toolsLoad);
		}

		if (selectedModels.length !== 1 && !atSelectedModel) {
			return;
		}

		const model = atSelectedModel ?? $models.find((m) => m.id === selectedModels[0]);
		if (model) {
			// Enable org-usable tools/skills by default (highest skill version).
			// Catalog "enabled by default" only seeds the workspace toggle; the
			// tools list already reflects org-admin enablement.
			selectedToolIds = defaultEnabledToolIds($tools ?? []);
		}
	};

	const showMessage = async (message) => {
		const _chatId = JSON.parse(JSON.stringify($chatId));
		let _messageId = JSON.parse(JSON.stringify(message.id));

		let messageChildrenIds = [];
		if (_messageId === null) {
			messageChildrenIds = Object.keys(history.messages).filter(
				(id) => history.messages[id].parentId === null
			);
		} else {
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		while (messageChildrenIds.length !== 0) {
			_messageId = messageChildrenIds.at(-1);
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		history.currentId = _messageId;

		await tick();
		await tick();
		await tick();

		const messageElement = document.getElementById(`message-${message.id}`);
		if (messageElement) {
			messageElement.scrollIntoView({ behavior: 'smooth' });
		}

		await tick();
		if (_chatId) setViewingLeaf(_chatId, history.currentId);
	};

	const mergeRemotePreservingLive = (remoteMessages, liveChat: string) => {
		if (!remoteMessages) return;
		const keep = liveMessageIdFor(liveChat);
		for (const [messageId, remote] of Object.entries(remoteMessages)) {
			if (messageId !== keep) {
				history.messages[messageId] = remote;
				continue;
			}
			const local = history.messages[messageId];
			// The server copy is the finished turn. Keeping an empty local
			// message here drops the reply and the liveness poll then calls it
			// a lost connection.
			if (!local || remote?.done === true) history.messages[messageId] = remote;
		}
	};

	const chatEventHandler = async (event, cb) => {
		const type = event?.data?.type ?? null;
		if (
			type === 'execute:python' ||
			type === 'execute:tool' ||
			type === 'request:chat:completion'
		) {
			return;
		}

		if (event.chat_id !== $chatId) return;
		// Transcript text is written once, in the cache. Painting happens in
		// onOpenTranscript so this handler cannot append the same tokens again.
		if (isTranscriptEvent(type)) return;

		await tick();
		const data = event?.data?.data ?? null;

		if (type === 'chat:title') {
			const title = typeof data === 'string' ? data : data?.title;
			if (title) chatTitle.set(title);
			if (title && event.chat_id) {
				chats.update((list) =>
					(list ?? []).map((item) => (item.id === event.chat_id ? { ...item, title } : item))
				);
			}
		} else if (type === 'notification') {
			const toastType = data?.type ?? 'info';
			const toastContent = data?.content ?? '';

			if (toastType === 'success') {
				toast.success(toastContent);
			} else if (toastType === 'error') {
				toast.error(toastContent);
			} else if (toastType === 'warning') {
				toast.warning(toastContent);
			} else {
				toast.info(toastContent);
			}
		} else if (type === 'confirmation' || type === 'input') {
			// The app layout queues these for every chat; see eventPrompts.
		} else if (type === 'execute') {
			try {
				const asyncFunction = new Function(`return (async () => { ${data.code} })()`);
				const result = await asyncFunction();

				if (cb) {
					cb(result);
				}
			} catch (error) {
				console.error('Error executing code:', error);
			}
		} else {
			console.log('Unknown message type', data);
		}
	};

	const onMessageHandler = async (event: {
		origin: string;
		data: { type: string; text: string };
	}) => {
		if (event.origin !== window.origin) {
			return;
		}

		// Replace with your iframe's origin
		if (event.data.type === 'input:prompt') {
			console.debug(event.data.text);

			const inputElement = document.getElementById('chat-input');

			if (inputElement) {
				prompt = event.data.text;
				inputElement.focus();
			}
		}

		if (event.data.type === 'action:submit') {
			console.debug(event.data.text);

			if (prompt !== '') {
				await tick();
				submitPrompt(prompt);
			}
		}

		if (event.data.type === 'input:prompt:submit') {
			console.debug(event.data.text);

			if (event.data.text !== '') {
				await tick();
				submitPrompt(event.data.text);
			}
		}
	};

	let stopDocumentWatch = () => {};
	let stopLostWatch = () => {};
	let stopPaint = () => {};
	let stopTailRequest = () => {};

	onMount(async () => {
		console.log('mounted');
		stopLostWatch = onTurnLost((id) => {
			if (id === get(chatId)) toast.error(GENERATION_LOST_MESSAGE);
		});
		stopDocumentWatch = onDocument((id, document) => {
			if (!document || id !== get(chatId)) return;
			const heldTop = autoScroll ? null : messagesContainerElement?.scrollTop ?? 0;
			if (heldTop != null) autoScroll = false;
			// Opening a chat fetches it into the cache and notifies here. That is
			// not a new response — settleScroll is still true — so do not mark
			// unseen or play a sound.
			if (!autoScroll && !settleScroll) {
				noteNewMessagesBelow(document?.chat?.history?.currentId || '');
			}
			if (document?.chat?.history && document.chat.history === history) {
				// ResponseMessage keeps a clone and only refreshes when the
				// messages object itself is replaced. Do not bump paintKey —
				// that remounts every bubble and snaps the pane to the end.
				const next = { ...history, messages: { ...history.messages } };
				document.chat.history = next;
				history = next;
				if (settleScroll) placeChatScroll(id);
				else if (heldTop != null) restoreReadingPosition(heldTop);
				else if (autoScroll) pinScrollToEnd();
				return;
			}
			if (isLive(id)) {
				const remoteMessages = document?.chat?.history?.messages;
				if (!remoteMessages) return;
				mergeRemotePreservingLive(remoteMessages, id);
				history = history;
				if (settleScroll) placeChatScroll(id);
				else if (heldTop != null) restoreReadingPosition(heldTop);
				return;
			}
			applyChatDocument(document);
			history = history;
			if (settleScroll) placeChatScroll(id);
			else if (heldTop != null) restoreReadingPosition(heldTop);
			else if (autoScroll) pinScrollToEnd();
		});
		stopPaint = onOpenTranscript((event) => paintTranscript(event));
		window.addEventListener('message', onMessageHandler);
		$socket?.on('chat-events', chatEventHandler);
		stopTailRequest = onChatTailRequest((id) => {
			if (id !== get(chatId)) return;
			heardBelowId = '';
			scrollToBottom();
		});

		if (!$chatId) {
			chatIdUnsubscriber = chatId.subscribe(async (value) => {
				if (!value) {
					await tick(); // Wait for DOM updates
					if (!chatAlive || get(chatId) || leftNewChatScreen()) return;
					await initNewChat();
				}
			});
		} else {
			if ($temporaryChatEnabled) {
				await goto('/');
			}
		}

		// The store calls this immediately with the current value. That first
		// "closed" notice is async, so it can land after a later open and
		// wipe the artifacts flag while leaving the pane expanded.
		stopControlsWatch = showControls.subscribe(async (value) => {
			await tick();
			if (!chatAlive || get(showControls) !== value) return;
			const panelShown = get(showArtifacts) || get(showCallOverlay);
			if (controlPane && controlPaneComponent && !$mobile) {
				try {
					if (value && panelShown) {
						controlPaneComponent.openPane();
						await tick();
						if (!chatAlive || !get(showControls)) return;
						controlPaneComponent.openPane();
					} else if (!value) {
						controlPane.collapse();
					}
				} catch (e) {
					// ignore
				}
			}

			if (!value && !get(showControls)) {
				if (!chatAlive || leftNewChatScreen()) return;
				showCallOverlay.set(false);
				showArtifacts.set(false);
			}
		});

		const chatInput = document.getElementById('chat-input');
		chatInput?.focus();

		chats.subscribe(() => {});
	});

	onDestroy(() => chatWorkspace.set(null));
	onDestroy(() => {
		chatAlive = false;
		clearTimeout(artifactCopyTimer);
		artifactCopy.set(null);
		if (scrollChatId) saveChatScroll(scrollChatId);
		stopDocumentWatch();
		stopLostWatch();
		stopPaint();
		stopTailRequest();
		stopControlsWatch();
		stopEventPromptWatch();
		chatIdUnsubscriber?.();
		if (artifactsBumpTimer) clearTimeout(artifactsBumpTimer);
		if (compactionTimer) clearTimeout(compactionTimer);
		window.removeEventListener('message', onMessageHandler);
		window.clearTimeout(scrollStopTimer);
		cancelAnimationFrame(tailWatch);
		$socket?.off('chat-events', chatEventHandler);
	});

	// File upload functions

	const uploadGoogleDriveFile = async (fileData) => {
		console.log('Starting uploadGoogleDriveFile with:', {
			id: fileData.id,
			name: fileData.name,
			url: fileData.url,
			headers: {
				Authorization: `Bearer ${token}`
			}
		});

		// Validate input
		if (!fileData?.id || !fileData?.name || !fileData?.url || !fileData?.headers?.Authorization) {
			throw new Error('Invalid file data provided');
		}

		const tempItemId = uuidv4();
		const fileItem = {
			type: 'file',
			file: '',
			id: null,
			url: fileData.url,
			name: fileData.name,
			collection_name: '',
			status: 'uploading',
			error: '',
			itemId: tempItemId,
			size: 0
		};

		try {
			files = [...files, fileItem];
			console.log('Processing web file with URL:', fileData.url);

			// Configure fetch options with proper headers
			const fetchOptions = {
				headers: {
					Authorization: fileData.headers.Authorization,
					Accept: '*/*'
				},
				method: 'GET'
			};

			// Attempt to fetch the file
			console.log('Fetching file content from Google Drive...');
			const fileResponse = await fetch(fileData.url, fetchOptions);

			if (!fileResponse.ok) {
				const errorText = await fileResponse.text();
				throw new Error(`Failed to fetch file (${fileResponse.status}): ${errorText}`);
			}

			// Get content type from response
			const contentType = fileResponse.headers.get('content-type') || 'application/octet-stream';
			console.log('Response received with content-type:', contentType);

			// Convert response to blob
			console.log('Converting response to blob...');
			const fileBlob = await fileResponse.blob();

			if (fileBlob.size === 0) {
				throw new Error('Retrieved file is empty');
			}

			console.log('Blob created:', {
				size: fileBlob.size,
				type: fileBlob.type || contentType
			});

			// Create File object with proper MIME type
			const file = new File([fileBlob], fileData.name, {
				type: fileBlob.type || contentType
			});

			console.log('File object created:', {
				name: file.name,
				size: file.size,
				type: file.type
			});

			if (file.size === 0) {
				throw new Error('Created file is empty');
			}

			fileItem.sourceFile = file;
			fileItem.size = file.size;
			fileItem.awaitingApproval = true;
			fileItem.status = 'uploaded';

			files = files;
			toast.success($i18n.t('File uploaded successfully'));
		} catch (e) {
			console.error('Error uploading file:', e);
			files = files.filter((f) => f.itemId !== tempItemId);
			toast.error(
				$i18n.t('Error uploading file: {{error}}', {
					error: e.message || 'Unknown error'
				})
			);
		}
	};

	//////////////////////////
	// Web functions
	//////////////////////////

	const applyStartupModel = () => {
		if ($chatId) return;
		if (selectedModels.some((id) => id && $models.some((model) => model.id === id))) return;
		const next = startupModels();
		if (next.length) {
			selectedModels = next;
		}
	};

	$: if (
		$preferencesReady &&
		$models.length > 0 &&
		!selectedModels.some((id) => id && $models.some((model) => model.id === id))
	) {
		applyStartupModel();
	}

	// The new-chat screen and a chat page are different component instances
	// that share the panel stores. Once navigation has left "/", this instance
	// must not clear the chat id or close the panel the next page just opened.
	const leftNewChatScreen = () => !chatIdProp && get(page).url.pathname.includes('/c/');

	// The workspace the next new chat starts in, from the picker under the
	// message box; '' for none.
	let newChatWorkspace = '';

	const initNewChat = async () => {
		if (!chatAlive || leftNewChatScreen()) return;
		newChatWorkspace = '';
		if ($page.url.searchParams.get('models')) {
			selectedModels = $page.url.searchParams.get('models')?.split(',');
		} else if ($page.url.searchParams.get('model')) {
			const urlModels = $page.url.searchParams.get('model')?.split(',');

			if (urlModels.length === 1) {
				const m = $models.find((m) => m.id === urlModels[0]);
				if (!m) {
					const modelSelectorButton = document.getElementById('model-selector-0-button');
					if (modelSelectorButton) {
						modelSelectorButton.click();
						await tick();

						const modelSelectorInput = document.getElementById('model-search-input');
						if (modelSelectorInput) {
							modelSelectorInput.focus();
							modelSelectorInput.value = urlModels[0];
							modelSelectorInput.dispatchEvent(new Event('input'));
						}
					}
				} else {
					selectedModels = urlModels;
				}
			} else {
				selectedModels = urlModels;
			}
		} else {
			const orgId = get(activeOrganizationId) || $user?.id;
			const orgDefaultModels = orgId
				? ($organizations.find((t) => t.id === orgId)?.default_models || '')
						.split(',')
						.map((s) => s.trim())
						.filter(Boolean)
				: [];

			if (orgDefaultModels.length) {
				selectedModels = orgDefaultModels;
				sessionStorage.removeItem('selectedModels');
			} else if (sessionStorage.selectedModels) {
				selectedModels = JSON.parse(sessionStorage.selectedModels);
				sessionStorage.removeItem('selectedModels');
			} else {
				if ($settings?.models) {
					selectedModels = $settings?.models;
				} else if ($config?.default_models) {
					console.log($config?.default_models.split(',') ?? '');
					selectedModels = $config?.default_models.split(',');
				}
			}
		}

		if ($models.length > 0) {
			selectedModels = selectedModels.filter((modelId) =>
				$models.some((model) => model.id === modelId)
			);
			if (selectedModels.length === 0 || (selectedModels.length === 1 && selectedModels[0] === '')) {
				selectedModels = [$models[0].id];
			}
		}

		await showCallOverlay.set(false);
		if (!chatAlive || leftNewChatScreen()) return;

		if ($page.url.pathname.includes('/c/')) {
			window.history.replaceState(history.state, '', `/`);
		}

		if (scrollChatId) saveChatScroll(scrollChatId);
		scrollChatId = '';
		autoScroll = true;
		newMessagesBelow = false;
		heardBelowId = '';

		if (!chatAlive || leftNewChatScreen()) return;
		await chatId.set('');
		if (!chatAlive || leftNewChatScreen()) return;
		await chatTitle.set('');
		if (!chatAlive || leftNewChatScreen()) return;
		artifactPanelGeneration += 1;
		await showArtifacts.set(false);
		await showControls.set(false);
		if (!chatAlive || leftNewChatScreen()) return;

		history = {
			messages: {},
			currentId: null
		};

		queuedSends = [];
		queueWaitsAfter = null;
		chatFiles = [];
		params = {};

		if ($page.url.searchParams.get('web-search') === 'true') {
			webSearchEnabled = true;
		}

		if ($page.url.searchParams.get('image-generation') === 'true') {
			imageGenerationEnabled = true;
		}

		if ($page.url.searchParams.get('tools')) {
			selectedToolIds = $page.url.searchParams
				.get('tools')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		} else if ($page.url.searchParams.get('tool-ids')) {
			selectedToolIds = $page.url.searchParams
				.get('tool-ids')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		}

		if ($page.url.searchParams.get('call') === 'true') {
			showCallOverlay.set(true);
			showControls.set(true);
		}

		if ($page.url.searchParams.get('q')) {
			prompt = $page.url.searchParams.get('q') ?? '';

			if (prompt) {
				await tick();
				submitPrompt(prompt);
			}
		}

		if ($models.length > 0) {
			selectedModels = selectedModels.map((modelId) =>
				$models.some((model) => model.id === modelId) ? modelId : ''
			);
			if (!selectedModels.some((modelId) => modelId)) {
				applyStartupModel();
			}
		}

		const chatInput = document.getElementById('chat-input');
		setTimeout(() => chatInput?.focus(), 0);
		revealApp();
	};

	const applyChatDocument = (loadedChat) => {
		const stored = putChat(loadedChat, null)?.document ?? loadedChat;
		chat = stored;
		const chatContent = stored.chat;
		if (!chatContent) return false;
		selectedModels =
			(chatContent?.models ?? undefined) !== undefined
				? chatContent.models
				: [chatContent.models ?? ''];
		if (!chatContent.history) {
			chatContent.history = convertMessagesToHistory(chatContent.messages);
		}
		history = chatContent.history;
		chatTitle.set(chatContent.title);
		params = {};
		chatFiles = chatContent?.files ?? [];
		const incomingId = history.currentId;
		const leaf = viewingLeafFor(stored.id);
		if (leaf && leaf !== incomingId && history?.messages?.[leaf]) {
			if (!incomingId || !messageDescendsFrom(history, incomingId, leaf)) {
				history.currentId = leaf;
			} else {
				setViewingLeaf(stored.id, incomingId);
			}
		}
		return true;
	};

	const messageDescendsFrom = (tree, messageId: string, ancestorId: string) => {
		let cursor = tree?.messages?.[messageId];
		const seen = new Set<string>();
		while (cursor && !seen.has(cursor.id)) {
			if (cursor.id === ancestorId) return true;
			seen.add(cursor.id);
			cursor = cursor.parentId ? tree.messages[cursor.parentId] : null;
		}
		return false;
	};

	const loadChat = async (id: string) => {
		if (scrollChatId && scrollChatId !== id) saveChatScroll(scrollChatId);
		scrollChatId = '';
		autoScroll = false;
		newMessagesBelow = false;
		heardBelowId = '';
		settleScroll = true;
		taskIds = null;
		stopRequested = false;
		chatId.set(id);

		const token = localStorage.token;
		const tasksPromise = getTaskIdsByChatId(token, id).catch(() => null);

		let loadedChat = null;
		try {
			loadedChat = (await documentForOpen(token, id)).document;
		} catch (error) {
			if (loadingChatId === id) {
				await goto('/');
			}
			return null;
		}
		if (loadingChatId !== id || !loadedChat) {
			if (loadingChatId === id && !loadedChat) await goto('/');
			return null;
		}
		// A chat from another of the user's orgs opens in that org, with its models and sidebar.
		await switchOrganization(loadedChat.organization_id, token).catch((error) =>
			toast.error(`${error}`)
		);
		if (loadingChatId !== id) return null;
		if (!applyChatDocument(loadedChat)) return null;
		loading = false;
		if (messagesLoad) await messagesLoad;
		await tick();
		scrollChatId = id;
		placeChatScroll(id);

		const currentUser = get(user);
		const listed = (get(chats) ?? []).find((item) => item?.id === id);
		const ownerPromise: Promise<string> =
			loadedChat.user_id && loadedChat.user_id !== currentUser?.id
				? listed?.owner_name
					? Promise.resolve(listed.owner_name)
					: getUserById(token, loadedChat.user_id)
							.then((owner) => owner?.name ?? '')
							.catch(() => '')
				: Promise.resolve(currentUser?.name ?? '');

		const [taskRes, ownerName] = await Promise.all([tasksPromise, ownerPromise]);
		if (loadingChatId !== id) {
			return null;
		}

		chatOwnerName = ownerName;

		await tick();
		if (settleScroll && get(chatId) === id) placeChatScroll(id);

		taskIds = taskRes?.task_ids?.length ? taskRes.task_ids : null;
		const hasLiveTask = !!(taskIds && taskIds.length);
		await settleLoadedTurn(id, token, hasLiveTask);
		history = history;

		await tick();
		if (settleScroll && get(chatId) === id) placeChatScroll(id);

		return true;
	};

	const messageNode = (id: string) => {
		const node = document.getElementById(`message-${id}`);
		return node instanceof HTMLElement ? node : null;
	};

	/** Lowest message still on screen. */
	const bottomMessageId = (container: HTMLElement) => {
		const viewTop = container.getBoundingClientRect().top;
		const viewBottom = container.getBoundingClientRect().bottom;
		let found = '';
		for (const node of container.querySelectorAll<HTMLElement>('[id^="message-"]')) {
			const id = node.id.slice('message-'.length);
			if (id.startsWith('edit-') || id.startsWith('index-input-') || id.startsWith('feedback-')) {
				continue;
			}
			const rect = node.getBoundingClientRect();
			if (rect.bottom <= viewTop) continue;
			if (rect.top >= viewBottom) break;
			found = id;
		}
		return found;
	};

	/** Line inside the message whose top is closest to the top of the pane. */
	const readingAnchor = (container: HTMLElement, message: HTMLElement) => {
		const line = container.getBoundingClientRect().top;
		let best: HTMLElement | null = null;
		let bestDistance = Infinity;
		for (const node of message.querySelectorAll<HTMLElement>(
			'p, li, pre, img, blockquote, h1, h2, h3, h4, h5, h6'
		)) {
			const distance = Math.abs(node.getBoundingClientRect().top - line);
			if (distance < bestDistance) {
				bestDistance = distance;
				best = node;
			}
		}
		if (!best) return null;
		const image = best instanceof HTMLImageElement ? best : best.querySelector('img');
		if (image instanceof HTMLImageElement && image.alt) {
			const copies = [...message.querySelectorAll('img')].filter((img) => img.alt === image.alt);
			return {
				kind: 'img' as const,
				key: image.alt,
				index: Math.max(copies.indexOf(image), 0),
				offset: image.getBoundingClientRect().top - line
			};
		}
		const text = (best.textContent || '').trim().slice(0, 80);
		if (!text) return null;
		return { kind: 'text' as const, key: text, index: 0, offset: best.getBoundingClientRect().top - line };
	};

	const anchorNode = (message: HTMLElement, kind?: string, key?: string, index = 0) => {
		if (!key) return null;
		if (kind === 'img') {
			const copies = [...message.querySelectorAll<HTMLElement>('img')].filter(
				(img) => img.getAttribute('alt') === key
			);
			return copies[index] ?? null;
		}
		const walker = document.createTreeWalker(message, NodeFilter.SHOW_TEXT);
		let current: Node | null;
		while ((current = walker.nextNode())) {
			if (!current.textContent?.includes(key)) continue;
			const parent = current.parentElement;
			return parent instanceof HTMLElement ? parent : null;
		}
		return null;
	};

	/** Put the saved line back at the same offset inside the pane. */
	const showSavedMessage = (
		container: HTMLElement,
		messageId?: string,
		messageOffset?: number,
		anchorKind?: string,
		anchorKey?: string,
		anchorOffset?: number,
		anchorIndex?: number
	) => {
		const node = messageId ? messageNode(messageId) : null;
		if (!node) return false;
		const anchor = anchorNode(node, anchorKind, anchorKey, anchorIndex ?? 0);
		const target = anchor ?? node;
		const top = target.getBoundingClientRect().top - container.getBoundingClientRect().top;
		const saved = anchor && typeof anchorOffset === 'number' ? anchorOffset : messageOffset;
		const delta =
			typeof saved === 'number'
				? top - saved
				: node.getBoundingClientRect().bottom - container.getBoundingClientRect().bottom;
		if (Math.abs(delta) < 2) return true;
		holdScrollPin();
		container.scrollTop += delta;
		if (scrollChatId) {
			const placed = chatScrollFor(scrollChatId);
			if (placed) {
				rememberChatScroll(scrollChatId, {
					...placed,
					top: container.scrollTop,
					atBottom: false
				});
			}
		}
		return true;
	};

	let pinCount = 0;
	let tailWatch = 0;
	const holdScrollPin = () => {
		pinCount += 1;
		pinningScroll = true;
		let done = false;
		const release = () => {
			if (done) return;
			done = true;
			pinCount = Math.max(0, pinCount - 1);
			pinningScroll = pinCount > 0;
		};
		// Release on the next frames only. Releasing on the same scroll event
		// lets on:scroll treat our own placement as the reader leaving.
		requestAnimationFrame(() => requestAnimationFrame(release));
	};

	const atPaneBottom = (element: HTMLElement) =>
		element.scrollHeight - element.scrollTop <= element.clientHeight + 5;

	/** Reader was following the tail, and this scroll is the pane growing under them. */
	const tailHeld = (element: HTMLElement, saved: { top: number; atBottom: boolean } | null) => {
		if (!autoScroll || !saved?.atBottom) return false;
		const atBottom = atPaneBottom(element);
		if (atBottom) return false;
		// A skill card or heartbeat that grows the transcript must not win over
		// a reader who already moved up, even when that growth happens in the
		// same frame as their scroll.
		if (element.scrollTop < saved.top - 2) return false;
		return true;
	};

	const markLeftTail = (element: HTMLElement) => {
		autoScroll = false;
		settleScroll = false;
		if (!scrollChatId) return;
		const previous = chatScrollFor(scrollChatId);
		// The line saved before this move is no longer the one being read.
		// captureScroll saves the new one when the scrolling stops.
		const moved = !previous || Math.abs(element.scrollTop - previous.top) >= 2;
		rememberChatScroll(scrollChatId, {
			...(moved
				? { messagesCount: previous?.messagesCount ?? 20, unseen: previous?.unseen }
				: previous),
			top: element.scrollTop,
			atBottom: false
		});
	};

	/** The reader has not moved since their line was saved, so it can be put back. */
	const onSavedLine = (element: HTMLElement) => {
		const saved = scrollChatId ? chatScrollFor(scrollChatId) : null;
		return (
			!!saved?.messageId && !saved.atBottom && Math.abs(element.scrollTop - saved.top) < 2
		);
	};

	const joinTail = (element: HTMLElement) => {
		newMessagesBelow = false;
		autoScroll = true;
		settleScroll = false;
		if (!scrollChatId) return;
		const previous = chatScrollFor(scrollChatId);
		rememberChatScroll(scrollChatId, {
			...(previous ?? { top: element.scrollTop, messagesCount: 20 }),
			top: element.scrollTop,
			atBottom: true,
			unseen: false
		});
	};

	/** Wheel/touch is user intent. Do not wait for on:scroll — pins swallow that. */
	const leaveTailFromUser = (event?: WheelEvent) => {
		if (!messagesContainerElement) return;
		const element = messagesContainerElement;
		// Trackpads still emit wheel when the transcript fits on screen.
		if (element.scrollHeight <= element.clientHeight + 5) return;
		if (event && event.deltaY > 0) {
			requestAnimationFrame(() => {
				if (messagesContainerElement && atPaneBottom(messagesContainerElement)) {
					joinTail(messagesContainerElement);
				}
			});
			return;
		}
		if (!autoScroll && !chatScrollFor(scrollChatId)?.atBottom) return;
		markLeftTail(element);
		// The pane may already have moved, and then on:scroll sees no change.
		captureWhenScrollStops();
	};

	const captureWhenScrollStops = () => {
		const id = scrollChatId;
		window.clearTimeout(scrollStopTimer);
		scrollStopTimer = window.setTimeout(() => {
			if (pinningScroll || scrollChatId !== id || !messagesContainerElement) return;
			captureScroll(id, messagesContainerElement);
		}, 150);
	};

	const captureScroll = (id: string, element: HTMLElement) => {
		const atBottom = atPaneBottom(element);
		const saved = chatScrollFor(id);
		// A resize (the sidebar, or images gaining height) moves the pane
		// without the reader scrolling. Keep the tail, or the line they placed.
		if (tailHeld(element, saved)) {
			autoScroll = true;
			pinScrollToEnd();
			return;
		}
		if (
			saved?.anchorKey &&
			!saved.atBottom &&
			!atBottom &&
			Math.abs(element.scrollTop - saved.top) < 2
		) {
			return;
		}
		const messageId = atBottom ? undefined : bottomMessageId(element);
		const node = messageId ? messageNode(messageId) : null;
		const anchor = node ? readingAnchor(element, node) : null;
		rememberChatScroll(id, {
			top: element.scrollTop,
			atBottom,
			messagesCount: saved?.messagesCount ?? 20,
			unseen: !atBottom && (newMessagesBelow || !!saved?.unseen),
			messageId,
			messageOffset: node
				? node.getBoundingClientRect().top - element.getBoundingClientRect().top
				: undefined,
			anchorKind: anchor?.kind,
			anchorKey: anchor?.key,
			anchorIndex: anchor?.index,
			anchorOffset: anchor?.offset
		});
	};

	const saveChatScroll = (id: string) => {
		window.clearTimeout(scrollStopTimer);
		const element = messagesContainerElement;
		if (!id || !element) return;
		captureScroll(id, element);
	};

	const placeSavedScroll = (element: HTMLElement) => {
		if (!scrollChatId) return;
		const saved = chatScrollFor(scrollChatId);
		const atBottom = !saved || saved.atBottom;
		if (settleScroll) autoScroll = atBottom;
		if (atBottom && autoScroll) {
			pinScrollToEnd();
			return;
		}
		if (saved?.messageId) {
			if (
				showSavedMessage(
					element,
					saved.messageId,
					saved.messageOffset,
					saved.anchorKind,
					saved.anchorKey,
					saved.anchorOffset,
					saved.anchorIndex
				)
			) {
				return;
			}
		}
		if (typeof saved?.top === 'number') {
			holdScrollPin();
			element.scrollTop = saved.top;
		}
	};

	const placeChatScroll = (id: string) => {
		const element = messagesContainerElement;
		if (!element || get(chatId) !== id) return;
		const saved = chatScrollFor(id);
		const atBottom = !saved || saved.atBottom;
		autoScroll = atBottom;
		if (!atBottom && saved?.unseen) {
			newMessagesBelow = true;
			if (history?.currentId) heardBelowId = history.currentId;
		}
		placeSavedScroll(element);
		if (autoScroll) watchSettledTail();
	};

	/** Follow the latest line while images finish laying out, without waiting on chat metadata. */
	const watchSettledTail = () => {
		cancelAnimationFrame(tailWatch);
		let lastHeight = -1;
		let stable = 0;
		const step = () => {
			tailWatch = 0;
			const element = messagesContainerElement;
			if (!element || !settleScroll || !autoScroll || !scrollChatId) return;
			const saved = chatScrollFor(scrollChatId);
			if (saved && !saved.atBottom) return;
			const pending = [...element.querySelectorAll('img')].some((img) => !img.complete);
			if (element.scrollHeight - element.scrollTop - element.clientHeight > 5) {
				pinScrollToEnd();
			}
			if (element.scrollHeight === lastHeight && !pending) stable += 1;
			else stable = 0;
			lastHeight = element.scrollHeight;
			if (stable < 3) tailWatch = requestAnimationFrame(step);
		};
		tailWatch = requestAnimationFrame(step);
	};

	const restoreReadingPosition = (top: number) => {
		autoScroll = false;
		holdingReadPosition = true;
		if (scrollChatId) {
			const saved = chatScrollFor(scrollChatId);
			if (saved) rememberChatScroll(scrollChatId, { ...saved, top, atBottom: false });
		}
		const apply = () => {
			if (!messagesContainerElement) {
				holdingReadPosition = false;
				return;
			}
			autoScroll = false;
			holdScrollPin();
			messagesContainerElement.scrollTop = top;
			requestAnimationFrame(() => {
				autoScroll = false;
				if (messagesContainerElement) messagesContainerElement.scrollTop = top;
				requestAnimationFrame(() => {
					holdingReadPosition = false;
				});
			});
		};
		void tick().then(apply);
	};

	const pinScrollToEnd = () => {
		const element = messagesContainerElement;
		if (!element || !autoScroll) return;
		const id = scrollChatId;
		const saved = id ? chatScrollFor(id) : null;
		if (settleScroll && saved && !saved.atBottom) return;
		holdScrollPin();
		element.scrollTop = element.scrollHeight;
		if (id) {
			const previous = chatScrollFor(id);
			rememberChatScroll(id, {
				top: element.scrollTop,
				atBottom: true,
				messagesCount: previous?.messagesCount ?? 20,
				unseen: false
			});
		}
	};

	// Keep the tail in view while a reply is streaming and this chat is
	// scrolled to the end. A saved offset is reapplied until the reader scrolls,
	// so a message that grows after open (images) lands on the same line.
	// A ResizeObserver runs after layout and before paint, so placing here
	// means the reader never sees the frame where the content had moved.
	const stickToEnd = (node: HTMLElement) => {
		const observer = new ResizeObserver(() => {
			if (autoScroll && !newMessagesBelow && !holdingReadPosition) pinScrollToEnd();
			else if (settleScroll || (!holdingReadPosition && onSavedLine(node))) placeSavedScroll(node);
		});
		const content = node.firstElementChild;
		if (content) observer.observe(content);
		observer.observe(node);
		return {
			destroy() {
				observer.disconnect();
			}
		};
	};

	const noteNewMessagesBelow = (messageId = '') => {
		if (autoScroll || settleScroll) return;
		newMessagesBelow = true;
		if (scrollChatId) {
			const saved = chatScrollFor(scrollChatId);
			if (saved) rememberChatScroll(scrollChatId, { ...saved, unseen: true });
		}
		if (!messageId || messageId === heardBelowId) return;
		heardBelowId = messageId;
	};

	const scrollToBottom = async () => {
		autoScroll = true;
		newMessagesBelow = false;
		await tick();
		const element = messagesContainerElement;
		if (!element) return;
		holdScrollPin();
		element.scrollTop = element.scrollHeight;
		if (scrollChatId) {
			const saved = chatScrollFor(scrollChatId);
			rememberChatScroll(scrollChatId, {
				top: element.scrollTop,
				atBottom: true,
				messagesCount: saved?.messagesCount ?? 20,
				unseen: false
			});
		}
	};
	const chatCompletedHandler = async (_chatId, _modelId, responseMessageId, _messages) => {
		taskIds = null;
		endLive(responseMessageId);
	};

	const chatActionHandler = async (chatId, actionId, modelId, responseMessageId, event = null) => {
		const messages = createMessagesList(history, responseMessageId);

		const res = await chatAction(localStorage.token, actionId, {
			model: modelId,
			messages: messages.map((m) => ({
				id: m.id,
				role: m.role,
				content: m.content,
				info: m.info ? m.info : undefined,
				timestamp: m.timestamp,
				...(m.sources ? { sources: m.sources } : {})
			})),
			...(event ? { event: event } : {}),
			model_item: $models.find((m) => m.id === modelId),
			chat_id: chatId,
			session_id: $socket?.id,
			id: responseMessageId
		}).catch((error) => {
			toast.error(`${error}`);
			messages.at(-1).error = { content: error };
			return null;
		});

		if (res !== null && res.messages) {
			// Update chat history with the new messages
			for (const message of res.messages) {
				history.messages[message.id] = {
					...history.messages[message.id],
					...(history.messages[message.id].content !== message.content
						? { originalContent: history.messages[message.id].content }
						: {}),
					...message
				};
			}
		}

		if ($chatId == chatId && !$temporaryChatEnabled && res?.messages?.length) {
			const upsert = {};
			for (const message of res.messages) {
				if (message?.id && history.messages[message.id]) {
					upsert[message.id] = history.messages[message.id];
				}
			}
			applyChatHistoryPatch(localStorage.token, chatId, {
				upsert,
				expected_revision: revisionOf(chatId)
			}).catch(() => {});
		}
	};

	const getChatEventEmitter = async (modelId: string, chatId: string = '') => {
		return setInterval(() => {
			$socket?.emit('usage', {
				action: 'chat',
				model: modelId,
				chat_id: chatId
			});
		}, 1000);
	};

	const createMessagePair = async (userPrompt) => {
		prompt = '';
		if (selectedModels.length === 0) {
			toast.error($i18n.t('Model not selected'));
		} else {
			const modelId = selectedModels[0];
			const model = $models.filter((m) => m.id === modelId).at(0);

			const messages = createMessagesList(history, history.currentId);
			const parentMessage = messages.length !== 0 ? messages.at(-1) : null;

			const userMessageId = uuidv4();
			const responseMessageId = uuidv4();

			const userMessage = {
				id: userMessageId,
				parentId: parentMessage ? parentMessage.id : null,
				childrenIds: [responseMessageId],
				role: 'user',
				content: userPrompt ? userPrompt : `[PROMPT] ${userMessageId}`,
				timestamp: Math.floor(Date.now() / 1000)
			};

			const responseMessage = {
				id: responseMessageId,
				parentId: userMessageId,
				childrenIds: [],
				role: 'assistant',
				content: `[RESPONSE] ${responseMessageId}`,
				done: true,

				model: modelId,
				modelName: model.name ?? model.id,
				modelIdx: 0,
				timestamp: Math.floor(Date.now() / 1000)
			};

			if (parentMessage) {
				parentMessage.childrenIds.push(userMessageId);
				history.messages[parentMessage.id] = parentMessage;
			}
			history.messages[userMessageId] = userMessage;
			history.messages[responseMessageId] = responseMessage;

			history.currentId = responseMessageId;

			await tick();

			if (autoScroll) {
				scrollToBottom();
			}

			if (messages.length === 0) {
				await initChatHandler(history);
			} else {
				await saveChatHandler($chatId, history, [
					userMessageId,
					responseMessageId,
					parentMessage?.id
				]);
			}
		}
	};

	const addMessages = async ({ modelId, parentId, messages }) => {
		const model = $models.filter((m) => m.id === modelId).at(0);

		let parentMessage = history.messages[parentId];
		let currentParentId = parentMessage ? parentMessage.id : null;
		const createdIds = parentMessage?.id ? [parentMessage.id] : [];
		for (const message of messages) {
			let messageId = uuidv4();

			if (message.role === 'user') {
				const userMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = userMessage;
				createdIds.push(messageId);
				parentMessage = userMessage;
				currentParentId = messageId;
			} else {
				const responseMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					done: true,
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: 0,
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = responseMessage;
				createdIds.push(messageId);
				parentMessage = responseMessage;
				currentParentId = messageId;
			}
		}

		history.currentId = currentParentId;
		await tick();

		if (autoScroll) {
			scrollToBottom();
		}

		if (messages.length === 0) {
			await initChatHandler(history);
		} else {
			await saveChatHandler($chatId, history, createdIds);
		}
	};

	const speakLatestSentence = (message) => {
		if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
			navigator.vibrate(5);
		}
		const messageContentParts = getMessageContentParts(
			message.content,
			$config?.audio?.tts?.split_on ?? 'punctuation'
		);
		messageContentParts.pop();
		if (
			messageContentParts.length > 0 &&
			messageContentParts[messageContentParts.length - 1] !== message.lastSentence
		) {
			message.lastSentence = messageContentParts[messageContentParts.length - 1];
			eventTarget.dispatchEvent(
				new CustomEvent('chat', {
					detail: {
						id: message.id,
						content: messageContentParts[messageContentParts.length - 1]
					}
				})
			);
		}
	};

	const paintCompletion = async (data, message, chatId) => {
		const { done, choices, content, error } = data;

		if (error) {
			const text =
				typeof error === 'string'
					? error
					: typeof error?.content === 'string'
						? error.content
						: typeof error?.message === 'string'
							? error.message
							: '';
			if (text) toast.error(text);
		}

		if (choices || content) speakLatestSentence(message);

		if (done) {
			taskIds = null;

			if ($settings.responseAutoCopy) {
				copyToClipboard(message.content);
			}

			if ($settings.responseAutoPlayback && !$showCallOverlay) {
				await tick();
				document.getElementById(`speak-button-${message.id}`)?.click();
			}

			const lastMessageContentPart =
				getMessageContentParts(
					message.content,
					$config?.audio?.tts?.split_on ?? 'punctuation'
				)?.at(-1) ?? '';
			if (lastMessageContentPart) {
				eventTarget.dispatchEvent(
					new CustomEvent('chat', {
						detail: { id: message.id, content: lastMessageContentPart }
					})
				);
			}
			eventTarget.dispatchEvent(
				new CustomEvent('chat:finish', {
					detail: {
						id: message.id,
						content: message.content
					}
				})
			);

			await chatCompletedHandler(
				chatId,
				message.model,
				message.id,
				createMessagesList(history, message.id)
			);
		}

		if (autoScroll) {
			pinScrollToEnd();
		} else if (choices || content || done) {
			noteNewMessagesBelow(message?.id || '');
		}
	};

	const bumpArtifactsSoon = () => {};

	const paintTranscript = (event) => {
		if (event?.chat_id !== get(chatId)) return;
		const type = event?.data?.type ?? null;
		const data = event?.data?.data ?? null;
		const message = event?.message_id ? history.messages?.[event.message_id] : null;
		history.messages = { ...history.messages };
		history = history;
		if (!message) return;
		if (type === 'chat:compaction') {
			if (data?.status === 'failed') toast.error($i18n.t('Compaction failed.'));
			return;
		}
		if (type === 'status') {
			if (data?.action === GENERATION_HEARTBEAT_ACTION) return;
			if (data?.done) bumpArtifactsSoon();
			if (autoScroll) pinScrollToEnd();
			return;
		}
		if (type === 'chat:completion') {
			paintCompletion(data, message, event.chat_id);
			bumpArtifactsSoon();
			return;
		}
		if (
			type === 'chat:message' ||
			type === 'replace' ||
			type === 'chat:message:files' ||
			type === 'files'
		) {
			bumpArtifactsSoon();
		}
		if (autoScroll) pinScrollToEnd();
		else noteNewMessagesBelow(message.id);
	};

	//////////////////////////
	// Chat functions
	//////////////////////////

	// Toasts why and returns false when the prompt cannot be sent now.
	const canSubmit = (userPrompt, sendFiles) => {
		if (!chatWritable) {
			toast.error($i18n.t('Clone this chat to continue it.'));
			return false;
		}
		if ($artifactCopy?.chatId === $chatId && $artifactCopy?.state === 'copying') {
			toast.error($i18n.t('Wait for the artifact copy to finish before sending.'));
			return false;
		}
		if (compacting) {
			toast.error($i18n.t('Wait for compaction to finish before sending.'));
			return false;
		}
		const messages = createMessagesList(history, history.currentId);
		const _selectedModels = selectedModels.map((modelId) =>
			$models.map((m) => m.id).includes(modelId) ? modelId : ''
		);
		if (JSON.stringify(selectedModels) !== JSON.stringify(_selectedModels)) {
			selectedModels = _selectedModels;
		}

		if (userPrompt === '' && sendFiles.length === 0) {
			toast.error($i18n.t('Please enter a prompt'));
			return false;
		}
		if (selectedModels.includes('')) {
			toast.error($i18n.t('Model not selected'));
			return false;
		}

		if (isReplyRunning(messages.at(-1))) {
			// Response not done
			return false;
		}
		if (messages.length != 0 && messages.at(-1).error && !messages.at(-1).content) {
			// Error in response
			toast.error($i18n.t(`Oops! There was an error in the previous response.`));
			return false;
		}
		if (
			sendFiles.length > 0 &&
			sendFiles.filter((file) => file.status === 'uploading').length > 0
		) {
			toast.error(
				$i18n.t(`Oops! There are files still uploading. Please wait for the upload to complete.`)
			);
			return false;
		}
		if (
			($config?.file?.max_count ?? null) !== null &&
			sendFiles.length + chatFiles.length > $config?.file?.max_count
		) {
			toast.error(
				$i18n.t(`You can only chat with a maximum of {{maxCount}} file(s) at a time.`, {
					maxCount: $config?.file?.max_count
				})
			);
			return false;
		}

		return true;
	};

	// A queued send leaves the chat bar's draft and attachments alone.
	const submitPrompt = async (userPrompt, { _raw = false, queued = false } = {}) => {
		const sendFiles = queued ? [] : files;
		console.log('submitPrompt', userPrompt, $chatId);
		if (!canSubmit(userPrompt, sendFiles)) return;
		const messages = createMessagesList(history, history.currentId);

		if (!queued) prompt = '';

		// Reset chat input textarea
		if (!queued && !($settings?.richTextInput ?? true)) {
			const chatInputElement = document.getElementById('chat-input');

			if (chatInputElement) {
				await tick();
				chatInputElement.style.height = '';
			}
		}

		pendingArtifactFiles = [];
		for (const item of sendFiles) {
			if (item.sandboxPath) continue;
			if (item.sourceFile instanceof File) {
				pendingArtifactFiles.push(item.sourceFile);
			} else if (item.type === 'image' && item.url) {
				pendingArtifactFiles.push(
					await fileFromDataUrl(item.url, item.name || `image-${Date.now()}`)
				);
			}
		}

		const _files = JSON.parse(
			JSON.stringify(sendFiles, (key, value) => (key === 'sourceFile' ? undefined : value))
		);
		chatFiles.push(
			..._files.filter(
				(item) =>
					['doc', 'file', 'collection'].includes(item.type) && !item.awaitingApproval
			)
		);
		chatFiles = chatFiles.filter(
			// Remove duplicates
			(item, index, array) =>
				array.findIndex((i) => JSON.stringify(i) === JSON.stringify(item)) === index
		);

		if (!queued) {
			files = [];
			prompt = '';
		}

		// Create user message
		let userMessageId = uuidv4();
		let userMessage = {
			id: userMessageId,
			parentId: messages.length !== 0 ? messages.at(-1).id : null,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			files: _files.length > 0 ? _files : undefined,
			timestamp: Math.floor(Date.now() / 1000), // Unix epoch
			models: selectedModels
		};

		// Add message to history and Set currentId to messageId
		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		// Append messageId to childrenIds of parent message
		if (messages.length !== 0) {
			history.messages[messages.at(-1).id].childrenIds.push(userMessageId);
		}

		// focus on chat input
		if (!queued) document.getElementById('chat-input')?.focus();

		saveSessionSelectedModels();

		await sendPrompt(history, userPrompt, userMessageId, { newChat: true });
	};

	$: replyRunning =
		(taskIds?.length ?? 0) > 0 || isReplyRunning(history?.messages?.[history?.currentId]);

	const setQueuedSends = (prompts: string[]) => {
		queuedSends = prompts;
		writeQueuedSends($chatId, prompts);
	};

	const queueSend = (userPrompt: string) => {
		if (queuedSends.length >= MAX_QUEUED_SENDS) {
			toast.error($i18n.t('Only {{count}} sends can be queued.', { count: MAX_QUEUED_SENDS }));
			return;
		}
		if (files.length > 0) {
			toast.error($i18n.t('Attachments cannot be queued. Send them when the reply is done.'));
			return;
		}
		setQueuedSends([...queuedSends, userPrompt]);
		prompt = '';
	};

	const deleteQueuedSend = (idx: number) => {
		setQueuedSends(queuedSends.filter((_, i) => i !== idx));
	};

	// Moves it to the front and stops the running reply; the queue then sends it
	// the way it sends after any stopped reply.
	const sendQueuedNow = async (idx: number) => {
		setQueuedSends([queuedSends[idx], ...queuedSends.filter((_, i) => i !== idx)]);
		if (replyRunning) await stopResponse();
	};

	const sendQueued = () => {
		const [userPrompt, ...rest] = queuedSends;
		// Another open tab of this chat may have sent it already.
		if ($chatId !== 'local') {
			const stored = readQueuedSends($chatId);
			if (stored[0] !== userPrompt) {
				queuedSends = stored;
				queueWaitsAfter = history.currentId;
				return;
			}
		}
		if (!canSubmit(userPrompt, [])) {
			// e.g. the reply before it failed: give the whole queue back to the chat
			// bar, in order, so nothing more is sent after a failure.
			prompt = [...queuedSends, prompt].filter(Boolean).join('\n');
			setQueuedSends([]);
			return;
		}
		setQueuedSends(rest);
		submitPrompt(userPrompt, { queued: true });
	};

	$: if (
		queuedSends.length > 0 &&
		!loading &&
		$chatId &&
		!replyRunning &&
		!compacting &&
		history.currentId !== queueWaitsAfter
	) {
		sendQueued();
	}

	const sendPrompt = async (
		_history,
		prompt: string,
		parentId: string,
		{ modelId = null, modelIdx = null, newChat = false } = {}
	) => {
		stopRequested = false;
		if (autoScroll) {
			scrollToBottom();
		}

		let _chatId = JSON.parse(JSON.stringify($chatId));
		_history = JSON.parse(JSON.stringify(_history));

		const responseMessageIds: Record<PropertyKey, string> = {};
		// If modelId is provided, use it, else use selected model
		let selectedModelIds = modelId
			? [modelId]
			: atSelectedModel !== undefined
				? [atSelectedModel.id]
				: selectedModels;

		// Create response messages for each selected model
		for (const [_modelIdx, modelId] of selectedModelIds.entries()) {
			const model = $models.filter((m) => m.id === modelId).at(0);

			if (model) {
				let responseMessageId = uuidv4();
				let responseMessage = {
					parentId: parentId,
					id: responseMessageId,
					childrenIds: [],
					role: 'assistant',
					content: '',
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: modelIdx ? modelIdx : _modelIdx,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				// Add message to history and Set currentId to messageId
				history.messages[responseMessageId] = responseMessage;
				history.currentId = responseMessageId;

				// Append messageId to childrenIds of parent message
				if (parentId !== null && history.messages[parentId]) {
					// Add null check before accessing childrenIds
					history.messages[parentId].childrenIds = [
						...history.messages[parentId].childrenIds,
						responseMessageId
					];
				}

				responseMessageIds[`${modelId}-${modelIdx ? modelIdx : _modelIdx}`] = responseMessageId;
			}
		}
		history = history;

		// Create new chat if newChat is true and first user message
		if (newChat && _history.messages[_history.currentId].parentId === null) {
			_chatId = await initChatHandler(_history);
		}
		kickToolRunner(_chatId);

		await tick();

		_history = JSON.parse(JSON.stringify(history));

		const userMessage = _history.messages[parentId];
		await copyPendingArtifacts(_chatId, userMessage?.files || []);
		if (userMessage && get(chatId) === _chatId && history.messages[parentId]) {
			history.messages[parentId] = {
				...history.messages[parentId],
				files: userMessage.files
			};
			history = history;
		}

		await Promise.all(
			selectedModelIds.map(async (modelId, _modelIdx) => {
				console.log('modelId', modelId);
				const model = $models.filter((m) => m.id === modelId).at(0);

				if (model) {
					const messages = createMessagesList(_history, parentId);
					// If there are image files, check if model is vision capable
					const hasImages = messages.some((message) =>
						message.files?.some((file) => file.type === 'image' && !file.awaitingApproval)
					);

					if (hasImages && !(model.info?.meta?.capabilities?.vision ?? true)) {
						toast.error(
							$i18n.t('Model {{modelName}} is not vision capable', {
								modelName: model.name ?? model.id
							})
						);
					}

					let responseMessageId =
						responseMessageIds[`${modelId}-${modelIdx ? modelIdx : _modelIdx}`];
					let responseMessage = _history.messages[responseMessageId];

					const chatEventEmitter = await getChatEventEmitter(model.id, _chatId);

					scrollToBottom();
					await sendPromptSocket(_history, model, responseMessageId, _chatId);

					if (chatEventEmitter) clearInterval(chatEventEmitter);
				} else {
					toast.error($i18n.t(`Model {{modelId}} not found`, { modelId }));
				}
			})
		);
	};

	const artifactUploadNote = (fileItems) => {
		const lines = [];
		for (const item of fileItems || []) {
			if (!(item?.awaitingApproval || item?.sandboxPath)) continue;
			const loc = item.sandboxPath || item.name;
			if (!loc) continue;
			lines.push(
				item.type === 'image'
					? `The user uploaded an image at \`${loc}\`.`
					: `The user uploaded a file at \`${loc}\`.`
			);
		}
		return lines.join('\n');
	};

	const withArtifactUploadNote = (content, fileItems) => {
		const note = artifactUploadNote(fileItems);
		if (!note) return content;
		if (typeof content !== 'string') return content;
		if (/The user uploaded an? (?:image|file) at `[^`]+`\./.test(content)) return content;
		return content.trim() ? `${content}\n\n${note}` : note;
	};

	const sendPromptSocket = async (_history, model, responseMessageId, _chatId) => {
		if (!$socket?.connected) {
			// One toast per send, not per model.
			toast.warning(SEND_WITHOUT_SOCKET_MESSAGE, { id: 'send-without-socket' });
		}
		if (_chatId && _chatId !== 'local') {
			const bound = holdHistory(_chatId, history);
			if (bound) history = bound;
		}
		const responseMessage = _history.messages[responseMessageId];
		const userMessage = _history.messages[responseMessage.parentId];

		let files = JSON.parse(JSON.stringify(chatFiles));
		files.push(
			...(userMessage?.files ?? []).filter(
				(item) =>
					['doc', 'file', 'collection'].includes(item.type) && !item.awaitingApproval
			),
			...(responseMessage?.files ?? []).filter((item) => ['web_search_results'].includes(item.type))
		);
		// Remove duplicates
		files = files.filter(
			(item, index, array) =>
				array.findIndex((i) => JSON.stringify(i) === JSON.stringify(item)) === index
		);

		scrollToBottom();
		eventTarget.dispatchEvent(
			new CustomEvent('chat:start', {
				detail: {
					id: responseMessageId
				}
			})
		);
		await tick();

		const stream = model?.info?.params?.stream_response ?? true;
		const persistedTurn = Boolean(_chatId && _chatId !== 'local' && !$temporaryChatEnabled);
		if (persistedTurn) {
			beginLive(_chatId, responseMessageId);
			holdPendingTurn(_chatId, [userMessage?.id, responseMessageId]);
		}
		const transcript = createMessagesList(_history, responseMessageId);
		const firstTurn = transcript.filter((message) => message.role === 'user').length <= 1;

		let messages = [
			// Keep UI <details type="tool_calls"> intact. The backend expands them
			// into native assistant tool_calls + role:tool messages. Do not run
			// processDetails() here — that rewrote tools as <tool_calls> XML and
			// taught the model a fake tool dialect on follow-up turns.
			...createMessagesList(_history, responseMessageId).map((message) => ({
				...message,
				content:
					typeof message.content === 'string'
						? removeDetails(message.content, ['reasoning', 'code_interpreter'])
						: message.content
			}))
		];

		messages = messages
			.map((message, idx, arr) => ({
				role: message.role,
				...(message.tool_calls ? { tool_calls: message.tool_calls } : {}),
				...(message.tool_call_id ? { tool_call_id: message.tool_call_id } : {}),
				...((message.files?.filter(
					(file) => file.type === 'image' && !file.awaitingApproval
				).length > 0 ?? false) &&
				message.role === 'user'
					? {
							content: [
								{
									type: 'text',
									text: withArtifactUploadNote(
										message?.merged?.content ?? message.content,
										message.files
									)
								},
								...message.files
									.filter((file) => file.type === 'image' && !file.awaitingApproval)
									.map((file) => ({
										type: 'image_url',
										image_url: {
											url: file.url
										}
									}))
							]
						}
					: {
							content: withArtifactUploadNote(
								message?.merged?.content ?? message.content,
								message.role === 'user' ? message.files : undefined
							)
						})
			}))
			.filter((message) => {
				if (message?.role === 'user' || message?.role === 'system') return true;
				if (message?.role === 'tool') return true;
				if (message?.tool_calls?.length) return true;
				const content = message?.content;
				if (typeof content === 'string') return !!content.trim();
				return Array.isArray(content) ? content.length > 0 : !!content;
			});

		const completionBody = {
				stream: stream,
				model: model.id,
				...(persistedTurn
					? {
							turn: {
								parent_id: userMessage?.parentId ?? null,
								expected_revision: revisionOf(_chatId),
								user_message: userMessage,
								assistant_message: {
									id: responseMessageId,
									parentId: userMessage?.id ?? null,
									childrenIds: [],
									role: 'assistant',
									content: '',
									done: false,
									model: model.id,
									modelName: model.name ?? model.id,
									modelIdx: responseMessage?.modelIdx ?? 0,
									timestamp: responseMessage?.timestamp
								}
							}
						}
					: { messages }),

				files: (files?.length ?? 0) > 0 ? files : undefined,
				tool_ids: selectedToolIds.length > 0 ? selectedToolIds : undefined,
				tool_servers: $toolServers,

				features: {
					image_generation:
						$config?.features?.enable_image_generation &&
						($user?.role === 'admin' || $user?.permissions?.features?.image_generation)
							? imageGenerationEnabled
							: false,
					code_interpreter:
						$config?.features?.enable_code_interpreter &&
						($user?.role === 'admin' || $user?.permissions?.features?.code_interpreter)
							? codeInterpreterEnabled
							: false,
					web_search:
						$config?.features?.enable_web_search &&
						($user?.role === 'admin' || $user?.permissions?.features?.web_search)
							? webSearchEnabled || ($settings?.webSearch ?? false) === 'always'
							: false,
					read_artifacts: readArtifactsEnabled,
					read_artifact_paths: readArtifactPaths,
					email: builtinFeatures.email !== false,
					scheduled_tasks: builtinFeatures.scheduled_tasks !== false,
					preferences: builtinFeatures.preferences !== false
				},
				variables: {
					...getPromptVariables(
						$user?.name,
						$settings?.userLocation
							? await getAndUpdateUserLocation(localStorage.token).catch((err) => {
									console.error(err);
									return undefined;
								})
							: undefined
					)
				},
				model_item: $models.find((m) => m.id === model.id),

				session_id: $socket?.id,
				chat_id: _chatId,
				id: responseMessageId,

				...(!$temporaryChatEnabled &&
				(selectedModels[0] === model.id || atSelectedModel !== undefined)
					? (() => {
							const untitled =
								($chatTitle || '').trim() === '' ||
								$chatTitle === 'New Chat' ||
								$chatTitle === $i18n.t('New Chat');
							const background_tasks = {
								...(untitled && ($settings?.title?.auto ?? true)
									? { title_generation: true }
									: {}),
								...(firstTurn ? { tags_generation: $settings?.autoTags ?? true } : {})
							};
							return Object.keys(background_tasks).length
								? { background_tasks }
								: {};
						})()
					: {}),

				...(stream && (model.info?.meta?.capabilities?.usage ?? false)
					? {
							stream_options: {
								include_usage: true
							}
						}
					: {})
		};
		const res = await generateOpenAIChatCompletion(
			localStorage.token,
			completionBody,
			`${WEBUI_BASE_URL}/api`
		).catch(async (error) => {
			if (isChatConflict(error) || isChatBusy(error)) {
				let retried = null;
				const recovered = await recoverSendConflict({
					refetch: () => refetchChat(localStorage.token, _chatId),
					retry: async () => {
						if (completionBody.turn) {
							// Another tab added to this conversation. Send this
							// message after the newest one instead of branching.
							const parentId = moveTurnToEnd(_chatId, completionBody.turn.user_message.id);
							completionBody.turn.parent_id = parentId;
							completionBody.turn.user_message = {
								...completionBody.turn.user_message,
								parentId
							};
							completionBody.turn.expected_revision = revisionOf(_chatId);
							if (get(chatId) === _chatId) history = history;
						}
						retried = await generateOpenAIChatCompletion(
							localStorage.token,
							completionBody,
							`${WEBUI_BASE_URL}/api`
						);
					}
				});
				if (recovered === 'retried') return retried;
			}
			const reason =
				writeErrorMessage(error) || formatGenerationRequestError(error);
			responseMessage.error = { content: reason };
			responseMessage.done = true;
			endLive(responseMessageId);
			toast.error(reason);
			if (get(chatId) === _chatId) {
				history.messages[responseMessageId] = responseMessage;
				history.currentId = responseMessageId;
			}
			return null;
		});

		if (res?.error) {
			await handleOpenAIError(res.error, responseMessage);
			return;
		}
		if (get(chatId) !== _chatId) return;

		if (res) {
			if (res.task_id) {
				if (stopRequested) {
					// User hit Stop before task_id arrived — cancel immediately.
					await stopTask(localStorage.token, res.task_id).catch(() => null);
					taskIds = null;
				} else if (taskIds) {
					taskIds.push(res.task_id);
				} else {
					taskIds = [res.task_id];
				}
			}
		}

		await tick();
		if (get(chatId) !== _chatId) return;
		if (autoScroll) {
			scrollToBottom();
		} else {
			newMessagesBelow = true;
		}
	};

	const handleOpenAIError = async (error, responseMessage) => {
		let errorMessage = '';
		let innerError;

		if (error) {
			innerError = error;
		}

		console.error(innerError);
		if (typeof innerError === 'string') {
			toast.error(innerError);
			errorMessage = innerError;
		} else if (innerError && 'detail' in innerError) {
			// FastAPI error
			toast.error(innerError.detail);
			errorMessage = innerError.detail;
		} else if (innerError && typeof innerError.content === 'string') {
			toast.error(innerError.content);
			errorMessage = innerError.content;
		} else if ('error' in innerError) {
			// OpenAI error
			if ('message' in innerError.error) {
				toast.error(innerError.error.message);
				errorMessage = innerError.error.message;
			} else {
				toast.error(innerError.error);
				errorMessage = innerError.error;
			}
		} else if ('message' in innerError) {
			// OpenAI error
			toast.error(innerError.message);
			errorMessage = innerError.message;
		}

		responseMessage.error = {
			content: isUsageLimitMessage(errorMessage)
				? errorMessage
				: $i18n.t(`Uh-oh! There was an issue with the response.`) + '\n' + errorMessage
		};
		responseMessage.done = true;
		endLive(responseMessage.id);
		taskIds = null;

		if (responseMessage.statusHistory) {
			responseMessage.statusHistory = responseMessage.statusHistory.filter(
				(status) => status.action !== 'knowledge_search'
			);
		}

		if (history?.messages?.[responseMessage.id]) {
			history.messages[responseMessage.id] = responseMessage;
		}
	};

	const markAssistantResponsesDone = (parentId: string | null | undefined) => {
		if (!parentId) {
			return;
		}
		const parent = history.messages[parentId];
		if (!parent?.childrenIds) {
			return;
		}
		for (const messageId of parent.childrenIds) {
			const message = history.messages[messageId];
			if (message?.role === 'assistant') {
				message.done = true;
				message.content = clearSpinningToolCalls(message.content ?? '');
				if (message.statusHistory?.length) {
					message.statusHistory = message.statusHistory.map((status) =>
						status?.done === false ? { ...status, done: true, hidden: true } : status
					);
				}
			}
		}
	};

	const stopResponse = async () => {
		// Optimistic UI: flip the stop button / spinners immediately.
		// The backend stop endpoint awaits task cancellation, which can stall
		// while the model is mid-think / mid-stream.
		stopRequested = true;
		const idsToStop = taskIds ? [...taskIds] : [];
		taskIds = null;
		const stoppingId = history.currentId;
		if (stoppingId) endLive(stoppingId);

		const responseMessage = history.messages[history.currentId];
		if (responseMessage?.role === 'assistant' && responseMessage.done !== true) {
			if (responseMessage.parentId) {
				markAssistantResponsesDone(responseMessage.parentId);
			} else {
				responseMessage.done = true;
				responseMessage.content = clearSpinningToolCalls(responseMessage.content ?? '');
				if (responseMessage.statusHistory?.length) {
					responseMessage.statusHistory = responseMessage.statusHistory.map((status) =>
						status?.done === false ? { ...status, done: true, hidden: true } : status
					);
				}
				history.messages[history.currentId] = responseMessage;
			}
			history = history;
		}

		if (autoScroll) {
			scrollToBottom();
		}

		await tick();

		if (responseMessage?.id) endLive(responseMessage.id);
		for (const taskId of idsToStop) {
			stopTask(localStorage.token, taskId).catch((error) => {
				toast.error(`${error}`);
			});
		}

	};

	// A reply still waiting on a long chat: stop it, compact up to the reply
	// before it, and ask again with the shorter prompt.
	const compactAndRetry = async (message) => {
		await stopResponse();
		const result = await compactCurrentChat(history.messages[message.parentId]?.parentId);
		if (result?.status === 'done') await regenerateResponse(message);
	};

	const submitMessage = async (parentId, prompt) => {
		let userPrompt = prompt;
		let userMessageId = uuidv4();

		let userMessage = {
			id: userMessageId,
			parentId: parentId,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			models: selectedModels
		};

		if (parentId !== null) {
			history.messages[parentId].childrenIds = [
				...history.messages[parentId].childrenIds,
				userMessageId
			];
		}

		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		await tick();

		if (autoScroll) {
			scrollToBottom();
		}

		await sendPrompt(history, userPrompt, userMessageId);
	};

	const regenerateResponse = async (message) => {
		console.log('regenerateResponse');

		if (history.currentId) {
			let userMessage = history.messages[message.parentId];
			let userPrompt = userMessage.content;

			if (autoScroll) {
				scrollToBottom();
			}

			if ((userMessage?.models ?? [...selectedModels]).length == 1) {
				// If user message has only one model selected, sendPrompt automatically selects it for regeneration
				await sendPrompt(history, userPrompt, userMessage.id);
			} else {
				// If there are multiple models selected, use the model of the response message for regeneration
				// e.g. many model chat
				await sendPrompt(history, userPrompt, userMessage.id, {
					modelId: message.model,
					modelIdx: message.modelIdx
				});
			}
		}
	};

	const kickToolRunner = (id) => {
		if (!id || id === 'local') return;
		if (!get(config)?.features?.enable_tool_runner) return;
		void startToolRunner(localStorage.token, id);
	};

	const continueResponse = async () => {
		console.log('continueResponse');
		const _chatId = JSON.parse(JSON.stringify($chatId));
		kickToolRunner(_chatId);

		if (history.currentId && history.messages[history.currentId].done == true) {
			const responseMessage = history.messages[history.currentId];
			responseMessage.done = false;
			await tick();

			const model = $models
				.filter((m) => m.id === (responseMessage?.selectedModelId ?? responseMessage.model))
				.at(0);

			if (model) {
				await sendPromptSocket(history, model, responseMessage.id, _chatId);
			}
		}
	};

	const mergeResponses = async (messageId, responses, _chatId) => {
		console.log('mergeResponses', messageId, responses);
		const message = history.messages[messageId];
		const mergedResponse = {
			status: true,
			content: ''
		};
		message.merged = mergedResponse;
		history.messages[messageId] = message;

		try {
			const [res, controller] = await generateMoACompletion(
				localStorage.token,
				message.model,
				history.messages[message.parentId].content,
				responses
			);

			if (res && res.ok && res.body) {
				const textStream = await createOpenAITextStream(res.body, $settings.splitLargeChunks);
				for await (const update of textStream) {
					const { value, done, sources, error, usage } = update;
					if (error || done) {
						break;
					}

					if (mergedResponse.content == '' && value == '\n') {
						continue;
					} else {
						mergedResponse.content += value;
						history.messages[messageId] = message;
					}

					if (autoScroll) {
						scrollToBottom();
					}
				}

				await saveChatHandler(_chatId, history, [messageId]);
			} else {
				console.error(res);
			}
		} catch (e) {
			console.error(e);
		}
	};

	const initChatHandler = async (history) => {
		let _chatId = $chatId;

		if (!$temporaryChatEnabled) {
			if (localStorage.artifactsPanel !== 'false') void openArtifactsPanel();
			// A chat started with another chat's artifacts already exists, empty;
			// its first turn is stored like any later one.
			if (!(_chatId && chat?.id === _chatId)) {
				chat = await createNewChat(
					localStorage.token,
					{
						id: _chatId,
						title: $i18n.t('New Chat'),
						models: selectedModels,
						params: params,
						history: history,
						messages: createMessagesList(history, history.currentId),
						tags: [],
						timestamp: Date.now()
					},
					get(activeOrganizationId),
					newChatWorkspace || null
				);

				_chatId = chat.id;
				putChat(chat, null);
				await chatId.set(_chatId);
				// Sends queued before the chat had an id are stored now.
				if (queuedSends.length > 0) writeQueuedSends(_chatId, queuedSends);
			}

			const createdAt = chat.updated_at ?? Math.floor(Date.now() / 1000);
			chats.update((list) => {
				const row = {
					id: chat.id,
					title: chat.title ?? chat.chat?.title,
					updated_at: createdAt,
					created_at: chat.created_at ?? createdAt,
					folder_id: chat.folder_id ?? null,
					visibility: chat.visibility,
					user_id: chat.user_id,
					pinned: !!chat.pinned,
					time_range: getTimeRange(createdAt)
				};
				const items = (list ?? []).filter((item) => item.id !== row.id);
				items.unshift(row);
				return items;
			});

			window.history.replaceState(history.state, '', `/c/${_chatId}`);
		} else {
			_chatId = 'local';
			await chatId.set('local');
		}
		await tick();

		return _chatId;
	};

	const saveChatHandler = async (_chatId, history, messageIds = []) => {
		if ($temporaryChatEnabled || $chatId !== _chatId || !messageIds?.length) return;
		const upsert = {};
		for (const id of messageIds) {
			if (id && history.messages?.[id]) upsert[id] = history.messages[id];
		}
		if (!Object.keys(upsert).length) return;
		try {
			const saved = await applyChatHistoryPatch(localStorage.token, _chatId, {
				upsert,
				expected_revision: revisionOf(_chatId)
			});
			if (saved) {
				chat = saved;
				putChat(saved, null);
			}
		} catch (error) {
			console.error(error);
			if (isChatConflict(error)) {
				const recovered = await recoverEditConflict({
					refetch: async () => {
						const document = await getChatById(localStorage.token, _chatId).catch(() => null);
						if (document && $chatId === _chatId) applyChatDocument(document);
					},
					reapply: async () => {
						const saved = await applyChatHistoryPatch(localStorage.token, _chatId, {
							upsert,
							expected_revision: revisionOf(_chatId)
						});
						if (saved) {
							chat = saved;
							putChat(saved, null);
						}
					}
				});
				if (recovered === 'reapplied') return;
				toast.error(writeErrorMessage(error) || CHAT_CONFLICT_MESSAGE);
				return;
			}
			const detail = typeof error?.detail === 'string' ? error.detail : '';
			toast.error(
				detail ? `${$i18n.t('Failed to save chat')}: ${detail}` : $i18n.t('Failed to save chat')
			);
		}
	};
</script>

<svelte:head>
	<title>
		{$chatTitle
			? `${$chatTitle.length > 30 ? `${$chatTitle.slice(0, 30)}...` : $chatTitle} | ${$WEBUI_NAME}`
			: `${$WEBUI_NAME}`}
	</title>
</svelte:head>

<audio id="audioElement" src="" style="display: none;" />

<EventConfirmDialog
	bind:show={showEventConfirmation}
	title={eventConfirmationTitle}
	message={eventConfirmationMessage}
	input={eventConfirmationInput}
	inputPlaceholder={eventConfirmationInputPlaceholder}
	inputValue={eventConfirmationInputValue}
	confirmLabel={eventConfirmationConfirmLabel || $i18n.t('Confirm')}
	choices={eventConfirmationChoices}
	on:confirm={(e) => answerEventPrompt(e.detail ? e.detail : true)}
	on:cancel={() => answerEventPrompt(false)}
/>

<div
	class="h-screen max-h-[100dvh] transition-width duration-200 ease-in-out {$showSidebar
		? '  md:max-w-[calc(100%-260px)]'
		: ' '} w-full max-w-full flex flex-col relative"
	id="chat-container"
>
	{#if !loading && ($settings?.backgroundImageUrl ?? null)}
		<div
			class="absolute {$showSidebar
				? 'md:max-w-[calc(100%-260px)] md:translate-x-[260px]'
				: ''} top-0 left-0 w-full h-full bg-cover bg-center bg-no-repeat"
			style="background-image: url({$settings.backgroundImageUrl})  "
		/>

		<div
			class="absolute top-0 left-0 w-full h-full bg-linear-to-t from-white to-white/85 dark:from-gray-900 dark:to-gray-900/90 z-0"
		/>
	{/if}

	<PaneGroup direction="horizontal" class="w-full h-full">
		<Pane
			id="chat-pane"
			bind:el={chatPaneEl}
			defaultSize={50}
			class="h-full flex relative max-w-full flex-col"
		>
			{#if loading}
				<div class="flex items-center justify-center h-full w-full">
					<div class="m-auto">
						<Spinner />
					</div>
				</div>
			{:else}
				<Navbar
					bind:this={navbarElement}
					chat={{
						id: $chatId,
						user_id: chat?.user_id,
						organization_id: chat?.organization_id,
						visibility: chat?.visibility,
						automation_id: chat?.automation_id,
						chat: {
							title: $chatTitle,
							models: selectedModels,
							params: params,
							history: history,
							timestamp: Date.now()
						}
					}}
					{history}
					title={$chatTitle}
					bind:selectedModels
					shareEnabled={!!history.currentId}
					onVisibilityChange={(visibility) => {
						if (chat) chat.visibility = visibility;
					}}
					{initNewChat}
					{compacting}
					onCompact={chatWritable ? compactCurrentChat : null}
				/>

				<div class="flex flex-col flex-auto z-10 w-full @container">
					{#if $settings?.landingPageMode === 'chat' || chatNotes.length > 0 || createMessagesList(history, history.currentId).length > 0}
						<div
							class=" pb-2.5 flex flex-col justify-between w-full flex-auto overflow-auto h-0 max-w-full z-10"
							id="messages-container"
							bind:this={messagesContainerElement}
							use:stickToEnd
							style="overflow-anchor: none"
							on:wheel|passive={leaveTailFromUser}
							on:touchmove|passive={leaveTailFromUser}
							on:load|capture={() => {
								if (!settleScroll || !messagesContainerElement) return;
								if (autoScroll) {
									pinScrollToEnd();
									return;
								}
								placeSavedScroll(messagesContainerElement);
							}}
							on:scroll={() => {
								if (
									holdingReadPosition ||
									pinningScroll ||
									!messagesContainerElement ||
									!scrollChatId
								)
									return;
								const element = messagesContainerElement;
								const atBottom = atPaneBottom(element);
								const previous = chatScrollFor(scrollChatId);
								if (tailHeld(element, previous)) {
									window.clearTimeout(scrollStopTimer);
									pinScrollToEnd();
									return;
								}
								if (settleScroll) {
									// Keep re-applying the saved line while images finish.
									// A real move off that line, or off the tail, is the reader.
									if (
										previous &&
										!previous.atBottom &&
										Math.abs(element.scrollTop - previous.top) < 8
									) {
										return;
									}
									if (previous?.atBottom && atBottom) return;
								}
								if (atBottom) joinTail(element);
								else markLeftTail(element);
								// Opening the sidebar resizes the pane and can emit scroll
								// without the reader moving. Keep the line they chose.
								if (
									previous &&
									!previous.atBottom &&
									Math.abs(element.scrollTop - previous.top) < 2
								) {
									return;
								}
								captureWhenScrollStops();
							}}
						>
							<!-- shrink-0: this box must grow with the transcript, or stickToEnd never hears it. -->
							<div class=" min-h-full w-full flex flex-col shrink-0">
								{#if chatNotes.length > 0}
									<!-- Below the navbar, which overlaps the top of this pane. -->
									<details
										class="mx-auto w-full max-w-[58rem] px-2.5 pt-12 shrink-0 text-xs text-body"
									>
										<summary
											class="cursor-pointer select-none rounded-lg border border-line px-2.5 py-1.5"
										>
											{$i18n.t('The chat was started with the following notes as context:')}
										</summary>
										<div
											class="mt-1 max-h-60 overflow-y-auto whitespace-pre-wrap break-words rounded-lg bg-gray-50 dark:bg-gray-900 px-2.5 py-2"
										>
											{chatNotes.join('\n\n')}
										</div>
									</details>
								{/if}
								<!-- A chat with notes and no messages opens as a chat, not the welcome screen. -->
								{#if messagesComponent && (chatNotes.length === 0 || Object.keys(history?.messages ?? {}).length > 0)}
									<svelte:component
										this={messagesComponent}
										chatId={$chatId}
										bind:history
										{paintKey}
										bind:autoScroll
										bind:prompt
										{selectedModels}
										{atSelectedModel}
										{sendPrompt}
										{showMessage}
										{submitMessage}
										{continueResponse}
										{regenerateResponse}
										{stopResponse}
										compactAndRetry={chatWritable ? compactAndRetry : null}
										{mergeResponses}
										{chatActionHandler}
										{addMessages}
										bottomPadding={files.length > 0}
										className={chatNotes.length > 0 ? 'h-full flex pt-2' : 'h-full flex pt-8'}
									/>
								{/if}
							</div>
						</div>

						<div class=" pb-4">
							{#if !chatWritable}
								<!-- In the composer's place, in its box. -->
								<div
									class="mx-auto w-full px-2.5 {($settings?.widescreenMode ?? null)
										? 'max-w-full'
										: 'max-w-[58rem]'}"
								>
									<div
										class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 rounded-3xl border border-line shadow-lg bg-white/90 dark:bg-gray-400/5 px-4 py-2.5 text-sm text-body"
									>
										<div class="min-w-0 flex-1 leading-snug">
											{$i18n.t('Owned by')}
											<span class="font-medium">{chatOwnerName || $i18n.t('a teammate')}</span>.
											{$i18n.t('Clone to continue.')}
										</div>
										<button
											class="btn-primary rounded-full shrink-0 flex items-center gap-1 px-3 py-1 text-sm disabled:opacity-70"
											disabled={cloning}
											aria-busy={cloning}
											on:click={async () => {
												cloning = true;
												try {
													const cloned = await cloneChatById(localStorage.token, $chatId).catch(
														(error) => {
															toast.error(`${error}`);
															return null;
														}
													);
													if (cloned) {
														await goto(`/c/${cloned.id}`);
													}
												} finally {
													cloning = false;
												}
											}}
										>
											{#if cloning}
												<Spinner className="size-3" />
											{/if}
											{$i18n.t('Clone to continue')}
										</button>
									</div>
								</div>
							{:else}
							<MessageInput
								{history}
								{taskIds}
								{compacting}
								{selectedModels}
								bind:files
								bind:prompt
								bind:autoScroll
								bind:newMessagesBelow
								bind:selectedToolIds
								bind:imageGenerationEnabled
								bind:codeInterpreterEnabled
								bind:readArtifactsEnabled
								bind:readArtifactPaths
								bind:builtinFeatures
								bind:webSearchEnabled
								bind:atSelectedModel
								toolServers={$toolServers}
								transparentBackground={$settings?.backgroundImageUrl ?? false}
								{stopResponse}
								{createMessagePair}
								onChange={(input) => {
									if (!$chatId) return;
									if (chatInputWorthSaving(input)) {
										localStorage.setItem(`chat-input-${$chatId}`, JSON.stringify(input));
									} else {
										localStorage.removeItem(`chat-input-${$chatId}`);
									}
								}}
								on:upload={async (e) => {
									const { type, data } = e.detail;

									if (type === 'google-drive') {
										await uploadGoogleDriveFile(data);
									}
								}}
								{queuedSends}
								onDeleteQueuedSend={deleteQueuedSend}
								onSendQueuedNow={sendQueuedNow}
								on:submit={async (e) => {
									if (e.detail || files.length > 0) {
										await tick();
										const userPrompt = ($settings?.richTextInput ?? true)
											? e.detail.replaceAll('\n\n', '\n')
											: e.detail;
										if (replyRunning) queueSend(userPrompt);
										else submitPrompt(userPrompt);
									}
								}}
							/>
							{/if}

							<div
								class="absolute bottom-1 text-xs text-muted text-center line-clamp-1 right-0 left-0"
							>
								<!-- {$i18n.t('LLMs can make mistakes. Verify important information.')} -->
							</div>
						</div>
					{:else}
						<div class="overflow-auto w-full h-full flex items-center">
							<Placeholder
								{history}
								{selectedModels}
								bind:workspaceId={newChatWorkspace}
								bind:files
								bind:prompt
								bind:autoScroll
								bind:selectedToolIds
								bind:imageGenerationEnabled
								bind:codeInterpreterEnabled
								bind:readArtifactsEnabled
								bind:builtinFeatures
								bind:webSearchEnabled
								bind:atSelectedModel
								transparentBackground={$settings?.backgroundImageUrl ?? false}
								toolServers={$toolServers}
								{stopResponse}
								{createMessagePair}
								on:submit={async (e) => {
									if (e.detail || files.length > 0) {
										await tick();
										submitPrompt(
											($settings?.richTextInput ?? true)
												? e.detail.replaceAll('\n\n', '\n')
												: e.detail
										);
									}
								}}
							/>
						</div>
					{/if}
				</div>
			{/if}
			</Pane>

			<ChatControls
				bind:this={controlPaneComponent}
				bind:files
				bind:pane={controlPane}
				chatId={$chatId}
				modelId={selectedModelIds?.at(0) ?? null}
				{submitPrompt}
				{stopResponse}
				{eventTarget}
			/>
		</PaneGroup>
</div>
