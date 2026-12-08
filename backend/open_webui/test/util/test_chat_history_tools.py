"""The model can search the user's chats, find places in one, and read a slice."""

import unittest
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import open_webui.config  # noqa: F401  Runs the migrations.
import open_webui.socket.main  # noqa: F401  Chat writes import it in a cycle.
from open_webui.internal.db import get_db
from open_webui.models.chats import Chat, ChatForm, Chats
from open_webui.utils import builtin_tools
from open_webui.utils.builtin_tools import (
    find_in_chat,
    get_builtin_tools,
    read_chat,
    search_chats,
)
from open_webui.utils.chat_transcript import find_places, read_slice, thread

TOOLS = {"search_chats", "find_in_chat", "read_chat"}


def _history(*turns, current=None):
    """Messages in one line of replies: (id, role, content), each the child of the one before."""
    messages = {}
    parent = None
    for number, (message_id, role, content) in enumerate(turns):
        messages[message_id] = {
            "id": message_id,
            "parentId": parent,
            "childrenIds": [],
            "role": role,
            "content": content,
            "timestamp": 1_700_000_000 + number * 60,
        }
        if parent:
            messages[parent]["childrenIds"].append(message_id)
        parent = message_id
    return {"messages": messages, "currentId": current or parent}


class TranscriptTest(unittest.TestCase):
    def test_thread_follows_the_branch_of_the_message_asked_for(self):
        history = _history(("u1", "user", "q"), ("a1", "assistant", "first"))
        history["messages"]["a2"] = {
            "id": "a2", "parentId": "u1", "childrenIds": [], "role": "assistant", "content": "second",
        }
        history["messages"]["u1"]["childrenIds"].append("a2")
        chat = {"history": history}
        self.assertEqual([m["id"] for m in thread(chat)], ["u1", "a1"])
        self.assertEqual([m["id"] for m in thread(chat, "a2")], ["u1", "a2"])
        self.assertEqual([m["id"] for m in thread(chat, "u1")], ["u1", "a2"])
        self.assertEqual(thread(chat, "missing"), [])

    def test_places_are_ranked_and_point_into_the_message(self):
        chat = {
            "history": _history(
                ("u1", "user", "Plot Kenya rainfall please"),
                ("a1", "assistant", "Kenya " * 3 + "is dry. " + "x" * 3000 + " rainfall and Kenya again"),
            )
        }
        places = find_places(chat, "kenya rain")
        # Both words once beats one word three times.
        self.assertEqual(
            [(p["message_id"], p["offset"], p["score"]) for p in places[:2]],
            [("u1", 5, 2.0), ("a1", 3027, 2.0)],
        )
        self.assertEqual((places[2]["message_id"], places[2]["offset"]), ("a1", 0))
        self.assertEqual(places[2]["score"], 1.5)
        text = chat["history"]["messages"]["a1"]["content"]
        self.assertTrue(text[3027:].startswith("rainfall"))
        self.assertEqual(find_places(chat, "infall"), [])

    def test_images_are_left_out_and_tool_calls_are_readable(self):
        chat = {
            "history": _history(
                (
                    "a1",
                    "assistant",
                    '<details type="tool_calls" name="plot" arguments="&quot;kenya&quot;"'
                    ' result="&quot;line one\\nline two&quot;">'
                    " data:image/png;base64,AAAAkenyaAAAA== done $\\theta$ &lt;b&gt;",
                )
            )
        }
        text = read_slice(chat)
        self.assertIn('arguments="kenya" result="line one\nline two"', text)
        # Text outside a tool call's tag is read as written.
        self.assertIn("[image] done $\\theta$ &lt;b&gt;", text)
        self.assertNotIn("AAAA", text)
        self.assertEqual(len(find_places(chat, "kenya")), 1)

    def test_a_slice_says_how_to_read_on(self):
        chat = {
            "history": _history(
                ("u1", "user", "a" * 50), ("a1", "assistant", "b" * 500), ("u2", "user", "c" * 50)
            )
        }
        whole = read_slice(chat)
        self.assertIn("message 1 of 3 | user", whole)
        self.assertIn("id u2", whole)
        self.assertTrue(whole.rstrip().endswith("[end of chat]"))

        part = read_slice(chat, "a1", offset=100, before=10, after=20)
        self.assertIn("b" * 30, part)
        self.assertNotIn("b" * 31, part)
        self.assertIn("[message id a1 (assistant), from character 90]", part)
        self.assertIn("To go on: message_id a1, offset 120, before 0", part)

        rest = read_slice(chat, "a1", offset=120, before=0, after=10_000)
        self.assertIn("b" * 380, rest)
        self.assertNotIn("b" * 381, rest)
        self.assertIn("c" * 50, rest)
        self.assertIsNone(read_slice(chat, "missing"))


