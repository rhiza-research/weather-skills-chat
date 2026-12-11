import { expect, test } from '@playwright/test';

// The composer starts as a plain textarea and becomes the rich editor once that has loaded.
test('the composer keeps what was typed while the editor loads', async ({ page }) => {
	await page.goto('/');
	await page.locator('#chat-input').click();
	await page.keyboard.type('first line', { delay: 20 });
	await page.keyboard.press('Shift+Enter');
	await page.keyboard.type('second line', { delay: 20 });
	await expect(page.locator('#chat-input.ProseMirror')).toBeFocused();
	await page.keyboard.type(' end');
	await expect(page.locator('#chat-input')).toHaveJSProperty(
		'innerText',
		'first line\nsecond line end'
	);
});
