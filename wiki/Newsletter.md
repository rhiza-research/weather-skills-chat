# Newsletter

The app can add its users to an email newsletter list kept in [Resend](https://resend.com). The list is one segment of the Resend account's contacts. The sync is off until a deployment sets the two settings below.

## Who is added

Each time the app starts, and once a day after that, it compares its users with the segment and adds every user who is not in it. This covers the people who already had an account when the sync was turned on and everyone who joins later.

- An account waiting for approval (see [[Requesting Access]]) is added after it is approved.
- A user is added as a subscribed contact. They are not sent an email asking them to confirm.
- A user who is already in the segment is left as they are.
- A user who is already a contact in Resend, but not in the segment, is put in the segment. Their subscription status is left as it is.

A user is matched to a Resend contact by email address, ignoring upper and lower case.

## Unsubscribing

Users unsubscribe with the link in any newsletter email. The app never changes an unsubscribed contact back to subscribed.

Contacts are managed in Resend, not in the app. To take someone off the list for good, unsubscribe them there. A contact who is deleted there, or taken out of the segment, is added again on the next sync while they still have an account.

The app only adds addresses. When a user changes their email address, the new address is added and the old one stays on the list. Deleting an account does not remove its address from the list.

## Settings

| Env var | Default | Effect |
|-|-|-|
| `RESEND_API_KEY` | empty | Resend API key used to add users. It must be a full access key, since a sending-only key cannot manage contacts. |
| `RESEND_NEWSLETTER_SEGMENT_ID` | empty | ID of the Resend segment that users are added to. No one is added unless this and `RESEND_API_KEY` are both set. When the segment does not exist, no one is added. |

Set these in production only. A staging or test deployment that has them adds its own users to the same list.
