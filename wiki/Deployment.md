# Deployment

Weather Skills Chat runs as one container image, usually on Kubernetes with the project's Helm chart.

## Container image

The image is published as `ghcr.io/rhiza-research/weather-skills-chat` for `linux/amd64`. Images are built from the `main` and `dev` branches, from pull requests, and from release tags shaped like `vX.Y.Z` or `vX.Y.Z-<suffix>`. Each image is tagged with its branch, pull request, or release version and with its commit, and builds of `main`, the default branch, are also tagged `latest`.

The image includes Python and the `git` and `uv` tools that [[Skill Packs]] need. The speech, embedding, and tokenizer models are built into the image outside the data directory, so mounting a data volume does not hide them.

The [[Tool Runner]] image, `ghcr.io/rhiza-research/weather-skills-sandbox-runner`, is built and published from the infrastructure repository, not from this one. That image includes a cache of the Python packages the Weather Skills catalog skills declare, so a new runner does not download those packages on the first skill.

| Env var | Default | Effect |
|-|-|-|
| `MODEL_CACHE_DIR` | `/app/backend/cache` in the image; `backend/cache` in a source checkout | Where the app loads the built-in models from |
| `RAG_EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Embedding model the app uses for documents |
| `WHISPER_MODEL` | `base` | Speech-to-text model |
| `TIKTOKEN_ENCODING_NAME` | `cl100k_base` | Tokenizer used to split documents |

The build arguments `USE_EMBEDDING_MODEL`, `WHISPER_MODEL`, and `USE_TIKTOKEN_ENCODING_NAME` only choose which models are built into the image. Their defaults match the defaults above. An image built with other models needs the matching variables above set when it runs.

## Release model

- Pull requests target the `dev` branch, and feature branches are rebased onto `dev`.
- Every push to `dev` builds an image and resets the `staging` branch to that commit, with the chart pinned to the new image. Argo CD deploys staging from the `staging` branch.
- A push to `main` builds an image and deploys nothing.
- A release is a semver tag such as `v1.2.3` or `v1.2.3-rc.1` on a commit that is on `main`. It builds an image and resets the `prod` branch to the tagged commit, with the chart pinned to the release image. Argo CD deploys production from the `prod` branch, so production gets that commit's chart as well as its image. A tag on a commit that is not on `main` is not deployed.
- A browser that has opened the app before opens it from its cache. After a deploy, the previous version appears first and the page switches to the new one once it has downloaded. In browsers that support view transitions, the previous version stays on screen until the new one is ready and then fades into it. If the person has already started using the page by then, it switches to the new version when they next move to another page.
- The workflow owns the `staging` and `prod` branches. Anything committed to them directly is overwritten.
- This wiki is published from `dev`, so it describes what is on staging.

## Pull request previews

Adding the label `preview` to a pull request gives it a preview at `https://chat-pr-<number>.<tailnet>.ts.net`, which only the tailnet can reach. Each pull request gets its own address, and any number can run at once.

A preview shows the pull request's frontend with the staging backend: staging's accounts, chats, models, and skill packs. Anything done in a preview changes staging's data. Changes the pull request makes to the backend are not in its preview.

The preview follows each push to the pull request a few minutes after its image is built. It is removed when the label is removed or the pull request is merged or closed.

Signing in with Google finishes on staging, not on the preview. To sign in to a preview with a Google account, sign in to staging, run `copy(localStorage.token)` in its browser console, then run `localStorage.token = '<pasted>'; location.reload()` in the preview's console. Email and password sign-in works on the preview itself.

## Helm chart

