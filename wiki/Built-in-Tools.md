# Built-in Tools

Besides the skills on [[Skill Packs]] and any Workspace tools selected for a chat, the model has a set of built-in tools. Users do not need to select them.

Some built-in tools can be turned off for a chat in the Built-in group of the chat's Tools list, and for a scheduled task in the same list on its page. They are on unless turned off:

- **Email**: `list_email_recipients` and `send_email`.
- **Scheduled tasks**: the scheduled task tools. Only chats have this switch, since a scheduled task's run never gets these tools.
- **Preferences**: `list_preferences` and `create_preference`.

The others are always on, apart from those that need a chat feature such as web search or running code.

## Built-in tools

| Tool | What it lets the model do |
|-|-|
| `list_available_tools` | List the tools and skills enabled in this chat, or every tool and skill the user can use. |
| `create_scheduled_task` | Turn the current chat into a scheduled task. It copies the chat's model, skills, and switches unless the model sets them, and can set anything the task page can, such as a time limit or sharing. A run cannot see any file the task does not allow, including the ones it makes, so the model is told to name the files a run needs, such as a plot the run should check, rather than let it read every file. When a task it creates or changes can read no files, the model is reminded. See [[Scheduled Tasks]]. |
| `list_scheduled_tasks` | List the scheduled tasks in the chat's organization that the user can see, with each one's schedule, model, time limit, skills, switches, sharing, last run and its result, and the start of its prompt, or show one task's whole prompt. |
| `update_scheduled_task` | Change any setting `create_scheduled_task` can set, turn the task's scheduled runs on or off, or remove its picture. |
| `delete_scheduled_task` | Delete a scheduled task and its run history. The model is told to do this only when the user asks. |
| `secrets_page` | Give the user a link to the page where they enter a secret. The model never receives the value. See [[Secrets]]. |
| `list_preferences` | Read the user's saved [[Preferences]]. |
| `create_preference` | Save a new preference. The model is told to ask the user first. |
| `search_chats` | Find the user's other chats by text, by when they were in use, or both. Each chat is listed with its id, its title, and when it was created and last updated, in the user's timezone. With text, it searches the same chats and matches the same way as [[Chat Search]], and lists the best matches first with a score. Without text, it lists the most recently used chats first, so the model can find "what we did yesterday". See [Reading other chats](#reading-other-chats). |
| `find_in_chat` | List the places in one chat where words appear, best first: the message, how far into it, who wrote it, when, and the text around it. A place needs only one of the words; places with more of them score higher. |
| `read_chat` | Read a chat as a transcript, from its start or around a place from `find_in_chat`. The model chooses how much to read before and after the place and can ask for the next part. Images are left out. |
| `list_artifacts` | List the chat's files, or one folder of them. The model can limit how many folder levels are listed, and can ask which skills produced each image, HTML page, and Zarr store directly in the folder it lists. |
| `read_artifact` | Send a file from the chat's files to the model. The user approves each read in a popup, unless the user has allowed it to read files (see below). Images are sent as images, scaled down only if too large for the model. Other files send their whole text; a long file is searched instead and the text matching the conversation is added to the model's context. A PDF also sends its first pages as images, so the model sees its figures, maps and tables. Folders and Zarr stores cannot be read this way. |
| `create_folder` | Create a folder in the chat's files. |
| `get_tool_runner_info` | Show the chat's [[Tool Runner]]: its size and CPU and memory limits, whether it is running, the memory it uses now, how many skills are running on it, the peak memory and CPU of the most recent skill, and the other sizes the chat can use. It does not start a runner. Offered when `request_tool_runner` is. |
| `request_tool_runner` | Switch the chat's [[Tool Runner]] to another size, for example a larger one for work that ran out of memory, or back to a smaller one. Sizes that need approval ask the user first. Offered when the tool runner is on, in saved chats and scheduled task runs. See [[Tool Runner#runner-sizes]]. |
| `copy_intermediate_result` | Copy a file or folder between the chat's files and its intermediate results folder, which skills use to pass data from one step to the next. |
| `display_image` | Show an image from the chat's files in the conversation, for the user. It also shows an `.html` page, such as an interactive Plotly figure, in a sandboxed frame with a button to open it full screen. If a skill in the same turn writes that file, the display waits for the skill. To send an image to the model, use `read_artifact`; the model cannot see an HTML page. |
| `list_email_recipients` | List the addresses the model may email. |
| `send_email` | Email a message, with files from the chat attached. |

The chat's files are described on [[Chat Artifacts]].

The scheduled task tools act as the user, so the model can change or delete only the tasks the user could change on the Scheduled tasks page. A scheduled task's run is not given these tools, so it cannot create, change, or delete scheduled tasks. Instead it has `report_task_result`, which records whether the run succeeded or failed, with a short summary and optionally an image from the chat's files for the task's picture. The results are described on [[Scheduled Tasks]].

## Reading other chats

With `search_chats`, `find_in_chat`, and `read_chat` the model can look up what was said in the user's earlier chats, for example to reuse a result or continue past work.

- The tools act as the user. `search_chats` covers the chats [[Chat Search]] covers: the user's own chats in the chat's organization and the chats shared with them there, except archived ones. `find_in_chat` and `read_chat` work on any chat the user can open, and treat any other chat as if it did not exist.
- The chat the model is in is left out of `search_chats`.
- What the model reads becomes part of the current chat's context. In a chat shared with an organization, the other members see what the model writes about it.
- A scheduled task's run is not given these tools.

## Reading chat files

The **File reading** button in the chat bar, labelled **enabled** or **disabled**, decides whether the model may read the chat's files with `read_artifact` without asking. It is off by default, with a crossed-out eye: each read waits for the user to answer a popup. Turned on, it shows an open eye and the model reads files without asking. Hovering the button explains the current setting.

The popup names the file and offers:

- **Allow once**: this read only.
- **Always allow this file**: this read, and later reads of the same file in this chat, without asking.
- **Allow all files in this chat**: turns the button on for this chat.
- **Cancel**: the model is told the user declined.

What the popup allows is kept with the chat's other chat bar switches (see [[Live Chat Updates]]). A popup for a chat the user is not looking at waits until they open it; see [[Notifications]].

Scheduled tasks have the same switch on their page, where it reads **Agent allowed to read files** or **Agent not allowed to read files**. No one is present to approve a read during a run, so with the switch off a run reads only the files the task names in the field below it, and none when the field is empty. The field takes file names relative to the run's files, separated by commas, such as `stations.csv, plots/*.png, **/*.csv`. They follow Unix glob rules: `*` matches any characters within one folder, `?` matches one character, and `**` matches any number of folders, so `plots/*.png` does not match `plots/old/a.png` but `plots/**/*.png` does. Each run is told these names at the end of its prompt. A task made from a chat starts with the files that chat always allows.

## Running code

When the code interpreter is turned on for a chat, the model can also run Python with `execute_code`. The admin chooses where code runs with `CODE_INTERPRETER_ENGINE`:

- `pyodide` runs the code in the user's browser. The model can copy files and Zarr stores from the chat's files into the code's workspace before it runs, and copy results back afterward. This needs a saved chat, and copying results back needs permission to change the chat.
- `jupyter` runs the code on a Jupyter server. File copying is not available.

PNG images the code prints are shown in the conversation.

| Env var | Default | Effect |
|-|-|-|
| `CODE_INTERPRETER_JUPYTER_URL` | empty | Address of the Jupyter server |
| `CODE_INTERPRETER_JUPYTER_AUTH` | empty | How the app signs in to the Jupyter server |
| `CODE_INTERPRETER_JUPYTER_AUTH_TOKEN` | empty | Jupyter token |
| `CODE_INTERPRETER_JUPYTER_AUTH_PASSWORD` | empty | Jupyter password |
| `CODE_INTERPRETER_JUPYTER_TIMEOUT` | `60` | Timeout, in seconds, for code run on the Jupyter server |

## Web search

When an admin has set up web search and a user turns it on for a chat, the model can search the web with `web_search`. The model sends one or more queries. For each query the tool runs the search, loads the top result pages, and gives the model each page's title, address, summary, and text.

The model is told to use search to support the weather analysis rather than as a general research assistant, and to tell the user what it found, where, and how it will use it. Admins can replace this guidance.

| Env var | Default | Effect |
|-|-|-|
| `ENABLE_WEB_SEARCH` | `False` | Turns web search on for the app |
| `WEB_SEARCH_ENGINE` | empty | The search engine to use; web search does not work until one is set |
| `WEB_SEARCH_RESULT_COUNT` | `3` | Result pages the model gets per query |
| `WEB_SEARCH_CONCURRENT_REQUESTS` | `10` | How many queries run at once, and how many pages are loaded per second |
| `ENABLE_WEB_LOADER_SSL_VERIFICATION` | `True` | Check the certificates of the pages loaded |
| `WEB_SEARCH_TRUST_ENV` | `False` | Load pages through the proxy configured in the server's environment |
| `WEB_SEARCH_TOOL_DESCRIPTION` | The guidance above | What the model is told about when and how to search |
| `WEB_SEARCH_DOMAIN_FILTER_LIST` | empty | Domains search results are limited to, as a JSON array of strings |

## Email

The model can email the user and the people they work with. Allowed recipients are the user and every member of each active workspace or platform organization the user belongs to. The model can attach files, folders, and Zarr stores from the chat's files. Folders and Zarr stores are sent as zip files, laid out as described on [[Chat Artifacts]]. The number and total size of attachments is limited.

Each email is sent in the user's name from the app's sender address, and replies go to the user. A footer names the user and gives a new link to the chat as it is when the email is sent, with the date the link expires; see [[Share Links]]. The link uses the public address set on [[Deployment]].

The same mail settings send [[Invitations]], password reset links (see [[Signing In and Out]]), access requests and approvals (see [[Requesting Access]]), credit requests (see [[Usage and Spending Caps]]), and feedback (see [[Getting Help]]):

| Env var | Default | Effect |
|-|-|-|
| `EMAIL_TOOL_SMTP_HOST` | empty | Mail server |
| `EMAIL_TOOL_SMTP_PORT` | `465` | Mail server port |
| `EMAIL_TOOL_SMTP_USERNAME` | empty | Mail server login |
| `EMAIL_TOOL_SMTP_PASSWORD` | empty | Mail server password |
| `EMAIL_TOOL_SMTP_USE_TLS` | `true` | Connect with TLS from the start when true; connect plain and upgrade with STARTTLS when false |
| `EMAIL_TOOL_FROM_EMAIL` | empty | Sender address |

Email works only when the host, login, password, and sender address are all set.

How these settings are read, and when a change made in the app takes effect, is described on [[Deployment]].
