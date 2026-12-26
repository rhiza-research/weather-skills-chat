<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { user } from '$lib/stores';
	import { resetPassword } from '$lib/apis/auths';
	import HelpContact from '$lib/components/common/HelpContact.svelte';
	import { preventDefault } from '$lib/utils/events';

	const i18n = getContext('i18n');

	let token = '';
	let password = '';
	let confirm = '';
	let done = false;
	let submitting = false;

	onMount(() => {
		token = new URLSearchParams(location.hash.slice(1)).get('token') || '';
		// Drop the token from the address bar and history once it is read.
		history.replaceState(history.state, '', location.pathname);
	});

	const submit = async () => {
		if (password !== confirm) {
			toast.error($i18n.t('The passwords do not match.'));
			return;
		}
		submitting = true;
		try {
			await resetPassword(token, password);
			// Every sign-in to the account just ended, this browser's included.
			localStorage.removeItem('token');
			user.set(undefined);
			done = true;
		} catch (err) {
			toast.error(`${err}`);
		}
		submitting = false;
	};
</script>

<svelte:head>
	<meta name="referrer" content="no-referrer" />
</svelte:head>

<div class="min-h-screen flex items-center justify-center px-6 bg-white dark:bg-gray-900">
	<div class="w-full max-w-md">
		{#if done}
			<div class="text-xl font-medium dark:text-white">{$i18n.t('Password changed')}</div>
			<p class="mt-3 text-sm text-gray-600 dark:text-gray-300">
				{$i18n.t('Every browser and device was signed out. Sign in with your new password.')}
			</p>
			<a
				class="mt-6 inline-flex px-4 py-2 rounded-full bg-gray-900 text-white dark:bg-white dark:text-gray-900 text-sm font-medium"
				href="/auth"
			>
				{$i18n.t('Sign in')}
			</a>
		{:else}
			<div class="text-xl font-medium dark:text-white">{$i18n.t('Choose a new password')}</div>
			<form class="mt-6 flex flex-col gap-3" onsubmit={preventDefault(submit)}>
				<label class="text-sm">
					<span class="text-gray-600 dark:text-gray-300">{$i18n.t('New password')}</span>
					<input
						class="mt-1 w-full rounded-lg py-2 px-3 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
						type="password"
						autocomplete="new-password"
						bind:value={password}
						required
					/>
				</label>
				<label class="text-sm">
					<span class="text-gray-600 dark:text-gray-300">{$i18n.t('Confirm new password')}</span>
					<input
						class="mt-1 w-full rounded-lg py-2 px-3 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
						type="password"
						autocomplete="new-password"
						bind:value={confirm}
						required
					/>
				</label>
				<button
					class="mt-2 px-4 py-2 rounded-full bg-gray-900 text-white dark:bg-white dark:text-gray-900 text-sm font-medium disabled:opacity-50"
					type="submit"
					disabled={submitting || !token}
				>
					{$i18n.t('Change password')}
				</button>
			</form>
			{#if !token}
				<p class="mt-3 text-sm text-gray-600 dark:text-gray-300">
					{$i18n.t('This link is incomplete.')}
					<a class="underline" href="/auth/forgot">{$i18n.t('Ask for a new one.')}</a>
				</p>
			{/if}
		{/if}
		<HelpContact className="mt-6 text-sm text-gray-500" label={$i18n.t('Need help? Contact')} />
	</div>
</div>
