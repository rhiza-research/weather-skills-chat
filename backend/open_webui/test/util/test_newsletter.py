"""Approved users the newsletter list has never held are added to it, once."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from open_webui.utils import newsletter


def _user(email, role="user"):
    return SimpleNamespace(email=email, role=role)


class FakeProvider:
    def __init__(self, known=(), fail=None):
        self.known = set(known)
        self.fail = fail or {}
        self.sent = []

    async def list_emails(self):
        return set(self.known)

    async def subscribe(self, email):
        self.sent.append(email)
        if email in self.fail:
            raise self.fail[email]


async def _sync(provider, users):
    with patch.object(newsletter.Users, "get_users", lambda: users):
        return await newsletter.sync_newsletter(provider)


class SyncTest(unittest.IsolatedAsyncioTestCase):
    async def test_adds_only_approved_users_the_list_has_never_held(self):
        provider = FakeProvider(known={"onlist@example.com", "left@example.com"})
        added = await _sync(
            provider,
            [
                _user("new@example.com"),
                _user("Admin@Example.com", role="admin"),
                _user("OnList@example.com"),
                _user("left@example.com"),  # unsubscribed, still on the list
                _user("waiting@example.com", role="pending"),
            ],
        )
        self.assertEqual(
            sorted(provider.sent), ["admin@example.com", "new@example.com"]
        )
        self.assertEqual(added, 2)

    async def test_a_refused_address_does_not_stop_the_others(self):
        provider = FakeProvider(
            fail={"bad@example.com": newsletter.Rejected("email_invalid")}
        )
        added = await _sync(
            provider, [_user("bad@example.com"), _user("good@example.com")]
        )
        self.assertEqual(sorted(provider.sent), ["bad@example.com", "good@example.com"])
        self.assertEqual(added, 1)

    async def test_a_rate_limit_ends_the_run(self):
        users = [_user(f"u{i}@example.com") for i in range(5)]
        provider = FakeProvider(
            fail={u.email: newsletter.RateLimited("429") for u in users}
        )
        added = await _sync(provider, users)
        self.assertEqual(len(provider.sent), 1)
        self.assertEqual(added, 0)


class ButtondownTest(unittest.IsolatedAsyncioTestCase):
    """Against a local server that answers as Buttondown's API spec describes."""

    async def asyncSetUp(self):
        self.requests = []
        self.post_reply = (201, {"email_address": "x"})

        async def list_subscribers(request):
            self.requests.append(request)
            page = int(request.query["page"])
            pages = {
                1: (["A@example.com", "b@example.com"], "more"),
                2: (["gone@example.com"], None),
            }
            emails, next_url = pages[page]
            return web.json_response(
                {
                    "results": [{"email_address": e} for e in emails],
                    "next": next_url,
                    "count": 3,
                }
            )

        async def create_subscriber(request):
            self.requests.append(request)
            self.body = await request.json()
            status, body = self.post_reply
            return web.json_response(body, status=status)

        app = web.Application()
        app.router.add_get("/subscribers", list_subscribers)
        app.router.add_post("/subscribers", create_subscriber)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.provider = newsletter.Buttondown("key-1")
        self.provider.URL = str(self.server.make_url("/subscribers"))

    async def test_lists_every_page_in_lower_case(self):
        self.assertEqual(
            await self.provider.list_emails(),
            {"a@example.com", "b@example.com", "gone@example.com"},
        )
        self.assertEqual(self.requests[0].headers["Authorization"], "Token key-1")

    async def test_subscribes_without_confirmation_or_collision_header(self):
        await self.provider.subscribe("new@example.com")
        self.assertEqual(
            self.body, {"email_address": "new@example.com", "type": "regular"}
        )
        headers = self.requests[0].headers
        self.assertEqual(headers["Authorization"], "Token key-1")
        self.assertNotIn("X-Buttondown-Collision-Behavior", headers)

    async def test_an_existing_address_is_refused(self):
        self.post_reply = (400, {"code": "email_already_exists", "detail": "x"})
        with self.assertRaises(newsletter.Rejected):
            await self.provider.subscribe("old@example.com")

    async def test_rate_limits_are_recognised(self):
        for reply in [
            (429, {"detail": "slow down"}),
            (400, {"code": "rate_limited", "detail": "x"}),
            (400, {"code": "newsletter_not_accepting_subscribers", "detail": "x"}),
        ]:
            self.post_reply = reply
            with self.assertRaises(newsletter.RateLimited, msg=reply):
                await self.provider.subscribe("new@example.com")

    async def test_other_failures_raise(self):
        self.post_reply = (401, {"detail": "bad key"})
        with self.assertRaises(Exception) as caught:
            await self.provider.subscribe("new@example.com")
        self.assertNotIsInstance(
            caught.exception, (newsletter.Rejected, newsletter.RateLimited)
        )


class ProviderChoiceTest(unittest.TestCase):
    def test_no_key_means_no_provider(self):
        with patch.object(newsletter, "BUTTONDOWN_API_KEY", ""):
            self.assertIsNone(newsletter.get_provider())
        with patch.object(newsletter, "BUTTONDOWN_API_KEY", "key-1"):
            self.assertIsInstance(newsletter.get_provider(), newsletter.Buttondown)
