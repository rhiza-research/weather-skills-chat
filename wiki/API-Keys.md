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

Admin access stops working if the person who made the key stops being a platform admin. Read admin settings includes exporting the settings, which shows the sign-in settings and the keys saved for connections, but not the LDAP bind password.

A key can have more than one of these. Write access does not include read access, so a key that needs both gets both. No key can be used for anything outside its list, such as chatting with a model, downloading the database, or the delete-all actions; those need someone signed in.

A key never reaches more than the person who made it can: it sees only the chats that person can see, and it has admin powers only if that person is an admin.

### What only a signed-in person can do

Whatever its access, a key can't change who can sign in, so it can't turn itself into a sign-in that outlives it. Only someone signed in can:

- make, list, or delete API keys
- set a password or change an email address
- change an account's role
- add people to the platform organization or change their role there
- invite an admin, or invite anyone to the platform organization
- change the sign-in settings or the LDAP settings
- import settings
- change the mail server settings, which carry password reset and invitation links
- change the tool servers, which can be sent the session of the person using them

## Managing keys

The **API keys** section lists each key with its name, its first few characters, its access, when it was made, and when it expires. An expired key stays in the list, marked expired, and no longer works. Deleting a key stops it working at once.

API keys are not sign-ins: signing out everywhere and changing the password leave them working, as described on [[Signing In and Out]]. Deleting an account deletes its keys.

## Admin settings

In the admin panel, under General settings:

| Setting                       | Default | Effect                                                                                         |
| ----------------------------- | ------- | ---------------------------------------------------------------------------------------------- |
| Enable API Key                | on      | When off, no key works and the **API keys** section is hidden                                  |
| API Key Endpoint Restrictions | off     | When on, every key works only on the parts of the app an admin lists, on top of its own access |

A key for the first admin can also be set when the app starts, as described on [[Deployment]].
