<script lang="ts">
	import DOMPurify from 'dompurify';
	import { toast } from 'svelte-sonner';

	import type { Token } from 'marked';
	import { getContext } from 'svelte';

	const i18n = getContext('i18n');
	const replyStreaming = getContext('replyStreaming');

	import {
		artifactHrefForChat,
		artifactPathForChat,
		getArtifactContentUrl,
		getArtifactViewUrl,
		isHtmlArtifact
	} from '$lib/apis/artifacts';
	import { helpEmailAddress } from '$lib/constants';
	import {
		chatArtifactLists,
		chatId,
		config,
		feedbackDraft,
		revealArtifact,
		showArtifacts,
		showControls
	} from '$lib/stores';
	import { copyToClipboard, safeLinkUrl, unescapeHtml } from '$lib/utils';
	import { feedbackLinkDraft } from '$lib/utils/feedback';

	// The model is told to link #feedback; a link to the help address opens the same form.
	// Returns the draft to pre-fill, or null when the link is not a feedback link.
	$: feedbackDraftFor = (href: string) =>
		feedbackLinkDraft(href) ??
		(href.toLowerCase() === `mailto:${helpEmailAddress($config?.help_email)}`.toLowerCase()
			? {}
			: null);

	const isInternalAppPath = (text: string) => {
		const path = text.trim();
		return path.startsWith('/') && !path.startsWith('//') && !/\s/.test(path);
	};

	import Image from '$lib/components/common/Image.svelte';
	import HtmlArtifactInline from '$lib/components/common/HtmlArtifactInline.svelte';
	import HtmlArtifactLink from '$lib/components/common/HtmlArtifactLink.svelte';
	import KatexRenderer from './KatexRenderer.svelte';
	import Source from './Source.svelte';
	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';

	export let id: string;
	export let tokens: Token[];
	export let onSourceClick: Function = () => {};

	// $chatId switches before the old chat's messages unmount; their files stay on their own chat.
	let ownChatId = '';
	$: if (!ownChatId && $chatId) ownChatId = $chatId;

	// A chat image's button opens it in the artifacts panel, beside its provenance.
	const openInArtifacts = (path: string) => {
		showArtifacts.set(true);
		showControls.set(true);
		revealArtifact.set(path);
	};
</script>

