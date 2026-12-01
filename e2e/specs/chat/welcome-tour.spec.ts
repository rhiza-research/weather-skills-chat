import { expect, test, type Page } from '@playwright/test';

const MAP = 'ghana_rainfall/ghana_rfe2_rainfall_2026-11-23_29.png';

async function takeTheTour(page: Page) {
	await page.goto('/');
	await page.locator('[data-tour="help"]').click();
	await page.getByRole('menuitem', { name: 'Take the tour' }).click();
	await expect(page.locator('.driver-popover')).toBeVisible({ timeout: 15_000 });
	const link = page.locator('#sidebar a[href^="/c/"]', { hasText: "Last week's rainfall in Ghana" });
	await expect(link).toHaveCount(1, { timeout: 15_000 });
	const id = (await link.getAttribute('href'))!.slice('/c/'.length);
	await page.keyboard.press('Escape');
	await expect(page.locator('.driver-popover')).toHaveCount(0);
	return id;
}

async function api(page: Page, method: string, path: string) {
	return page.evaluate(
		async ([method, path]) => {
			const res = await fetch(path, {
				method,
				headers: { authorization: `Bearer ${localStorage.token}` }
			});
			return { status: res.status, body: await res.json().catch(() => null) };
		},
		[method, path]
	);
}

test('the tour gives the user an example chat with its files, and makes it again once deleted', async ({
	page
}) => {
	const first = await takeTheTour(page);

	const files = await api(page, 'GET', `/api/v1/chats/${first}/artifacts`);
	expect(files.status).toBe(200);
	expect(JSON.stringify(files.body)).toContain(MAP);

	// The parts the tour points at in the chat. If these go missing after a change to how chats
	// are shown, update scripts/build_welcome_chat.py and run it again.
	await page.goto(`/c/${first}`);
	await expect(page.locator('[data-tour="skill-steps"]').first()).toBeVisible({ timeout: 15_000 });
	await expect(page.locator('[data-tour="provenance"]')).toBeVisible({ timeout: 15_000 });
	await expect(page.locator(`img[alt="${MAP}"]`)).toBeVisible({ timeout: 15_000 });

	// Running the tour again reuses the copy.
	expect(await takeTheTour(page)).toBe(first);

	expect((await api(page, 'DELETE', `/api/v1/chats/${first}`)).body).toBe(true);
	const again = await takeTheTour(page);
	expect(again).not.toBe(first);
	expect((await api(page, 'GET', `/api/v1/chats/${again}`)).status).toBe(200);

	await api(page, 'DELETE', `/api/v1/chats/${again}`);
});
