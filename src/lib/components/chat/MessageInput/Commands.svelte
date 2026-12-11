<script>
	import { createEventDispatcher, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';

	const dispatch = createEventDispatcher();

	import { knowledge, prompts } from '$lib/stores';

	import { removeLastWordFromString } from '$lib/utils';
	import { getPrompts } from '$lib/apis/prompts';
	import { getKnowledgeBases } from '$lib/apis/knowledge';

	import { whenAppIdle } from '$lib/utils/idle';
	import Spinner from '$lib/components/common/Spinner.svelte';

	export let prompt = '';
	export let files = [];

	// The menus open only on / # @ or {{secret, so they load then (or once the page is idle).
	let Prompts = null;
	let Knowledge = null;
	let Models = null;
	let Secrets = null;
	const loadSecrets = () => import('./Commands/Secrets.svelte').then((m) => (Secrets = m.default));
	const loadMenus = () =>
		Promise.all([
			import('./Commands/Prompts.svelte').then((m) => (Prompts = m.default)),
			import('./Commands/Knowledge.svelte').then((m) => (Knowledge = m.default)),
			import('./Commands/Models.svelte').then((m) => (Models = m.default)),
			loadSecrets()
		]);
	whenAppIdle(loadMenus);

	let loading = false;
	let commandElement = null;

	export const selectUp = () => {
		commandElement?.selectUp();
	};

	export const selectDown = () => {
		commandElement?.selectDown();
	};

	let command = '';
	$: command = prompt?.split('\n').pop()?.split(' ')?.pop() ?? '';
	$: secretMatch = (prompt?.split('\n').pop() ?? '').match(/\{\{secret:?([A-Za-z0-9_]*)$/);

	let show = false;
	$: show =
		!!secretMatch ||
		['/', '#', '@'].includes(command?.charAt(0)) ||
		'\\#' === command.slice(0, 2);

	$: if (show) {
		init();
	}

	const init = async () => {
		if (secretMatch) {
			loading = !Secrets;
			await loadSecrets();
			loading = false;
			return;
		}
		loading = true;
		await Promise.all([
			loadMenus(),
			(async () => {
				prompts.set(await getPrompts(localStorage.token));
			})(),
			(async () => {
				knowledge.set(await getKnowledgeBases(localStorage.token));
			})()
		]);
		loading = false;
	};
</script>

{#if show}
	{#if !loading}
		{#if secretMatch}
			<svelte:component this={Secrets} bind:this={commandElement} bind:prompt query={secretMatch[1] ?? ''} />
		{:else if command?.charAt(0) === '/'}
			<svelte:component this={Prompts} bind:this={commandElement} bind:prompt bind:files {command} />
		{:else if (command?.charAt(0) === '#' && command.startsWith('#') && !command.includes('# ')) || ('\\#' === command.slice(0, 2) && command.startsWith('#') && !command.includes('# '))}
			<svelte:component
				this={Knowledge}
				bind:this={commandElement}
				bind:prompt
				command={command.includes('\\#') ? command.slice(2) : command}
				on:select={(e) => {
					console.log(e);
					if (files.find((f) => f.id === e.detail.id)) {
						return;
					}

					files = [
						...files,
						{
							...e.detail,
							status: 'processed'
						}
					];

					dispatch('select');
				}}
			/>
		{:else if command?.charAt(0) === '@'}
			<svelte:component
				this={Models}
				bind:this={commandElement}
				{command}
				on:select={(e) => {
					prompt = removeLastWordFromString(prompt, command);

					dispatch('select', {
						type: 'model',
						data: e.detail
					});
				}}
			/>
		{/if}
	{:else}
		<div
			id="commands-container"
			class="px-2 mb-2 text-left w-full absolute bottom-0 left-0 right-0 z-10"
		>
			<div class="flex w-full rounded-xl border border-line">
				<div
					class="max-h-60 flex flex-col w-full rounded-xl bg-page dark:text-gray-100"
				>
					<Spinner />
				</div>
			</div>
		</div>
	{/if}
{/if}
