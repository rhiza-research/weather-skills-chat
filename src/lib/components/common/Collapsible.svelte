<script lang="ts" context="module">
	import type { ComponentType } from 'svelte';

	// Tool-call extras load when first shown; shared, so later tool calls render them inside
	// their opening slide.
	const loaded: Record<string, ComponentType> = {};
	const parts = {
		ToolCallDetails: () => import('./ToolCallDetails.svelte'),
		HtmlArtifactInline: () => import('./HtmlArtifactInline.svelte'),
		ProvenanceView: () => import('../chat/ProvenanceView.svelte')
	};
</script>

<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';

	import { getContext, createEventDispatcher, onDestroy } from 'svelte';
	const i18n = getContext('i18n');

	import dayjs from '$lib/dayjs';
	import duration from 'dayjs/plugin/duration';
	import relativeTime from 'dayjs/plugin/relativeTime';
	import { decodeEntities } from '$lib/utils/entities';

	dayjs.extend(duration);
	dayjs.extend(relativeTime);

	const formatToolElapsed = (seconds: number) => {
		if (!Number.isFinite(seconds) || seconds < 0) return '';
		const whole = Math.floor(seconds);
		if (whole < 60) return `${whole}s`;
		const minutes = Math.floor(whole / 60);
		const rem = whole % 60;
		return rem ? `${minutes}m ${rem}s` : `${minutes}m`;
	};

	const dispatch = createEventDispatcher();

	import { slide } from 'svelte/transition';
	import { quintOut } from 'svelte/easing';

	import ChevronUp from '../icons/ChevronUp.svelte';
	import ChevronDown from '../icons/ChevronDown.svelte';
	import Spinner from './Spinner.svelte';
	import Image from './Image.svelte';
	import { toolArgRows, toolCallHead } from '$lib/chat/toolArgs';
	import { whenAppIdle } from '$lib/utils/idle';
	import {
		getArtifactContentUrl,
		getArtifactProvenance,
		getArtifactViewUrl,
		imageAccept,
		isHtmlArtifact
	} from '$lib/apis/artifacts';
	import { chatArtifactLists, chatId } from '$lib/stores';

	export let open = false;

	export let className = '';
	export let buttonClassName =
		'w-fit text-muted hover:text-gray-700 dark:hover:text-gray-300 transition';

	export let id = '';
	export let title = null;
	export let attributes = null;

	export let chevron = false;
	export let grow = false;

	export let disabled = false;
	export let hide = false;
	export let showResultMedia = true;
	export let showTitle = true;

	const collapsibleId = uuidv4();

	// Keep user-expanded state across parent re-renders (e.g. streaming content updates).
	let userControlled = false;
	let localOpen = open;
	$: if (!userControlled) {
		localOpen = open;
	}
	$: dispatch('change', localOpen);

	const toggleOpen = () => {
		if (disabled) return;
		userControlled = true;
		localOpen = !localOpen;
		open = localOpen;
	};

	function unwrapJSON(value: any): any {
		if (typeof value !== 'string') {
			return value;
		}
		const trimmed = value.trim();
		if (!trimmed) {
			return value;
		}
		try {
			return unwrapJSON(JSON.parse(trimmed));
		} catch (e) {
			return value;
		}
	}

	function toolCallDisplay(name: string, argsRaw: string): string {
		const toolName = name || 'tool';
		const args = unwrapJSON(argsRaw);
		if (args && typeof args === 'object' && !Array.isArray(args)) {
			const display = args.display;
			if (typeof display === 'string' && display.trim()) {
				return display.trim();
			}
		}
		return toolName;
	}

	function parseLegacySkillOutput(text: string) {
		const sections: { stdout?: string; stderr?: string; meta: string[] } = { meta: [] };
		const lines = text.split(/\r?\n/);
		let mode: 'meta' | 'stdout' | 'stderr' = 'meta';
		const buckets = { stdout: [] as string[], stderr: [] as string[] };

		for (const line of lines) {
			if (/^stdout:\s*$/i.test(line)) {
				mode = 'stdout';
				continue;
			}
			if (/^stderr:\s*$/i.test(line)) {
				mode = 'stderr';
				continue;
			}
			if (mode === 'stdout') {
				buckets.stdout.push(line);
			} else if (mode === 'stderr') {
				buckets.stderr.push(line);
			} else if (line.trim()) {
				sections.meta.push(line);
			}
		}

		const stdout = buckets.stdout.join('\n').trim();
		const stderr = buckets.stderr.join('\n').trim();
		if (!stdout && !stderr) {
			return null;
		}

		const meta: Record<string, any> = {};
		for (const line of sections.meta) {
			const match = line.match(/^([a-zA-Z_]+)=(.*)$/);
			if (match) {
				meta[match[1]] = match[2];
			}
		}

		return {
			exit_code: meta.exit_code !== undefined ? Number(meta.exit_code) : undefined,
			script: meta.script,
			cwd: meta.cwd,
			stdout,
			stderr
		};
	}

	function parseToolResult(raw: string) {
		const parsed = unwrapJSON(raw);
		if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
			const hasStreams =
				'stdout' in parsed || 'stderr' in parsed || 'exit_code' in parsed || 'ok' in parsed;
			if (hasStreams) {
				return {
					kind: 'structured' as const,
					exit_code: parsed.exit_code,
					ok: parsed.ok,
					script: parsed.script,
					cwd: parsed.cwd,
					stdout: typeof parsed.stdout === 'string' ? parsed.stdout : '',
					stderr: typeof parsed.stderr === 'string' ? parsed.stderr : '',
					extra: parsed
				};
			}
		}

		if (typeof parsed === 'string') {
			const legacy = parseLegacySkillOutput(parsed);
			if (legacy) {
				return {
					kind: 'structured' as const,
					exit_code: legacy.exit_code,
					ok: legacy.exit_code === 0,
					script: legacy.script,
					cwd: legacy.cwd,
					stdout: legacy.stdout || '',
					stderr: legacy.stderr || '',
					extra: null
				};
			}
			return { kind: 'text' as const, text: parsed };
		}

		if (parsed === null || parsed === undefined || parsed === '') {
			return { kind: 'empty' as const };
		}

		return {
			kind: 'json' as const,
			text: typeof parsed === 'string' ? parsed : JSON.stringify(parsed, null, 2)
		};
	}

	function extractExecuteCodeSource(name: string, argsRaw: string): string | null {
		if (name !== 'execute_code') {
			return null;
		}
		const args = unwrapJSON(argsRaw);
		if (args && typeof args === 'object' && typeof args.code === 'string') {
			return args.code;
		}
		return null;
	}

	$: toolArgsRaw = attributes?.type === 'tool_calls' ? decodeEntities(attributes?.arguments ?? '') : '';
	$: toolCallLabel =
		attributes?.type === 'tool_calls'
			? toolCallDisplay(attributes?.name ?? '', toolArgsRaw)
			: '';
	$: toolLabelIsCustom =
		attributes?.type === 'tool_calls' &&
		toolCallLabel !== (attributes?.name || 'tool');
	$: toolArgsParsed = attributes?.type === 'tool_calls' ? unwrapJSON(toolArgsRaw) : null;
	$: toolCallArgs = attributes?.type === 'tool_calls' ? toolArgRows(toolArgsParsed) : [];
	$: toolCallHeadLine =
		attributes?.type === 'tool_calls' ? toolCallHead(attributes?.name ?? '', toolArgsParsed) : '';
	$: executeCodeSource =
		attributes?.type === 'tool_calls'
			? extractExecuteCodeSource(attributes?.name ?? '', toolArgsRaw)
			: null;
	$: toolResultRaw = attributes?.type === 'tool_calls' ? decodeEntities(attributes?.result ?? '') : '';
	$: toolResult = attributes?.type === 'tool_calls' ? parseToolResult(toolResultRaw) : null;
	$: toolFailed =
		toolResult?.kind === 'structured' &&
		((toolResult.exit_code !== undefined &&
			toolResult.exit_code !== null &&
			toolResult.exit_code !== 0) ||
			toolResult.ok === false);
	$: toolFiles =
		attributes?.type === 'tool_calls' ? unwrapJSON(decodeEntities(attributes?.files ?? '')) : null;

	$: displayImagePath = (() => {
		if (attributes?.type !== 'tool_calls' || attributes?.name !== 'display_image') {
			return null;
		}
		const args = unwrapJSON(toolArgsRaw);
		if (args && typeof args === 'object' && !Array.isArray(args)) {
			const path = typeof args.path === 'string' ? args.path.trim() : '';
			return path || null;
		}
		return null;
	})();

	// display_image on an .html page shows it in a sandboxed frame. The tool's
	// note starts with "Showing" once the file is there.
	$: displayHtmlPath =
		displayImagePath && isHtmlArtifact(displayImagePath) ? displayImagePath : null;
	$: displayHtmlShown =
		Boolean(displayHtmlPath) &&
		String(unwrapJSON(toolResultRaw) ?? '')
			.trim()
			.startsWith('Showing');

	let displayImageSrc = '';
	let displayImageLoadedKey = '';

	async function loadDisplayImageOnce(cid: string, path: string, requestKey: string) {
		const delays = [0, 400, 800, 1600];
		for (const delay of delays) {
			if (delay) {
				await new Promise((resolve) => setTimeout(resolve, delay));
			}
			if (requestKey !== displayImageLoadedKey) return;
			try {
				const res = await fetch(getArtifactContentUrl(cid, path, true), {
					headers: { authorization: `Bearer ${localStorage.token}`, accept: await imageAccept() }
				});
				if (!res.ok) continue;
				const type = (res.headers.get('content-type') || '').split(';')[0].trim();
				if (!type.startsWith('image/')) continue;
				const blob = await res.blob();
				if (blob.size < 24) continue;
				if (requestKey !== displayImageLoadedKey) return;
				if (displayImageSrc.startsWith('blob:')) {
					URL.revokeObjectURL(displayImageSrc);
				}
				displayImageSrc = URL.createObjectURL(blob);
				return;
			} catch (err) {
				console.error('display_image load failed', err);
			}
		}
	}

	function startDisplayImageLoad(requestKey: string) {
		if (!requestKey || requestKey === displayImageLoadedKey) return;
		displayImageLoadedKey = requestKey;
		const sep = requestKey.indexOf('::');
		loadDisplayImageOnce(requestKey.slice(0, sep), requestKey.slice(sep + 2), requestKey);
	}

	// Start loading once the image nears the viewport, like a lazy <img>.
	function whenNearViewport(node: HTMLElement, requestKey: string) {
		let key = requestKey;
		const observer = new IntersectionObserver(
			(entries) => {
				if (!entries.some((entry) => entry.isIntersecting)) return;
				observer.disconnect();
				startDisplayImageLoad(key);
			},
			{ rootMargin: '300px' }
		);
		observer.observe(node);
		return {
			update(nextKey: string) {
				if (nextKey === key) return;
				key = nextKey;
				observer.disconnect();
				observer.observe(node);
			},
			destroy() {
				observer.disconnect();
			}
		};
	}

	function clearDisplayImage() {
		if (displayImageSrc.startsWith('blob:')) {
			URL.revokeObjectURL(displayImageSrc);
		}
		displayImageSrc = '';
		displayImageLoadedKey = '';
	}

	// The transcript remounts for each chat, so the first chat a card sees is its own.
	// $chatId switches before the old chat's cards unmount; they must not load from the new one.
	let cardChatId = '';
	$: if (!cardChatId && $chatId) cardChatId = $chatId;
	$: onCardChat = Boolean(cardChatId) && $chatId === cardChatId;
	let displayImageFile: any = null;
	$: displayImageFile =
		cardChatId && displayImagePath
			? $chatArtifactLists[cardChatId]?.find((entry) => entry.path === displayImagePath)
			: null;
	// The image's own size, capped to the chat's width, like Image's box.
	$: displayBox = displayImageFile?.width
		? [displayImageFile.width, displayImageFile.height]
		: [600, 400];

	$: displayImageRequestKey =
		showResultMedia &&
		displayImagePath &&
		!displayHtmlPath &&
		onCardChat &&
		attributes?.done === 'true'
			? `${cardChatId}::${displayImagePath}`
			: '';

	$: if (
		displayImageRequestKey !== displayImageLoadedKey &&
		(displayImageSrc || !displayImageRequestKey)
	) {
		clearDisplayImage();
	}

	// The shown image's crumbs load with the card, before the image itself, so the tour can
	// point at them; its full lineage, which can run to megabytes, only when the row is opened.
	let displayProvenance: Array<any> = [];
	let displayProvenanceCrumbs: string[] = [];
	let displayProvenanceOpen = false;
	let displayProvenanceKey = '';
	let displayProvenanceLoading = false;
	$: displayProvenanceWant =
		cardChatId && displayImagePath && (displayImageRequestKey || displayHtmlShown)
			? `${cardChatId}::${displayImagePath}`
			: '';
	$: if (displayProvenanceWant !== displayProvenanceKey) {
		displayProvenanceKey = displayProvenanceWant;
		displayProvenance = [];
		displayProvenanceCrumbs = [];
		displayProvenanceOpen = false;
		if (displayProvenanceWant) {
			const key = displayProvenanceWant;
			getArtifactProvenance(localStorage.token, cardChatId, displayImagePath, true)
				.then((res) => {
					if (key === displayProvenanceKey) displayProvenanceCrumbs = res?.crumbs ?? [];
				})
				.catch(() => {});
		}
	}

	const toggleDisplayProvenance = () => {
		displayProvenanceOpen = !displayProvenanceOpen;
		if (!displayProvenanceOpen || displayProvenance.length || displayProvenanceLoading) return;
		const key = displayProvenanceKey;
		displayProvenanceLoading = true;
		getArtifactProvenance(localStorage.token, cardChatId, displayImagePath)
			.then((res) => {
				if (key === displayProvenanceKey) displayProvenance = res?.branches ?? [];
			})
			.catch(() => {})
			.finally(() => (displayProvenanceLoading = false));
	};

	const secretNamesFromValue = (value: any): string[] => {
		if (!Array.isArray(value)) return [];
		const names: string[] = [];
		const seen = new Set<string>();
		for (const item of value) {
			const name = typeof item === 'string' ? item.trim() : '';
			if (!name || seen.has(name)) continue;
			seen.add(name);
			names.push(name);
		}
		return names;
	};

	$: toolSecretNames = (() => {
		if (attributes?.type !== 'tool_calls') return [] as string[];
		const fromResult =
			toolResult?.kind === 'structured'
				? secretNamesFromValue(toolResult.extra?.env_secrets)
				: [];
		if (fromResult.length) return fromResult;
		const args = unwrapJSON(toolArgsRaw);
		if (args && typeof args === 'object' && !Array.isArray(args)) {
			return secretNamesFromValue(args.env_secrets);
		}
		return [] as string[];
	})();

	let toolNowMs = Date.now();
	let toolElapsedTimer: ReturnType<typeof setInterval> | null = null;
	/** Freeze the first started_at we see so stream rewrites can't reset the live clock. */
	let lockedToolStartedAt: number | null = null;

	$: if (attributes?.type === 'tool_calls') {
		if (attributes?.done === 'true') {
			lockedToolStartedAt = null;
		} else if (
			lockedToolStartedAt === null &&
			attributes?.started_at != null &&
			attributes?.started_at !== ''
		) {
			const started = Number(attributes.started_at);
			if (Number.isFinite(started)) {
				lockedToolStartedAt = started;
			}
		}
	} else {
		lockedToolStartedAt = null;
	}

	$: toolIsRunning =
		attributes?.type === 'tool_calls' &&
		attributes?.done !== 'true' &&
		lockedToolStartedAt !== null;

	$: {
		if (toolIsRunning) {
			if (!toolElapsedTimer) {
				toolNowMs = Date.now();
				toolElapsedTimer = setInterval(() => {
					toolNowMs = Date.now();
				}, 1000);
			}
		} else if (toolElapsedTimer) {
			clearInterval(toolElapsedTimer);
			toolElapsedTimer = null;
		}
	}

	$: toolElapsedLabel = (() => {
		if (attributes?.type !== 'tool_calls') return '';
		if (attributes?.done === 'true' && attributes?.duration != null && attributes?.duration !== '') {
			const seconds = Number(attributes.duration);
			return Number.isFinite(seconds) ? formatToolElapsed(seconds) : '';
		}
		if (!toolIsRunning || lockedToolStartedAt === null) return '';
		return formatToolElapsed(Math.max(0, Math.floor(toolNowMs / 1000 - lockedToolStartedAt)));
	})();

	let ToolCallDetails: ComponentType | null = null;
	let HtmlArtifactInline: ComponentType | null = null;
	let ProvenanceView: ComponentType | null = null;
	const part = (name: keyof typeof parts, set: (component: ComponentType) => void) => {
		if (loaded[name]) set(loaded[name]);
		else parts[name]().then((m) => set((loaded[name] = m.default)));
	};
	// Warmed once the page is idle, so the first open renders them inside its slide.
	if (attributes?.type === 'tool_calls') {
		whenAppIdle(() => parts.ToolCallDetails().then((m) => (loaded.ToolCallDetails ??= m.default)));
	}
	$: if (attributes?.type === 'tool_calls' && localOpen && !hide && !ToolCallDetails) {
		part('ToolCallDetails', (c) => (ToolCallDetails = c));
	}
	$: if (displayHtmlPath && displayHtmlShown && onCardChat && !HtmlArtifactInline) {
		part('HtmlArtifactInline', (c) => (HtmlArtifactInline = c));
	}
	$: if (displayProvenanceOpen && !ProvenanceView) part('ProvenanceView', (c) => (ProvenanceView = c));

	onDestroy(() => {
		clearDisplayImage();
		if (toolElapsedTimer) {
			clearInterval(toolElapsedTimer);
			toolElapsedTimer = null;
		}
	});
