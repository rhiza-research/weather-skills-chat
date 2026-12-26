<script lang="ts">
	import { playNotificationSound } from '$lib/utils/notificationSound';

	import { createEventDispatcher, getContext, onMount } from 'svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import { stopPropagation } from '$lib/utils/events';

	const dispatch = createEventDispatcher();
	const i18n = getContext('i18n');

	export let onClick: Function = () => {};
	export let title: string = '';
	export let content: string;
	export let focusedOnThisChat = false;
	export let sound: 'reply' | 'approval' = 'reply';

	let html = '';

	onMount(async () => {
		const [{ default: DOMPurify }, { marked }] = await Promise.all([
			import('dompurify'),
			import('marked')
		]);
		html = DOMPurify.sanitize(marked(content) as string);
		playNotificationSound({ focusedOnThisChat, kind: sound });
	});
</script>

<div
	class="relative flex min-w-[var(--width)] w-full bg-panel text-strong border border-line rounded-xl"
>
	<button
		type="button"
		class="absolute top-1.5 right-1.5 z-10 rounded-md p-0.5 text-muted hover:text-gray-700 dark:hover:text-gray-200"
		aria-label={$i18n.t('Close')}
		onclick={stopPropagation(() => dispatch('closeToast'))}
	>
		<XMark className="size-3" strokeWidth="2.5" />
	</button>

	<button
		type="button"
		class="flex gap-2.5 text-left w-full px-4 py-4 pr-8"
		onclick={() => {
			onClick();
			dispatch('closeToast');
		}}
	>
		<div class="shrink-0 self-top -translate-y-0.5">
			<img src={'/static/favicon.png'} alt="favicon" class="size-7 rounded-full" />
		</div>

		<div>
			{#if title}
				<div class=" text-sm font-medium mb-0.5 line-clamp-1 capitalize">{title}</div>
			{/if}

			<div class=" line-clamp-2 text-xs self-center dark:text-gray-300 font-normal">
				{@html html}
			</div>
		</div>
	</button>
</div>
