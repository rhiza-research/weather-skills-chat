/** Matches the server's limit on the summary call. */
export const COMPACTION_TIMEOUT_MS = 180_000;

/** Context from which a reply waiting too long offers to compact and retry. */
export const COMPACT_RETRY_TOKENS = 400_000;

/**
 * Seconds a model call may wait for its first token before the page calls it
 * slow, a quarter sooner than production timings in Langfuse suggest. A
 * prompt read from the provider's cache starts much sooner, so it gets half as
 * long: 3.75 s per 100k tokens of context and at least 7.5, against 7.5 s and
 * at least 15.
 */
export const slowWaitSeconds = (contextUsed = 0, cached = false) =>
	0.75 *
	(cached ? Math.max(10, contextUsed / 20_000) : Math.max(20, contextUsed / 10_000));

export type CompactionStep = 'sending' | 'waiting' | 'receiving';

export type Compaction = {
	status?: string;
	started_at?: number;
	/** When each step of the summary call began, in seconds since the epoch. */
	steps?: Partial<Record<CompactionStep, number>>;
	summary?: string;
	context_estimate?: number;
	context_window?: number;
};

/** A compaction still running; one older than the timeout died with its server. */
export const compactionRunning = (compaction: Compaction | null | undefined, nowMs = Date.now()) =>
	compaction?.status === 'running' &&
	typeof compaction.started_at === 'number' &&
	nowMs - compaction.started_at * 1000 < COMPACTION_TIMEOUT_MS;

/**
 * The step running now and its seconds so far. Without steps (a reloaded
 * page), the whole compaction's seconds.
 */
export const compactionStep = (
	compaction: Compaction,
	nowMs = Date.now()
): { step: CompactionStep | null; seconds: number } => {
	const [step, start] = (Object.entries(compaction.steps ?? {}).at(-1) ?? [
		null,
		compaction.started_at ?? 0
	]) as [CompactionStep | null, number];
	return { step, seconds: Math.max(0, Math.floor(nowMs / 1000 - start)) };
};

/** When a running compaction counts as failed, in ms since the epoch. */
export const compactionExpiresAt = (compaction: Compaction) =>
	(compaction.started_at ?? 0) * 1000 + COMPACTION_TIMEOUT_MS;

function* branch(history: any) {
	const seen = new Set<string>();
	for (
		let message = history?.messages?.[history?.currentId];
		message && !seen.has(message.id);
		message = history.messages[message.parentId]
	) {
		seen.add(message.id);
		yield message;
	}
}

/** The running compaction on the open branch, if any. */
export const runningCompaction = (history: any, nowMs = Date.now()): Compaction | null => {
	for (const message of branch(history)) {
		if (compactionRunning(message.compaction, nowMs)) return message.compaction;
	}
	return null;
};

/**
 * How full the model's context is: the latest real count on the branch, or the
 * estimate a compaction made until the next reply reports a real one.
 */
export const contextShown = (
	history: any
): { used: number; window: number; estimate: boolean } | null => {
	for (const message of branch(history)) {
		const compaction = message.compaction;
		if (
			compaction?.status === 'done' &&
			typeof compaction.context_estimate === 'number' &&
			compaction.context_window
		) {
			return {
				used: compaction.context_estimate,
				window: compaction.context_window,
				estimate: true
			};
		}
		if (message.usage?.context_window) {
			return {
				used: message.usage.context_used,
				window: message.usage.context_window,
				estimate: false
			};
		}
	}
	return null;
};
