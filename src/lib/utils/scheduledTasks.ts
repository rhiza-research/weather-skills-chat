import cronstrue from 'cronstrue';
/** Who may change a scheduled task, mirroring can_manage_automation on the server. */
export const canManageTask = (
	task: { user_id: string; visibility?: string } | null,
	userId: string | undefined,
	orgRole: string | undefined
): boolean => {
	if (!task) return true;
	if (task.user_id === userId) return true;
	return task.visibility === 'organization' && (orgRole === 'owner' || orgRole === 'admin');
};

/** A new task's fields from a chat: its title, user turns, model, and tool choices. */
export const taskFromChat = (chatId: string, chat) => {
	const messages = chat?.chat?.messages ?? [];
	const userTurns = messages
		.filter((m) => m.role === 'user')
		.map((m) => m.content)
		.filter(Boolean);
	let tool_ids = null;
	let features = null;
	try {
		const input = JSON.parse(localStorage.getItem(`chat-input-${chatId}`) ?? 'null');
		if (input) {
			tool_ids = Array.isArray(input.selectedToolIds)
				? input.selectedToolIds.filter(Boolean)
				: null;
			features = {
				web_search: !!input.webSearchEnabled,
				code_interpreter: !!input.codeInterpreterEnabled,
				read_artifacts: !!input.readArtifactsEnabled,
				read_artifact_paths: Array.isArray(input.readArtifactPaths) ? input.readArtifactPaths : [],
				...(input.builtinFeatures ?? {})
			};
		}
	} catch {
		// No saved chat input: the task starts with a new chat's tools.
	}
	return {
		name: chat?.title || 'Scheduled chat',
		prompt: userTurns.join('\n\n') || chat?.title || '',
		model: chat?.chat?.models?.[0] || '',
		source_chat_id: chatId,
		// A chat in a workspace schedules runs that work in the same one.
		workspace_id: chat?.workspace_id ?? null,
		visibility: chat?.visibility ?? 'private',
		tool_ids,
		features
	};
};

type TaskRun = {
	id: string;
	status: string;
	started_at?: number | null;
	finished_at?: number | null;
};

type SidebarTask = {
	id: string;
	name: string;
	created_at: number;
	updated_at?: number;
	seen_run_id?: string | null;
	last_run?: TaskRun | null;
};

/** A finished run older than this gets no dot, seen or not. */
export const DOT_MAX_AGE_S = 7 * 24 * 60 * 60;

export type TaskDot = 'running' | 'success' | 'failure' | 'unknown' | 'error';

const DOTS: TaskDot[] = ['running', 'success', 'failure', 'unknown', 'error'];

/** The dot for a run's result, or null for none, such as a stopped run. */
export const runDot = (run: TaskRun): TaskDot | null =>
	DOTS.includes(run.status as TaskDot) ? (run.status as TaskDot) : null;

/** The dot beside a task in the sidebar, or null for none. */
export const taskDot = (task: SidebarTask, now = Date.now() / 1000): TaskDot | null => {
	const run = task.last_run;
	if (!run) return null;
	const dot = runDot(run);
	if (dot === 'running') return dot;
	if (run.id === task.seen_run_id) return null;
	const ended = run.finished_at ?? run.started_at ?? 0;
	if (now - ended > DOT_MAX_AGE_S) return null;
	return dot;
};

export type TaskSort = 'recent' | 'name' | 'created' | 'updated';

export const sortTasks = <T extends SidebarTask>(tasks: T[], by: TaskSort): T[] => {
	const byName = (a: T, b: T) => a.name.localeCompare(b.name);
	const sorted = [...tasks];
	if (by === 'name') return sorted.sort(byName);
	if (by === 'created') return sorted.sort((a, b) => b.created_at - a.created_at || byName(a, b));
	if (by === 'updated')
		return sorted.sort((a, b) => (b.updated_at ?? 0) - (a.updated_at ?? 0) || byName(a, b));
	return sorted.sort(
		(a, b) =>
			(b.last_run?.started_at ?? -1) - (a.last_run?.started_at ?? -1) || byName(a, b)
	);
};

/** A task's schedule in English, in the time zone it runs in: UTC when it has none. */
export const describeSchedule = (
	cron: string | null | undefined,
	timezone?: string | null
): string => {
	if (!cron) return 'Runs only when started';
	try {
		const text = cronstrue.toString(cron, { throwExceptionOnParseError: true });
		return `${text} (${timezone || 'UTC'})`;
	} catch {
		return cron;
	}
};
