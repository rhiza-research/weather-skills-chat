import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { get } from 'svelte/store';
import { expect, test } from 'vitest';
import { chats, filedChats, pinnedChats } from '$lib/stores';
import { applyChatListRow, loadChatList, putChatListRow } from './listRow';

const layoutSource = readFileSync(
	resolve(dirname(fileURLToPath(import.meta.url)), '../../routes/+layout.svelte'),
	'utf8'
);

const orgA = 'org-a';
const orgB = 'org-b';

const row = (id: string, extra: Record<string, unknown> = {}) => ({
	id,
	organization_id: orgA,
	updated_at: 100,
	title: id,
	...extra
});

test('a chat:list row from another organization is ignored', () => {
	const existing = [row('keep')];
	const next = applyChatListRow(row('foreign', { organization_id: orgB, updated_at: 200 }), existing, [], {
		organizationId: orgA
	});
	expect(next.chats.map((item) => item.id)).toEqual(['keep']);
});

test('a filed chat is not added to the unfiled list', () => {
	const existing = [row('keep')];
	const next = applyChatListRow(row('filed', { folder_id: 'folder-1', updated_at: 200 }), existing, [], {
		organizationId: orgA,
		folderId: null
	});
	expect(next.chats.map((item) => item.id)).toEqual(['keep']);
});

test('a chat that moves into a folder is removed from the unfiled list', () => {
	const existing = [row('filed'), row('keep')];
	const next = applyChatListRow(
		row('filed', { folder_id: 'folder-1', updated_at: 200 }),
		existing,
		[],
		{ organizationId: orgA, folderId: null }
	);
	expect(next.chats.map((item) => item.id)).toEqual(['keep']);
});

test('rows stay ordered by updated_at instead of always jumping to the top', () => {
	const existing = [row('newer', { updated_at: 300 }), row('older', { updated_at: 100 })];
	const next = applyChatListRow(row('older', { updated_at: 150 }), existing, [], {
		organizationId: orgA
	});
	expect(next.chats.map((item) => item.id)).toEqual(['newer', 'older']);
});