class ChatHistoryToolsTest(unittest.TestCase):
    def setUp(self):
        self.user = f"user-{uuid.uuid4()}"
        self.other = f"user-{uuid.uuid4()}"
        patcher = patch.object(
            builtin_tools.Users,
            "get_user_by_id",
            side_effect=lambda user_id: SimpleNamespace(id=user_id, role="user"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _chat(self, title, *turns, user=None):
        chat = Chats.insert_new_chat(
            user or self.user,
            ChatForm(chat={"title": title, "history": _history(*turns)}),
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        return chat.id

    def _as_user(self, chat_id="current"):
        return {"__user__": {"id": self.user}, "__metadata__": {"chat_id": chat_id}}

    def test_search_lists_the_users_other_chats(self):
        mine = self._chat("Kenya outlook", ("u1", "user", "mediogram for kenya"))
        current = self._chat("Now", ("u1", "user", "find my mediogram chats"))
        theirs = self._chat("Secret", ("u1", "user", "mediogram"), user=self.other)

        text = search_chats("mediogram", **self._as_user(current))
        self.assertIn(mine, text)
        self.assertIn("Kenya outlook", text)
        self.assertNotIn(current, text)
        self.assertNotIn(theirs, text)
        self.assertIn("No other chat", search_chats("zzqqxx", **self._as_user(current)))

    def _used(self, chat_id, created, updated):
        stamps = {
            "created_at": int(datetime.fromisoformat(created + "+00:00").timestamp()),
            "updated_at": int(datetime.fromisoformat(updated + "+00:00").timestamp()),
        }
        with get_db() as db:
            db.query(Chat).filter_by(id=chat_id).update(stamps)
            db.commit()

    def test_search_by_time_lists_the_chats_in_use_then(self):
        old = self._chat("Last week", ("u1", "user", "kenya"))
        yesterday = self._chat("Yesterday", ("u1", "user", "kenya"))
        spanning = self._chat("Started earlier", ("u1", "user", "ghana"))
        self._used(old, "2026-11-28T09:00", "2026-11-28T10:00")
        self._used(yesterday, "2026-12-06T09:00", "2026-12-06T10:30")
        self._used(spanning, "2026-12-01T09:00", "2026-12-06T08:00")

        day = search_chats(since="2026-12-06", until="2026-12-06", **self._as_user())
        self.assertIn("It is now ", day)
        self.assertIn(
            f"id {yesterday} | created 2026-12-06 09:00 | last updated 2026-12-06 10:30 | Yesterday",
            day,
        )
        self.assertLess(day.index(yesterday), day.index(spanning))
        self.assertNotIn(old, day)
        self.assertNotIn("score", day)

        both = search_chats("kenya", since="2026-12-06", **self._as_user())
        self.assertIn(yesterday, both)
        self.assertNotIn(spanning, both)
        self.assertNotIn(old, both)

        recent = search_chats(limit=2, **self._as_user())
        self.assertLess(recent.index(yesterday), recent.index(spanning))
        self.assertNotIn(old, recent)

        self.assertIn("No other chat", search_chats(since="2026-12-07", **self._as_user()))
        self.assertIn("must be a date", search_chats(since="yesterday", **self._as_user()))

    def test_dates_are_in_the_users_timezone(self):
        # 22:30 UTC on the 5th is 01:30 on the 6th in Nairobi.
        late = self._chat("Late", ("u1", "user", "kenya"))
        self._used(late, "2026-12-05T22:00", "2026-12-05T22:30")
        nairobi = {
            "__user__": {"id": self.user},
            "__metadata__": {
                "chat_id": "current",
                "variables": {"{{CURRENT_TIMEZONE}}": "Africa/Nairobi"},
            },
        }
        self.assertNotIn(late, search_chats(since="2026-12-06", **self._as_user()))
        text = search_chats(since="2026-12-06", **nairobi)
        self.assertIn(f"id {late} | created 2026-12-06 01:00 | last updated 2026-12-06 01:30", text)
        self.assertIn("(Africa/Nairobi)", text)

    def test_find_and_read_one_chat(self):
        chat = self._chat(
            "Kenya outlook",
            ("u1", "user", "plot a mediogram"),
            ("a1", "assistant", "Here is the mediogram for Nairobi."),
        )
        found = find_in_chat(chat, "mediogram nairobi", **self._as_user())
        self.assertIn("message_id a1 | offset 12 | assistant", found)
        self.assertLess(found.index("message_id a1"), found.index("message_id u1"))

        read = read_chat(chat, message_id="a1", offset=12, **self._as_user())
        self.assertIn("Chat `Kenya outlook`", read)
        self.assertIn("plot a mediogram", read)
        self.assertIn("Here is the mediogram for Nairobi.", read)

    def test_a_chat_the_user_cannot_read_looks_missing(self):
        theirs = self._chat("Secret", ("u1", "user", "mediogram"), user=self.other)
        for text in (
            find_in_chat(theirs, "mediogram", **self._as_user()),
            read_chat(theirs, **self._as_user()),
            read_chat("no-such-chat", **self._as_user()),
        ):
            self.assertEqual(text, "No chat with that id that you can read.")

    def test_a_scheduled_run_does_not_get_the_tools(self):
        offered = set(get_builtin_tools({"__metadata__": {"chat_id": "c"}}))
        self.assertTrue(TOOLS <= offered)
        headless = set(get_builtin_tools({"__metadata__": {"chat_id": "c", "headless": True}}))
        self.assertFalse(TOOLS & headless)

    def test_search_ranks_the_strongest_match_first(self):
        with get_db() as db:
            if db.bind.dialect.name != "postgresql":
                self.skipTest("needs Postgres")
        weak = self._chat("Notes", ("u1", "user", "kenya once " + "filler " * 300))
        strong = self._chat("Kenya", ("u1", "user", "kenya kenya kenya rainfall in kenya"))
        text = search_chats("kenya", **self._as_user())
        self.assertLess(text.index(strong), text.index(weak))
