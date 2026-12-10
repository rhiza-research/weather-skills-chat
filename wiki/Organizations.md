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
- Admins manage members, settings, shared preferences, shared secrets, and the shared workspaces on [[Chat Workspaces]], and can turn catalog items on or off for the organization.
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
- Set organization spending limits, allow an organization to use large tool runners, and allow it to add its own models, skills, or knowledge.

A manager cannot set a password, change the account of anyone in the platform organization, delete users or organizations, read other people's chats, change who is in the platform organization, or open the rest of the admin panel.

## Catalog

Models, skill packs, and knowledge bases form a catalog.

- Public items are managed by platform admins in the platform organization and appear in every organization. A platform admin decides whether each one starts on or off. An organization admin can then turn it on or off for their own organization. A platform admin can also withdraw an item from every organization; it stays listed in the platform organization so it can be brought back.
- Organization items are private to one organization. Its admins can add models, skill packs, or knowledge bases only when a platform admin or manager allows that kind for the organization. All three are off by default.

A platform admin or manager can also allow an organization to use large tool runners, the runner sizes that need approval, with **Allow large runners** in the organizations list. It is off by default. The platform organization can always use them. See [[Tool Runner#runner-sizes]].

[[Skill Packs]] adds controls for single skills inside a pack.

## Sharing

Chats, scheduled tasks, chat workspaces, preferences, and folders are either private or shared with the organization. Everything in a personal organization is private.

- A chat's owner can share it with the organization, with **Share chat with this organization** in the chat's **…** menu in the sidebar or at the top of the chat. Every member can then read it. Only the owner can change it.
- Any member can pin a shared chat with **Pin** in its **…** menu in the sidebar, which also lists it under Pinned in their team chats. The chat stays in its folder or in the chat list as well. Dragging a chat onto Pinned also pins it. Only the chat's owner can drag it out of Pinned, which unpins it and moves it where it is dropped; a member's drop of a chat they don't own does nothing, and they unpin it from its **…** menu. Pinning is per user: it does not pin the chat for the owner or for other members, and it does not change the chat.
- If the owner makes a shared chat private, it leaves other members' chat lists, including their Pinned lists. They can no longer open it.
- Cloning a chat makes a private copy for the person who cloned it, in the same organization. Cloning from a share link puts the private copy in the organization the person is working in. Starting a new chat with a chat's files works the same way; see [[Chat Artifacts]].
- A chat's owner who belongs to more than one organization can choose **Clone chat to another organization** from the same menu, for a private or a shared chat. They pick one of their other organizations; a private copy of the chat, with its files, is made there for them, and the app switches to that organization with the copy open. Members cannot clone someone else's chat into another organization.
- Shared chats go in the organization's team folders, and private chats in their owner's own folders.

| Env var | Default | Effect |
|-|-|-|
| `ENABLE_ADMIN_CHAT_ACCESS` | `True` | Lets platform admins, while the platform organization is active, read chats shared in any organization, including ones they do not belong to. It never opens private chats and never allows changes. |

## Deleting an organization

The owner or a platform admin can delete a workspace organization. This deletes everything in it: chats, scheduled tasks and their run history, chat workspaces, secrets, preferences, folders, skill packs, knowledge bases, models, catalog choices, and usage records.

Spending limits are described on [[Usage and Spending Caps]], and inviting people on [[Invitations]].
