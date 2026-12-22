import { expect, test } from '@playwright/test';
import { seedChat } from '../../chats';

test('a link to a chat that cannot be opened lands on a working new chat', async ({ page }) => {
	// Makes sure the e2e model exists, so a new chat has one to select.
	await seedChat('model for a new chat', 'unused');
	// One tool, so the count shows whether the new chat turned its tools on.
	await page.route('**/api/v1/tool_summary', (route) =>
		route.fulfill({ json: [{ id: 'e2e_tool', name: 'E2E tool', meta: {} }] })
	);

	await page.goto(`/c/${crypto.randomUUID()}`);

	await expect(page).toHaveURL(/\/$/);
	await expect(page.locator('#model-selector-0-button')).toContainText('E2E Sender');
	await expect(page.getByRole('button', { name: 'Available Tools' })).toHaveText('1');
});
