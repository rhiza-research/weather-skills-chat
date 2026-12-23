import { WEBUI_API_BASE_URL } from '$lib/constants';
import { parseApiError } from '$lib/apis/response';
import { organizationHeaders } from '$lib/apis/organizations';

const request = async (token: string, path: string, options: RequestInit = {}) => {
	const res = await fetch(`${WEBUI_API_BASE_URL}${path}`, {
		...options,
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`,
			...organizationHeaders(),
			...(options.headers || {})
		}
	});
	if (!res.ok) {
		const err = await parseApiError(res);
		throw err.detail ?? err;
	}
	return res.json();
};

export const getWorkspaces = async (token: string) => request(token, '/workspaces/');

export const getWorkspaceById = async (token: string, id: string) =>
	request(token, `/workspaces/${id}`);

export const createWorkspace = async (token: string, workspace: object) =>
	request(token, '/workspaces/', { method: 'POST', body: JSON.stringify(workspace) });

// The chat's own files become a workspace of this name, which takes the chat's id.
export const createWorkspaceFromChat = async (token: string, chatId: string, name: string) =>
	request(token, `/workspaces/chat/${chatId}`, { method: 'POST', body: JSON.stringify({ name }) });

export const updateWorkspaceById = async (token: string, id: string, workspace: object) =>
	request(token, `/workspaces/${id}/update`, { method: 'POST', body: JSON.stringify(workspace) });

export const transferWorkspace = async (token: string, id: string, userId: string) =>
	request(token, `/workspaces/${id}/owner`, {
		method: 'POST',
		body: JSON.stringify({ user_id: userId })
	});

export const deleteWorkspaceById = async (token: string, id: string) =>
	request(token, `/workspaces/${id}`, { method: 'DELETE' });

export type WorkspaceAccess = 'read' | 'write' | 'manage';

export type WorkspaceSharing = {
	organization_name: string;
	organization_logo: string | null;
	/** What every member of the workspace's organization may do; null for nothing. */
	organization_access: WorkspaceAccess | null;
	/** The members it is shared with by name, and what each may do. */
	user_access: Record<string, WorkspaceAccess>;
	/** The organization's other members. */
	members: {
		user_id: string;
		name: string | null;
		email: string | null;
		profile_image_url: string | null;
	}[];
};

/** Who a workspace is shared with. With `change`, sets everyone's access or the people first. */
export const workspaceSharing = async (
	token: string,
	id: string,
	change?: {
		organization_access?: WorkspaceAccess | 'none';
		user_access?: Record<string, WorkspaceAccess>;
	}
): Promise<WorkspaceSharing> =>
	request(
		token,
		`/workspaces/${id}/sharing`,
		change && { method: 'POST', body: JSON.stringify(change) }
	);
