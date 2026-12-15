import { redirect } from '@sveltejs/kit';

// The Automations page is now Scheduled tasks.
export const load = () => redirect(307, '/scheduled-tasks');
