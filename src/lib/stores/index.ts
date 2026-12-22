import { APP_NAME } from '$lib/constants';
import { type Writable, derived, writable } from 'svelte/store';
import type { ModelConfig } from '$lib/apis';
import type { Banner } from '$lib/types';
import type { FeedbackDraft } from '$lib/utils/feedback';
import type { Socket } from 'socket.io-client';

// Backend
export const WEBUI_NAME = writable(APP_NAME);
export const config: Writable<Config | undefined> = writable(undefined);
export const user: Writable<SessionUser | undefined> = writable(undefined);

// Electron App
export const isApp = writable(false);
export const appInfo = writable(null);
export const appData = writable(null);

// Frontend
export const MODEL_DOWNLOAD_POOL = writable({});

export const mobile = writable(false);

export const socket: Writable<null | Socket> = writable(null);
export const socketConnected = writable(false);
/** Artifact file lists pushed over the socket, keyed by chat id. */
export const chatArtifactLists = writable<Record<string, any[]>>({});
/** Latest tool-runner status and metrics sample pushed over the socket. */
export const chatRunner = writable<{
	id: string;
	state: string;
	metrics?: Record<string, any> | null;
} | null>(null);
export const activeUserIds: Writable<null | string[]> = writable(null);
export const USAGE_POOL: Writable<null | string[]> = writable(null);

export const theme = writable('system');

export const TTSWorker = writable(null);

export const chatId = writable('');
export const chatTitle = writable('');
// The top bar's Rename edits the chat's title in its sidebar row.
export const renamingChatId = writable<string | null>(null);

export const chats = writable<any[] | null>(null);
export const pinnedChats = writable<any[]>([]);
// Sidebar section or folder a dragged chat or folder would drop into.
export const dropTarget: Writable<{ el: HTMLElement; name: string } | null> = writable(null);
// Scheduled tasks in the active organization, with each one's last run.
export const scheduledTasks = writable(null);
export const tags = writable<any[]>([]);
export const teams = writable([]);
export const organizations = writable([]);
export const activeOrganizationId = writable(null);
/** The platform organization is active and the user is its manager, not an admin. */
export const platformManager = derived(
	[organizations, activeOrganizationId],
	([$organizations, $activeOrganizationId]) =>
		($organizations ?? []).some(
			(org: any) =>
				org.id === $activeOrganizationId && org.kind === 'platform' && org.role === 'manager'
		)
);
/** Full-screen hold while the active organization catalog and chat list reload. */
export const switchingOrganization = writable(false);
/** Settings and organization membership have been loaded for this session. */
export const preferencesReady = writable(false);

export const models: Writable<Model[]> = writable([]);

export const prompts: Writable<null | Prompt[]> = writable(null);
export const knowledge: Writable<null | Document[]> = writable(null);
export const tools = writable(null);
export const functions = writable(null);

export const toolServers = writable([]);

export const banners: Writable<Banner[]> = writable([]);

export const settings: Writable<Settings> = writable({});

export const showSidebar = writable(false);
export const showSettings = writable(false);
export const showArchivedChats = writable(false);
// Opens the feedback form, pre-filling the fields it gives. Set back to null once opened.
export const feedbackDraft: Writable<FeedbackDraft | null> = writable(null);

export const showControls = writable(false);
export const showArtifacts = writable(false);
/** A file the artifacts panel opens next, set by clicking its image in the chat. */
export const revealArtifact: Writable<string | null> = writable(null);
// The workspace the open chat's files live in, or null.
export const chatWorkspace = writable<string | null>(null);
// That workspace's readable address, when the viewer can work in it: copied
// links and code use it, as it outlives the chat.
export const chatWorkspaceAddress = writable<string | null>(null);
// Its name, likewise.
export const chatWorkspaceName = writable('');
// Whether the viewer may rename it, or, for a chat in none, name its files into one.
export const chatWorkspaceRenamable = writable(false);
// The share link the page is showing; its files load from the public share API.
export const sharedChatId: Writable<string | null> = writable(null);
export const showCallOverlay = writable(false);
/** Bump to force the artifacts panel to reload its file list. */
export const artifactsRefresh = writable(0);
/** A chat whose files are still being copied in, or failed to copy; null when none. */
export const artifactCopy: Writable<{ chatId: string; state: 'copying' | 'failed' } | null> =
	writable(null);

export const temporaryChatEnabled = writable(false);
export const scrollPaginationEnabled = writable(false);
export const currentChatPage = writable(1);

export const isLastActiveTab = writable(true);
export const playingNotificationSound = writable(false);

export type Model = OpenAIModel | OllamaModel;

type BaseModel = {
	id: string;
	name: string;
	info?: ModelConfig;
	owned_by: 'ollama' | 'openai' | 'arena';
};

export interface OpenAIModel extends BaseModel {
	owned_by: 'openai';
	external: boolean;
	source?: string;
}

export interface OllamaModel extends BaseModel {
	owned_by: 'ollama';
	details: OllamaModelDetails;
	size: number;
	description: string;
	model: string;
	modified_at: string;
	digest: string;
	ollama?: {
		name?: string;
		model?: string;
		modified_at: string;
		size?: number;
		digest?: string;
		details?: {
			parent_model?: string;
			format?: string;
			family?: string;
			families?: string[];
			parameter_size?: string;
			quantization_level?: string;
		};
		urls?: number[];
	};
}

type OllamaModelDetails = {
	parent_model: string;
	format: string;
	family: string;
	families: string[] | null;
	parameter_size: string;
	quantization_level: string;
};

type Settings = {
	models?: string[];
	conversationMode?: boolean;
	speechAutoSend?: boolean;
	responseAutoPlayback?: boolean;
	audio?: AudioSettings;
	showUsername?: boolean;
	notificationEnabled?: boolean;
	title?: TitleSettings;
	splitLargeDeltas?: boolean;
	chatDirection: 'LTR' | 'RTL' | 'auto';
	ctrlEnterToSend?: boolean;
	tourSeen?: boolean;
};

type AudioSettings = {
	STTEngine?: string;
	TTSEngine?: string;
	speaker?: string;
	model?: string;
	nonLocalVoices?: boolean;
};

type TitleSettings = {
	auto?: boolean;
	model?: string;
	modelExternal?: string;
	prompt?: string;
};

type Prompt = {
	command: string;
	user_id: string;
	title: string;
	content: string;
	timestamp: number;
};

type Document = {
	collection_name: string;
	filename: string;
	name: string;
	title: string;
};

type Config = {
	status: boolean;
	name: string;
	version: string;
	image_tag?: string | null;
	build_hash?: string;
	help_email?: string | null;
	default_locale: string;
	default_models: string;
	default_prompt_suggestions: PromptSuggestion[];
	features: {
		auth: boolean;
		auth_trusted_header: boolean;
		enable_api_key: boolean;
		enable_signup: boolean;
		enable_login_form: boolean;
		enable_password_reset?: boolean;
		enable_web_search?: boolean;
		enable_google_drive_integration: boolean;
		enable_onedrive_integration: boolean;
		enable_image_generation: boolean;
		enable_admin_export: boolean;
		enable_admin_chat_access: boolean;
		enable_community_sharing: boolean;
		enable_autocomplete_generation: boolean;
		enable_feedback_email?: boolean;
	};
	oauth: {
		providers: {
			[key: string]: string;
		};
	};
};

type PromptSuggestion = {
	content: string;
	title: [string, string];
};

type SessionUser = {
	id: string;
	email: string;
	name: string;
	role: string;
	profile_image_url: string;
};
