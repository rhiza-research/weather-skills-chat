<script>
	import { marked } from '$lib/utils/marked/setup';
	import { replaceTokens, processResponseContent } from '$lib/utils';
	import { user } from '$lib/stores';

	import MarkdownTokens from './Markdown/MarkdownTokens.svelte';
	import { createEventDispatcher } from 'svelte';

	const dispatch = createEventDispatcher();

	export let id = '';
	export let content;
	export let model = null;
	export let save = false;

	export let sourceIds = [];

	export let onSourceClick = () => {};
	export let onTaskClick = () => {};
	export let groupActivity = true;
	export let status = null;

	let tokens = [];

	$: tokens = content
		? marked.lexer(
				replaceTokens(processResponseContent(content), sourceIds, model?.name, $user?.name)
			)
		: [];
</script>

{#key id}
	<MarkdownTokens
		{tokens}
		{id}
		{save}
		{groupActivity}
		{status}
		{onTaskClick}
		{onSourceClick}
		on:update={(e) => {
			dispatch('update', e.detail);
		}}
		on:code={(e) => {
			dispatch('code', e.detail);
		}}
	/>
{/key}
