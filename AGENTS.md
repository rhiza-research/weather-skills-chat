# weather-skills-chat

## Wiki

`wiki/` explains what the chat app does and how it works. `.github/workflows/publish-wiki.yml` publishes it to the GitHub wiki on every push to `dev`, replacing edits made in the wiki UI.

Every PR that changes what users or admins can do, see, or configure updates `wiki/` in the same PR: add a page for a new feature, change pages whose content the PR changes, and remove what no longer exists. Read every page before deciding none is affected, since shared files such as `backend/open_webui/env.py`, `backend/open_webui/config.py`, and `backend/open_webui/utils/organizations.py` feed several pages.

What belongs on a page:

- What a feature is, what a user or admin can do with it, and how it behaves from their side.
- Roles and permissions.
- Settings an admin sets, with their default and effect. This includes a timeout or size limit when it is an admin setting.
- Deployment and platform requirements.

What stays out:

- Code-level detail: fixed byte limits, timeouts, path lists, regexes, exact error strings, HTTP status codes, internal mechanisms.
- API endpoints and request bodies. The API documents itself.
- Bugs and defects. They go in issues.
- Real third-party credential names as examples. The wiki is public. Use a placeholder such as `NAME`.

Page rules:

- A filename becomes the page title with hyphens read as spaces: `Skill-Packs.md` is the page `Skill Packs`, linked as `[[Skill Packs]]`.
- `Home.md` is the landing page. `_Sidebar.md` is the only page list; add new pages to it and remove deleted pages from it.
- When a page is removed, fix every `[[...]]` link that pointed to it.
- Current behavior only. No history.
- Each fact lives on one page; other pages link to it.

## Translations

UI text goes through `$i18n.t('...')`, and the English text is the key. Locale files are `src/lib/i18n/locales/<locale>/translation.json`. A missing or empty value shows the English text.

Every PR that adds or changes UI text updates the locale files in the same PR:

- Add each new key to every locale's `translation.json`. In `en-US` and every locale other than French and Spanish, set its value to `""`.
- Translate it in the supported locales, `fr-FR` and `es-ES`. Follow the wording those files already use for similar strings.
- Record each AI translation in that locale's `translation.ai.json` under `translations`, with `ai_generated`, `model` and `translated_at`. A reviewer deletes the entry once a speaker of the language has checked it.
- When you change the English text of a key, rename the key in every locale, and translate it again in French and Spanish.
- When you remove the last use of a key, remove it from every locale and from both `translation.ai.json` files.
- Keys are sorted case-insensitively. Insert lines in place instead of re-serializing a file, since re-serializing rewrites some of them.
- Do not run `npm run i18n:parse`. It rewrites every locale file.

## UI styling

Buttons, dropdown menus, popovers and form fields use the shared classes in `src/app.css`: `btn-primary`, `btn-secondary`, `btn-ghost`, `btn-tonal`, `menu-panel`, `menu-item`, `field`, `field-outline` and `field-select`. Add width or layout utilities next to a class, such as `menu-panel max-w-[180px]`. Floating panels use `menu-panel` too; dialogs use `Modal` and keep its default surface. Do not hand-write their colors, padding, radius, hover or shadow. When a new pattern repeats, add a class there.

## Local development stack

`scripts/preview.sh` builds a local stack from the current checkout, with staging's settings, models, skill packs, and sample chats. Each branch or worktree gets its own stack, so several can run side by side. It needs `gcloud` signed in with access to secrets in GCP project `sheerwater`, Tailscale connected, and Docker running.

```bash
scripts/preview.sh up      # build and start a stack named after the current branch
scripts/preview.sh ls      # list running stacks and their ports
scripts/preview.sh down    # remove the stack, its data, and its image
```

`up` ends by printing the stack's address, its test accounts and their password, and two ways to sign in: a line to run in a browser tool's page, which signs in as the admin and reloads, and a sign-in page link with the email filled in. Sign in with what it prints. The stack is removed after 60 minutes without a request; `up --idle=MINUTES` changes that. `wiki/Development.md` has the full options.

## Contributing

- Open every PR against `dev`, not `main`.
- A PR that changes the UI includes before and after screenshots from a local stack (above).
