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

export type ChatListContext = {
	organizationId?: string | null;
	folderId?: string | null;
};

const byUpdatedAt = (a: ChatListRow, b: ChatListRow) =>
	(b.updated_at ?? 0) - (a.updated_at ?? 0);

const without = (list: ChatListRow[], id: string) => list.filter((item) => item.id !== id);

export function applyChatListRow(
	row: ChatListRow | null | undefined,
	chats: ChatListRow[],
	pinnedChats: ChatListRow[],
	context: ChatListContext = {}
): { chats: ChatListRow[]; pinnedChats: ChatListRow[] } {
	if (!row?.id) return { chats, pinnedChats };
	if (row.removed || row.archived) {
		return { chats: without(chats, row.id), pinnedChats: without(pinnedChats, row.id) };
	}

	if (
		context.organizationId != null &&
		row.organization_id != null &&
		row.organization_id !== context.organizationId
	) {
		return { chats: without(chats, row.id), pinnedChats: without(pinnedChats, row.id) };
	}

	const next = { ...row, time_range: getTimeRange(row.updated_at) };
	// Pins are per user, so a row without `pinned` keeps the pin as it is. A
	// pinned chat also stays in its folder or in the chat list.
	const pinned = row.pinned ?? pinnedChats.some((item) => item.id === row.id);
	const nextPinned = pinned
		? [...without(pinnedChats, row.id), next].sort(byUpdatedAt)
		: without(pinnedChats, row.id);

	const viewingFolder = context.folderId != null && context.folderId !== '';
	// A scheduled-task run is listed under its task instead.
	if (viewingFolder ? row.folder_id !== context.folderId : row.folder_id || row.automation_id) {
		return { chats: without(chats, row.id), pinnedChats: nextPinned };
	}

	return {
		chats: [...without(chats, row.id), next].sort(byUpdatedAt),
		pinnedChats: nextPinned
	};
}

// The newest revision seen for each chat, and whether it removed the chat, so an
// older row from a snapshot or a late event cannot undo a newer one. Revisions
// only grow, so this is never reset.
const seen = new Map<string, { revision: number; removed: boolean }>();
// chat:list rows that arrive while a snapshot loads are applied after it.
let loading = 0;
let held: ChatListRow[] = [];

const gone = (row: ChatListRow) => !!(row.removed || row.archived);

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

/** Chats in folders: a row is listed while it has a folder. */
export function applyFiledRow(
	row: ChatListRow,
	filed: ChatListRow[],
	organizationId?: string | null
): ChatListRow[] {
	const rest = without(filed, row.id);
	const otherOrganization =
		organizationId != null && row.organization_id != null && row.organization_id !== organizationId;
	if (!row.folder_id || gone(row) || otherOrganization) return rest;
	return [...rest, row].sort(byUpdatedAt);
}

type Snapshot = {
	chats?: ChatListRow[];
	pinnedChats?: ChatListRow[];
	filedChats?: ChatListRow[];
};

// A row newer than the snapshot's stays as it is.
const keepNewer = (rows: ChatListRow[], current: ChatListRow[]) =>
	rows.flatMap((row) => (isStale(row) ? current.filter((item) => item.id === row.id) : [row]));

/**
 * Load sidebar rows from the server: `chats` replaces the list, or with `merge`
 * goes into it, and `pinnedChats` and `filedChats` replace their lists.
 */
export async function loadChatList<T extends Snapshot>(
	load: () => Promise<T>,
	{ merge = false } = {}
): Promise<T> {
	loading += 1;
	try {
		const snapshot = await load();
		const rows = [
			...(snapshot.pinnedChats ?? []),
			...(snapshot.filedChats ?? []),
			...(snapshot.chats ?? [])
		];
		const newer = rows.filter((row) => !isStale(row));
		if (snapshot.pinnedChats) {
			pinnedChats.set(keepNewer(snapshot.pinnedChats, get(pinnedChats) ?? []));
		}
		if (snapshot.filedChats) {
			filedChats.set(keepNewer(snapshot.filedChats, get(filedChats) ?? []));
		}
		if (snapshot.chats) {
			const page = keepNewer(snapshot.chats, get(chats) ?? []);
			const ids = new Set(page.map((row) => row.id));
			chats.set(
				merge
					? [...(get(chats) ?? []).filter((row) => !ids.has(row.id)), ...page].sort(byUpdatedAt)
					: page
			);
		}
		newer.forEach(remember);
		return snapshot;
	} finally {
		loading -= 1;
		if (!loading) {
			const rows = held;
			held = [];
			rows.forEach(putChatListRow);
		}
	}
}

/** Put a chat:list row into the sidebar lists. */
export function putChatListRow(row: ChatListRow | null | undefined) {
	if (!row?.id) return;
	if (loading) {
		held.push(row);
		return;
	}
	if (isStale(row)) return;
	remember(row);
	const next = applyChatListRow(row, get(chats) ?? [], get(pinnedChats) ?? [], {
		organizationId: get(activeOrganizationId),
		folderId: null
	});
	chats.set(next.chats);
	pinnedChats.set(next.pinnedChats);
	filedChats.set(applyFiledRow(row, get(filedChats) ?? [], get(activeOrganizationId)));
}
