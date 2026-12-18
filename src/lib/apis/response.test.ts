import i18next from 'i18next';
import { expect, test } from 'vitest';
import { parseApiError } from './response';

const jsonResponse = (status: number, body: unknown) =>
	new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});

test('a 409 keeps the server revision so the tab can adopt it', async () => {
	const error = await parseApiError(
		jsonResponse(409, {
			detail: { message: 'Another user has edited the chat. Please try again.', revision: 11 }
		})
	);
	expect(error.status).toBe(409);
	expect(error.revision).toBe(11);
	expect(String(error.detail)).toMatch(/another user has edited the chat/i);
});

test('a busy-chat write error stays user-readable', async () => {
	const error = await parseApiError(
		jsonResponse(409, {
			detail: {
				message: 'This chat is being edited by another window. Please try again shortly.'
			}
		})
	);
	expect(String(error.detail)).toMatch(/another window/i);
	expect(String(error.detail)).not.toMatch(/^409$/);
});

test('a 503 says it is our server and how long to wait', async () => {
	const error = await parseApiError(
		new Response('<html><h1>Unavailable</h1></html>', { status: 503 })
	);
	expect(error.status).toBe(503);
	expect(String(error.detail)).toMatch(/our server.*about two minutes/i);
});

test('a message the server built from a template comes back in the user language', async () => {
	await i18next.init({
		lng: 'fr-FR',
		resources: {
			'fr-FR': {
				translation: {
					'The model provider ({{provider}}) could not be reached. Try again in a moment.':
						'Le fournisseur du modèle ({{provider}}) est injoignable. Réessayez dans un instant.'
				}
			}
		}
	});
	const body = (key: string) => ({
		detail: 'The model provider (Acme) could not be reached. Try again in a moment.',
		localized: { key, values: { provider: 'Acme' } }
	});
	const translated = await parseApiError(
		jsonResponse(502, body('The model provider ({{provider}}) could not be reached. Try again in a moment.'))
	);
	expect(translated.detail).toBe('Le fournisseur du modèle (Acme) est injoignable. Réessayez dans un instant.');
	// Without a translation the English text stays.
	const untranslated = await parseApiError(jsonResponse(502, body('No such key {{provider}}')));
	expect(untranslated.detail).toBe('The model provider (Acme) could not be reached. Try again in a moment.');
});
