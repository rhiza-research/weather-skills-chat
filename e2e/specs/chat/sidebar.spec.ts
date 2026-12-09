import { expect, test, type APIRequestContext } from '@playwright/test';
import { ageChat, clearChats, seedChat, sendTurn, type SeededChat } from '../../chats';
import { listing, openSidebar, waitForSocket } from '../../helpers';

function expectOneSection(rows: { sections: string[] }, name: string) {
	expect(rows.sections.filter((section) => section === name)).toHaveLength(1);
}

test('chatting with an older chat moves it into Today on every open page', async ({ page }) => {
	await clearChats();
	const today = await seedChat('listed today', 'today reply');
	const extraToday = await seedChat('also today', 'another today reply');
	const moving = await seedChat('moves to today', 'older reply');
	const staying = await seedChat('stays previous', 'still previous');
	await ageChat(staying.token, staying.id, 3);
	await ageChat(moving.token, moving.id, 5);

	const other = await page.context().newPage();
	const thisSocket = waitForSocket(page);
	const otherSocket = waitForSocket(other);
	await page.goto(`/c/${moving.id}`);
	await other.goto(`/c/${today.id}`);
	await thisSocket;
	await otherSocket;
	await openSidebar(page);
	await openSidebar(other);

	const ids = [today.id, extraToday.id, moving.id, staying.id];
	for (const tab of [page, other]) {
		await expect
			.poll(async () => {
				const rows = await listing(tab);
				return ids.every((id) => rows.chats.some((chat) => chat.id === id));
			})
			.toBe(true);
		const before = await listing(tab);
		expectOneSection(before, 'Today');
		expectOneSection(before, 'Previous 7 days');
		const moved = before.chats.filter((chat) => chat.id === moving.id);
		expect(moved).toHaveLength(1);
		expect(moved[0].section).toBe('Previous 7 days');
		expect(before.chats.find((chat) => chat.id === staying.id)?.section).toBe('Previous 7 days');
		expect(before.chats.find((chat) => chat.id === today.id)?.section).toBe('Today');
	}

	await sendTurn(moving.token, moving.id, 'bump this chat into today');

	for (const tab of [page, other]) {
		await expect
			.poll(async () => {
				const after = await listing(tab);
				const copies = after.chats.filter((chat) => chat.id === moving.id);
				return {
					todays: after.sections.filter((section) => section === 'Today').length,
					previous: after.sections.filter((section) => section === 'Previous 7 days').length,
					copies: copies.length,
					section: copies[0]?.section ?? '',
					firstToday: after.chats.find((chat) => chat.section === 'Today')?.id ?? ''
				};
			})
			.toEqual({
				todays: 1,
				previous: 1,
				copies: 1,
				section: 'Today',
				firstToday: moving.id
			});
		const after = await listing(tab);
		expect(after.chats.find((chat) => chat.id === staying.id)?.section).toBe('Previous 7 days');
		expect(after.chats.find((chat) => chat.id === today.id)?.section).toBe('Today');
	}
});

test('pinning from the chat menu adds the chat to Pinned without reloading the lists', async ({
	page
}) => {
	await clearChats();
	const chat = await seedChat('pin me', 'pinned reply');
	// The sidebar hears the change over the socket.
	const socket = waitForSocket(page);
	await page.goto(`/c/${chat.id}`);
	await socket;
	await openSidebar(page);
	const sectionsOf = async () =>
		(await listing(page)).chats
			.filter((row) => row.id === chat.id)
			.map((row) => row.section)
			.sort();
	await expect.poll(sectionsOf).toEqual(['Today']);

	const reloads: string[] = [];
	page.on('request', (request) => {
		const url = new URL(request.url());
		// A later page can still load to fill the space the chat leaves.
		const reload =
			url.pathname === '/api/v1/chats/'
				? url.searchParams.get('page') === '1'
				: /^\/api\/v1\/chats\/([^/]+\/)?pinned$/.test(url.pathname);
		if (request.method() === 'GET' && reload) reloads.push(url.pathname + url.search);
	});
	const row = page.locator(`#sidebar a[href="/c/${chat.id}"]`).locator('..');
	await row.hover();
	await row.getByLabel('Chat Menu').click();
	const pinned = page.waitForResponse((response) => response.url().endsWith(`/${chat.id}/pin`));
	await page.getByRole('menuitem', { name: 'Pin', exact: true }).click();
	await pinned;

	// Pinned sits above the date groups; the chat stays in Today too.
	await expect.poll(sectionsOf).toEqual(['', 'Today']);
	await expect(page.locator('#sidebar').getByRole('button', { name: 'Pinned' })).toBeVisible();
	expect(reloads).toEqual([]);

	await page.keyboard.press('Escape');
	await expect(page.getByRole('menu')).toHaveCount(0);
	const pinnedRow = page.locator(`#sidebar a[href="/c/${chat.id}"]`).first().locator('..');
	await pinnedRow.hover();
	await pinnedRow.getByLabel('Chat Menu').click();
	await page.getByRole('menuitem', { name: 'Rename', exact: true }).click();
	await page.locator('#sidebar input:focus').fill('renamed pin');
	await page.keyboard.press('Enter');
	await expect
		.poll(async () => (await listing(page)).chats.filter((row) => row.title === 'renamed pin').length)
		.toBe(2);
	expect(await sectionsOf()).toEqual(['', 'Today']);
});

