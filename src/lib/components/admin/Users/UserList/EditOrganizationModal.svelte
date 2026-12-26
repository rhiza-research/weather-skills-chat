<script>
	import XMarkSolid from '$lib/components/icons/XMarkSolid.svelte';
	import { toast } from 'svelte-sonner';
	import { createEventDispatcher, getContext } from 'svelte';

	import { updateOrganizationById } from '$lib/apis/organizations';
	import { ORG_FLAGS } from '$lib/utils/catalog';
	import Modal from '$lib/components/common/Modal.svelte';
	import Textarea from '$lib/components/common/Textarea.svelte';
	import { preventDefault } from '$lib/utils/events';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	export let show = false;
	export let selectedOrg = null;

	let name = '';
	let description = '';
	let unlimited = false;
	let limitUsd = 300;
	let flags = {};
	let loading = false;
	let initialized = false;

	$: isPersonal = selectedOrg?.kind === 'personal';

	$: if (show && selectedOrg && !initialized) {
		name = selectedOrg.name ?? '';
		description = selectedOrg.description ?? '';
		flags = Object.fromEntries(ORG_FLAGS.map(([key]) => [key, !!selectedOrg[key]]));
		if (selectedOrg.monthly_limit_usd == null) {
			unlimited = true;
			limitUsd = 300;
		} else {
			unlimited = false;
			limitUsd = Number(selectedOrg.monthly_limit_usd);
		}
		initialized = true;
	}
	$: if (!show) {
		initialized = false;
	}

	const submitHandler = async () => {
		if (!selectedOrg?.id || (!isPersonal && !name.trim())) {
			toast.error($i18n.t('Organization name cannot be empty.'));
			return;
		}
		let monthlyLimit = null;
		if (!unlimited) {
			const parsed = Number(limitUsd);
			if (!Number.isFinite(parsed) || parsed < 0) {
				toast.error($i18n.t('Monthly usage limit must be a number greater than or equal to 0.'));
				return;
			}
			monthlyLimit = parsed;
		}
		loading = true;
		try {
			const payload = {
				monthly_limit_usd: monthlyLimit,
				...flags
			};
			if (!isPersonal) {
				payload.name = name.trim();
				payload.description = description.trim();
			}
			await updateOrganizationById(localStorage.token, selectedOrg.id, payload);
			dispatch('save');
			show = false;
		} catch (error) {
			toast.error(`${error}`);
		}
		loading = false;
	};
</script>

<Modal size="sm" bind:show>
	<div>
		<div class=" flex justify-between dark:text-gray-300 px-5 py-4">
			<h2 class="modal-title">{$i18n.t('Edit Organization')}</h2>
			<button
				class="self-center"
					aria-label={$i18n.t('Close')}
				onclick={() => {
					show = false;
				}}
			>
				<XMarkSolid className="size-5" />
			</button>
		</div>
		<hr class="border-line my-2" />

		<div class="flex flex-col w-full p-5 dark:text-gray-200">
			<form
				class="flex flex-col w-full"
				onsubmit={preventDefault(() => {
					submitHandler();
				})}
			>
				{#if !isPersonal}
					<div class="flex flex-col w-full">
						<div class="mb-0.5 text-xs text-muted">{$i18n.t('Name')}</div>
						<input
							class="field-bare text-sm"
							type="text"
							bind:value={name}
							placeholder={$i18n.t('Organization name')}
							autocomplete="off"
							required
						/>
					</div>

					<div class="flex flex-col w-full mt-3">
						<div class="mb-0.5 text-xs text-muted">{$i18n.t('Description')}</div>
						<Textarea
							className="w-full text-sm bg-transparent outline-hidden resize-none"
							rows={2}
							bind:value={description}
							placeholder={$i18n.t('Organization description')}
						/>
					</div>
				{/if}

				<div class="flex flex-col w-full {isPersonal ? '' : 'mt-3'}">
					<div class="mb-0.5 text-xs text-muted">{$i18n.t('Monthly usage limit')}</div>
					<label class="flex items-center gap-2 text-sm mt-1">
						<input type="checkbox" bind:checked={unlimited} />
						{$i18n.t('Unlimited')}
					</label>
					{#if !unlimited}
						<div class="flex items-center gap-1.5 mt-2">
							<span class="text-sm text-muted">$</span>
							<input
								class="field-bare text-sm"
								type="number"
								min="0"
								step="0.01"
								bind:value={limitUsd}
								placeholder="300"
							/>
						</div>
					{/if}
				</div>

				<div class="flex flex-col gap-1.5 mt-3">
					{#each ORG_FLAGS as [key, label]}
						<label class="flex items-center gap-2 text-sm">
							<input type="checkbox" bind:checked={flags[key]} />
							{$i18n.t(label)}
						</label>
					{/each}
				</div>

				<div class="flex justify-end pt-4">
					<button
						class="px-4 py-1.5 text-sm font-medium bg-inverse hover:bg-gray-900 text-on-inverse dark:hover:bg-gray-100 transition rounded-full disabled:opacity-50"
						type="submit"
						disabled={loading}
					>
						{$i18n.t('Save')}
					</button>
				</div>
			</form>
		</div>
	</div>
</Modal>