</script>

<div {id} class={className}>
	{#if showTitle && title !== null}
		<!-- svelte-ignore a11y-no-static-element-interactions -->
		<!-- svelte-ignore a11y-click-events-have-key-events -->
		<div
			class="{buttonClassName} cursor-pointer"
			on:pointerup={toggleOpen}
		>
			<div
				class=" w-full font-medium flex items-center justify-between gap-2 {attributes?.done &&
				attributes?.done !== 'true'
					? 'shimmer'
					: ''}
			"
			>
				{#if attributes?.done && attributes?.done !== 'true'}
					<div>
						<Spinner className="size-4" />
					</div>
				{/if}

				<div class="">
					{#if attributes?.type === 'reasoning'}
						{#if attributes?.done === 'true'}
							{#if attributes?.duration}
								{#if attributes.duration < 60}
									{$i18n.t('Thought for {{DURATION}} seconds', {
										DURATION: attributes.duration
									})}
								{:else}
									{$i18n.t('Thought for {{DURATION}}', {
										DURATION: dayjs.duration(attributes.duration, 'seconds').humanize()
									})}
								{/if}
							{:else}
								{$i18n.t('Thought')}
							{/if}
						{:else}
							{$i18n.t('Thinking...')}
						{/if}
					{:else if attributes?.type === 'code_interpreter'}
						{#if attributes?.done === 'true'}
							{$i18n.t('Analyzed')}
						{:else}
							{$i18n.t('Analyzing...')}
						{/if}
					{:else if attributes?.type === 'tool_calls'}
						<span class="text-sm font-medium text-body">
							{#if toolLabelIsCustom}
								{toolCallLabel}{toolElapsedLabel ? ` (${toolElapsedLabel})` : ''}{attributes?.done ===
								'true'
									? ''
									: '…'}
							{:else if attributes?.done === 'true'}
								{attributes.name}{toolElapsedLabel ? ` (${toolElapsedLabel})` : ''}
							{:else}
								{$i18n.t('Running')}
								{attributes.name}{toolElapsedLabel ? ` (${toolElapsedLabel})` : ''}…
							{/if}
							{#if attributes?.done === 'true' && toolFailed}
								<span class="ml-2 text-xs font-normal text-red-600 dark:text-red-400"
									>{$i18n.t('failed')}</span
								>
							{/if}
						</span>
					{:else}
						{title}
					{/if}
				</div>

				<div class="flex self-center translate-y-[1px]">
					{#if localOpen}
						<ChevronUp strokeWidth="3.5" className="size-3.5" />
					{:else}
						<ChevronDown strokeWidth="3.5" className="size-3.5" />
					{/if}
				</div>
			</div>
		</div>
	{:else if title === null}
		<!-- svelte-ignore a11y-no-static-element-interactions -->
		<!-- svelte-ignore a11y-click-events-have-key-events -->
		<div
			class="{buttonClassName} cursor-pointer"
			on:pointerup={toggleOpen}
		>
			<div>
				<div class="flex items-start justify-between">
					<slot />

					{#if chevron}
						<div class="flex self-start translate-y-1">
							{#if localOpen}
								<ChevronUp strokeWidth="3.5" className="size-3.5" />
							{:else}
								<ChevronDown strokeWidth="3.5" className="size-3.5" />
							{/if}
						</div>
					{/if}
				</div>

				{#if grow}
					{#if localOpen && !hide}
						<div
							transition:slide={{ duration: 300, easing: quintOut, axis: 'y' }}
							on:pointerup={(e) => {
								e.stopPropagation();
							}}
						>
							<slot name="content" />
						</div>
					{/if}
				{/if}
			</div>
		</div>
	{/if}

	{#if attributes?.type === 'tool_calls'}
		{#if !grow}
			{#if localOpen && !hide}
				<div
					class="mt-1.5 ml-1 border-l border-line-strong pl-3"
					transition:slide={{ duration: 300, easing: quintOut, axis: 'y' }}
					on:pointerup={(e) => e.stopPropagation()}
				>
					<svelte:component
						this={ToolCallDetails}
						head={toolCallHeadLine}
						args={toolCallArgs}
						pythonCode={executeCodeSource ?? ''}
						blockId={collapsibleId}
						done={attributes?.done === 'true'}
						result={toolResult}
						failed={toolFailed}
						secretNames={toolSecretNames}
					/>
				</div>
			{/if}

			{#if showResultMedia && attributes?.done === 'true'}
				{#if displayHtmlPath && displayHtmlShown && onCardChat}
					<svelte:component
						this={HtmlArtifactInline}
						src={getArtifactViewUrl(cardChatId, displayHtmlPath)}
						downloadUrl={getArtifactContentUrl(cardChatId, displayHtmlPath)}
						title={displayHtmlPath}
					/>
				{:else if displayImageSrc}
					<Image
						id={`${collapsibleId}-tool-calls-${attributes?.id}-display-image`}
						src={displayImageSrc}
						fullSrc={displayImagePath ? getArtifactContentUrl(cardChatId, displayImagePath) : ''}
						alt={displayImagePath ?? 'Image'}
						width={displayImageFile?.width}
						height={displayImageFile?.height}
					/>
				{:else if displayImageRequestKey}
					<div
						use:whenNearViewport={displayImageRequestKey}
						class="max-w-full rounded-lg bg-surface"
						style="width: {displayBox[0]}px; aspect-ratio: {displayBox[0]} / {displayBox[1]}"
					></div>
				{:else if typeof toolFiles === 'object' && Array.isArray(toolFiles)}
					{#each toolFiles ?? [] as file, idx}
						{#if typeof file === 'string' && file.startsWith('data:image/')}
							<Image
								id={`${collapsibleId}-tool-calls-${attributes?.id}-result-${idx}`}
								src={file}
								alt="Image"
							/>
						{/if}
					{/each}
				{/if}
				{#if displayProvenanceCrumbs.length}
					<div class="w-full mt-1 mb-4" data-tour="provenance">
						<button
							type="button"
							class="w-fit max-w-full flex items-center gap-2 font-medium text-muted hover:text-gray-700 dark:hover:text-gray-300 transition"
							aria-expanded={displayProvenanceOpen}
							on:click={toggleDisplayProvenance}
						>
							<!-- The provenance mark the plot skill draws on its figures. -->
							<svg
								class="size-4 shrink-0 text-[#A80F2D]"
								viewBox="0 0 24 24"
								fill="none"
								aria-hidden="true"
							>
								<circle cx="12" cy="12" r="10" stroke="currentColor" stroke-width="1.5" />
								<path
									fill="currentColor"
									d="M12 6.5l1.5 3.6 3.9.3-3 2.6.9 3.8L12 14.8l-3.3 2 .9-3.8-3-2.6 3.9-.3z"
								/>
							</svg>
							<span class="min-w-0 text-base truncate text-left"
								>{$i18n.t('Provenance')}:
								<span class="text-sm">{displayProvenanceCrumbs.join(' → ')}</span></span
							>
							<span class="flex self-center translate-y-[1px]">
								{#if displayProvenanceOpen}
									<ChevronUp strokeWidth="3.5" className="size-3.5" />
								{:else}
									<ChevronDown strokeWidth="3.5" className="size-3.5" />
								{/if}
							</span>
						</button>
						{#if displayProvenanceOpen}
							<div
								class="mt-1.5 rounded-lg border border-line bg-gray-50 dark:bg-gray-900 px-3 py-2"
								transition:slide={{ duration: 300, easing: quintOut, axis: 'y' }}
							>
								{#if displayProvenance.length && ProvenanceView}
									<svelte:component
										this={ProvenanceView}
										branches={displayProvenance}
										fileName={displayImagePath?.split('/').pop() ?? ''}
										title={displayImagePath ?? ''}
										maxHeight={220}
									/>
								{:else if displayProvenanceLoading || displayProvenance.length}
									<Spinner className="size-4" />
								{:else}
									<span class="text-sm text-muted">{$i18n.t('Could not load provenance.')}</span>
								{/if}
							</div>
						{/if}
					</div>
				{/if}
			{/if}
		{/if}
	{:else if !grow}
		{#if localOpen && !hide}
			<div transition:slide={{ duration: 300, easing: quintOut, axis: 'y' }}>
				<slot name="content" />
			</div>
		{/if}
	{/if}
</div>