/** Put the chat in a new, open folder, the only one, so the sidebar does not scroll. */
async function fileChat(request: APIRequestContext, chat: SeededChat) {
	const headers = { authorization: `Bearer ${chat.token}` };
	for (const old of await (await request.get('/api/v1/folders/', { headers })).json()) {
		await request.delete(`/api/v1/folders/${old.id}`, { headers });
	}
	const folder = await (
		await request.post('/api/v1/folders/', { headers, data: { name: 'Folder' } })
	).json();
	await request.post(`/api/v1/folders/${folder.id}/update/expanded`, {
		headers,
		data: { is_expanded: true }
	});
	await request.post(`/api/v1/chats/${chat.id}/folder`, {
		headers,
		data: { folder_id: folder.id }
	});
	return folder;
}

test('a chat in a folder shows a rename made elsewhere without a reload', async ({
	page,
	request
}) => {
	await clearChats();
	const chat = await seedChat('filed chat', 'filed reply');
	const headers = { authorization: `Bearer ${chat.token}` };
	await fileChat(request, chat);

	const socket = waitForSocket(page);
	await page.goto('/');
	await socket;
	await openSidebar(page);
	const row = page.locator(`#sidebar a[href="/c/${chat.id}"]`);
	await expect(row).toContainText('filed chat');

	await request.post(`/api/v1/chats/${chat.id}`, {
		headers,
		data: { chat: { title: 'renamed elsewhere' } }
	});
	await expect(row).toContainText('renamed elsewhere');
});

test('dragging a chat moves it out of its folder, onto Pinned, and back off Pinned', async ({
	page,
	request
}) => {
	await clearChats();
	const moving = await seedChat('dragged chat', 'dragged reply');
	const other = await seedChat('already pinned', 'pinned reply');
	const folder = await fileChat(request, moving);
	await request.post(`/api/v1/chats/${other.id}/pin`, {
		headers: { authorization: `Bearer ${moving.token}` }
	});

	const socket = waitForSocket(page);
	await page.goto('/');
	await socket;
	await openSidebar(page);
	const sidebar = page.locator('#sidebar');
	const rows = sidebar.locator(`a[href="/c/${moving.id}"]`);
	const inFolder = sidebar
		.locator('div[draggable="true"]', { has: page.locator(`#folder-${folder.id}-button`) })
		.locator(`a[href="/c/${moving.id}"]`);
	const sections = async () =>
		(await listing(page)).chats
			.filter((row) => row.id === moving.id)
			.map((row) => row.section)
			.sort();
	const drag = (row: typeof rows, target: string) =>
		row
			.locator('xpath=ancestor::*[@draggable="true"][1]')
			.dragTo(sidebar.getByRole('button', { name: target, exact: true }));

	await expect(inFolder).toHaveCount(1);

	await drag(rows.first(), 'Private chats');
	await expect(inFolder).toHaveCount(0);
	await expect.poll(sections).toEqual(['Today']);

	await drag(rows.first(), 'Pinned');
	// Pinned sits above the date groups; the chat stays in Today too.
	await expect.poll(sections).toEqual(['', 'Today']);

	await drag(rows.first(), 'Private chats');
	await expect.poll(sections).toEqual(['Today']);
});

test('a chat started from the composer appears in the sidebar', async ({ page }) => {
	await clearChats();
	await seedChat('existing chat', 'existing reply');
	// The reply never arrives; the chat is stored when the message is sent.
	await page.route('**/api/chat/completions', (route) =>
		route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ status: true, task_id: 'e2e-task' })
		})
	);
	const socket = waitForSocket(page);
	await page.goto('/');
	await socket;
	await openSidebar(page);

	await page.locator('#chat-input').fill('a brand new question');
	await page.locator('#chat-input').press('Enter');
	await expect(page).toHaveURL(/\/c\/[^/]+$/);
	const id = new URL(page.url()).pathname.split('/').pop();
	await expect(page.locator(`#sidebar a[href="/c/${id}"]`)).toBeVisible();
});
