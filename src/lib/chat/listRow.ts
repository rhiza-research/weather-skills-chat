import { get } from 'svelte/store';
import { getTimeRange } from '$lib/utils';
import { activeOrganizationId, chats, filedChats, pinnedChats } from '$lib/stores';

export type ChatListRow = {
	id: string;
	organization_id?: string | null;
	folder_id?: string | null;
	pinned?: boolean;
	archived?: boolean;
	removed?: boolean;
	automation_id?: string | null;
	updated_at?: number;
	title?: string;
	visibility?: string;
	revision?: number;
	time_range?: string;
	[key: string]: unknown;
};

type Lists = { chats: ChatListRow[]; pinnedChats: ChatListRow[]; filedChats: ChatListRow[] };

const byUpdatedAt = (a: ChatListRow, b: ChatListRow) =>
	(b.updated_at ?? 0) - (a.updated_at ?? 0);

const without = (list: ChatListRow[], id: string) => list.filter((item) => item.id !== id);

const gone = (row: ChatListRow) => !!(row.removed || row.archived);

/** Put a row under Pinned if it is pinned, and in its folder or the chat list. */
export function applyChatListRow(
	row: ChatListRow,
	lists: Lists,
	organizationId?: string | null
): Lists {
	const rest = {
		chats: without(lists.chats, row.id),
		pinnedChats: without(lists.pinnedChats, row.id),
		filedChats: without(lists.filedChats, row.id)
	};
	const otherOrganization =
		organizationId != null &&
		row.organization_id != null &&
		row.organization_id !== organizationId;
	if (gone(row) || otherOrganization) return rest;

	const next = { ...row, time_range: getTimeRange(row.updated_at) };
	const add = (list: ChatListRow[]) => [...list, next].sort(byUpdatedAt);
	// Pins are per user, so a row without `pinned` keeps the pin as it is.
	const pinned = row.pinned ?? lists.pinnedChats.some((item) => item.id === row.id);
	return {
		pinnedChats: pinned ? add(rest.pinnedChats) : rest.pinnedChats,
		filedChats: row.folder_id ? add(rest.filedChats) : rest.filedChats,
		// A scheduled-task run is listed under its task instead.
		chats: row.folder_id || row.automation_id ? rest.chats : add(rest.chats)
	};
}

// The newest revision seen for each chat, and whether it removed the chat, so an
// older row from a load or a late event cannot undo a newer one. Revisions only
// grow, so this is never reset.
const seen = new Map<string, { revision: number; removed: boolean }>();

function isStale(row: ChatListRow) {
	const last = seen.get(row.id);
	if (!last || typeof row.revision !== 'number') return false;
	if (row.revision !== last.revision) return row.revision < last.revision;
	return last.removed && !gone(row);
}

function remember(row: ChatListRow) {
	if (typeof row.revision === 'number') {
		seen.set(row.id, { revision: row.revision, removed: gone(row) });
	}
}

// A row newer than the loaded one stays as it is.
const keepNewer = (rows: ChatListRow[], current: ChatListRow[]) =>
	rows.flatMap((row) => (isStale(row) ? current.filter((item) => item.id === row.id) : [row]));

/**
 * Load sidebar rows from the server: `chats` replaces the list, or with `merge`
 * goes into it, and `pinnedChats` and `filedChats` replace their lists.
 */
export async function loadChatList<T extends Partial<Lists>>(
	load: () => Promise<T>,
	{ merge = false } = {}
): Promise<T> {
	const loaded = await load();
	const rows = [
		...(loaded.pinnedChats ?? []),
		...(loaded.filedChats ?? []),
		...(loaded.chats ?? [])
	];
	const newer = rows.filter((row) => !isStale(row));
	if (loaded.pinnedChats) pinnedChats.set(keepNewer(loaded.pinnedChats, get(pinnedChats)));
	if (loaded.filedChats) filedChats.set(keepNewer(loaded.filedChats, get(filedChats)));
	if (loaded.chats) {
		const page = keepNewer(loaded.chats, get(chats) ?? []);
		const ids = new Set(page.map((row) => row.id));
		chats.set(
			merge
				? [...(get(chats) ?? []).filter((row) => !ids.has(row.id)), ...page].sort(byUpdatedAt)
				: page
		);
	}
	newer.forEach(remember);
	return loaded;
}

/** Put a chat:list row into the sidebar lists. */
export function putChatListRow(row: ChatListRow | null | undefined) {
	if (!row?.id || isStale(row)) return;
	remember(row);
	const next = applyChatListRow(
		row,
		{ chats: get(chats) ?? [], pinnedChats: get(pinnedChats), filedChats: get(filedChats) },
		get(activeOrganizationId)
	);
	chats.set(next.chats);
	pinnedChats.set(next.pinnedChats);
	filedChats.set(next.filedChats);
}
