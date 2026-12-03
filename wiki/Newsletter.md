# Newsletter

The app can add its users to an email newsletter list kept in [Buttondown](https://buttondown.com) or [Resend](https://resend.com). The sync is off until a deployment sets one of the services up with the settings below. When both are set up, users are added to both.

## Who is added

Once a day the app compares its users with the newsletter list and adds every user whose address the list has never held. This covers the people who already had an account when the sync was turned on and everyone who joins later.

- An account waiting for approval (see [[Requesting Access]]) is added after it is approved.
- A user is added as a confirmed subscriber. They are not sent an email asking them to confirm.
- A user who is already on the list is left as they are.

In Resend the list is one segment of the account's contacts. A user who is already a contact in Resend is put in the segment, and their subscription status is left as it is.

Buttondown limits how many subscribers can be added in a day. When there are more users to add than it allows, the rest are added on the following days.

## Unsubscribing

Users unsubscribe with the link in any newsletter email. The app never adds an unsubscribed address again and never changes an unsubscribed contact back to subscribed.

Subscribers are managed in the newsletter service, not in the app. To take someone off the list for good, unsubscribe them there. A subscriber who is deleted there, or taken out of the Resend segment, is added again on the next sync while they still have an account.

The app only adds addresses. When a user changes their email address, the new address is added and the old one stays on the list. Deleting an account does not remove its address from the list.

## Settings

| Env var | Default | Effect |
|-|-|-|
| `BUTTONDOWN_API_KEY` | empty | API key of the Buttondown newsletter that users are added to. When empty, no one is added to Buttondown. |
| `RESEND_API_KEY` | empty | Resend API key used to add users. It must be a full access key, since a sending-only key cannot manage contacts. |
| `RESEND_NEWSLETTER_SEGMENT_ID` | empty | ID of the Resend segment that users are added to. No one is added to Resend unless this and `RESEND_API_KEY` are both set. |

Set these in production only. A staging or test deployment that has them adds its own users to the same list.