test('the app sidebar applies chat:list rows through putChatListRow', () => {
	expect(layoutSource).toMatch(/putChatListRow/);
	expect(layoutSource).toMatch(/from ['\"]\$lib\/chat\/listRow['\"]/);
});

test('a removed row leaves both the chat list and the pinned list', () => {
	const next = applyChatListRow(
		{ id: 'gone', removed: true },
		[row('gone'), row('keep')],
		[row('gone', { pinned: true })],
		{ organizationId: orgA }
	);
	expect(next.chats.map((item) => item.id)).toEqual(['keep']);
	expect(next.pinnedChats).toEqual([]);
});

test('a pinned chat that has a folder stays in the pinned list', () => {
	const next = applyChatListRow(
		row('kept', { pinned: true, folder_id: 'folder' }),
		[],
		[row('kept', { pinned: true })],
		{ organizationId: orgA }
	);
	expect(next.pinnedChats.map((item) => item.id)).toEqual(['kept']);
});

test('a pinned chat in a folder stays under Pinned and out of the unfiled list', () => {
	const next = applyChatListRow(
		row('shared', { folder_id: 'team-folder', updated_at: 200 }),
		[row('keep')],
		[row('shared')],
		{ organizationId: orgA, folderId: null }
	);
	expect(next.chats.map((item) => item.id)).toEqual(['keep']);
	expect(next.pinnedChats.map((item) => item.id)).toEqual(['shared']);
});

test('an explicit unpin takes the chat off Pinned', () => {
	const next = applyChatListRow(row('mine', { pinned: false }), [], [row('mine')], {
		organizationId: orgA
	});
	expect(next.chats.map((item) => item.id)).toEqual(['mine']);
	expect(next.pinnedChats).toEqual([]);
});

test('a pinned chat with no folder shows under Pinned and in the chat list', () => {
	const next = applyChatListRow(row('mine', { updated_at: 200 }), [row('keep')], [row('mine')], {
		organizationId: orgA
	});
	expect(next.chats.map((item) => item.id)).toEqual(['mine', 'keep']);
	expect(next.pinnedChats.map((item) => item.id)).toEqual(['mine']);
});

test('a scheduled-task run chat stays out of the chat list, pinned or not', () => {
	const run = row('run', { automation_id: 'task-1', updated_at: 200 });
	const next = applyChatListRow(run, [row('keep')], [], { organizationId: orgA, folderId: null });
	expect(next.chats.map((item) => item.id)).toEqual(['keep']);

	const pinned = applyChatListRow({ ...run, pinned: true }, [row('keep')], [], {
		organizationId: orgA,
		folderId: null
	});
	expect(pinned.chats.map((item) => item.id)).toEqual(['keep']);
	expect(pinned.pinnedChats.map((item) => item.id)).toEqual(['run']);

	const unpinned = applyChatListRow({ ...run, pinned: false }, [row('keep')], pinned.pinnedChats, {
		organizationId: orgA,
		folderId: null
	});
	expect(unpinned.chats.map((item) => item.id)).toEqual(['keep']);
	expect(unpinned.pinnedChats).toEqual([]);
});

const listed = () => (get(chats) ?? []).map((item) => `${item.id}:${item.title}`);

test('a chat:list row that arrives while the list loads is applied after it', async () => {
	let respond = (_: unknown) => {};
	const loading = loadChatList(() => new Promise<any>((resolve) => (respond = resolve)));
	putChatListRow(row('r1', { title: 'renamed', revision: 2 }));
	respond({ chats: [row('r1', { title: 'old', revision: 1 })], pinnedChats: [] });
	await loading;
	expect(listed()).toEqual(['r1:renamed']);
});

test('a late row older than the one shown is ignored', async () => {
	await loadChatList(async () => ({ chats: [row('r2', { title: 'new', revision: 3 })] }));
	putChatListRow(row('r2', { title: 'old', revision: 2 }));
	expect(listed()).toEqual(['r2:new']);
});

test('a later page does not bring back a deleted chat or list a chat twice', async () => {
	const page = () => [row('r3', { revision: 1 }), row('r4', { revision: 1, updated_at: 90 })];
	await loadChatList(async () => ({ chats: page() }));
	putChatListRow({ id: 'r3', removed: true, revision: 1 });
	await loadChatList(async () => ({ chats: page() }), { merge: true });
	expect(listed()).toEqual(['r4:r4']);
});

test('a refresh keeps a pinned row newer than its own', async () => {
	await loadChatList(async () => ({ chats: [], pinnedChats: [row('p', { revision: 1 })] }));
	putChatListRow(row('p', { title: 'renamed', revision: 2 }));
	await loadChatList(async () => ({ pinnedChats: [row('p', { revision: 1 })] }), { merge: true });
	expect(get(pinnedChats).map((item) => item.title)).toEqual(['renamed']);
});

test('rows without a revision are applied as before', async () => {
	await loadChatList(async () => ({ chats: [row('r5', { title: 'new', revision: 3 })] }));
	putChatListRow(row('r5', { title: 'unversioned' }));
	expect(listed()).toEqual(['r5:unversioned']);
});

const filed = () => get(filedChats).map((item) => `${item.id}:${item.title}`);

test('a chat moved into a folder is listed there and leaves it when moved out', async () => {
	await loadChatList(async () => ({ chats: [row('m', { revision: 1 })], filedChats: [] }));
	putChatListRow(row('m', { folder_id: 'f', revision: 2 }));
	expect([listed(), filed()]).toEqual([[], ['m:m']]);
	putChatListRow(row('m', { folder_id: null, revision: 3 }));
	expect([listed(), filed()]).toEqual([['m:m'], []]);
});

test('a chat in a folder is renamed or removed there by chat:list rows', async () => {
	await loadChatList(async () => ({ filedChats: [row('f1', { folder_id: 'f', revision: 1 })] }));
	putChatListRow(row('f1', { folder_id: 'f', title: 'renamed', revision: 2 }));
	// A folder load that started before the rename does not undo it.
	await loadChatList(async () => ({ filedChats: [row('f1', { folder_id: 'f', revision: 1 })] }));
	expect(filed()).toEqual(['f1:renamed']);
	putChatListRow({ id: 'f1', removed: true, revision: 2 });
	expect(filed()).toEqual([]);
});
