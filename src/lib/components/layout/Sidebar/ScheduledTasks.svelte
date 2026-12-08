<script lang="ts">
	import EllipsisHorizontalSolid from '$lib/components/icons/EllipsisHorizontalSolid.svelte';
	import { createEventDispatcher, getContext, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { DropdownMenu } from 'bits-ui';
	import {
		activeOrganizationId,
		chatId,
		mobile,
		scheduledTasks,
		showSidebar,
		user
	} from '$lib/stores';
	import { getAutomationRuns, runAutomationById } from '$lib/apis/automations';
	import { sortTasks, taskDot, type TaskSort } from '$lib/utils/scheduledTasks';
	import { loadScheduledTasks, markTaskSeen, setTaskPinned } from '$lib/utils/scheduledTaskStore';
	import { flyAndScale } from '$lib/utils/transitions';
	import Folder from '$lib/components/common/Folder.svelte';
	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import TaskDot from '$lib/components/scheduledTasks/TaskDot.svelte';
	import TaskImage from '$lib/components/scheduledTasks/TaskImage.svelte';
	import TaskMenu from '$lib/components/scheduledTasks/TaskMenu.svelte';
	import BarsArrowUp from '$lib/components/icons/BarsArrowUp.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import ChatItem from './ChatItem.svelte';

	export let isPersonal = false;

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	const RECENT_RUNS = 5;
	const RUN_DOTS = ['running', 'success', 'failure', 'unknown', 'error'];
	// Run chats by task id, for the tasks expanded in this sidebar.
	let runs: Record<string, any[]> = {};

	const loadRuns = async (id: string) => {
		const list = await getAutomationRuns(localStorage.token, id, RECENT_RUNS).catch(() => []);
		runs = { ...runs, [id]: list.filter((run) => run.chat_id && !run.chat_archived) };
	};

	// Under its task, a run chat's default title "<task> — <date>" shows just the date.
	const runTitle = (task, run) => {
		const title = run.chat_title ?? '';
		const prefix = `${task.name} — `;
		return title.startsWith(prefix) && title.length > prefix.length
			? title.slice(prefix.length)
			: title;
	};

	const toggleRuns = (id: string) => {
		if (runs[id]) {
			const { [id]: _, ...rest } = runs;
			runs = rest;
		} else {
			loadRuns(id);
		}
	};

	// Reload an expanded task's runs when one starts or ends.
	const runKeys = new Map<string, string>();
	$: for (const task of $scheduledTasks ?? []) {
		const key = `${task.last_run?.id}:${task.last_run?.status}:${task.last_run?.chat_id}`;
		if (runKeys.has(task.id) && runKeys.get(task.id) !== key && runs[task.id]) loadRuns(task.id);
		runKeys.set(task.id, key);
	}

	const readSetting = (key: string, fallback: string) => {
		try {
			return localStorage.getItem(key) ?? fallback;
		} catch {
			return fallback;
		}
	};
	const saveSetting = (key: string, value: string) => {
		try {
			localStorage.setItem(key, value);
		} catch {
			// Not remembered in this browser.
		}
	};

	let open = readSetting('showScheduledTasks', 'true') === 'true';
	let sortBy = readSetting('scheduledTaskSort', 'recent') as TaskSort;
	let showSort = false;
	// A clock tick, so dots on week-old runs disappear without a reload.
	let now = Date.now() / 1000;
	const clock = setInterval(() => (now = Date.now() / 1000), 60_000);
	onDestroy(() => clearInterval(clock));

	$: sortOptions = [
		{ value: 'recent', label: $i18n.t('Recently run') },
		{ value: 'name', label: $i18n.t('Name') },
		{ value: 'created', label: $i18n.t('Newest') }
	] as { value: TaskSort; label: string }[];

	let loadedOrg = null;
	$: if ($activeOrganizationId && $activeOrganizationId !== loadedOrg) {
		loadedOrg = $activeOrganizationId;
		runs = {};
		runKeys.clear();
		scheduledTasks.set(null);
		loadScheduledTasks(localStorage.token);
	}

	$: pinned = sortTasks(
		// Tasks whose scheduled runs are off stay on the Scheduled tasks page only.
		($scheduledTasks ?? []).filter((task) => task.pinned && task.enabled),
		sortBy
	);

	const closeOnMobile = () => {
		if ($mobile) showSidebar.set(false);
	};

	const openTask = async (task) => {
		closeOnMobile();
		const run = task.last_run;
		if (!run?.chat_id) {
			goto(`/scheduled-tasks/${task.id}`);
			return;
		}
		await markTaskSeen(localStorage.token, task);
		goto(`/c/${run.chat_id}`);
	};

	const runNow = async (task) => {
		try {
			const run = await runAutomationById(localStorage.token, task.id);
			toast.success($i18n.t('Run started'));
			closeOnMobile();
			if (run?.chat_id) goto(`/c/${run.chat_id}`);
		} catch (error) {
			toast.error(`${error}`);
		}
	};
</script>

{#if pinned.length > 0}
	<Folder
		bind:open
		className="px-2 mt-0.5 mb-3"
		name={$i18n.t('Scheduled tasks')}
		emphasis="strong"
		dragAndDrop={false}
		on:change={(e) => saveSetting('showScheduledTasks', String(e.detail))}
	>
		<div slot="actions">
			<Dropdown bind:show={showSort}>
				<Tooltip content={$i18n.t('Sort')}>
					<button
						class="p-0.5 rounded-xl hover:bg-tint"
						aria-label={$i18n.t('Sort scheduled tasks')}
					>
						<BarsArrowUp className="size-3.5" strokeWidth="2" />
					</button>
				</Tooltip>
				<div slot="content">
					<DropdownMenu.Content
						class="menu-panel max-w-[180px]"
						sideOffset={-2}
						side="bottom"
						align="end"
						transition={flyAndScale}
					>
						{#each sortOptions as option (option.value)}
							<DropdownMenu.Item
								class="flex gap-2 items-center justify-between px-3 py-1.5 text-sm cursor-pointer hover:bg-tint rounded-xl"
								on:click={() => {
									sortBy = option.value;
									saveSetting('scheduledTaskSort', sortBy);
								}}
							>
								{option.label}
								{#if sortBy === option.value}
									<Check className="size-3.5" strokeWidth="2.5" />
								{/if}
							</DropdownMenu.Item>
						{/each}
					</DropdownMenu.Content>
				</div>
			</Dropdown>
		</div>

		<div
			class="ml-3 pl-1 mt-px flex flex-col max-h-48 overflow-y-auto border-s border-line"
		>
			{#each pinned as task (task.id)}
				{@const dot = taskDot(task, now)}
				{@const current = task.last_run?.chat_id && task.last_run.chat_id === $chatId}
				<div
					class="group flex items-center gap-1 rounded-lg pl-0.5 pr-2 py-1.5 text-sm {current
						? 'bg-gray-100 dark:bg-gray-900'
						: 'hover:bg-gray-100 dark:hover:bg-gray-900'}"
				>
					<button
						class="shrink-0 p-0.5 rounded text-muted hover:text-gray-900 dark:hover:text-white"
						aria-label={runs[task.id] ? $i18n.t('Hide recent runs') : $i18n.t('Show recent runs')}
						aria-expanded={!!runs[task.id]}
						on:click={() => toggleRuns(task.id)}
					>
						{#if runs[task.id]}
							<ChevronDown className="size-3" strokeWidth="2.5" />
						{:else}
							<ChevronRight className="size-3" strokeWidth="2.5" />
						{/if}
					</button>
					<button
						class="flex-1 min-w-0 flex items-center gap-2 text-left"
						on:click={() => openTask(task)}
					>
						<TaskImage {task} className="size-5 rounded text-xs" />
						<Tooltip
							content={task.name}
							className="min-w-0"
							placement="top-start"
							tippyOptions={{ delay: [250, 0], showOnCreate: true }}
						>
							<div class="truncate">{task.name}</div>
						</Tooltip>
						<TaskDot {dot} />
					</button>
					<div class="invisible group-hover:visible shrink-0 flex items-center">
						<TaskMenu
							pinned={task.pinned}
							onPin={(value) => setTaskPinned(localStorage.token, task.id, value)}
							onRun={() => runNow(task)}
							onEdit={() => {
								closeOnMobile();
								goto(`/scheduled-tasks/${task.id}`);
							}}
						>
							<button
								aria-label={$i18n.t('Scheduled task menu')}
								class="self-center dark:hover:text-white transition"
							>
								<EllipsisHorizontalSolid className="size-4" />
							</button>
						</TaskMenu>
					</div>
				</div>
				{#if runs[task.id]}
					<!-- About three rows tall, so other tasks stay in view; the rest scroll. -->
					<div class="ml-3 pl-1 border-s border-line max-h-[6.5rem] overflow-y-auto">
						{#each runs[task.id] as run (run.id)}
							<ChatItem
								id={run.chat_id}
								automationId={task.id}
								title={runTitle(task, run)}
								isMine={run.chat_user_id === $user?.id}
								visibility={run.chat_visibility ?? 'private'}
								{isPersonal}
								on:change={() => {
									loadRuns(task.id);
									dispatch('change');
								}}
							>
								<svelte:fragment slot="status">
									<TaskDot dot={RUN_DOTS.includes(run.status) ? run.status : null} />
								</svelte:fragment>
							</ChatItem>
						{:else}
							<div class="px-3 py-1.5 text-xs text-muted">{$i18n.t('No runs yet')}</div>
						{/each}
					</div>
				{/if}
			{/each}
		</div>
	</Folder>
{/if}
