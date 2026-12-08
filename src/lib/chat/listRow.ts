import { get } from 'svelte/store';
import { getTimeRange } from '$lib/utils';
import { activeOrganizationId, chats, pinnedChats } from '$lib/stores';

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

/** Put a chat:list row, or a chat this tab just changed, into the sidebar lists. */
export function putChatListRow(row: (ChatListRow & { chat?: unknown }) | null | undefined) {
	if (!row?.id) return;
	// A chat response also carries the transcript, which the list does not keep.
	const { chat: _transcript, ...fields } = row;
	const next = applyChatListRow(fields, get(chats) ?? [], get(pinnedChats) ?? [], {
		organizationId: get(activeOrganizationId),
		folderId: null
	});
	chats.set(next.chats);
	pinnedChats.set(next.pinnedChats);
}
