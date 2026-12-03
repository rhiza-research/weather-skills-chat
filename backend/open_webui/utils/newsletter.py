"""Adds the app's approved users to the newsletter list.

The list provider is the record of who has been added: each run asks it for
every address it holds and adds the approved users it has never seen. Nothing
is stored here. An address the provider already holds, unsubscribed ones
included, is never sent again, so an unsubscribe is never undone.

To use another provider, write a class with the two NewsletterProvider methods
and return it from get_provider().
"""

import asyncio
import logging
from typing import Optional, Protocol

import aiohttp

from open_webui.env import BUTTONDOWN_API_KEY, SRC_LOG_LEVELS
from open_webui.models.users import Users

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])


class RateLimited(Exception):
    """The provider is taking no more subscribers for now."""


class Rejected(Exception):
    """The provider refused this address. Other addresses may still go in."""


class NewsletterProvider(Protocol):
    async def list_emails(self) -> set[str]:
        """Every address on the list in lower case, unsubscribed ones included."""
        ...

    async def subscribe(self, email: str) -> None:
        """Add an address without a confirmation email.

        Raises RateLimited or Rejected. Must not resubscribe an address that
        unsubscribed.
        """
        ...


class Buttondown:
    URL = "https://api.buttondown.com/v1/subscribers"

    def __init__(self, api_key: str):
        self._headers = {"Authorization": f"Token {api_key}"}

    def _session(self) -> aiohttp.ClientSession:
        return aiohttp.ClientSession(
            headers=self._headers, timeout=aiohttp.ClientTimeout(total=30)
        )

    async def list_emails(self) -> set[str]:
        emails: set[str] = set()
        page = 1
        async with self._session() as session:
            while True:
                async with session.get(self.URL, params={"page": page}) as response:
                    response.raise_for_status()
                    body = await response.json()
                emails.update(s["email_address"].lower() for s in body["results"])
                if not body.get("next"):
                    return emails
                page += 1

    async def subscribe(self, email: str) -> None:
        # No X-Buttondown-Collision-Behavior header: "add" would resubscribe
        # an address that unsubscribed. The default refuses it.
        async with self._session() as session:
            async with session.post(
                self.URL, json={"email_address": email, "type": "regular"}
            ) as response:
                if response.status == 201:
                    return
                try:
                    code = (await response.json()).get("code")
                except Exception:
                    code = None
                if response.status == 429 or code in (
                    "rate_limited",
                    "newsletter_not_accepting_subscribers",
                ):
                    raise RateLimited(code or response.status)
                if response.status == 400:
                    raise Rejected(code)
                response.raise_for_status()
                raise RuntimeError(f"Unexpected status {response.status}")


def get_provider() -> Optional[NewsletterProvider]:
    """The configured list, or None when no provider is set up."""
    if BUTTONDOWN_API_KEY:
        return Buttondown(BUTTONDOWN_API_KEY)
    return None


async def sync_newsletter(provider: NewsletterProvider) -> int:
    """Add approved users the list has never held. Returns how many went in."""
    known = await provider.list_emails()
    users = await asyncio.to_thread(Users.get_users)
    missing = {u.email.lower() for u in users if u.role != "pending"} - known
    added = 0
    for email in missing:
        try:
            await provider.subscribe(email)
        except Rejected as e:
            # shortcut: a refused address is tried again every run, one request
            # each; store the refusal if these ever eat into the provider's limit.
            log.warning("Newsletter provider refused a user: %s", e)
            continue
        except RateLimited as e:
            log.info(
                "Newsletter provider rate limit (%s): %d of %d added, rest next run",
                e,
                added,
                len(missing),
            )
            break
        added += 1
    return added
