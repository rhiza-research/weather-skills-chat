import { afterEach, describe, expect, it } from 'vitest';
import { activeOrganizationId, config, models, organizations, settings, user } from '$lib/stores';
import { startupModels } from './startupModels';

const have = (...ids: string[]) => models.set(ids.map((id) => ({ id, name: id }) as never));

afterEach(() => {
	models.set([]);
	organizations.set([]);
	activeOrganizationId.set(null);
	settings.set({} as never);
	config.set(undefined as never);
	user.set(undefined as never);
});

describe('startupModels', () => {
	it("prefers the organization's default, then the user's, then the app's", () => {
		have('a', 'b', 'c');
		config.set({ default_models: 'c' } as never);
		expect(startupModels()).toEqual(['c']);

		settings.set({ models: ['b'] } as never);
		expect(startupModels()).toEqual(['b']);

		activeOrganizationId.set('org-1' as never);
		organizations.set([{ id: 'org-1', default_models: ' a ' }] as never);
		expect(startupModels()).toEqual(['a']);
	});

	it('keeps only models the user has, else falls back to the first one', () => {
		have('a', 'b');
		settings.set({ models: ['gone', 'b'] } as never);
		expect(startupModels()).toEqual(['b']);

		settings.set({ models: ['gone'] } as never);
		expect(startupModels()).toEqual(['a']);
	});

	it('is empty when the user has no models', () => {
		expect(startupModels()).toEqual([]);
	});
});
