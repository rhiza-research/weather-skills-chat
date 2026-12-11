/// <reference types="@sveltejs/kit" />
/// <reference lib="webworker" />
// App pages, the sign-in page and the files their first load needs come from a cache, so a
// returning visit paints without waiting for the network. Each release is fetched in the
// background and used from the next load.
import { version } from '$service-worker';

const sw = self as unknown as ServiceWorkerGlobalScope;
const PREFIX = 'app-shell-';
const CACHE = PREFIX + version;

// The page's boot manifest (scripts/boot-manifest.mjs): first-load files and app pages.
const manifest = (html: string) => {
	const json = html.match(/<script id="wsc-boot-routes"[^>]*>(.*?)<\/script>/s)?.[1];
	return json ? JSON.parse(json) : null;
};
let appSegments: string[] | null = null;

sw.addEventListener('install', (event) => {
	event.waitUntil(
		(async () => {
			const page = await fetch('/', { cache: 'no-cache' });
			const boot = page.ok && manifest(await page.clone().text());
			// No manifest under `vite dev`: nothing is cached and every request goes to the network.
			if (!boot) return;
			// Mid-rollout, '/' can come from a server still on another release; retry on a later visit.
			if (boot.version !== version) throw new Error('service worker: page is another release');
			const cache = await caches.open(CACHE);
			await cache.addAll(boot.files.map(([file]: [string]) => file));
			await cache.put('/', page);
			await sw.skipWaiting();
		})()
	);
});

sw.addEventListener('activate', (event) => {
	event.waitUntil(
		caches
			.keys()
			.then((keys) =>
				Promise.all(
					keys
						.filter((key) => key.startsWith(PREFIX) && key !== CACHE)
						.map((key) => caches.delete(key))
				)
			)
	);
});

sw.addEventListener('fetch', (event) => {
	const { request } = event;
	const url = new URL(request.url);
	if (request.method !== 'GET' || url.origin !== sw.location.origin) return;

	if (request.mode === 'navigate') {
		event.respondWith(
			(async () => {
				const page = await caches.match('/', { cacheName: CACHE });
				if (page) {
					appSegments ??= manifest(await page.clone().text())?.appSegments ?? [];
					const segment = url.pathname.split('/')[1];
					if (!segment || segment === 'auth' || appSegments!.includes(segment)) return page;
				}
				return fetch(request);
			})()
		);
	} else if (url.pathname.startsWith('/_app/immutable/')) {
		event.respondWith(caches.match(request).then((hit) => hit ?? fetch(request)));
	}
});
