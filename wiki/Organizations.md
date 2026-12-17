# Organizations

An organization is a space that people share. Chats, scheduled tasks, secrets, preferences, folders, skill packs, knowledge bases, models, and usage all belong to an organization. The app works in one active organization at a time, and everything a user sees and does happens in it. Users who belong to several organizations switch between them, either from the Organization row near the top of the sidebar, above search, which always shows the active organization, or from the user menu. The app remembers the active organization in each browser.

A chat stays in the organization it was created in. Its replies use that organization's skills, secrets, preferences, models, and limits, even when the user has another organization active. When the user is no longer a member of that organization, or it is inactive, the active organization is used instead. Opening a chat from another organization the user belongs to, whether from the sidebar, a link, or a notification, switches the app to that organization first. A chat the user can read in an organization they do not belong to opens without switching.

## Kinds of organization

| Kind | What it is | Members |
|-|-|-|
| Personal | Every user has one. It is the default active organization. | Only that user |
| Workspace | A shared organization for a team. Any verified user can create one. It stays inactive until a platform admin or manager activates it. | Owners, admins, and users |
| Platform | One organization for the people who run the app. | Owners, admins, and managers |

Inactive organizations are hidden and cannot be used. Personal organizations and the platform organization cannot be deactivated or deleted.

## Roles

An organization member is an owner, an admin, or a user.

- Owners can do everything admins can, and are the only ones who can make someone an owner or change an owner's role.
- Admins manage members, settings, shared preferences, and shared secrets, and can turn catalog items on or off for the organization.
- Users work in the organization and use what it offers.

An organization always keeps at least one owner. Organization admins add people by inviting them by email, whether or not they already have an account; see [[Invitations]]. Only platform admins and managers add existing accounts directly, by searching users by name or email. Adding a person whose account is waiting for approval activates the account.

Admins and owners can change the organization's name, description, logo, and default models. In **Organization settings** they can also archive every chat shared with the organization. Each one is archived for every member, and its owner can unarchive it. Private chats are not changed.

## Platform admins

A platform admin is an admin or owner of the platform organization. Platform admins activate new organizations, see every organization, set organization spending limits, manage the public catalog, and can add and remove members in any organization.

The Open WebUI admin role, including the admin settings, applies only while the platform organization is active. A platform admin or manager who opens an admin page while another organization is active, for example from a link in an email, is switched to the platform organization, and the page reloads there. In any other organization, a platform admin works with the role their membership there gives them. An existing Open WebUI admin account is added to the platform organization as an admin on its next request.

## Platform managers

A platform manager is a member of the platform organization with the manager role. Managers look after users and organizations and have no other admin rights. A platform admin gives the role under **Platform organization membership** in the admin panel, by inviting someone as a manager or by changing a member's role.

While the platform organization is active, a manager opens **Users and Organizations** in the admin panel, and there can:

- See every user and organization.
- Approve accounts that are waiting for approval, and invite people to the platform as users. See [[Requesting Access]] and [[Invitations]].
- Change a user's name and email address.
- Activate new organizations, and change an organization's name and description.
- Add a person to any organization except the platform organization, as a user or an admin, and remove members who are not owners.
- Set organization spending limits, allow an organization to use large tool runners or the Zarr map, and allow it to add its own models, skills, or knowledge.

A manager cannot set a password, change the account of anyone in the platform organization, delete users or organizations, read other people's chats, change who is in the platform organization, or open the rest of the admin panel.

## Catalog

Models, skill packs, and knowledge bases form a catalog.

- Public items are managed by platform admins in the platform organization and appear in every organization. A platform admin decides whether each one starts on or off. An organization admin can then turn it on or off for their own organization. A platform admin can also withdraw an item from every organization; it stays listed in the platform organization so it can be brought back.
- Organization items are private to one organization. Its admins can add models, skill packs, or knowledge bases only when a platform admin or manager allows that kind for the organization. All three are off by default. These switches, and **Allow large runners** below, are in the organization's edit dialog, or the user's for a personal organization. Hovering the edit button lists the ones that are on.

A platform admin or manager can also allow an organization to use large tool runners, the runner sizes that need approval, with **Allow large runners**. It is off by default. The platform organization can always use them. See [[Tool Runner#runner-sizes]].

A platform admin or manager can also allow an organization to open a chat's Zarr stores on a map, with **Allow Zarr map** in the organizations list. It is off by default. The platform organization can always use it. See [[Chat Artifacts]].

[[Skill Packs]] adds controls for single skills inside a pack.

## Sharing

Chats, scheduled tasks, and preferences are either private or shared with the organization. A chat can also be shared with named members. Folders are always each user's own. Everything in a personal organization is private.

- A chat's owner shares it in the **Share chat** dialog, opened with the share button at the top of the chat or **Share chat** in the chat's **…** menu, at the top of the chat or in the sidebar. Under **People with read access**, the owner searches for **Everyone in** the organization or one of its members, picks an entry, and adds it with the check button. Each entry added is listed, with the organization's logo or each member's picture, and a button that removes it. People added by name and everyone in the organization can read the chat and its files. Only the owner can change it. Links for people outside the organization are made under **Public snapshots**; see [[Share Links]]. In a personal organization the dialog offers links only.
- The sidebar has two sections. **My chats** lists the chats the user owns, whoever they are shared with. **Shared with me** lists other people's chats the user can read, whether shared with them by name or with everyone in the organization. A personal organization has only **My chats**.
- Any member can pin a chat shared with them with **Pin** in its **…** menu in the sidebar, which also lists it under Pinned in **Shared with me**. The chat stays in its folder or in the chat list as well. Dragging a chat onto Pinned also pins it, and dragging it out of Pinned unpins it and moves it where it is dropped. Pinning is per user: it does not pin the chat for the owner or for other members, and it does not change the chat.
- When the owner stops sharing a chat with someone, it leaves that person's chat list, including their Pinned list, and they can no longer open it. Turning off **Everyone in** the organization leaves the chat shared with the members picked by name.
- Someone removed from the organization loses the chats shared with them by name, and does not get them back if they are added again.
- Cloning a chat makes a private copy for the person who cloned it, in the same organization. Cloning from a share link puts the private copy in the organization the person is working in. Starting a new chat with a chat's files works the same way; see [[Chat Artifacts]].
- A chat's owner who belongs to more than one organization can choose **Clone chat to another organization** from the same menu, for a private or a shared chat. They pick one of their other organizations; a private copy of the chat, with its files, is made there for them, and the app switches to that organization with the copy open. Members cannot clone someone else's chat into another organization.
- Each section has its own folders, and they are the user's alone: nobody else sees them or what is filed in them. A user's own chats go in **My chats** folders, and other people's chats in **Shared with me** folders. Filing a chat someone else owns does not move it for its owner or for anyone else. Deleting a **Shared with me** folder puts its chats back in the **Shared with me** list; it does not delete them.

| Env var | Default | Effect |
|-|-|-|
| `ENABLE_ADMIN_CHAT_ACCESS` | `True` | Lets platform admins, while the platform organization is active, read chats shared with everyone in any organization, including ones they do not belong to. It never opens private chats or chats shared only with named members, and never allows changes. |

## Deleting an organization

The owner or a platform admin can delete a workspace organization. This deletes everything in it: chats, scheduled tasks and their run history, secrets, preferences, folders, skill packs, knowledge bases, models, catalog choices, and usage records.

Spending limits are described on [[Usage and Spending Caps]], and inviting people on [[Invitations]].
