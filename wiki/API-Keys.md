An API key lets a script or another program use the app as the person who made it, without signing in. Each person can have several keys, each with its own name, access, and expiry date. Keys are managed in Settings, under Account, in the **API keys** section.

## Making a key

A new key needs:

- **Name**: what the key is for, so it can be told apart from the others later.
- **Access**: what the key may do. See [Access](#access).
- **Expires after (days)**: from 1 to 365 days. The default is 90.

The key is shown once, right after it is made. Copy it then: the app keeps only a form of the key that can't be turned back into it, so nobody, including admins, can see it again. A lost key can't be recovered; delete it and make a new one.

## Access

| Access          | What the key may do                                  |
| --------------- | ---------------------------------------------------- |
| Full access     | Everything the person can do in the app              |
| Read chats      | View the person's chats and their artifacts          |
| Read artifacts  | View chat artifacts, but not the chats               |
| Write chats     | Create, change, and delete chats and their artifacts |
| Write artifacts | Add and change chat artifacts, but not the chats     |

Platform admins can also give a key admin access:

| Access               | What the key may do                                                   |
| -------------------- | --------------------------------------------------------------------- |
| Read users           | View users, groups, organizations, and invitations                    |
| Write users          | Add, change, and remove users, groups, organizations, and invitations |
| Read admin settings  | View the admin panel's settings, models, and skill packs              |
| Write admin settings | Change the admin panel's settings, models, and skill packs            |

Admin settings access does not cover downloading the database, the delete-all actions, or Pipelines; those need full access. Admin access stops working if the person who made the key stops being a platform admin.

A key can have more than one of these. Write access does not include read access, so a key that needs both gets both. A key without full access can't be used for anything outside its list, such as chatting with a model; that needs full access.

A key never reaches more than the person who made it can: it sees only the chats that person can see, and it has admin powers only if that person is an admin.

## Managing keys

The **API keys** section lists each key with its name, its first few characters, its access, when it was made, and when it expires. An expired key stays in the list, marked expired, and no longer works. Deleting a key stops it working at once.

A key can't be used to make, list, or delete keys. Managing keys needs the person to be signed in.

API keys are not sign-ins: signing out everywhere and changing the password leave them working, as described on [[Signing In and Out]]. Deleting an account deletes its keys.

## Admin settings

In the admin panel, under General settings:

| Setting                       | Default | Effect                                                                                         |
| ----------------------------- | ------- | ---------------------------------------------------------------------------------------------- |
| Enable API Key                | on      | When off, no key works and the **API keys** section is hidden                                  |
| API Key Endpoint Restrictions | off     | When on, every key works only on the parts of the app an admin lists, on top of its own access |

A key for the first admin can also be set when the app starts, as described on [[Deployment]].
