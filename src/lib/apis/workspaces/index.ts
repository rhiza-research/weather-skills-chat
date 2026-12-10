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

export const updateWorkspaceById = async (token: string, id: string, workspace: object) =>
	request(token, `/workspaces/${id}/update`, { method: 'POST', body: JSON.stringify(workspace) });

export const deleteWorkspaceById = async (token: string, id: string) =>
	request(token, `/workspaces/${id}`, { method: 'DELETE' });
