# Live Chat Updates

Chats, the chat list, and each chat's files update on their own while the app is open. A user does not reload the page to see what happened in another browser tab, or what another member did in a shared chat.

## What updates live

- **Messages.** A message sent in one tab appears in every other open tab of the same chat, and the reply streams there as it is written.
- **The chat list.** A chat moves to the top of Today when a message is sent or edited in it, or when it is archived, moved to a folder, or shared. Pinning or unpinning a chat adds it to or removes it from Pinned in the user's other open tabs, but not for anyone else. New chats appear, and deleted chats disappear, in every open tab. Chats in folders update the same way: a renamed, archived, or deleted chat changes or leaves its folder in every open tab. New chats and pins made while a tab was offline appear when its connection returns.
- **Files.** The file list next to a chat updates when a skill or an upload adds or changes files. See [[Chat Artifacts]].
- **Assistant activity.** While the assistant is thinking, waiting, or running skills, those updates share one line that changes in place, including timers. Several skills at once may show one short description for the batch. Opening the line shows the thinking and each skill call. Images and code-interpreter output still appear in the chat. When the assistant writes a reply, the line becomes a short summary such as **Thought for 12 seconds, called 6 skills**. The reply itself is always in the chat.
- **Tool runner.** Opening a saved chat shows its [[Tool Runner]] status when that path is on — paused if none is running, or starting or ready if one already is. Sending a message starts a runner if that chat had none. Other tabs of the same chat see the same status in the top bar, and the same CPU and memory while a runner is up. If a skill is called while the runner is paused or starting, the assistant keeps a waiting line (**Waiting for model…** or **Waiting on weather skills runner**) until the runner is ready; the skill call is not shown yet. If the runner dies while the chat is open, the next skill starts a new one and the top bar goes back to starting, then ready. That wait status does not stay up while the skill itself is installing or running.
- **Shared chats.** Members of an organization see these updates for chats shared with it, and a deleted chat leaves their open pages. Who can read a chat, and what happens when it stops being shared, is described on [[Organizations]].

## Switching chats

After sign-in, the app keeps the chats used in the past week in the browser, a few of the user's own and a few shared with the active organization. Opening one of them shows it at once, and a newer version, if there is one, loads behind it. Switching organization drops the previous organization's chats from the browser.

Each chat also keeps its chat bar in this browser: the unsent draft, the tools chosen, and switches such as web search, running code, and Read files. Coming back to the chat restores them, with or without a draft.

## Reading position

Each chat remembers where the user was reading. Coming back to a chat, or reloading the page, returns to the same place, or to the newest message if the user was at the end. The place is kept for the browser tab, so a new tab opens a chat at its newest message. The line being read stays where it is while images and other content above it finish loading. When a reply arrives while the user is reading further up — including when a skill finishes — the page stays where it is and a **New messages** button appears; it scrolls to the newest message. Whenever the user is scrolled up with nothing new below, the same button reads **Jump to latest**. Scrolling back to the newest message hides the button. The chat's scrollbar is always shown. Opening a chat from a reply notice goes to the newest message. Reply sounds and notices are described on [[Notifications]].

## Changes from two places at once

Only a chat's owner can change it, but the owner can have it open in several tabs.

- If the chat changed in another tab since this tab last saw it, a new message is sent again without asking. It is added after the newest message, so the conversation stays in one line.
- If a message cannot be sent, it stays on screen with an error on its reply, and the user can retry it.
- If an edit or a deletion conflicts with a change made elsewhere, the app loads the latest version and asks the user to try again.
- If another tab is saving the same chat at that moment, the app asks the user to try again shortly.

## Losing the connection

When the connection to the server drops and comes back, the page catches up: the chat list, the chats kept in the browser, their files, and the scheduled tasks with their latest runs are loaded again. If a reply stops arriving and the server is no longer working on it, the reply is marked as interrupted, and the user can retry it.

## Running several replicas

Live updates travel over the app's websocket connection. With more than one app replica, the replicas share that connection's state through Redis, so an update made on one replica reaches browsers connected to another. The Helm chart runs one replica by default, which needs neither setting.

| Env var | Default | Effect |
|-|-|-|
| `WEBSOCKET_MANAGER` | empty | Set to `redis` to share websocket state between replicas |
| `WEBSOCKET_REDIS_URL` | `REDIS_URL` | The Redis server used when `WEBSOCKET_MANAGER` is `redis` |
