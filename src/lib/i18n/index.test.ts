import i18next from 'i18next';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { initI18n, serverText } from './index';

// Start the app's i18n in a browser with this saved choice and these languages.
const start = async (saved: string | undefined, browserLanguages: string[]) => {
	const store = new Map<string, string>(saved ? [['locale', saved]] : []);
	const localStorage = {
		getItem: (key: string) => store.get(key) ?? null,
		setItem: (key: string, value: string) => void store.set(key, value),
		removeItem: (key: string) => void store.delete(key)
	};
	vi.stubGlobal('localStorage', localStorage);
	vi.stubGlobal('window', { localStorage, location: { search: '' } });
	vi.stubGlobal('navigator', { languages: browserLanguages });
	vi.stubGlobal('document', { documentElement: { setAttribute: () => {} } });

	// i18next is one shared instance, so each start waits for its own init to finish.
	const ready = new Promise((resolve) => i18next.on('initialized', resolve));
	initI18n(saved);
	await ready;
	return { language: i18next.language, saved: store.get('locale') };
};

describe('initI18n', () => {
	afterEach(() => vi.unstubAllGlobals());

	it('keeps a saved language the picker offers', async () => {
		expect((await start('es-ES', ['de-DE'])).language).toBe('es-ES');
	});

	it('replaces a saved language the picker no longer offers', async () => {
		expect(await start('de-DE', ['de-DE', 'fr-CA'])).toEqual({
			language: 'fr-FR',
			saved: 'fr-FR'
		});
	});

	it('does not load a kept locale folder for a browser in that language', async () => {
		expect((await start(undefined, ['it-IT', 'it'])).language).toBe('en-US');
	});
});

describe('serverText', () => {
	it('translates a server message that is a locale key, filling in its values', async () => {
		const i18n = i18next.createInstance();
		await i18n.init({
			lng: 'fr-FR',
			resources: {
				'fr-FR': {
					translation: {
						'Model not found': 'Modèle introuvable',
						'Still waiting for model… ({{elapsed}}s)': 'Toujours en attente du modèle… ({{elapsed}} s)'
					}
				}
			}
		});
		expect(serverText(i18n, 'Model not found')).toBe('Modèle introuvable');
		expect(serverText(i18n, 'Still waiting for model… ({{elapsed}}s)', { elapsed: 7 })).toBe(
			'Toujours en attente du modèle… (7 s)'
		);
	});

	it('fills in a template whose translation is empty, as in en-US', async () => {
		const i18n = i18next.createInstance();
		await i18n.init({
			lng: 'en-US',
			returnEmptyString: false,
			resources: { 'en-US': { translation: { 'Still waiting for model… ({{elapsed}}s)': '' } } }
		});
		expect(serverText(i18n, 'Still waiting for model… ({{elapsed}}s)', { elapsed: 7 })).toBe(
			'Still waiting for model… (7s)'
		);
		// Text with separators that is not a key still shows as sent.
		expect(serverText(i18n, 'Running tool: fetch.py', { done: false })).toBe('Running tool: fetch.py');
	});

	it('leaves any other text as the server sent it', async () => {
		const i18n = i18next.createInstance();
		await i18n.init({ lng: 'fr-FR', resources: {} });
		expect(serverText(i18n, 'Provider said: {{x}} failed.')).toBe('Provider said: {{x}} failed.');
		expect(serverText(i18n, 42)).toBe(42);
	});
});
