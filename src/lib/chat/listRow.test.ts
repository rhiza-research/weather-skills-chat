import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from 'vitest';
import { applyChatListRow } from './listRow';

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
