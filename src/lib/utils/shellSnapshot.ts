// Records where the app's chrome sits as plain boxes (geometry only, never text), so the boot
// script in src/app.html draws the next load's placeholder there.

export const SHELL_SNAPSHOT_KEY = 'wsc-shell-v1';

/** 0 text line, 1 icon or image, 2 outlined box (the composer), 3 side panel */
type Item = [kind: 0 | 1 | 2 | 3, x: number, y: number, w: number, h: number, color?: string];

const MAX_ITEMS = 300;

// The app centers things on half pixels; whole pixels would shift them when it appears.
const px = (value: number) => Math.round(value * 10) / 10;

const routeKind = (path: string) =>
	path === '/' ? 'home' : path.split('/')[1] === 'c' ? 'chat' : 'page';

const visible = (el: Element) => {
	const check = (el as Element & { checkVisibility?: (o: object) => boolean }).checkVisibility;
	if (check) return check.call(el, { opacityProperty: true, visibilityProperty: true });
	const style = getComputedStyle(el);
	return style.visibility !== 'hidden' && style.opacity !== '0';
};

/** The visible part of a box: cut to every scrolling or clipping container around it. */
const clipCache = new Map<Element, DOMRect | null>();
const clipOf = (el: Element | null): DOMRect | null => {
	if (!el || el === document.body) return null;
	if (clipCache.has(el)) return clipCache.get(el)!;
	let clip = clipOf(el.parentElement);
	const style = getComputedStyle(el);
	if (style.overflowX !== 'visible' || style.overflowY !== 'visible') {
		const r = el.getBoundingClientRect();
		const left = Math.max(r.left, clip?.left ?? -Infinity);
		const top = Math.max(r.top, clip?.top ?? -Infinity);
		const right = Math.min(r.right, clip?.right ?? Infinity);
		const bottom = Math.min(r.bottom, clip?.bottom ?? Infinity);
		clip = new DOMRect(left, top, Math.max(0, right - left), Math.max(0, bottom - top));
	}
	clipCache.set(el, clip);
	return clip;
};

const collect = (root: Element | null, items: Item[], seen: Set<string>, maxY = Infinity) => {
	if (!root || !visible(root)) return;
	const vw = innerWidth;
	const vh = innerHeight;
	let current: Element | null = null;
	const push = (kind: Item[0], rect: DOMRect | DOMRectReadOnly) => {
		// Cut to scrolled-out or clipped parts (the fourth suggestion, for one).
		const clip = clipOf(current);
		const right = Math.min(rect.right, vw, clip?.right ?? Infinity);
		const bottom = Math.min(rect.bottom, vh, clip?.bottom ?? Infinity);
		const x = Math.max(0, px(Math.max(rect.left, clip?.left ?? -Infinity)));
		const y = Math.max(0, px(Math.max(rect.top, clip?.top ?? -Infinity)));
		const w = px(right - x);
		const h = px(bottom - y);
		// A line cut more than in half reads as a stray mark.
		if (kind === 0 && h < (rect.bottom - rect.top) / 2) return;
		if (w < 2 || h < 2 || y > maxY || items.length >= MAX_ITEMS) return;
		const key = `${kind},${x},${y},${w},${h}`;
		if (seen.has(key)) return;
		seen.add(key);
		items.push([kind, x, y, w, h]);
	};

	const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
		acceptNode: (node) => {
			if (node.nodeType === Node.TEXT_NODE) {
				return node.textContent?.trim() ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
			}
			const el = node as Element;
			// Hidden subtrees and the inside of icons are skipped whole.
			if (el.tagName !== 'svg' && el.parentElement?.closest('svg')) return NodeFilter.FILTER_REJECT;
			if (!visible(el)) return NodeFilter.FILTER_REJECT;
			return NodeFilter.FILTER_ACCEPT;
		}
	});
	const range = document.createRange();
	// A TreeWalker starts below its root, and the composer box can be the root itself.
	if ((root as HTMLElement).dataset?.tour === 'composer') push(2, root.getBoundingClientRect());
	for (let node = walker.nextNode(); node && items.length < MAX_ITEMS; node = walker.nextNode()) {
		if (node.nodeType === Node.TEXT_NODE) {
			// The composer's text is the user's; the placeholder draws a real field there.
			if (node.parentElement?.closest('#chat-input')) continue;
			current = node.parentElement;
			range.selectNodeContents(node);
			for (const rect of range.getClientRects()) push(0, rect);
			continue;
		}
		const el = node as Element;
		current = el.parentElement;
		const tag = el.tagName;
		if (tag === 'svg' || tag === 'IMG') {
			const rect = el.getBoundingClientRect();
			if (rect.width <= 64 && rect.height <= 64) push(1, rect);
		} else if ((el as HTMLElement).dataset?.tour === 'composer') {
			push(2, el.getBoundingClientRect());
		} else if (el.id === 'chat-input' || el.closest('#chat-input')) {
			// Drawn as a real field.
		} else if ((tag === 'INPUT' || tag === 'TEXTAREA') && !(el as HTMLInputElement).value) {
			placeholderLine(el as HTMLInputElement, push);
		}
	}
};

