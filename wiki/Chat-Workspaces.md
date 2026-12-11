# Chat Workspaces

A chat workspace is a named folder of files that is kept between chats. A chat or scheduled task started in a workspace uses the workspace's files as its own, in place of the separate files every other chat gets on [[Chat Artifacts]]. What one chat or run leaves there, the next one finds: data fetched once, a dataset that grows each day, plots from earlier runs.

Chat workspaces are not the **Workspace** page in the sidebar, which holds models, skills, and secrets and has a tab for managing them, and are not organizations.

## Private and shared workspaces

A workspace is private or shared with the organization. This is chosen when it is created and does not change.

- A **private** workspace is made by any user, for themselves. Only they work in it.
- A **shared** workspace is made by an organization admin. Every member of the organization can work in it. A personal organization has no shared workspaces.

## Where workspaces are

There are two places:

- **Under the message box of a new chat**, the **Workspace** list is where a chat is started in a workspace and where a private workspace is made. See [Chats in a workspace](#chats-in-a-workspace).
- **The Chat workspaces tab** on the sidebar's **Workspace** page, beside Models, Skills, Secrets, and Preferences, lists the workspaces the user can work in, in the active organization: their own, and in an organization the shared ones, each with how many chats and scheduled tasks it has. Those who manage a workspace rename it there, by changing its name in place, and delete it there. Organization admins also create shared workspaces there, by typing a name and pressing **New shared workspace**.

A workspace has no page of its own. Its files are seen in the files panel of a chat that is in it.

## A workspace's address

A workspace's files have an address of their own that does not depend on any chat. It contains the workspace's name, so it can be read, and part of its id. It keeps working when chats in the workspace are deleted and when the workspace is renamed, and stops only when the workspace is deleted.

In a chat that is in a workspace, **Copy link** and **Copy code to open in Python** on [[Chat Artifacts]] copy this address in place of the chat's, for anyone who can work in the workspace. Someone who only reads the chat gets the chat's address. The address is read with an API key the same way a chat's files are, by those who can work in the workspace.

This makes a workspace a place to publish data: a scheduled task that writes or updates files there each day keeps them at the same addresses for scripts to read.

## Chats in a workspace

On a new chat, **Workspace** under the message box lists the workspaces the user can work in. Choosing one starts the chat in that workspace when the first message is sent. **New workspace…** in that list asks for a name and creates a private workspace. The list is not shown for a temporary chat. A chat is put in a workspace only when it starts; it stays there, and a chat that was started outside a workspace cannot be moved into one. The chat is private, belongs to the person who started it, and is in the workspace's organization. Its files are not private when the workspace is shared: every member can see what it writes there.

In that chat:

- The chat's files are the workspace's files. Skills read and write them, uploads land there, and the files panel shows them, with the workspace's name beside **Artifacts**.
- With every message, the model is told the workspace's name, that its files are kept after the chat and shared with the workspace's other chats and scheduled tasks, how many files, Zarr stores, images, and folders it held when the chat started, what is at its top level, and to list and explore the files before downloading anything again. The chat's top shows the same note, collapsed under **The chat was started with the following notes as context:**.
- Several chats and runs can work in a workspace at the same time. They see each other's files as they are written, and the intermediate results folder is shared too. A chat's file list is read again each time the chat is opened; while it stays open, it does not follow what another chat writes.
- Anyone who can read the chat can read all of the workspace's files through it, in that chat's files panel. Sharing a chat that is in a private workspace with the organization therefore shows its members every file in the workspace, also the files other chats put there and files added later, and the chat's **…** menu says so when it shares the chat. They cannot change the files, and the workspace is not in their lists. To work on the files they clone the chat.

Deleting a chat in a workspace leaves the workspace's files. Cloning one, making a share link to it, or using **New chat with these artifacts** copies the workspace's files as they are then; the copy is not in the workspace, and the model in a clone is told so.

## Scheduled tasks in a workspace

A scheduled task's page has a **Workspace** field listing the workspaces the user can work in, in the organization. Every run of the task then starts in that workspace, as a chat does, with the same note to the model. Scheduling a chat that is in a workspace, from its menu or by asking the model, puts the new task in the same workspace when the user can work in it.

A run started with Run now by someone who cannot work in the workspace, which happens when a task shared with the organization uses a private workspace, works on a copy of the workspace's files in that person's chat. The model is told the files are a copy and that changes do not reach the workspace. See [[Scheduled Tasks]].

## Who can do what

| | Private workspace | Shared workspace |
|---|---|---|
| Create it | Any user | Organization admins |
| Work in it: start chats, attach scheduled tasks, upload, browse and download files, also from scripts as on [[Chat Artifacts]] | Its creator | Every member of the organization |
| Read its files through a chat in it | Anyone who can read that chat | Anyone who can read that chat |
| Rename and delete it | Its creator | Organization admins |

A shared workspace holds every member's work, so only admins manage it. Members who work in it share everything in it: a file one member's chat writes can be read and run by another member's chat.

## Deleting a workspace

**Delete** asks for confirmation and says how many chats and scheduled tasks are affected. For a shared workspace it adds that they may belong to other members. Then:

- The workspace's files are deleted, in the way a deleted chat's are on [[Chat Artifacts]].
- Its chats are archived. They keep their messages, are no longer in a workspace, and have no files.
- Its scheduled tasks have their scheduled runs turned off and no longer use a workspace. Turning one back on runs it with files of its own each time.

## Size

A workspace's files have the same ceiling as one chat's files on [[Tool Runner]].
