# Workspaces

A workspace is a named folder of files that is kept between chats. A chat or scheduled task started in a workspace uses the workspace's files as its own, in place of the separate files every other chat gets on [[Chat Artifacts]]. What one chat or run leaves there, the next one finds: data fetched once, a dataset that grows each day, plots from earlier runs.

A workspace is not the kind of organization called a workspace on [[Organizations]]. Workspaces are managed on a tab of the sidebar's **Configuration** page, beside Models, Skills, Secrets, and Preferences.

## Owning and sharing a workspace

Any user can make a workspace. It belongs to them and to the organization they made it in, and only they can use it until they share it.

It is shared with **Share** on the workspace's card on the **Workspaces** tab, which opens the **Share workspace** dialog.

Under **People with access**, a search finds the organization's members by name or email, and **Everyone in** the organization. Each is added with **Read**, **Write**, or **Manage**, and is then listed with that access, which can be changed, and a remove button.

Someone with **Read** access can open the workspace's files. Someone with **Write** access can also work in it: start chats and scheduled tasks in it and upload files. Someone with **Manage** access can also share it: they open the same dialog and change anyone's access, their own included. A person named with one level while everyone has another gets the higher of the two. Only the owner renames or deletes the workspace, and the owner's access cannot be changed.

A workspace in a personal organization cannot be shared. Someone removed from the organization loses the workspaces shared with them by name, and does not get them back if they are added again. When its owner leaves the organization or is deleted, the workspace goes to whoever it was shared with first to manage, else first to write. With no one, it is deleted with its files.

## Where workspaces are

There are two places:

