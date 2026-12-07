# Chat Search

The **Search** box at the top of the sidebar finds chats by their text. While it holds text, the chat list shows only the matching chats, most recently updated first.

## What is searched

- The chat's title.
- Every message in the chat: what people typed, the model's replies, and the tool calls the model made, with their inputs and results. A chat can be found by the name of a skill it ran or of a file it made.

Images in a chat are not searched.

Search covers the chats the user can see in the active organization: their own, and those shared with the organization (see [[Organizations]]). Archived chats are left out.

## How text is matched

- Every word typed must be in the chat. The words can be in any order and anywhere in the chat, and capitals are ignored.
- A typed word matches the start of a word. `precip` finds "precipitation"; `cast` does not find "forecast".
- Punctuation separates words. `mediogram` finds `plot_mediogram` and `mediogram.png`.
- Spelling is not corrected.

A chat with an unusually large amount of text is found only by its title and its most recent messages.

## Tags

`tag:` followed by a tag's name shows only the chats with that tag, and `tag:none` shows the chats with no tags. Typing `tag:` lists the user's tags to pick from. Tags and text can be combined: `tag:kenya rainfall` finds the chats tagged `kenya` that mention rainfall.

## Search by the model

The model can search and read the user's other chats with the tools on [[Built-in Tools#reading-other-chats]].

## With SQLite

The matching above needs Postgres. On SQLite (see [[Deployment]]) the typed text is matched as one run of characters, anywhere in a title or message. `cast` finds "forecast", and `kenya rainfall` finds only chats where those two words appear together in that order. Search also gets slower as chats grow, because every chat is read on each search.
