import { expect, test } from '@playwright/test';

test.use({ serviceWorkers: 'allow' });

test('a return visit opens from the service worker, and the API still needs the network', async ({
	page,
	context
}) => {
	await page.goto('/');
	await page.evaluate(() => navigator.serviceWorker.ready);
	expect((await page.goto('/'))?.fromServiceWorker()).toBe(true);

	await context.setOffline(true);
	expect((await page.goto('/'))?.ok()).toBe(true);
	await expect(page.goto('/api/version')).rejects.toThrow();
});
