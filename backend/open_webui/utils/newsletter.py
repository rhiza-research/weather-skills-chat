"""Adds the app's approved users to the newsletter list.

The list provider is the record of who has been added: each run asks it for
every address it holds and adds the approved users it has never seen. Nothing
is stored here. An address the provider already holds, unsubscribed ones
included, is never sent again, so an unsubscribe is never undone.

Resend is the one provider. To use another, write a class with the two
NewsletterProvider methods and return it from get_provider().
"""

import asyncio
import logging
from typing import Optional, Protocol

import aiohttp

from open_webui.env import (
    RESEND_API_KEY,
    RESEND_NEWSLETTER_SEGMENT_ID,
    SRC_LOG_LEVELS,
)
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


def _session(headers: dict) -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        headers=headers, timeout=aiohttp.ClientTimeout(total=30)
    )


class Resend:
    """Resend keeps one contact per address and sends a newsletter to a
    segment of them, so the list here is one segment.

    Checked against the live API: creating a contact Resend already holds
    resets its unsubscribed flag, and addresses that differ only in case are
    separate contacts. So a contact is only created when Resend holds the
    address in no spelling, and an existing one is put in the segment by id,
    which leaves the flag alone.
    """

    URL = "https://api.resend.com"
    # Resend limits requests per second, so a 429 is waited out, not left
    # for the next run.
    ATTEMPTS = 4

    def __init__(self, api_key: str, segment_id: str):
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._segment_id = segment_id
        # Lower-case address -> id of every contact Resend holds.
        self._contact_ids: Optional[dict[str, str]] = None

    async def _request(self, session, method: str, path: str, **kwargs):
        for attempt in range(self.ATTEMPTS):
            async with session.request(method, self.URL + path, **kwargs) as response:
                if response.status != 429:
                    try:
                        body = await response.json()
                    except Exception:
                        body = {}
                    return response.status, body if isinstance(body, dict) else {}
                try:
                    wait = float(response.headers.get("retry-after", 1))
                except ValueError:
                    wait = 1
            if attempt < self.ATTEMPTS - 1:
                await asyncio.sleep(min(wait, 10))
        raise RateLimited(429)

    async def _get(self, session, path: str, **params) -> dict:
        status, body = await self._request(session, "GET", path, params=params)
        if status != 200:
            raise RuntimeError(f"Resend GET {path} failed: {status} {body.get('name')}")
        return body

    async def _contacts(self, session, **params) -> list[dict]:
        contacts: list[dict] = []
        params["limit"] = 100
        while True:
            body = await self._get(session, "/contacts", **params)
            contacts += body["data"]
            if not body.get("has_more") or not body["data"]:
                return contacts
            params["after"] = body["data"][-1]["id"]

    async def list_emails(self) -> set[str]:
        async with _session(self._headers) as session:
            # A segment that does not exist lists as empty, which would make
            # every user look new.
            await self._get(session, f"/segments/{self._segment_id}")
            everyone = await self._contacts(session)
            members = await self._contacts(session, segment_id=self._segment_id)
        self._contact_ids = {c["email"].lower(): c["id"] for c in everyone}
        return {c["email"].lower() for c in members}

    async def subscribe(self, email: str) -> None:
        if self._contact_ids is None:
            await self.list_emails()
        contact_id = self._contact_ids.get(email.lower())
        async with _session(self._headers) as session:
            if contact_id:
                status, body = await self._request(
                    session,
                    "POST",
                    f"/contacts/{contact_id}/segments/{self._segment_id}",
                )
            else:
                status, body = await self._request(
                    session,
                    "POST",
                    "/contacts",
                    json={"email": email, "segments": [{"id": self._segment_id}]},
                )
        if 200 <= status < 300:
            return
        if status in (400, 404, 409, 422):
            raise Rejected(body.get("name") or status)
        raise RuntimeError(f"Resend answered {status} {body.get('name')}")


def get_provider() -> Optional[NewsletterProvider]:
    """The list that is set up, or None when the sync is off."""
    if RESEND_API_KEY and RESEND_NEWSLETTER_SEGMENT_ID:
        return Resend(RESEND_API_KEY, RESEND_NEWSLETTER_SEGMENT_ID)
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
            # each; store the refusal if these ever add up.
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
