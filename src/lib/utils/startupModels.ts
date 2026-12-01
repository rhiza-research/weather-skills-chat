import { get } from 'svelte/store';
import { activeOrganizationId, config, models, organizations, settings, user } from '$lib/stores';

type Organization = { id: string; default_models?: string };

/**
 * The models a new chat starts with: the organization's default, else the user's,
 * else the app's, keeping only models the user has; else the first model they have.
 */
export const startupModels = (): string[] => {
	const available = get(models) ?? [];
	const orgId = get(activeOrganizationId) || get(user)?.id;
	const orgs: Organization[] = get(organizations) ?? [];
	const orgDefaults = orgId
		? (orgs.find((org) => org.id === orgId)?.default_models || '')
				.split(',')
				.map((id) => id.trim())
				.filter(Boolean)
		: [];
	const userDefaults = get(settings)?.models;
	const appDefaults = get(config)?.default_models;
	let next: string[] = [];
	if (orgDefaults.length) {
		next = orgDefaults;
	} else if (userDefaults) {
		next = userDefaults;
	} else if (appDefaults) {
		next = appDefaults.split(',');
	}
	next = next.filter((id) => available.some((model) => model.id === id));
	if (!next.length && available[0]) next = [available[0].id];
	return next;
};
