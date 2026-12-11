// Apart from scheduledTasks.ts, so cronstrue loads only with the scheduled-task pages.
import cronstrue from 'cronstrue';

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
