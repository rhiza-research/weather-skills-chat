"""Approved users the newsletter list has never held are added to it, once."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from open_webui.utils import automation_scheduler, newsletter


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


class ResendTest(unittest.IsolatedAsyncioTestCase):
    """Against a local server that behaves as the live Resend API was seen to:
    creating a contact it already holds resets the unsubscribed flag, addresses
    are matched by exact case, and a segment that does not exist lists as empty.
    """

    PAGE = 2

    async def asyncSetUp(self):
        self.calls = []
        self.replies = []  # (status, body) answers given before the normal ones
        # id -> contact, newest first as Resend lists them
        self.contacts = {
            "c4": {"email": "Left@Example.com", "unsubscribed": True},
            "c3": {"email": "Away@Example.com", "unsubscribed": True},
            "c2": {"email": "member@example.com", "unsubscribed": False},
            "c1": {"email": "A@example.com", "unsubscribed": False},
        }
        self.segment = {"c1", "c2", "c4"}  # c3 is held by Resend, not in the segment

        def canned(request):
            self.calls.append((request.method, request.path))
            self.headers = request.headers
            if self.replies:
                status, body = self.replies.pop(0)
                headers = {"retry-after": "0"} if status == 429 else {}
                return web.json_response(body, status=status, headers=headers)

        def not_found():
            return web.json_response({"name": "not_found"}, status=404)

        async def get_segment(request):
            if (reply := canned(request)) is not None:
                return reply
            if request.match_info["segment"] != "seg-1":
                return not_found()
            return web.json_response({"object": "segment", "id": "seg-1"})

        async def list_contacts(request):
            if (reply := canned(request)) is not None:
                return reply
            ids = list(self.contacts)
            if "segment_id" in request.query:
                wanted = self.segment if request.query["segment_id"] == "seg-1" else ()
                ids = [i for i in ids if i in wanted]
            if "after" in request.query:
                ids = ids[ids.index(request.query["after"]) + 1 :]
            page = ids[: self.PAGE]
            return web.json_response(
                {
                    "object": "list",
                    "has_more": len(ids) > self.PAGE,
                    "data": [{"id": i, **self.contacts[i]} for i in page],
                }
            )

        async def add_to_segment(request):
            if (reply := canned(request)) is not None:
                return reply
            contact = request.match_info["contact"]
            if contact not in self.contacts or request.match_info["segment"] != "seg-1":
                return not_found()
            self.segment.add(contact)
            return web.json_response({"id": contact}, status=201)

        async def create_contact(request):
            body = await request.json()
            if (reply := canned(request)) is not None:
                return reply
            if "@" not in body["email"]:
                return web.json_response({"name": "validation_error"}, status=422)
            held = [i for i, c in self.contacts.items() if c["email"] == body["email"]]
            contact = held[0] if held else f"c{len(self.contacts) + 1}"
            self.contacts[contact] = {"email": body["email"], "unsubscribed": False}
            self.segment.update(contact for s in body.get("segments", []))
            return web.json_response({"object": "contact", "id": contact}, status=201)

        app = web.Application()
        app.router.add_get("/segments/{segment}", get_segment)
        app.router.add_get("/contacts", list_contacts)
        app.router.add_post("/contacts/{contact}/segments/{segment}", add_to_segment)
        app.router.add_post("/contacts", create_contact)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.provider = self._provider("seg-1")

    def _provider(self, segment):
        provider = newsletter.Resend("key-1", segment)
        provider.URL = str(self.server.make_url("")).rstrip("/")
        return provider

    def _posts(self):
        return [path for method, path in self.calls if method == "POST"]

    async def test_lists_every_page_of_the_segment_in_lower_case(self):
        self.assertEqual(
            await self.provider.list_emails(),
            {"a@example.com", "member@example.com", "left@example.com"},
        )
        self.assertEqual(self.headers["Authorization"], "Bearer key-1")

    async def test_a_segment_that_does_not_exist_fails_the_run(self):
        provider = self._provider("seg-typo")
        with self.assertRaises(RuntimeError):
            await provider.list_emails()
        with self.assertRaises(RuntimeError):
            await provider.subscribe("new@example.com")
        self.assertEqual(self._posts(), [])

    async def test_a_new_address_is_created_in_the_segment(self):
        await self.provider.list_emails()
        await self.provider.subscribe("new@example.com")
        self.assertEqual(self._posts(), ["/contacts"])
        self.assertEqual(
            self.contacts["c5"], {"email": "new@example.com", "unsubscribed": False}
        )
        self.assertIn("c5", self.segment)

    async def test_a_held_contact_joins_the_segment_and_stays_unsubscribed(self):
        await self.provider.list_emails()
        await self.provider.subscribe("away@example.com")
        self.assertEqual(self._posts(), ["/contacts/c3/segments/seg-1"])
        self.assertIn("c3", self.segment)
        self.assertTrue(self.contacts["c3"]["unsubscribed"])
        self.assertEqual(len(self.contacts), 4)

    async def test_subscribe_looks_contacts_up_when_the_list_was_not_read(self):
        await self.provider.subscribe("away@example.com")
        self.assertEqual(self._posts(), ["/contacts/c3/segments/seg-1"])
        self.assertTrue(self.contacts["c3"]["unsubscribed"])

    async def test_a_sync_leaves_every_unsubscribe_in_place(self):
        added = await _sync(
            self.provider,
            [
                _user("new@example.com"),
                _user("away@example.com"),  # unsubscribed, not in the segment
                _user("left@example.com"),  # unsubscribed, in the segment
                _user("member@example.com"),
                _user("waiting@example.com", role="pending"),
            ],
        )
        self.assertEqual(added, 2)
        self.assertEqual(
            sorted(self._posts()), ["/contacts", "/contacts/c3/segments/seg-1"]
        )
        self.assertTrue(self.contacts["c3"]["unsubscribed"])
        self.assertTrue(self.contacts["c4"]["unsubscribed"])
        self.assertEqual(
            sorted(c["email"].lower() for c in self.contacts.values()),
            [
                "a@example.com",
                "away@example.com",
                "left@example.com",
                "member@example.com",
                "new@example.com",
            ],
        )

    async def test_a_rate_limit_is_waited_out(self):
        await self.provider.list_emails()
        self.replies = [(429, {"name": "rate_limit_exceeded"})]
        await self.provider.subscribe("new@example.com")
        self.assertEqual(self._posts(), ["/contacts", "/contacts"])

    async def test_a_lasting_rate_limit_ends_the_run(self):
        await self.provider.list_emails()
        self.replies = [(429, {"name": "rate_limit_exceeded"})] * 10
        with self.assertRaises(newsletter.RateLimited):
            await self.provider.subscribe("new@example.com")
        self.assertEqual(len(self._posts()), newsletter.Resend.ATTEMPTS)

    async def test_a_refused_address_is_rejected(self):
        await self.provider.list_emails()
        with self.assertRaises(newsletter.Rejected):
            await self.provider.subscribe("not-an-address")
        self.replies = [(400, {"name": "validation_error"})]
        with self.assertRaises(newsletter.Rejected):
            await self.provider.subscribe("bad@example.com")

    async def test_other_failures_raise(self):
        await self.provider.list_emails()
        self.replies = [(401, {"name": "restricted_api_key"})]
        with self.assertRaises(RuntimeError):
            await self.provider.subscribe("new@example.com")
        self.replies = [(401, {"name": "restricted_api_key"})]
        with self.assertRaises(RuntimeError):
            await self.provider.list_emails()


class ProviderChoiceTest(unittest.TestCase):
    def _provider(self, key="", segment=""):
        with (
            patch.object(newsletter, "RESEND_API_KEY", key),
            patch.object(newsletter, "RESEND_NEWSLETTER_SEGMENT_ID", segment),
        ):
            return newsletter.get_provider()

    def test_the_sync_is_off_unless_the_key_and_segment_are_both_set(self):
        self.assertIsNone(self._provider())
        self.assertIsNone(self._provider(key="k"))
        self.assertIsNone(self._provider(segment="s"))
        self.assertIsInstance(self._provider(key="k", segment="s"), newsletter.Resend)


class ScheduleTest(unittest.TestCase):
    def _start(self, provider):
        scheduler = automation_scheduler.scheduler
        self.addCleanup(
            lambda: scheduler.get_job("newsletter-sync")
            and scheduler.remove_job("newsletter-sync")
        )
        with (
            patch.object(scheduler, "start"),
            patch.object(newsletter, "get_provider", return_value=provider),
            patch.object(
                automation_scheduler.AutomationRuns, "mark_interrupted", return_value=0
            ),
            patch.object(
                automation_scheduler.Automations,
                "get_enabled_scheduled",
                return_value=[],
            ),
        ):
            automation_scheduler.start_scheduler(app=None)
        return scheduler.get_job("newsletter-sync")

    def test_the_sync_runs_at_startup_and_then_daily_at_three(self):
        job = self._start(FakeProvider())
        now = datetime.now(job.next_run_time.tzinfo)
        self.assertLess(abs(job.next_run_time - now), timedelta(seconds=5))
        # A late start must not skip the run: the loop is busy at startup.
        self.assertIsNone(job.misfire_grace_time)
        following = job.trigger.get_next_fire_time(None, now)
        self.assertEqual((following.hour, following.minute), (3, 0))
        self.assertLessEqual(following - now, timedelta(days=1))

    def test_nothing_is_scheduled_when_the_sync_is_off(self):
        self.assertIsNone(self._start(None))