The chart lives in the repository under `charts/weather-skills-chat`. Its [README](https://github.com/rhiza-research/weather-skills-chat/blob/main/charts/weather-skills-chat/README.md) describes every value, including storage, Postgres, storage for skill data, OAuth sign-in, web search, and OpenTelemetry. The values below change how the app itself behaves.

- `secretName` is required. It names a Kubernetes Secret that you create, which must hold `WEBUI_SECRET_KEY`. The README lists the other keys the chart reads from it.
- `image.tag` selects the app version. By default it follows the chart's `appVersion`.
- By default the app runs as one replica, with SQLite stored on a persistent volume.
- SQLite supports one app process only: one replica, and `UVICORN_WORKERS` left at 1. Running more needs Postgres, or two processes can erase each other's changes to the same chat.
- [[Chat Search]] matches text differently on SQLite and Postgres.
- [[Scheduled Tasks]] need one app process even with Postgres. Each process runs every task's schedule, so with more than one a task runs more than once, and a process that starts marks every unfinished run as an error.
- `sandbox.isolation` chooses how skills are isolated: `off` (the default), `auto` or `sandlock` or `landlock_only` for confinement on the chat server (see [[Skill Packs]]), or `k8s` for a [[Tool Runner]]. Staging and production both use `k8s`.
- `skillVenvs.enabled` gives each pod its own volume for skill environments, and `skillVenvs.maxBytes` sets how much of it skills may use. See [[Skill Packs]].
- `langfuse.enabled` turns [[Tracing]] on or off.
- With more than one app process, a setting saved in the admin settings reaches the other processes within seconds. A setting given as an environment variable is fixed for every process.

Chat and [[Tool Runner]] container logs go to Cloud Logging in the cluster project.

## Event-loop watchdog

The chat server answers every request, socket, and health check from one event loop. When something holds that loop, everything else waits, and a hold longer than the liveness probe's timeout restarts the pod. The watchdog writes these holds to the server log:

- Each stall: a hold at least as long as the stall threshold, with how long it lasted.
- The code holding the loop, as a stack trace taken while the stall is still happening.
- Once a minute, a summary: the longest hold and the share of that minute the loop was held.
- Each slow garbage-collection pass, with how long it took and which thread ran it. A full pass holds the whole server, whichever thread runs it.
- Once an hour, a heap summary: how many objects the garbage collector scans, how many it skips because they were frozen at startup, and the most common object types.

It costs about 0.2% of one CPU core when the server is idle, and adds no delay that could be measured under load, so it is meant to stay on in production. The hourly heap summary holds the server for about a quarter as long as one full garbage-collection pass.

| Env var | Default | Effect |
|-|-|-|
| `LOOP_WATCHDOG_ENABLED` | `true` | Turns the watchdog on or off |
| `LOOP_WATCHDOG_STALL_MS` | `250` | How long the loop must be held, in milliseconds, to be logged as a stall |

## How settings are read

Each setting is read from the environment variable named on these pages. A few settings also have an alias, a second variable listed beside the setting, which sets it the same way. When both a setting's own variable and its alias are set, the app uses the setting's own variable and logs a warning naming both. When either name is set, the app uses its value on every start, and changes made in the admin settings are ignored. For a text setting, an empty value counts as set. When the variable is not set, the admin settings control the setting: the app uses the value last saved there, or the built-in default when nothing was saved or `ENABLE_PERSISTENT_CONFIG` is false. `ENABLE_PERSISTENT_CONFIG` is true by default. The container image sets none of these variables.

Settings that hold a list or a group of values take JSON. When such a variable is empty, is not valid JSON, is the wrong kind of JSON value, or has an entry of the wrong shape or with a key the setting does not have, the app does not start, and the error names the variable. A JSON value replaces the setting's default entirely; nothing from the default is kept.

## Model providers

The app reaches models through OpenAI-compatible providers, which admins set up in the admin settings or in the environment, and Ollama servers, which are set up in the environment only. Connections are numbered from `0` in the order of their addresses. A second provider can serve as a backup when the first stops answering. See [[Model Fallback]].

| Env var | Default | Effect |
|-|-|-|
| `ENABLE_OLLAMA_API` | `false` | Connects the app to Ollama servers. When it is off, the app does not look for an Ollama server. |
| `OPENAI_API_BASE_URLS` | `https://api.openai.com/v1` | Addresses of the OpenAI-compatible connections, separated by `;`. Alias: `OPENAI_API_BASE_URL`. |
| `OPENAI_API_KEYS` | one connection with no key | Keys of those connections, in the same order, separated by `;`. Alias: `OPENAI_API_KEY`. |
| `OPENAI_API_CONFIGS` | empty | Settings of each OpenAI-compatible connection, as a JSON object keyed by connection number, such as `{"0": {"model_call_tracing": "openrouter"}}`. Model-call tracing is described on [[Tracing]]. |
| `OLLAMA_BASE_URLS` | empty | Addresses of the Ollama servers, separated by `;`. With none set, the app connects to no Ollama server even when `ENABLE_OLLAMA_API` is on. A trailing `/` is removed from each address. Alias: `OLLAMA_BASE_URL`. |
| `OLLAMA_API_CONFIGS` | empty | Settings of each Ollama connection, as a JSON object keyed by connection number |
| `TOOL_SERVER_CONNECTIONS` | empty | Tool servers, as a JSON array of objects, each with a `url` and the `path` of its OpenAPI description |

`OPENAI_API_BASE_URLS`, `OPENAI_API_KEYS`, and `OLLAMA_BASE_URLS` are read the same way from their own variable and from their alias: the value is split at `;` and spaces around each entry are removed. A key may be empty, which means a connection with no key; an empty `OPENAI_API_KEYS` value means no key for every address. Otherwise, when both the addresses and the keys are set, they must have the same number of entries. An address may not be empty, so an empty address value, a stray `;` in an address list, or an Ollama address of only `/` stops the app from starting. In the two `_CONFIGS` settings, a connection number must belong to an address the app has.

The Helm chart sets `ENABLE_OLLAMA_API` from `ollama.enabled`, which is `false` by default.

## Prompt caching

Calls to an Anthropic model on any OpenAI-compatible connection ask the provider to cache the conversation. A later call that starts with the same conversation reads it from the cache, which costs much less than sending it again. The provider keeps a cached conversation for five minutes from the start of the last call that wrote or read it.

To keep a chat's cache from expiring, the app re-sends the chat's last model call with the reply cut to one token when 4.5 minutes pass without a new call. While the chat's reply is running, such as during a long tool run, it keeps doing this. After the reply has ended or been stopped, it does this at most a set number of times, while the user reads and answers. The chat's next model call starts the count again. A [[Scheduled Tasks]] run gets none after it ends. A chat gets no more once it is compacted, until its next model call, because that call sends the summary and not the cached conversation (see [[Chat Compaction]]).

These keep-alive calls are never shown or saved in the chat. They are recorded as usage and count toward [[Usage and Spending Caps]].

| Env var | Default | Effect |
|-|-|-|
| `CACHE_KEEPALIVE_IDLE_COUNT` | `3` | Keep-alive calls after a chat's reply ends. The default keeps the cache for about 18 minutes after the reply's last model call started. `0` sends none. |

## First admin

When the app starts with no users and both `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` are set, it creates one account and makes it the owner of the platform organization. That account is the first platform admin, described on [[Organizations]]. Signup settings are not changed.

| Env var | Default | Effect |
|-|-|-|
| `BOOTSTRAP_ADMIN_EMAIL` | empty | First admin's email |
| `BOOTSTRAP_ADMIN_PASSWORD` | empty | First admin's password |
| `BOOTSTRAP_ADMIN_NAME` | `admin` | First admin's display name |
| `BOOTSTRAP_ADMIN_API_KEY` | not set | API key of the `BOOTSTRAP_ADMIN_EMAIL` account: `sk-` followed by more characters, with no spaces. The app sets it on every start, replacing a key made in the app. The app does not start when `ENABLE_API_KEY` is off or another account already has the key. |

## Catalog from the environment

On every start, before it answers requests, the app can create public catalog models and install public skill packs, owned by the `BOOTSTRAP_ADMIN_EMAIL` account. The catalog is described on [[Organizations]], and skill packs from the environment on [[Skill Packs]]. When `CATALOG_MODELS` or `SKILL_PACKS` lists anything, or `BOOTSTRAP_ADMIN_API_KEY` is set, that account must exist and be an owner or admin of the platform organization. Otherwise, or when anything they ask for fails, the app does not start.

| Env var | Default | Effect |
|-|-|-|
| `CATALOG_MODELS` | not set | Public models, as a JSON array of model objects, each with `id`, `name`, `base_model_id`, `meta`, and `params`, and optionally `access_control`, `is_active`, and `enabled_by_default`. Each `id` must be non-empty and listed once. A model whose `id` already exists is overwritten from the variable on every start, so changes made to it in the app last only until the next start. A model taken out of the variable is left as it is. |

For a model served through OpenRouter, a catalog model's `params` can hold `provider`, OpenRouter's [provider routing preferences](https://openrouter.ai/docs/guides/routing/provider-selection), which the app sends unchanged with every request for that model. For example, `{"provider": {"quantizations": ["fp8"]}}` lets OpenRouter use only providers that serve the model at fp8. The field is sent whatever the connection is, so set it only on models served through OpenRouter.

## Sign-in

| Env var | Default | Effect |
|-|-|-|
| `OAUTH_GROUPS_CLAIM` | `groups` | The sign-in claim that lists a user's groups |
| `LDAP_SEARCH_FILTER` | empty | Extra filter for LDAP user searches |

## Branding and links

| Env var | Default | Effect |
|-|-|-|
| `WEBUI_NAME` | `Weather Skills` | App name |
| `WEBUI_URL` | `http://localhost:3000` | The app's public address, used in links in emails and in what the model sends users |
| `WEBUI_FAVICON_URL` | `<WEBUI_URL>/static/favicon.png` | Browser tab icon |
| `WEBUI_BANNERS` | empty | [[Banners]] shown to users, as a JSON array of objects, each with `id`, `type` (the tag color: `blue`, `green`, `yellow`, `orange`, `red`, `purple`, or `gray`), `content`, `dismissible`, and `timestamp`, and optionally `title` (the text in the colored tag; empty shows a colored dot) and `expires_at` (Unix seconds after which the banner stops showing) |
| `WEBUI_HELP_EMAIL` | `help@weather-skills.org` | Support address that receives feedback from the app (see [[Getting Help]]), shown on pages before sign-in |
| `WEBUI_IMAGE_TAG` | empty | Release label shown in the app; when empty, the app version is shown. The Helm chart sets it to the image tag. |

## Formatting instruction

| Env var | Default | Effect |
|-|-|-|
| `RENDERING_PROMPT` | "Responses will be interpreted as github markdown. Please use proper escape sequences if you would like to use markdown-specific characters but not render them as markdown" | Instruction added to every chat telling the model how its replies are displayed; empty turns it off |

## Tool rounds per reply

In one reply, the model can call tools, read their results, and call more, round after round. Calls the model makes together count as one round. When a reply reaches the limit and the model still wants to call tools, the reply ends with a message saying it hit the tool-call limit before finishing. Each new message starts the count again. This applies to chats and to [[Scheduled Tasks]] runs alike.

| Env var | Default | Effect |
|-|-|-|
| `MAX_TOOL_CALL_RETRIES` | `1000` | Most tool rounds the model can take in one reply |

## Other admin settings

| Env var | Default | Effect |
|-|-|-|
| `DEFAULT_PROMPT_SUGGESTIONS` | Four weather examples | Suggestions shown on a new chat, as a JSON array of objects, each with a `title` array of strings and a `content` string |
| `MODEL_ORDER_LIST` | empty | Order of models in the model picker, as a JSON array of model ids |
| `USER_PERMISSIONS` | Built from the `USER_PERMISSIONS_*` variables | Default user permissions, as a JSON object of permission groups, each an object of `true` or `false` flags. It replaces the default entirely, so a group or flag it leaves out is not granted. When it is set, the `USER_PERMISSIONS_*` variables are not used. |
| `EVALUATION_ARENA_MODELS` | empty | Arena models, as a JSON array of objects, each with an `id`, a `name`, and a `meta` object |
| `COMFYUI_WORKFLOW_NODES` | empty | Which ComfyUI workflow nodes receive the image prompt and settings, as a JSON array of objects |
| `IMAGES_GEMINI_API_BASE_URL` | empty | Address of the Gemini image generation API |
| `IMAGES_GEMINI_API_KEY` | empty | Key for the Gemini image generation API |
| `RAG_EMBEDDING_BATCH_SIZE` | `1` | How many texts are sent to the embedding model at once |
| `RAG_OLLAMA_BASE_URL` | empty | Ollama server used for document embeddings when the embedding engine is Ollama |
