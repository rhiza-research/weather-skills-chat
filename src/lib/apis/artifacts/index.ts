import { WEBUI_API_BASE_URL } from '$lib/constants';
import { parseApiError } from '$lib/apis/response';
import { get } from 'svelte/store';
import { sharedChatId } from '$lib/stores';

/** Where a chat's files are read from: a share link's from the public share API. */
export const artifactsBase = (chatId: string) =>
	`${WEBUI_API_BASE_URL}/${chatId === get(sharedChatId) ? 'shares' : 'chats'}/${chatId}/artifacts`;

export const getChatArtifacts = async (token: string, chatId: string) => {
	const res = await fetch(artifactsBase(chatId), {
		headers: { authorization: `Bearer ${token}` }
	});
	if (!res.ok) throw await parseApiError(res);
	return res.json();
};

/** Whether the chat's files are still being copied in from another chat. */
export const getArtifactCopyState = async (
	token: string,
	chatId: string
): Promise<'copying' | 'failed' | 'done'> => {
	const res = await fetch(`${WEBUI_API_BASE_URL}/chats/${chatId}/artifacts/copy`, {
		headers: { authorization: `Bearer ${token}` }
	});
	if (!res.ok) throw await parseApiError(res);
	return (await res.json()).state;
};

/** Full provenance branches for one entry, or with crumbsOnly just its crumbs. */
export const getArtifactProvenance = async (
	token: string,
	chatId: string,
	path: string,
	crumbsOnly = false
) => {
	const res = await fetch(
		`${artifactsBase(chatId)}/provenance?path=${encodeURIComponent(path)}${crumbsOnly ? '&crumbs=true' : ''}`,
		{ headers: { authorization: `Bearer ${token}` } }
	);
	if (!res.ok) throw await parseApiError(res);
	return res.json();
};

/** A workspace's own address for its files. Unlike a chat's, it outlives the
 * chats in the workspace, so copied links and code use it. */
export const workspaceArtifactsBase = (address: string) =>
	`${WEBUI_API_BASE_URL}/workspaces/${address}/artifacts`;

/** preview: an image's smaller AVIF copy, for showing in the chat; downloads use the original. */
export const getArtifactContentUrl = (
	chatId: string,
	path: string,
	preview = false,
	base = artifactsBase(chatId)
) => `${base}/content?path=${encodeURIComponent(path)}${preview ? '&preview=1' : ''}`;

// fetch() sends its own Accept, so a preview is asked for as AVIF only where a
// 1×1 AVIF loads; older browsers get the original.
const avifLoads =
	typeof Image === 'undefined'
		? Promise.resolve(false)
		: new Promise<boolean>((resolve) => {
				const image = new Image();
				image.onload = () => resolve(true);
				image.onerror = () => resolve(false);
				image.src = 'data:image/avif;base64,AAAAHGZ0eXBhdmlmAAAAAGF2aWZtaWYxbWlhZgAAAOltZXRhAAAAAAAAACFoZGxyAAAAAAAAAABwaWN0AAAAAAAAAAAAAAAAAAAAAA5waXRtAAAAAAABAAAAHmlsb2MAAAAARAAAAQABAAAAAQAAAQ0AAAAaAAAAKGlpbmYAAAAAAAEAAAAaaW5mZQIAAAAAAQAAYXYwMUNvbG9yAAAAAGhpcHJwAAAASWlwY28AAAAUaXNwZQAAAAAAAAABAAAAAQAAAA5waXhpAAAAAAEIAAAADGF2MUOBABwAAAAAE2NvbHJuY2x4AAEADQAGgAAAABdpcG1hAAAAAAAAAAEAAQQBAoMEAAAAIm1kYXQSAAoHGAAGmAhoNTINH/UV3/4s/JA1kW5X0A==';
			});

/** The Accept header for fetching an image preview. */
export const imageAccept = async () =>
	(await avifLoads) ? 'image/avif,image/*,*/*;q=0.8' : 'image/*,*/*;q=0.8';

/** HTML artifacts (for example Plotly figures) rendered inline by the server,
 * which sandboxes them. Load only in a sandboxed iframe (HtmlArtifactFrame). */
export const getArtifactViewUrl = (chatId: string, path: string, base = artifactsBase(chatId)) =>
	`${base}/view/${path
		.split('/')
		.map(encodeURIComponent)
		.join('/')}`;

export const isHtmlArtifact = (path: string | null | undefined) =>
	/\.html?$/i.test(String(path ?? '').trim());

