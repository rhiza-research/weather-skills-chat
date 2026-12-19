import i18next from 'i18next';
import resourcesToBackend from 'i18next-resources-to-backend';
import LanguageDetector from 'i18next-browser-languagedetector';
import type { i18n as i18nType, TOptions } from 'i18next';
import { writable } from 'svelte/store';
import languages from './locales/languages.json';
import { loadDayjsLocale } from '$lib/dayjs';

const createI18nStore = (i18n: i18nType) => {
	const i18nWritable = writable(i18n);

	i18n.on('initialized', () => {
		i18nWritable.set(i18n);
	});
	i18n.on('loaded', () => {
		i18nWritable.set(i18n);
	});
	i18n.on('added', () => i18nWritable.set(i18n));
	i18n.on('languageChanged', () => {
		i18nWritable.set(i18n);
		// Relative times follow the language once its dayjs locale has loaded.
		loadDayjsLocale(i18n.languages).then(
			() => i18nWritable.set(i18n),
			(error) => console.error('Could not load dayjs locale:', error)
		);
	});
	return i18nWritable;
};

const createIsLoadingStore = (i18n: i18nType) => {
	const isLoading = writable(false);

	// if loaded resources are empty || {}, set loading to true
	i18n.on('loaded', (resources) => {
		// console.log('loaded:', resources);
		Object.keys(resources).length !== 0 && isLoading.set(false);
	});

	// if resources failed loading, set loading to true
	i18n.on('failedLoading', () => {
		isLoading.set(true);
	});

	return isLoading;
};

export const initI18n = (defaultLocale?: string | undefined) => {
	// Locale folders left out of languages.json are kept for later but never load.
	const supportedLngs = languages.map((language) => language.code);
	// A saved choice that has left the picker gives way to the browser's languages.
	if (defaultLocale && !supportedLngs.includes(defaultLocale)) defaultLocale = undefined;

	let detectionOrder = defaultLocale
		? ['querystring', 'localStorage']
		: ['querystring', 'localStorage', 'navigator'];
	let fallbackDefaultLocale = defaultLocale ? [defaultLocale] : ['en-US'];

	const loadResource = (language: string, namespace: string) =>
		import(`./locales/${language}/${namespace}.json`);

	i18next
		.use(resourcesToBackend(loadResource))
		.use(LanguageDetector)
		.init({
			debug: false,
			detection: {
				order: detectionOrder,
				caches: ['localStorage'],
				lookupQuerystring: 'lang',
				lookupLocalStorage: 'locale'
			},
			supportedLngs,
			fallbackLng: {
				default: fallbackDefaultLocale
			},
			ns: 'translation',
			returnEmptyString: false,
			interpolation: {
				escapeValue: false // not needed for svelte as it escapes by default
			}
		});

	const lang = i18next?.language || defaultLocale || 'en-US';
	document.documentElement.setAttribute('lang', lang);
};

const i18n = createI18nStore(i18next);
const isLoadingStore = createIsLoadingStore(i18next);

export const getLanguages = async () => languages;
export const changeLanguage = (lang: string) => {
	document.documentElement.setAttribute('lang', lang);
	i18next.changeLanguage(lang);
};

// The server writes its messages in English, the locale key, so one with a key shows translated.
// A template with values is filled in even untranslated: en-US keys map to "", which exists() treats as missing.
export const serverText = <T>(i18n: i18nType, text: T, values?: TOptions | null): T | string =>
	typeof text !== 'string'
		? text
		: values
			? i18n.t(text, { ...values, defaultValue: text })
			: i18n.exists(text)
				? i18n.t(text)
				: text;

// A message the server built from a template sends it with its values: build it in the user's language.
export const localizedText = <T>(
	i18n: i18nType,
	text: T,
	localized?: { key: string; values?: TOptions } | null
): T | string => (localized && i18n.exists(localized.key) ? i18n.t(localized.key, localized.values) : text);

export default i18n;
export const isLoading = isLoadingStore;
