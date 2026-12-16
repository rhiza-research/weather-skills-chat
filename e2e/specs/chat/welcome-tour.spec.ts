import { expect, test, type Page } from '@playwright/test';

const MAP = 'ghana_rainfall/ghana_rfe2_rainfall_2026-11-23_29.png';

/** Starts the tour from the ? menu and returns the example chat it made. */
async function startTour(page: Page) {
	await page.goto('/');
	await page.locator('[data-tour="help"]').click();
	await page.getByRole('menuitem', { name: 'Take the tour' }).click();
	await expect(page.locator('.driver-popover')).toBeVisible({ timeout: 15_000 });
	const link = page.locator('#sidebar a[href^="/c/"]', { hasText: 'Welcome chat' });
	await expect(link).toHaveCount(1, { timeout: 15_000 });
	return (await link.getAttribute('href'))!.slice('/c/'.length);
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

test('the tour gives the user an example chat with its files, and removes it when it ends', async ({
	page
}) => {
	const id = await startTour(page);
	const files = await api(page, 'GET', `/api/v1/chats/${id}/artifacts`);
	expect(files.status).toBe(200);
	expect(JSON.stringify(files.body)).toContain(MAP);

	await page.keyboard.press('Escape');
	await expect(page.locator('.driver-popover')).toHaveCount(0);
	await expect
		.poll(async () => (await api(page, 'GET', `/api/v1/chats/${id}`)).status)
		.not.toBe(200);
	await expect(page.locator('#sidebar a', { hasText: 'Welcome chat' })).toHaveCount(0);
});

test('the example chat shows the parts the tour points at', async ({ page }) => {
	const id = await startTour(page);
	// Leaving the page ends the tour without removing the chat, as closing the tab does.
	await page.goto(`/c/${id}`);
	// If these go missing after a change to how chats are shown, update
	// scripts/build_welcome_chat.py and run it again.
	await expect(page.locator('[data-tour="skill-steps"]').first()).toBeVisible({ timeout: 15_000 });
	await expect(page.locator('[data-tour="provenance"]')).toBeVisible({ timeout: 15_000 });
	// The map loads as it comes into view, as when the tour points at its provenance.
	await page.locator('[data-tour="provenance"]').scrollIntoViewIfNeeded();
	await expect(page.locator(`img[alt="${MAP}"]`)).toBeVisible({ timeout: 15_000 });

	// A tour cut short leaves the copy, and the next tour reuses it.
	expect(await startTour(page)).toBe(id);
	await page.keyboard.press('Escape');
	await expect(page.locator('#sidebar a', { hasText: 'Welcome chat' })).toHaveCount(0);
});