/** Relative markdown hrefs point at this chat's sandbox. Absolute URLs do not. */
export const artifactHrefForChat = (href: string, chatId: string | null | undefined) => {
	const path = artifactPathForChat(href, chatId);
	return path && chatId ? getArtifactContentUrl(chatId, path) : null;
};

/** The sandbox path a relative markdown href points at, or null. */
export const artifactPathForChat = (href: string, chatId: string | null | undefined) => {
	if (!chatId || chatId === 'local') return null;
	let raw = (href || '').trim();
	if (
		!raw ||
		raw.startsWith('#') ||
		raw.startsWith('/') ||
		raw.startsWith('//') ||
		/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(raw)
	) {
		return null;
	}
	raw = raw.split('#')[0].split('?')[0];
	try {
		raw = decodeURIComponent(raw);
	} catch {
		return null;
	}
	raw = raw.replace(/^\.\//, '').replace(/\\/g, '/');
	if (!raw || raw === '.') return null;
	if (raw.split('/').some((part) => part === '' || part === '..')) return null;
	return raw;
};

export const getArtifactArchiveUrl = (chatId: string, path: string) =>
	`${artifactsBase(chatId)}/archive?path=${encodeURIComponent(path)}&format=zip`;

/** Total bytes of a file or folder, to warn before a large download; null if unsizable. */
export const getArtifactSize = async (token: string, chatId: string, path: string) => {
	const res = await fetch(
		`${artifactsBase(chatId)}/size?path=${encodeURIComponent(path)}`,
		{ headers: { authorization: `Bearer ${token}` } }
	);
	if (!res.ok) throw await parseApiError(res);
	return (await res.json()).size as number | null;
};

/** Python that opens a chat's Zarr store with xarray, reading only the chunks it needs. */
export const zarrPythonSnippet = (
	chatId: string,
	path: string,
	base = `${WEBUI_API_BASE_URL}/chats/${chatId}/artifacts`
) => {
	const rel = path.split('/').map(encodeURIComponent).join('/');
	const url = new URL(
		`${base}/files/${rel}`,
		window.location.origin
	).href;
	return `import xarray as xr

API_KEY = "sk-..."  # your API key, from Settings > Account

ds = xr.open_zarr(
    "${url}",
    storage_options={"headers": {"Authorization": f"Bearer {API_KEY}"}},
)
`;
};

export const fileFromDataUrl = async (dataUrl: string, name: string) => {
	const res = await fetch(dataUrl);
	const blob = await res.blob();
	const subtype = (blob.type.split('/')[1] || 'png').split(';')[0] || 'png';
	const filename = name.includes('.') ? name : `${name}.${subtype}`;
	return new File([blob], filename, { type: blob.type || 'application/octet-stream' });
};

export const copyFileIntoChatArtifacts = async (
	token: string,
	chatId: string | undefined | null,
	file: File
) => {
	if (!chatId || chatId === 'local') return null;
	const res = await uploadChatArtifact(token, chatId, file.name, file);
	return res?.path || file.name;
};

export const uploadChatArtifact = async (
	token: string,
	chatId: string,
	path: string,
	file: File
) => {
	const form = new FormData();
	form.append('path', path);
	form.append('file', file);
	const res = await fetch(`${WEBUI_API_BASE_URL}/chats/${chatId}/artifacts`, {
		method: 'POST',
		headers: { authorization: `Bearer ${token}` },
		body: form
	});
	if (!res.ok) throw await parseApiError(res);
	return res.json();
};

export const getArtifactArchive = async (token: string, chatId: string, paths: string[]) => {
	const qs = new URLSearchParams();
	for (const path of paths) {
		qs.append('path', path);
	}
	const res = await fetch(`${artifactsBase(chatId)}/archive?${qs}`, {
		headers: { authorization: `Bearer ${token}` }
	});
	if (!res.ok) throw await parseApiError(res);
	return await res.arrayBuffer();
};

export const uploadArtifactArchive = async (token: string, chatId: string, data: ArrayBuffer) => {
	const form = new FormData();
	form.append('file', new Blob([data], { type: 'application/gzip' }), 'outputs.tar.gz');
	const res = await fetch(`${WEBUI_API_BASE_URL}/chats/${chatId}/artifacts/archive`, {
		method: 'POST',
		headers: { authorization: `Bearer ${token}` },
		body: form
	});
	if (!res.ok) throw await parseApiError(res);
	return res.json();
};
