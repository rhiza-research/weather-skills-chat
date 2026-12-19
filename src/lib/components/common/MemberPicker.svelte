<script context="module" lang="ts">
	export const EVERYONE = 'everyone';
</script>

<script lang="ts">
	import { avatarSrc } from '$lib/utils';
	import UsersSolid from '$lib/components/icons/UsersSolid.svelte';

	type Member = {
		user_id: string;
		name: string | null;
		email: string | null;
		profile_image_url: string | null;
	};

	// A search over `members`, with an optional entry for everyone in the organization.
	export let members: Member[] = [];
	export let everyone: { label: string; logo: string | null } | null = null;
	export let placeholder = '';
	export let picked: Member | typeof EVERYONE | null = null;
	export let search = '';

	$: query = search.trim().toLowerCase();
	$: matchEveryone = !picked && !!everyone && everyone.label.toLowerCase().includes(query);
	$: matches = picked
		? []
		: members.filter((m) => `${m.name ?? ''} ${m.email ?? ''}`.toLowerCase().includes(query));

	const pick = (entry: Member | typeof EVERYONE) => {
		picked = entry;
		search =
			entry === EVERYONE
				? (everyone?.label ?? '')
				: entry.name && entry.email
					? `${entry.name} (${entry.email})`
					: entry.name || entry.email || '';
	};
</script>

<!-- The matches show while the search has focus or text in it. -->
<div class="group relative flex-1">
	<!-- The picked entry keeps its picture, as in the matches. -->
	{#if picked}
		<span
			class="pointer-events-none absolute top-1/2 left-3 flex -translate-y-1/2"
			aria-hidden="true"
		>
			{#if picked !== EVERYONE}
				<img
					src={avatarSrc(picked.profile_image_url)}
					alt=""
					class="size-5 shrink-0 rounded-full object-cover"
				/>
			{:else if everyone?.logo}
				<img
					src={everyone?.logo}
					alt=""
					class="size-5 shrink-0 rounded-full object-cover"
				/>
			{:else}
				<span class="flex size-5 shrink-0 items-center justify-center text-muted">
					<UsersSolid className="size-4" />
				</span>
			{/if}
		</span>
	{/if}
	<input
		class="field-outline focus:border-gray-500 {picked ? 'pl-10' : ''}"
		type="search"
		autocomplete="off"
		{placeholder}
		aria-label={placeholder}
		bind:value={search}
		on:input={() => {
			picked = null;
		}}
		on:keydown={(e) => {
			if (e.key === 'Enter' && !picked && (matchEveryone || matches.length)) {
				e.preventDefault();
				pick(matchEveryone ? EVERYONE : matches[0]);
			}
		}}
	/>
	{#if matchEveryone || matches.length}
		<ul
			class="menu-panel absolute top-full right-0 left-0 mt-1 max-h-48 flex-col overflow-y-auto {search.trim()
				? 'flex'
				: 'hidden group-focus-within:flex'}"
		>
			{#if matchEveryone}
				<li>
					<button
						type="button"
						class="menu-item w-full text-left"
						on:click={() => pick(EVERYONE)}
					>
						<!-- The organization's logo, or the team icon when it has none. -->
						{#if everyone?.logo}
							<img
								src={everyone?.logo}
								alt=""
								class="size-5 shrink-0 rounded-full object-cover"
							/>
						{:else}
							<span class="flex size-5 shrink-0 items-center justify-center text-muted">
								<UsersSolid className="size-4" />
							</span>
						{/if}
						<span class="truncate">{everyone?.label}</span>
					</button>
				</li>
			{/if}
			{#each matches as member (member.user_id)}
				<li>
					<button
						type="button"
						class="menu-item w-full text-left"
						on:click={() => pick(member)}
					>
						<img
							src={avatarSrc(member.profile_image_url)}
							alt=""
							class="size-5 shrink-0 rounded-full object-cover"
						/>
						<span class="truncate">
							{member.name || member.email}
							{#if member.name && member.email}
								<span class="text-xs text-muted">{member.email}</span>
							{/if}
						</span>
					</button>
				</li>
			{/each}
		</ul>
	{/if}
</div>
