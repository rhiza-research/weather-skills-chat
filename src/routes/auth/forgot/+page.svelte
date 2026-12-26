<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { requestPasswordReset } from '$lib/apis/auths';
	import HelpContact from '$lib/components/common/HelpContact.svelte';
	import { preventDefault } from '$lib/utils/events';

	const i18n = getContext('i18n');

	let email = '';
	let sent = false;
	let submitting = false;

	const submit = async () => {
		submitting = true;
		try {
			await requestPasswordReset(email);
			sent = true;
		} catch (err) {
			toast.error(`${err}`);
		}
		submitting = false;
	};
</script>

<div class="min-h-screen flex items-center justify-center px-6 bg-white dark:bg-gray-900">
	<div class="w-full max-w-md">
		<div class="text-xl font-medium dark:text-white">{$i18n.t('Reset your password')}</div>
		{#if sent}
			<p class="mt-3 text-sm text-gray-600 dark:text-gray-300">
				{$i18n.t(
					'If an account uses {{email}}, we sent it a link to choose a new password. The link expires in 1 hour.',
					{ email }
				)}
			</p>
		{:else}
			<p class="mt-3 text-sm text-gray-600 dark:text-gray-300">
				{$i18n.t("Enter your account's email and we'll send you a link to choose a new password.")}
			</p>
			<form class="mt-6 flex flex-col gap-3" onsubmit={preventDefault(submit)}>
				<label class="text-sm">
					<span class="text-gray-600 dark:text-gray-300">{$i18n.t('Email')}</span>
					<input
						class="mt-1 w-full rounded-lg py-2 px-3 text-sm bg-gray-50 dark:bg-gray-850 outline-hidden"
						type="email"
						autocomplete="email"
						bind:value={email}
						required
					/>
				</label>
				<button
					class="mt-2 px-4 py-2 rounded-full bg-gray-900 text-white dark:bg-white dark:text-gray-900 text-sm font-medium disabled:opacity-50"
					type="submit"
					disabled={submitting}
				>
					{$i18n.t('Send link')}
				</button>
			</form>
		{/if}
		<a class="mt-6 inline-block text-sm underline text-gray-600 dark:text-gray-300" href="/auth">
			{$i18n.t('Back to sign in')}
		</a>
		<HelpContact className="mt-6 text-sm text-gray-500" label={$i18n.t('Need help? Contact')} />
	</div>
</div>