{#each tokens as token}
	{#if token.type === 'escape'}
		{unescapeHtml(token.text)}
	{:else if token.type === 'html'}
		{@const html = DOMPurify.sanitize(token.text)}
		{#if html && html.includes('<video')}
			{@html html}
		{:else if token.text.includes(`<source_id`)}
			<Source {id} {token} onClick={onSourceClick} />
		{:else}
			{@html html}
		{/if}
	{:else if token.type === 'link' && isHtmlArtifact(artifactPathForChat(token.href ?? '', ownChatId))}
		{@const htmlPath = artifactPathForChat(token.href ?? '', ownChatId) ?? ''}
		<HtmlArtifactLink
			src={getArtifactViewUrl(ownChatId, htmlPath)}
			downloadUrl={getArtifactContentUrl(ownChatId, htmlPath)}
			title={htmlPath}
			linkTitle={token.title ?? undefined}
		>
			{#if token.tokens}
				<svelte:self id={`${id}-a`} tokens={token.tokens} {onSourceClick} />
			{:else}
				{token.text}
			{/if}
		</HtmlArtifactLink>
	{:else if token.type === 'link' && feedbackDraftFor(token.href ?? '') !== null}
		<button
			type="button"
			class="inline-flex items-center px-2 py-0.5 rounded-full border border-line-strong hover:bg-tint text-sm transition"
			on:click={() => feedbackDraft.set(feedbackDraftFor(token.href ?? '') ?? {})}
		>
			{#if token.tokens}
				<svelte:self id={`${id}-a`} tokens={token.tokens} {onSourceClick} />
			{:else}
				{token.text}
			{/if}
		</button>
	{:else if token.type === 'link'}
		{@const sandboxHref = artifactHrefForChat(token.href ?? '', ownChatId)}
		{@const href = sandboxHref ?? safeLinkUrl(token.href)}
		{@const internalLink = !sandboxHref && isInternalAppPath(token.href ?? '')}
		{#if token.tokens}
			<a
				{href}
				target={internalLink ? undefined : '_blank'}
				rel={internalLink ? undefined : 'nofollow'}
				download={sandboxHref ? '' : undefined}
				title={token.title}
			>
				<svelte:self id={`${id}-a`} tokens={token.tokens} {onSourceClick} />
			</a>
		{:else}
			<a
				{href}
				target={internalLink ? undefined : '_blank'}
				rel={internalLink ? undefined : 'nofollow'}
				download={sandboxHref ? '' : undefined}
				title={token.title}>{token.text}</a
			>
		{/if}
	{:else if token.type === 'image' && isHtmlArtifact(artifactPathForChat(token.href ?? '', ownChatId))}
		{@const htmlPath = artifactPathForChat(token.href ?? '', ownChatId) ?? ''}
		<HtmlArtifactInline
			src={getArtifactViewUrl(ownChatId, htmlPath)}
			downloadUrl={getArtifactContentUrl(ownChatId, htmlPath)}
			title={token.text || htmlPath}
		/>
	{:else if token.type === 'image'}
		{@const path = artifactPathForChat(token.href ?? '', ownChatId)}
		{#if path}
			{@const listed = $chatArtifactLists[ownChatId]}
			{@const file = listed?.find((entry) => entry.path === path)}
			<div class="group/image relative flex w-fit">
				<Image
					src={getArtifactContentUrl(ownChatId, path, true)}
					fullSrc={getArtifactContentUrl(ownChatId, path)}
					alt={token.text}
					lazy={!listed || !!file?.width}
					width={file?.width}
					height={file?.height}
				/>
				<button
					type="button"
					class="absolute right-1.5 bottom-2.5 rounded-lg bg-black/60 p-1 text-white opacity-0 group-hover/image:opacity-100 focus-visible:opacity-100 hover:bg-black/80"
					aria-label={$i18n.t('Show in artifacts')}
					title={$i18n.t('Show in artifacts')}
					on:click={() => openInArtifacts(path)}
				>
					<FolderOpen className="size-3.5" strokeWidth="2" />
				</button>
			</div>
		{:else}
			<Image src={token.href} alt={token.text} />
		{/if}
	{:else if token.type === 'strong'}
		<strong><svelte:self id={`${id}-strong`} tokens={token.tokens} {onSourceClick} /></strong>
	{:else if token.type === 'em'}
		<em><svelte:self id={`${id}-em`} tokens={token.tokens} {onSourceClick} /></em>
	{:else if token.type === 'codespan'}
		{@const codespanText = unescapeHtml(token.text)}
		{#if isInternalAppPath(codespanText)}
			<a href={codespanText.trim()} class="codespan underline">{codespanText}</a>
		{:else}
			<!-- svelte-ignore a11y-click-events-have-key-events -->
			<!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
			<code
				class="codespan cursor-pointer"
				on:click={() => {
					copyToClipboard(codespanText);
					toast.success($i18n.t('Copied to clipboard'));
				}}>{codespanText}</code
			>
		{/if}
	{:else if token.type === 'br'}
		<br />
	{:else if token.type === 'del'}
		<del><svelte:self id={`${id}-del`} tokens={token.tokens} {onSourceClick} /></del>
	{:else if token.type === 'inlineKatex'}
		{#if token.text}
			<KatexRenderer content={token.text} displayMode={false} />
		{/if}
	{:else if token.type === 'text'}
		{#if $replyStreaming}
			<!-- One span per word, so each new one can fade in. -->
			{#each token.raw.split(/(?<=\s)/) as word}<span class="word">{word}</span>{/each}
		{:else}
			{token.raw}
		{/if}
	{/if}
{/each}
