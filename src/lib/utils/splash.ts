import { startShellSnapshots } from './shellSnapshot';

let revealed = false;

/** Fade from the placeholder to the app; no animation when reduced motion is preferred, or when
 * the previous release's last frame fades into the app instead (src/app.html). */
const fadeOut = (remove: () => void) => {
	const splash = document.getElementById('splash-screen');
	const held = document.documentElement.classList.contains('boot-held');
	if (!splash || held || matchMedia('(prefers-reduced-motion: reduce)').matches) {
		remove();
		return;
	}
	splash.style.transition = 'opacity 200ms ease-out';
	splash.style.opacity = '0';
	splash.style.pointerEvents = 'none';
	setTimeout(remove, 220);
};

const stylesReady = () => {
	const links = [...document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]')];
	return Promise.all(
		links.map(
			(link) =>
				new Promise<void>((resolve) => {
					if (link.sheet) {
						resolve();
						return;
					}
					link.addEventListener('load', () => resolve(), { once: true });
					link.addEventListener('error', () => resolve(), { once: true });
				})
		)
	);
};

const nextPaint = () => new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));

/** Lift the boot splash after the destination page's CSS is applied. */
export const revealApp = () => {
	if (revealed || typeof document === 'undefined') return;
	revealed = true;
	void stylesReady()
		.then(() => nextPaint())
		.then(() => {
			document.documentElement.classList.remove('boot-progress');
		})
		.then(() => nextPaint())
		.then(() => nextPaint())
		.then(() => {
			// The composer takes over anything typed into the placeholder's field.
			window.dispatchEvent(new Event('wsc:reveal'));
			fadeOut(() => {
				document.getElementById('splash-screen')?.remove();
				document.documentElement.classList.remove(
					'boot-shell',
					'boot-auth',
					'boot-held',
					'shell-sidebar',
					'shell-chat',
					'shell-page',
					'shell-no-composer',
					'shell-snapped'
				);
			});
			startShellSnapshots();
		});
};
