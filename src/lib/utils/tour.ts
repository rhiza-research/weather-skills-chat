import { driver, type DriveStep, type Side } from 'driver.js';
import i18next from 'i18next';
import 'driver.js/dist/driver.css';
import './tour.css';
import { get } from 'svelte/store';
import { goto } from '$app/navigation';
import { deleteChatById, getWelcomeChat } from '$lib/apis/chats';
import { updateUserSettings } from '$lib/apis/users';
import { refreshSidebar } from '$lib/chat/reconnect';
import { rememberChatScroll } from '$lib/chat/scroll';
import { chatId as openChatId, settings, showSidebar } from '$lib/stores';
import { startupModels } from '$lib/utils/startupModels';

// A row without an element is a centered popover. With `open`, that button is clicked to open
// a menu for the step, and the open menu is highlighted. An `open` path is visited instead. A
// `click` row waits for a click on the element, then shows `click` about what opened.
type Row = [
	element: string | undefined,
	title: string,
	description: string,
	side?: Side,
	open?: string,
	click?: string
];

export const startTour = async (t: (key: string, opts?: object) => string) => {
	showSidebar.set(true);
	await new Promise((resolve) => setTimeout(resolve, 800));

	// The tour ends in the user's own copy of an example chat, removed when the tour ends. The
	// server makes the copy, or returns the one a tour cut short left behind.
	const chatId: string | undefined = (
		await getWelcomeChat(localStorage.token, startupModels(), i18next.language).catch(() => null)
	)?.id;
	if (chatId) await refreshSidebar(true);
	const chat = chatId ? `/c/${chatId}` : undefined;
	// Open it at the top, where the request and the skills are, not at its newest line.
	if (chat) rememberChatScroll(chatId!, { top: 0, atBottom: false, messagesCount: 20 });
	const work: Row = [
		chat && '[data-tour="skill-steps"]',
		t('Watch the AI work'),
		t(
			"Each weather skill the AI runs shows up in the chat as a step. Expand a step to see the weather skill's name and settings. Sometimes the AI stops to ask you a question and waits for your answer."
		),
		'bottom',
		chat,
		t('Each line is one skill the AI ran. Expand one to see its settings and what it returned.')
	];
	const artifacts: Row = [
		chat ? '[data-tour="artifacts"]' : '#artifacts-toggle-button',
		t('Artifacts Panel'),
		t(
			"Every map, chart, table and data file from the chat is saved here, and you can download any of them. Open a file's provenance to see the weather skills, datasets, versions and settings that made it."
		),
		chat ? 'left' : 'bottom',
		chat
	];
	const check: Row = [
		undefined,
		t('Check the result'),
		t(
			"Provenance shows what ran, but not whether it's what you wanted. Check the dataset, dates, units and area, and check any numbers in the reply against the files. To change something, ask in the same chat."
		)
	];

	const rows: Row[] = [
		[
			undefined,
			t('Welcome to Weather Chat'),
			t(
				'Ask for weather and climate analysis in plain language. The AI picks from weather skills, analysis steps built and reviewed by experts, and every file keeps a record of how it was made. You can skip this tour and open it again from the ? menu.'
			)
		],
		[
			'#sidebar-new-chat-button',
			t('New chat'),
			t(
				'Start a new chat for each new analysis. The AI reads the whole chat every time it replies, so long chats use more credits.'
			),
			'right'
		],
		[
			'[data-tour="organization"]',
			t('Your organization'),
			t(
				"Your chats, files and scheduled tasks belong to the organization you're in when you create them. Check which one you're in before you start, and switch here."
			),
			'right'
		],
		[
			'a[href="/workspace"]',
			t('Configuration'),
			t(
				"Preferences are standing instructions the AI follows in every chat, such as the units you like. Secrets are access keys for data sources like ECMWF or TAHMO. You'll find both here."
			),
			'right'
		],
		[
			'[data-tour="composer"]',
			t('Your request'),
			t(
				'A good request names the dataset, place, time period, how to summarize it, the units and the output. For example: "Show weekly CHIRPS rainfall totals in mm for Ghana for the last 4 complete weeks, as one map per week."'
			),
			'top'
		],
		[
			'[data-tour="tools"]',
			t('Tools and Skills'),
			t(
				"The built-in tools and every weather skill the AI can use in this chat. The list depends on your organization. If a step isn't on it, the AI can't do it here."
			),
			'top'
		],
		[
			'[data-tour="upload"]',
			t('Upload files'),
			t(
				'Add your own files, such as a CSV of station rainfall or a NetCDF forecast. In a private chat only you can see them. In a shared chat, everyone in your organization can.'
			),
			'top'
		],
		[
			'[data-tour="read-files"]',
			t('What the AI can see'),
			t(
				"The AI asks before it opens any file in the chat, even a plot it made, so it won't notice a plot that looks wrong unless you let it look. Turn this on to let it read files without asking."
			),
			'top'
		],
		[
			'[data-tour="web-search"]',
			t('Web search'),
			t(
				"Off by default. When it's on, the AI may look up an answer online instead of running a weather skill, and that answer has no provenance. Turn it on only when you need news or other information from the internet."
			),
			'top'
		],
		...(chat ? [] : [work, artifacts, check]),
		[
			'[data-tour="chats"]',
			t('Your chats'),
			t(
				"Chats you start are private until you share them. Use a chat's ... menu to pin, tag, clone, archive or schedule it, or to share it with your organization or by link. Anyone you share with sees everything in the chat."
			),
			'right'
		],
		[
			'a[href="/scheduled-tasks"]',
			t('Scheduled tasks'),
			t(
				'A scheduled task runs an analysis on a schedule, such as every morning. Get the result right in the chat first, because the task repeats any mistake every time it runs. Scheduled tasks run in your time zone, and each run uses credits. A green status icon means a run finished, not that the result is correct, so check the new file and its date. Turn off scheduled tasks you no longer need with the switch on the Scheduled tasks page.'
			),
			'right'
		],
		[
			'[role="menu"]',
			t('Your account'),
			t(
				"This menu shows your organization and the credits you've used. Settings, where you can change the language, and your archived chats are here too."
			),
			'right',
			'#sidebar-user-menu-button'
		],
		[
			'[data-tour="help"]',
			t('Help'),
			t('Contact support, see keyboard shortcuts, or take this tour again from the ? menu.'),
			'left'
		],
		...(chat
			? ([
					[
						`a[href="${chat}"]`,
						t('An example chat'),
						t('A finished example chat is now in your chats. Open it to see how a chat works.'),
						'right',
						chat,
						t('The chat keeps the request, every skill the AI ran and every file it made.')
					],
					work,
					[
						'[data-tour="provenance"]',
						t('Provenance'),
						t(
							'Every figure lists the weather skills that made it. Click to see each skill with its dataset, version and settings.'
						),
						'bottom',
						chat,
						t('The graph follows the data from its source through each skill to this figure.')
					],
					artifacts,
					[
						'[data-tour="artifact-folder"]',
						t('Folders'),
						t('The AI saves its files in folders. Open one to see what is in it.'),
						'left',
						chat,
						t('These are the files this chat made. Download any of them from its row.')
					],
					[
						'[data-tour="artifact-file"]',
						t('Files'),
						t('Open a map or chart to preview it.'),
						'left',
						chat,
						t('It opens above the list, where you can also show it full screen.')
					],
					check,
					[
						'#sidebar-new-chat-button',
						t('Try it yourself'),
						t(
							'Start a new chat and ask your own question. This example chat is removed when the tour ends.'
						),
						'right',
						chat
					]
				] as Row[])
			: [])
	];

	// Skip parts that are not on screen, such as web search when it is off.
	const onScreen = (selector?: string) => {
		if (!selector) return true;
		const box = document.querySelector(selector)?.getBoundingClientRect();
		return !!box && box.width > 0;
	};

	// The overlay takes the wheel, so a step's element scrolled away, such as by scrolling over the
	// provenance, could not be scrolled back. Scroll what holds the element instead.
	const wheel = (e: WheelEvent) => {
		const element = tour.getActiveElement();
		if (!element || element.contains(e.target as Node)) return;
		const scrolls = (box: HTMLElement) =>
			box.scrollHeight > box.clientHeight && /auto|scroll/.test(getComputedStyle(box).overflowY);
		let box = element.parentElement;
		while (box && !scrolls(box)) box = box.parentElement;
		box?.scrollBy(e.deltaX, e.deltaY);
	};
	let pulsing: Element | undefined;

	const tour = driver({
		steps: rows
			// Example chat steps wait for the chat to load. Without a chat, chat is undefined, and
			// open === chat would keep every step that has no open path.
			.filter(([element, , , , open]) => (chat && open === chat) || onScreen(open ?? element))
			.map(([element, title, description, side, open, click]): DriveStep => {
				const popover = { title, description, side };
				// Without an element, such as the skill steps with no example chat, there is nothing to click.
				const after = element ? click : undefined;
				const wait = after ? { ...popover, disableButtons: ['next' as const] } : popover;
				if (!open) return { element, popover: wait, data: { after } };
				let opened = false;
				const visit = () => goto(open);
				return {
					// driver.js waits while this returns null, until the menu or page renders.
					element: (() => {
						// The chat page's Artifacts panel opens once the chat has loaded and scrolled.
						const here = location.pathname === open;
						const loaded = !here || document.querySelector('[data-tour="artifacts"]');
						const menu = loaded ? document.querySelector(element!) : null;
						if (!menu && !opened && !here) {
							if (open === chat) visit();
							else document.querySelector<HTMLElement>(open)?.click();
						}
						opened = true;
						return menu;
					}) as () => Element,
					waitForElement: open === chat ? 10000 : 1000,
					onDeselected: () => {
						if (open === chat) return;
						const escape = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true });
						document.querySelector(element!)?.dispatchEvent(escape);
						opened = false;
					},
					popover: wait,
					data: { after }
				};
			}),
		showProgress: true,
		progressText: t('{{current}} of {{total}}', {
			current: '{{current}}',
			total: '{{total}}'
		}),
		popoverClass: 'wsc-tour',
		overlayClickBehavior: 'none',
		overlayOpacity: 0.5,
		stagePadding: 6,
		stageRadius: 12,
		nextBtnText: t('Next'),
		prevBtnText: t('Back'),
		doneBtnText: t('Done'),
		onPopoverRender: (popover, { driver }) => {
			pulsing?.classList.remove('wsc-tour-click');
			pulsing = undefined;
			// A click on what the step points at swaps the prompt for what opened, and lets Next on.
			const after = driver.getActiveStep()?.data?.after;
			if (after) {
				pulsing = driver.getActiveElement();
				pulsing?.classList.add('wsc-tour-click');
				const note = Object.assign(document.createElement('div'), {
					className: 'driver-popover-instruction',
					innerText: t('Click it to continue')
				});
				popover.footer.before(note);
				driver.getActiveElement()?.addEventListener(
					'click',
					() => {
						pulsing?.classList.remove('wsc-tour-click');
						Object.assign(note, { className: 'wsc-tour-after', innerText: after });
						driver.updatePopover({ disableButtons: [] });
						// What opened can move the element, as the file preview does.
						setTimeout(() => driver.refresh(), 300);
					},
					{ once: true }
				);
			}
			// On the last step, clicking what it points at, such as New chat, ends the tour.
			if (driver.isLastStep()) {
				driver
					.getActiveElement()
					?.addEventListener('click', () => driver.destroy(), { once: true });
				return;
			}
			const skip = document.createElement('button');
			skip.className = 'wsc-tour-skip';
			skip.innerText = t('Skip tour');
			skip.onclick = () => driver.destroy();
			popover.footer.prepend(skip);
		},
		onDestroyed: async () => {
			pulsing?.classList.remove('wsc-tour-click');
			window.removeEventListener('wheel', wheel);
			// The example chat is only for the tour. Leave it before deleting it, and clear the open
			// chat first, as switching organization does, or the new chat skips its model and tools.
			if (chatId) {
				if (location.pathname === chat) {
					openChatId.set('');
					await goto('/');
				}
				await deleteChatById(localStorage.token, chatId).catch(() => null);
				await refreshSidebar(true);
			}
			settings.set({ ...get(settings), tourSeen: true });
			await updateUserSettings(localStorage.token, { ui: get(settings) });
		}
	});
	window.addEventListener('wheel', wheel, { passive: true });
	tour.drive();
};