- **Under the message box of a new chat**, the **Workspace** list is where a chat is started in a workspace and where a workspace is made. It lists the workspaces the user can write to, under **My workspaces** and **Workspaces shared with me**. See [Chats in a workspace](#chats-in-a-workspace).
- **The Workspaces tab** on the **Configuration** page lists, for the active organization, the user's own workspaces under **My workspaces** and the ones other people shared with them under **Workspaces shared with me**. Each has a **Copy API link** button for its address and shows how many chats and scheduled tasks it has. A user's own workspace is marked **Private**, **Shared** when it is shared with named people, or **Organization** when it is shared with everyone, and has **Share**, **Rename**, and **Delete**. A workspace shared with the user is marked **Read**, **Write**, or **Manage** and names its owner; one they manage also has **Share**. **New workspace** at the top asks for a name and creates one.

A workspace has no page of its own. Its files are seen in the files panel of a chat that is in it, or read at its address.

## A workspace's address

A workspace's files have an address of their own that does not depend on any chat. It contains the workspace's name, so it can be read, and part of its id. It keeps working when chats in the workspace are deleted and when the workspace is renamed, and stops only when the workspace is deleted.

In a chat that is in a workspace, **Copy link** and **Copy code to open in Python** on [[Chat Artifacts]] copy this address in place of the chat's, for anyone who can read the workspace. Someone who can read the chat but not the workspace gets the chat's address. The address is read with an API key the same way a chat's files are, by those who can read the workspace.

This makes a workspace a place to publish data: a scheduled task that writes or updates files there each day keeps them at the same addresses for scripts to read, and sharing the workspace with **Read** access lets other people's scripts read them without being able to change them.

## Chats in a workspace

On a new chat, the folder button in the message box reads **New workspace**: the chat is not put in a workspace and keeps its own files, which no other chat sees. The button opens a list of the workspaces the user can write to. Choosing one starts the chat in that workspace when the first message is sent, and the button then shows its name. Typing a name in **Create a workspace** at the bottom of the list creates a workspace owned by the user and chooses it. The button is not shown for a temporary chat. A chat is put in a workspace when it starts, or when its files are made into one (below), and it stays there. The chat is private, belongs to the person who started it, and is in the workspace's organization. Its files are not private when the workspace is shared: everyone the workspace is shared with can see what the chat writes there.

At the top of a chat's file list, next to the workspace's name or **No workspace**, the person who started the chat has **Rename**. In a chat in no workspace, naming it and confirming makes the chat's files a workspace of that name, owned by them and in the chat's organization, with the chat in it; the files stay as they are. In a chat in a workspace, the workspace's owner can rename it there.

In a chat in a workspace:

- The chat's files are the workspace's files. Skills read and write them, uploads land there, and the files panel shows them, with the workspace's name beside **Artifacts**.
- With every message, the model is told the workspace's name, that its files are kept after the chat and shared with the workspace's other chats and scheduled tasks, how many files, Zarr stores, images, and folders it held when the chat started, what is at its top level, and to list and explore the files before downloading anything again. The chat's top shows the same note, collapsed under **The chat was started with the following notes as context:**.
- Several chats and runs can work in a workspace at the same time. They see each other's files as they are written, and the intermediate results folder is shared too. A chat's file list is read again each time the chat is opened; while it stays open, it does not follow what another chat writes.
- Anyone who can read the chat can read all of the workspace's files through it, in that chat's files panel. Sharing a chat that is in a workspace therefore shows the people it is shared with every file in the workspace, also the files other chats put there and files added later, and the **Share chat** dialog says so. They cannot change the files, and the workspace is not in their lists unless it is shared with them too. To work on the files they clone the chat.
- If the person who started the chat is lowered to **Read**, the chat stays theirs to read, with the workspace's files, but they can no longer send messages or upload files in it. If the workspace stops being shared with them, or they leave the organization, the chat stays theirs to read but its workspace files are no longer shown to them, and they cannot share the chat.

Deleting a chat in a workspace leaves the workspace's files. Cloning one or making a share link to it copies the workspace's files as they are then; the copy is not in the workspace, and the model in a clone is told so.

## Scheduled tasks in a workspace

A scheduled task's page has a **Workspace** field listing the workspaces the user can write to, in the organization. Every run of the task then starts in that workspace, as a chat does, with the same note to the model. Asking the model to schedule a chat that is in a workspace puts the new task in the same workspace when the user can write to it.

A run by someone who cannot write to the workspace works on a copy of the workspace's files in that person's chat. This happens when a task shared with the organization uses a workspace that is not shared with everyone for writing and another member starts it with Run now, and when the task's owner has lost write access to the workspace. The model is told the files are a copy and that changes do not reach the workspace. See [[Scheduled Tasks]].

## Who can do what

| | Who |
|---|---|
| Create a workspace | Any user |
| Rename, delete, or transfer it to someone it is shared with | Its owner |
| Share it | Its owner and people with **Manage** access |
| Work in it: start chats, attach scheduled tasks, upload files | Its owner and people with **Write** or **Manage** access |
| Open its files at its address, also from scripts as on [[Chat Artifacts]] | Its owner and people with any access |
| Read its files through a chat in it | Anyone who can read that chat |

People who work in a workspace share everything in it: a file one person's chat writes can be read and run by another person's chat.

## Deleting a workspace

**Delete** on a workspace that is shared first offers to transfer it instead, to anyone it is shared with, whatever their access. The person chosen becomes its owner and everyone else keeps the access they have; the former owner keeps only what everyone in the organization may do.

Choosing to delete it, or deleting a workspace that is not shared, asks for confirmation and says how many chats and scheduled tasks are affected. For a workspace that is shared it adds that it is deleted for everyone it is shared with, whatever their access, and that some of the chats and tasks may be theirs. Then:

- The workspace's files are deleted, in the way a deleted chat's are on [[Chat Artifacts]].
- Its chats are archived. They keep their messages, are no longer in a workspace, and have no files.
- Its scheduled tasks have their scheduled runs turned off. Turning one back on makes its runs fail until the task is given another workspace or none.

## Size

A workspace's files have the same ceiling as one chat's files on [[Tool Runner]].
