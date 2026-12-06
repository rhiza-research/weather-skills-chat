<script>
	import { addTagById, deleteTagById, getAllTags, getTagsById } from '$lib/apis/chats';
	import { tags as _tags } from '$lib/stores';
	import { createEventDispatcher, onMount } from 'svelte';

	const dispatch = createEventDispatcher();

	import Tags from '../common/Tags.svelte';
	import { toast } from 'svelte-sonner';

	export let chatId = '';
	let tags = [];

	const addTag = async (tagName) => {
		const res = await addTagById(localStorage.token, chatId, tagName).catch(async (error) => {
			toast.error(`${error}`);
			return null;
		});
		if (!res) {
			return;
		}

		tags = res;
		if (!$_tags.some((known) => known.name === tagName)) {
			_tags.set(await getAllTags(localStorage.token));
		}
		dispatch('add', {
			name: tagName
		});
	};

	const deleteTag = async (tagName) => {
		tags = await deleteTagById(localStorage.token, chatId, tagName);
		// The server drops a tag no other chat has.
		_tags.set(await getAllTags(localStorage.token));
		dispatch('delete', {
			name: tagName
		});
	};

	onMount(async () => {
		if (chatId) {
			tags = (await getTagsById(localStorage.token, chatId).catch(() => null)) ?? [];
		}
	});
</script>

<Tags
	{tags}
	className="px-3 py-1.5"
	on:delete={(e) => {
		deleteTag(e.detail);
	}}
	on:add={(e) => {
		addTag(e.detail);
	}}
/>