/** The background actually painted in the middle of a box, below any transparent layers. */
const paintedBackground = (rect: DOMRect) => {
	const x = rect.left + rect.width / 2;
	const y = rect.top + rect.height / 2;
	for (const el of document.elementsFromPoint(x, y)) {
		const color = getComputedStyle(el).backgroundColor;
		if (color && color !== 'transparent' && !/rgba\(.*,\s*0\)$/.test(color)) return color;
	}
	return undefined;
};

let canvas: HTMLCanvasElement | null = null;

/** A text line as wide as a field's placeholder, which is not a text node. */
const placeholderLine = (el: HTMLInputElement, push: (kind: Item[0], rect: DOMRect) => void) => {
	const text = el.placeholder;
	if (!text) return;
	const style = getComputedStyle(el);
	canvas ??= document.createElement('canvas');
	const context = canvas.getContext('2d');
	if (!context) return;
	context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
	const box = el.getBoundingClientRect();
	const lineHeight = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.5;
	const left = box.left + (parseFloat(style.paddingLeft) || 0);
	const top = box.top + (parseFloat(style.paddingTop) || 0);
	const width = Math.min(context.measureText(text).width, box.right - left);
	push(0, new DOMRect(left, top, width, Math.min(lineHeight, box.height)));
};

const snapshot = () => {
	if (!localStorage.token) return;
	clipCache.clear();
	const sidebar = document.getElementById('sidebar');
	if (!sidebar) return;

	let kind = routeKind(location.pathname);
	// A chat still loading has no navbar, and no composer yet.
	if (kind === 'chat' && !document.querySelector('#chat-pane > nav')) return;
	// Home and chats by what they show: a composer below messages, a centered one, or none (false).
	let layout: string | false = kind;
	if (kind !== 'page') {
		kind = document.getElementById('messages-container') ? 'chat' : 'home';
		layout = !!document.querySelector('[data-tour="composer"]') && kind;
	}
	const items: Item[] = [];
	const seen = new Set<string>();

	const panel = document.getElementById('chat-controls-pane');
	const panelRect = panel?.getBoundingClientRect();
	if (panelRect && panelRect.width > 48) {
		const x = Math.round(panelRect.left);
		items.push([3, x, 0, innerWidth - x, innerHeight, paintedBackground(panelRect)]);
		// Only the panel's header is the same from chat to chat.
		collect(panel, items, seen, panelRect.top + 40);
	}

	const sidebarOpen = sidebar.getBoundingClientRect().width > 48;
	if (sidebarOpen) collect(sidebar, items, seen);
	collect(document.querySelector('[data-tour="help"]'), items, seen);
	if (kind === 'home') {
		collect(document.getElementById('chat-pane'), items, seen);
	} else if (kind === 'chat') {
		// The messages differ per chat, so only the frame around them is kept.
		collect(document.querySelector('#chat-pane > nav'), items, seen);
		collect(document.querySelector('[data-tour="composer"]'), items, seen);
	}

	let stored: Record<string, unknown> = {};
	try {
		stored = JSON.parse(localStorage.getItem(SHELL_SNAPSHOT_KEY) ?? '{}') ?? {};
	} catch {
		stored = {};
	}
	// Where the composer's text starts, for the placeholder's field.
	const field = document.getElementById('chat-input');
	const fieldRect = field?.getBoundingClientRect();
	const input =
		fieldRect && fieldRect.width > 0 && kind !== 'page'
			? [
					px(fieldRect.left),
					px(fieldRect.top),
					px(fieldRect.width),
					px(Math.max(fieldRect.height, 28))
				]
			: undefined;
	// Both the stand-in and the editor label themselves with the placeholder.
	const placeholder =
		field?.getAttribute('placeholder') || field?.getAttribute('aria-label') || undefined;

	const theme = localStorage.theme ?? 'system';
	// A different window size or theme invalidates every route's snapshot, not each page's layout.
	if (stored.w !== innerWidth || stored.h !== innerHeight || stored.theme !== theme) {
		stored = { layouts: stored.layouts };
	}
	// The layout each of the latest 100 home and chat pages had (src/app.html).
	const layouts = { ...(stored.layouts as Record<string, string | false>) };
	delete layouts[location.pathname];
	if (kind !== 'page') layouts[location.pathname] = layout;
	stored = {
		...stored,
		w: innerWidth,
		h: innerHeight,
		theme,
		...(placeholder ? { placeholder } : {}),
		layouts: Object.fromEntries(Object.entries(layouts).slice(-100)),
		// A page without a composer is kept out of the layout that pages with one share.
		...(layout && { [kind]: { sidebar: sidebarOpen, items, input } })
	};
	try {
		localStorage.setItem(SHELL_SNAPSHOT_KEY, JSON.stringify(stored));
	} catch {
		// Storage full or blocked: the generic placeholder still works.
	}
};

let installed = false;

/** Take a snapshot once the page has settled, and again whenever the tab is left. */
export const startShellSnapshots = () => {
	if (installed || typeof window === 'undefined') return;
	installed = true;
	const later = () =>
		'requestIdleCallback' in window
			? requestIdleCallback(snapshot, { timeout: 4000 })
			: setTimeout(snapshot, 1500);
	setTimeout(later, 1500);
	addEventListener('pagehide', snapshot);
	document.addEventListener('visibilitychange', () => {
		if (document.visibilityState === 'hidden') snapshot();
	});
};
