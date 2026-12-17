<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { onDestroy, getContext, createEventDispatcher } from 'svelte';
	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	import {
		chatId,
		showArtifacts,
		showControls,
		chatArtifactLists,
		artifactCopy,
		revealArtifact,
		zarrMapEnabled
	} from '$lib/stores';
	import {
		getArtifactContentUrl,
		getArtifactProvenance,
		getArtifactViewUrl,
		imageAccept,
		isHtmlArtifact,
		uploadChatArtifact
	} from '$lib/apis/artifacts';
	import { shouldLoadArtifactList } from '$lib/chat/artifactsList';
	import { ensureArtifacts, refreshArtifacts } from '$lib/chat/cache';
	import XMark from '../icons/XMark.svelte';
	import ArrowLeft from '../icons/ArrowLeft.svelte';
	import { isUnsupportedArchive } from '$lib/utils';
	import ArrowsPointingOut from '../icons/ArrowsPointingOut.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import ImagePreview from '../common/ImagePreview.svelte';
	import HtmlPreview from '../common/HtmlPreview.svelte';
	import HtmlArtifactFrame from '../common/HtmlArtifactFrame.svelte';
	import ArtifactBrowser from './ArtifactBrowser.svelte';
	import { crumbsKey, openedCrumbs } from './ArtifactTreeNode.svelte';
	import { goto } from '$app/navigation';
	import ArrowUpTray from '../icons/ArrowUpTray.svelte';
	import PencilSquare from '../icons/PencilSquare.svelte';
	import { newChatWithArtifacts } from '$lib/apis/chats';
	import Spinner from '../common/Spinner.svelte';
	import ProvenanceView from './ProvenanceView.svelte';
	import ZarrMap from './ZarrMap.svelte';

	// A share link's frozen files: browse and download only.
	export let readOnly = false;

	let files: any[] = [];
	let selectedImage: string | null = null;
	// A Zarr store open on the map in the top viewer.
	let zarrPath: string | null = null;
	let zarrFullscreen = false;
	// Full screen moves the map to <body>, above the chat's stacking context, without remounting it.
	const toBody = (node: HTMLElement, on: boolean) => {
		const [home, anchor] = [node.parentNode!, node.nextSibling];
		const update = (on: boolean) =>
			on ? document.body.appendChild(node) : home.insertBefore(node, anchor);
		update(on);
		return { update };
	};
	let previewUrl: string | null = null;
	let showImageModal = false;
	// HTML artifacts (Plotly figures) load straight from the view route in a
	// sandboxed frame, not as a blob.
	let previewHtmlUrl = '';
	let showHtmlModal = false;
	// Modification time of the open file, so a skill rewriting it reloads the
	// preview when the new file list arrives.
	let previewModified: number | null = null;

	const fileModified = (path: string | null) =>
		(files.find((file) => file?.path === path)?.modified as number | undefined) ?? null;

	const htmlPreviewUrl = (path: string, modified: number | null) =>
		modified ? `${getArtifactViewUrl($chatId, path)}?v=${modified}` : getArtifactViewUrl($chatId, path);
	let modalAlt = '';

	// Set by Chat.svelte while this chat's files are copied in from another chat.
	$: copyState = $artifactCopy?.chatId === $chatId ? $artifactCopy.state : null;
	let startingChat = false;
	const startChatWithArtifacts = async () => {
		startingChat = true;
		try {
			const created = await newChatWithArtifacts(localStorage.token, $chatId);
			await goto(`/c/${created.id}`);
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			startingChat = false;
		}
	};
	let uploading = false;
	let fileInput: HTMLInputElement;
	let loadingFiles = false;
	let loadQueued = false;
	let loadedArtifactKey = '';

	const revokePreview = () => {
		if (previewUrl) {
			URL.revokeObjectURL(previewUrl);
			previewUrl = null;
		}
	};

	// The current image stays up until the new one has loaded, so switching does not flash.
	const loadPreview = async (path: string) => {
		const res = await fetch(getArtifactContentUrl($chatId, path, true), {
			headers: { authorization: `Bearer ${localStorage.token}`, accept: await imageAccept() }
		});
		if (path !== selectedImage) return null; // another file was opened meanwhile
		if (!res.ok) {
			revokePreview();
			toast.error($i18n.t('Could not load preview'));
			return null;
		}
		const blob = await res.blob();
		if (path !== selectedImage) return null;
		revokePreview();
		previewUrl = URL.createObjectURL(blob);
		return previewUrl;
	};

	// Opening a file while full screen keeps it full screen.
	const openImage = async (path: string) => {
		closeProvenance();
		selectedImage = path;
		modalAlt = path;
		previewModified = fileModified(path);
		zarrPath =
			$zarrMapEnabled && files.find((file) => file?.path === path)?.kind === 'zarr' ? path : null;
		if (zarrPath) {
			revokePreview();
			previewHtmlUrl = '';
			showImageModal = showHtmlModal = false;
			return;
		}
		if (isHtmlArtifact(path)) {
			revokePreview();
			previewHtmlUrl = htmlPreviewUrl(path, previewModified);
			showHtmlModal ||= showImageModal;
			showImageModal = false;
			return;
		}
		const url = await loadPreview(path);
		if (path !== selectedImage) return;
		previewHtmlUrl = '';
		showImageModal ||= showHtmlModal;
		showHtmlModal = false;
		if (!url) showImageModal = false;
	};

	// Left / right step through the open file's folder of images and plots, in list order.
	const stepPreview = async (event: KeyboardEvent) => {
		if (zarrFullscreen && event.key === 'Escape') zarrFullscreen = false;
		const current = selectedImage;
		if (!current || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight')) return;
		if ((event.target as HTMLElement)?.closest?.('input, textarea, [contenteditable]')) return;
		const dir = (path: string) => path.slice(0, path.lastIndexOf('/') + 1);
		const media = files
			.filter(
				(file) =>
					(file?.kind === 'image' || file?.kind === 'html') && dir(file.path) === dir(current)
			)
			.sort((a, b) => a.path.localeCompare(b.path));
		const i = media.findIndex((file) => file.path === current);
		const next = media[i + (event.key === 'ArrowRight' ? 1 : -1)];
		if (!next) return;
		event.preventDefault();
		openImage(next.path);
	};

	const clearPreview = () => {
		selectedImage = null;
		zarrPath = null;
		zarrFullscreen = false;
		modalAlt = '';
		showImageModal = false;
		showHtmlModal = false;
		previewHtmlUrl = '';
		previewModified = null;
		revokePreview();
	};

	const expandPreview = () => {
		if (provenancePath) {
			provenanceFullscreen = true;
		} else if (zarrPath) {
			zarrFullscreen = true;
		} else if (previewHtmlUrl) {
			showHtmlModal = true;
		} else if (previewUrl) {
			showImageModal = true;
		}
	};

	// The open file and its provenance belong to one chat: close them when the chat changes.
	$: $chatId, clearPreview(), closeProvenance();

	$: if ($revealArtifact) {
		openImage($revealArtifact);
		revealArtifact.set(null);
	}

	$: previewTitle = selectedImage || modalAlt || '';

	// Provenance opened from a file's stamp or crumbs takes the top viewer until it is
	// closed or a file is opened; a rewritten file loads it again.
	let provenancePath: string | null = null;
	let provenance: any[] | null = null;
	let provenanceModified: number | null = null;
	let provenanceFullscreen = false;
	let provenanceMode: 'graph' | 'text' = 'graph';

	const openProvenance = async (path: string) => {
		const modified = fileModified(path);
		if (path === provenancePath && modified === provenanceModified && provenance) return;
		provenancePath = path;
		provenanceModified = modified;
		provenance = null;
		try {
			const res = await getArtifactProvenance(localStorage.token, $chatId, path);
			const branches = res?.branches;
			if (path !== provenancePath) return;
			if (branches?.length) {
				provenance = branches;
				if (Array.isArray(res?.crumbs) && res.crumbs.length)
					openedCrumbs.update((all) => ({ ...all, [crumbsKey($chatId, path, modified)]: res.crumbs }));
			} else {
				closeProvenance();
				toast.info($i18n.t('No provenance recorded for this file.'));
			}
		} catch (e) {
			console.error(e);
			if (path !== provenancePath) return;
			closeProvenance();
			toast.error($i18n.t('Could not load provenance.'));
		}
	};

	const closeProvenance = () => {
		provenancePath = null;
		provenance = null;
		provenanceModified = null;
		provenanceFullscreen = false;
	};

	$: if (provenancePath && files) {
		const modified = fileModified(provenancePath);
		if (modified && provenanceModified && modified !== provenanceModified)
			openProvenance(provenancePath);
	}

	// The open file was rewritten (new list from chat:artifacts): reload it.
	$: if (selectedImage && files) {
		const modified = fileModified(selectedImage);
		if (modified && previewModified === null) {
			previewModified = modified;
		} else if (modified && modified !== previewModified) {
			previewModified = modified;
			if (isHtmlArtifact(selectedImage)) {
				previewHtmlUrl = htmlPreviewUrl(selectedImage, modified);
			} else if (!zarrPath) {
				loadPreview(selectedImage);
			}
		}
	}
	$: hasPreview = !!previewUrl || !!previewHtmlUrl || !!provenancePath || !!zarrPath;

	// Shared by the preview and file list header bars. mt-2 min-h-9 centres a bar on the chat
	// navbar's 36px buttons, which start 8px down.
	const bar = 'flex items-center justify-between gap-2 px-3 mt-2 min-h-9 shrink-0';
	const barTitle = 'text-sm font-medium break-words min-w-0';
	const barActions = 'flex items-center gap-3 shrink-0 whitespace-nowrap';
	const barButton =
		'flex items-center gap-1.5 text-sm text-muted hover:text-gray-700 dark:hover:text-gray-300 disabled:opacity-50';

	const closePanel = () => {
		showArtifacts.set(false);
		showControls.set(false);
		dispatch('close');
	};

	const loadFiles = async () => {
		if (!$chatId || $chatId === 'local') {
			files = [];
			return;
		}
		if (loadingFiles) {
			loadQueued = true;
			return;
		}
		loadingFiles = true;
		try {
			const id = $chatId;
			const listed = await refreshArtifacts(localStorage.token, id);
			// The user may have switched chats while this was in flight.
			if (id === $chatId) files = Array.isArray(listed) ? listed : [];
		} catch (e) {
			files = [];
			loadedArtifactKey = '';
			console.error(e);
		} finally {
			loadingFiles = false;
			if (loadQueued) {
				loadQueued = false;
				await loadFiles();
			}
		}
	};

	const onUpload = async (e: Event) => {
		const input = e.currentTarget as HTMLInputElement;
		const file = input.files?.[0];
		if (!file) return;
		if (isUnsupportedArchive(file.name)) {
			toast.error(
				$i18n.t('{{name}} is an archive the agent cannot open. Unzip it and upload the files inside.', {
					name: file.name
				})
			);
			input.value = '';
			return;
		}
		if (!$chatId || $chatId === 'local') {
			toast.error($i18n.t('Save the chat before uploading artifacts.'));
			input.value = '';
			return;
		}
		uploading = true;
		try {
			await uploadChatArtifact(localStorage.token, $chatId, file.name, file);
			await loadFiles();
			toast.success($i18n.t('Uploaded {{NAME}}', { NAME: file.name }));
			if (/\.(png|jpe?g|gif|webp)$/i.test(file.name)) {
				await openImage(file.name);
			}
		} catch (err) {
			console.error(err);
			toast.error(`${err?.detail ?? err ?? 'Upload failed'}`);
		} finally {
			uploading = false;
			input.value = '';
		}
	};

	// A cached file list paints with the transcript. Fetch only when this chat
	// has no list yet. Later changes arrive on chat:artifacts, or from an upload.
	$: {
		if ($showArtifacts && $chatId && $chatId !== 'local') {
			const listed = $chatArtifactLists[$chatId];
			if (Array.isArray(listed)) {
				files = listed;
				loadedArtifactKey = $chatId;
			} else if (shouldLoadArtifactList(listed) && loadedArtifactKey !== $chatId) {
				loadedArtifactKey = $chatId;
				// Drop the previous chat's list so it doesn't show while this one loads.
				files = [];
				loadFiles();
			}
		} else {
			if (!$chatId || $chatId === 'local') files = [];
			loadedArtifactKey = '';
		}
	}

	onDestroy(() => {
		revokePreview();
	});
</script>

<svelte:window on:keydown={stepPreview} />

<!-- The panel shows the smaller copy; full screen shows and downloads the original. -->
<ImagePreview
	bind:show={showImageModal}
	src={selectedImage && $chatId
		? `${getArtifactContentUrl($chatId, selectedImage)}&v=${previewModified ?? ''}`
		: ''}
	placeholder={previewUrl || ''}
	alt={modalAlt}
/>

<HtmlPreview
	bind:show={showHtmlModal}
	src={previewHtmlUrl}
	downloadUrl={selectedImage && $chatId ? getArtifactContentUrl($chatId, selectedImage) : ''}
	title={modalAlt}
/>

<div class="w-full h-full max-h-full relative flex flex-col bg-surface min-h-0 overflow-hidden" data-tour="artifacts">
	{#if hasPreview}
		<div
			class="flex flex-col min-h-0 shrink-0 h-1/2 border-b border-line"
		>
			<div class={bar}>
				<div class={barTitle}>
					{provenancePath ? `${$i18n.t('Provenance')}: ${provenancePath}` : previewTitle}
				</div>
				<div class={barActions}>
					<Tooltip content={$i18n.t('Open in full screen')} placement="bottom">
						<button
							type="button"
							class={barButton}
							on:click={expandPreview}
							aria-label={$i18n.t('Expand image')}
						>
							<ArrowsPointingOut className="size-4" strokeWidth="2" />
						</button>
					</Tooltip>
					<Tooltip content={$i18n.t('Back')} placement="bottom">
						<button
							type="button"
							class={barButton}
							on:click={() => (provenancePath ? closeProvenance() : clearPreview())}
							aria-label={$i18n.t('Back')}
						>
							<ArrowLeft className="size-4" strokeWidth="2" />
						</button>
					</Tooltip>
				</div>
			</div>
			{#if provenancePath}
				<div class="flex-1 min-h-0 w-full px-3 pb-2">
					{#if provenance}
						<ProvenanceView
							branches={provenance}
							fileName={provenancePath.split('/').pop() ?? ''}
							title={provenancePath}
							fill
							fullscreenButton={false}
							bind:mode={provenanceMode}
							bind:fullscreen={provenanceFullscreen}
						/>
					{:else}
						<div class="flex items-center gap-1.5 text-xs text-subtle">
							{$i18n.t('Loading provenance')}
							<Spinner className="size-3" />
						</div>
					{/if}
				</div>
			{:else if zarrPath && $chatId}
				<div
					use:toBody={zarrFullscreen}
					class={zarrFullscreen
						? 'fixed inset-0 z-[9999] flex flex-col bg-page text-strong px-4 pb-4'
						: 'flex-1 min-h-0 w-full flex flex-col px-2 pb-2'}
				>
					{#if zarrFullscreen}
						<div class="flex items-center justify-between gap-2 h-12 shrink-0">
							<div class="text-sm body truncate min-w-0">{zarrPath}</div>
							<button
								type="button"
								class="p-1 rounded-md muted hover:text-gray-800 dark:hover:text-gray-200 hover:bg-tint"
								aria-label={$i18n.t('Close')}
								on:click={() => (zarrFullscreen = false)}
							>
								<XMark className="size-4" />
							</button>
						</div>
					{/if}
					<div class="flex-1 min-h-0">
						{#key `${zarrPath}:${previewModified}`}
							<ZarrMap chatId={$chatId} path={zarrPath} />
						{/key}
					</div>
				</div>
			{:else if previewHtmlUrl}
				<div
					class="flex-1 min-h-0 w-full overflow-hidden px-3 pb-2"
				>
					<div
						class="h-full w-full overflow-hidden rounded border border-line"
					>
						<HtmlArtifactFrame
							src={previewHtmlUrl}
							title={previewTitle}
							fit="contain"
							lazy={false}
						/>
					</div>
				</div>
			{:else}
				<button
					type="button"
					class="flex-1 min-h-0 w-full flex items-center justify-center overflow-hidden px-3 pb-2 cursor-zoom-in"
					on:click={(e) => {
						if (e.detail) e.currentTarget.blur();
						expandPreview();
					}}
				>
					<img
						class="max-w-full max-h-full object-contain rounded border border-line bg-page"
						src={previewUrl}
						alt={previewTitle || 'preview'}
					/>
				</button>
			{/if}
		</div>
	{/if}

	<div class="flex flex-col min-h-0 flex-1 overflow-hidden @container">
		<div class={bar}>
			<div class={barTitle}>{$i18n.t('Artifacts')}</div>
			<!-- The full row measures about 392px; narrower than 400px, the new-chat button drops its label. -->
			<div class={barActions}>
				{#if !readOnly && !copyState && files.length > 0 && $chatId && $chatId !== 'local'}
					<Tooltip content={$i18n.t('Start a new chat with a copy of these artifacts')} placement="bottom">
						<button
							type="button"
							class={barButton}
							disabled={startingChat}
							on:click={startChatWithArtifacts}
							aria-label={$i18n.t('New chat with these artifacts')}
						>
							<PencilSquare className="size-4" strokeWidth="2" />
							<span class="hidden @min-[400px]:inline">{$i18n.t('New chat with these artifacts')}</span>
						</button>
					</Tooltip>
				{/if}
				{#if !readOnly && copyState !== 'copying'}
					<Tooltip
						placement="bottom"
						content={uploading
							? $i18n.t('Uploading...')
							: $i18n.t("Upload a file to this chat's artifacts")}
					>
						<button
							type="button"
							class={barButton}
							disabled={uploading || !$chatId || $chatId === 'local'}
							on:click={() => fileInput?.click()}
						>
							<ArrowUpTray className="size-4" strokeWidth="2" />
							{uploading ? $i18n.t('Uploading...') : $i18n.t('Upload')}
						</button>
					</Tooltip>
					<input
						bind:this={fileInput}
						type="file"
						class="hidden"
						on:change={onUpload}
					/>
				{/if}
				<Tooltip content={$i18n.t('Close artifacts')} placement="bottom">
					<button
						type="button"
						class={barButton}
						on:click={closePanel}
						aria-label={$i18n.t('Close artifacts')}
					>
						<XMark className="size-4" />
					</button>
				</Tooltip>
			</div>
		</div>

		<div class="flex flex-col gap-2 flex-1 min-h-0 overflow-y-auto overscroll-contain px-3 pb-3">
			{#if copyState === 'copying'}
				<div class="flex items-center gap-2 text-xs text-muted" role="status">
					<Spinner className="size-3.5" />
					{$i18n.t('Artifact copy in progress...')}
				</div>
			{:else if copyState === 'failed'}
				<div class="text-xs text-red-600 dark:text-red-400" role="alert">
					{$i18n.t('Artifact copy failed, please try again')}
				</div>
			{/if}
			{#if copyState !== 'copying'}
				<ArtifactBrowser
					{files}
					{selectedImage}
					loading={loadingFiles && !Array.isArray($chatArtifactLists[$chatId])}
					on:openImage={(e) => openImage(e.detail.path)}
					on:openProvenance={(e) => openProvenance(e.detail.path)}
				/>
			{/if}
		</div>
	</div>
</div>
