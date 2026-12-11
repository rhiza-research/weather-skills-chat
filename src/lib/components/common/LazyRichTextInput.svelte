<script lang="ts" context="module">
	import type { ComponentType } from 'svelte';

	// Tiptap and ProseMirror load after the first paint; shared, so later composers start with it.
	let loaded: ComponentType | null = null;
</script>

<script lang="ts">
	import { afterUpdate, createEventDispatcher, onDestroy, onMount, tick } from 'svelte';
	import { whenAppIdle } from '$lib/utils/idle';

	const dispatch = createEventDispatcher();

	export let value = '';
	export let id = '';
	export let placeholder = 'Type here...';
	export let className = 'input-prose';
	export let oncompositionstart = (e: CompositionEvent) => {};
	export let oncompositionend = (e: CompositionEvent) => {};

	let textarea: HTMLTextAreaElement | null = null;
	let editorHost: HTMLDivElement | null = null;
	// The editor mounts hidden and takes over once rendered, so no frame is empty or unfocused.
	let editorRendered = false;
	let editorShown = false;
	// No swap mid IME composition.
	let composing = false;

	let RichTextInputComponent = loaded;
	const load = () => {
		if (RichTextInputComponent) return;
		import('./RichTextInput.svelte').then((m) => (RichTextInputComponent = loaded = m.default));
	};

	// The editor reads markdown, where a lone newline is a space; until shown it gets hard breaks.
	const withHardBreaks = (text: string) => text.replace(/([^\n])\n(?=[^\n])/g, '$1  \n');
	let editorValue = withHardBreaks(value ?? '');
	const fromEditor = (next: string) => {
		if (editorShown && next !== value) value = next;
	};
	const toEditor = (next: string) => {
		const converted = editorShown ? next : withHardBreaks(next ?? '');
		if (converted !== editorValue) editorValue = converted;
	};
	$: fromEditor(editorValue);
	$: toEditor(value);

	const showEditor = async () => {
		const hadFocus = !!textarea && document.activeElement === textarea;
		editorShown = true;
		// The hidden editor's copy can be a keystroke old.
		editorValue = withHardBreaks(value ?? '');
		await tick();
		if (hadFocus) focusAtEnd(editorHost?.querySelector<HTMLElement>('.ProseMirror') ?? null);
	};
	// Not after a space or line break: the editor's markdown would drop it.
	$: if (editorRendered && !composing && !editorShown && !/\s$/.test(value ?? '')) showEditor();

	// Grow with the text, including a restored draft or a suggestion.
	afterUpdate(() => {
		if (!textarea) return;
		textarea.style.height = '';
		textarea.style.height = `${textarea.scrollHeight}px`;
	});

	// Text typed into the placeholder's field (src/app.html) is mirrored into `value`; on reveal
	// the composer takes the caret and focus.
	let stopEarlyInput = () => {};
	// Through Tiptap's API: after a plain DOM focus it moves the caret back to the start.
	const focusAtEnd = (field: HTMLElement | null) => {
		const editor = (field as (HTMLElement & { editor?: { commands: { focus: (at: 'end') => void } } }) | null)?.editor;
		if (editor) {
			// Tiptap focuses a frame later; no key may fall in between.
			field!.focus({ preventScroll: true });
			editor.commands.focus('end');
		} else if (field instanceof HTMLTextAreaElement) {
			field.focus({ preventScroll: true });
			field.setSelectionRange(field.value.length, field.value.length);
		}
	};
	const adoptEarlyInput = () => {
		const early = document.getElementById('shell-input') as HTMLTextAreaElement | null;
		if (!early || !id) return;
		const mirror = () => {
			if (early.value !== (early.dataset.initial ?? '')) value = early.value;
		};
		// Synchronous, so no keystroke falls between the two fields.
		const takeOver = () => {
			stopEarlyInput();
			mirror();
			const focused = document.activeElement === early;
			// Left in place for the fade, released so it stops holding the focus.
			early.dataset.released = '1';
			early.tabIndex = -1;
			if (focused) focusAtEnd(document.getElementById(id));
		};
		mirror();
		early.addEventListener('input', mirror);
		window.addEventListener('wsc:reveal', takeOver, { once: true });
		stopEarlyInput = () => {
			early.removeEventListener('input', mirror);
			window.removeEventListener('wsc:reveal', takeOver);
		};
	};
	onDestroy(() => stopEarlyInput());

	onMount(() => {
		adoptEarlyInput();
		whenAppIdle(load);
	});
</script>

{#if !editorShown}
	<!-- Same id, so focus and shortcuts find it; no focus ring, like the editor. -->
	<textarea
		bind:this={textarea}
		bind:value
		{id}
		{placeholder}
		rows="1"
		dir="auto"
		aria-label={placeholder}
		style="outline: none"
		class="{className} block w-full bg-transparent resize-none overflow-hidden p-0 m-0 border-0 placeholder:text-[#767676] dark:placeholder:text-[#adb5bd]"
		on:pointerdown={load}
		on:input={load}
		on:keydown={(event) => {
			load();
			dispatch('keydown', { event });
		}}
		on:keyup={(event) => dispatch('keyup', { event })}
		on:paste={(event) => {
			load();
			dispatch('paste', { event });
		}}
		on:focus={(event) => dispatch('focus', { event })}
		on:compositionstart={(event) => {
			composing = true;
			oncompositionstart(event);
		}}
		on:compositionend={(event) => {
			composing = false;
			oncompositionend(event);
		}}
	/>
{/if}

{#if RichTextInputComponent}
	<div bind:this={editorHost} style:display={editorShown ? null : 'none'}>
		<svelte:component
			this={RichTextInputComponent}
			bind:value={editorValue}
			oncreate={() => (editorRendered = true)}
			id={editorShown ? id : ''}
			{placeholder}
			{className}
			{oncompositionstart}
			{oncompositionend}
			{...$$restProps}
			on:keydown
			on:keyup
			on:paste
			on:focus
		/>
	</div>
{/if}
