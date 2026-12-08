"""Sidebar chat search matches a chat's title and every message in its history.

The Postgres tests need DATABASE_URL to point at a Postgres database; pytest
runs on sqlite otherwise and skips them.
"""

import unittest
import uuid

import open_webui.config  # noqa: F401  Runs the migrations.
import open_webui.socket.main  # noqa: F401  Chat writes import it in a cycle.
from open_webui.internal.db import get_db
from open_webui.models.chats import ChatForm, Chats


def _dialect():
    with get_db() as db:
        return db.bind.dialect.name


class ChatSearchTest(unittest.TestCase):
    def setUp(self):
        self.user = f"user-{uuid.uuid4()}"

    def _chat(self, title, *contents, user=None, **extra):
        messages = {
            f"m{i}": {"id": f"m{i}", "role": "assistant", "content": content}
            for i, content in enumerate(contents)
        }
        chat = Chats.insert_new_chat(
            user or self.user,
            ChatForm(
                chat={"title": title, "history": {"messages": messages}, **extra}
            ),
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        return chat.id

    def _found(self, text):
        return {
            chat.id
            for chat in Chats.get_chats_by_user_id_and_search_text(self.user, text)
        }

    def test_finds_a_message_that_is_only_in_the_history(self):
        # The server writes replies to history.messages; the flat `messages`
        # list is only refreshed when a browser saves the chat.
        chat = self._chat("Outlook", "the mediogram is ready", messages=[])
        self.assertEqual(self._found("mediogram"), {chat})

    def test_finds_the_title(self):
        chat = self._chat("Kenya outlook", "hello")
        self.assertEqual(self._found("kenya"), {chat})

    def test_other_users_chats_stay_hidden(self):
        self._chat("Kenya outlook", "hello", user=f"user-{uuid.uuid4()}")
        self.assertEqual(self._found("kenya"), set())

    def test_tag_filter_without_text(self):
        chat = self._chat("Kenya outlook", "hello")
        self.assertEqual(self._found("tag:none"), {chat})
        self.assertEqual(self._found("tag:none kenya"), {chat})
        self.assertEqual(self._found("tag:none ghana"), set())


class ChatSearchIndexTest(ChatSearchTest):
    """What the Postgres index adds to the sqlite substring match."""

    def setUp(self):
        if _dialect() != "postgresql":
            self.skipTest("needs Postgres")
        super().setUp()

    def test_words_inside_tool_call_blocks(self):
        chat = self._chat(
            "Plot",
            '<details type="tool_calls" name="skill_plot_mediogram"'
            ' arguments="&quot;--out /tmp/kenya-rain.png&quot;" result="saved">',
        )
        for typed in ("mediogram", "plot", "kenya", "rain", "png", "saved"):
            self.assertEqual(self._found(typed), {chat}, typed)

    def test_matches_word_starts_only(self):
        chat = self._chat("Rain", "Total precipitation was high.")
        self.assertEqual(self._found("precip"), {chat})
        self.assertEqual(self._found("PRECIP"), {chat})
        self.assertEqual(self._found("cipitation"), set())

    def test_every_word_typed_must_appear(self):
        both = self._chat("One", "kenya had rainfall")
        self._chat("Two", "kenya was dry")
        self.assertEqual(self._found("rainfall kenya"), {both})

    def test_escaped_newlines_do_not_join_words(self):
        chat = self._chat("Tool", r"envelope\nzarr written\tok")
        self.assertEqual(self._found("zarr"), {chat})
        self.assertEqual(self._found("ok"), {chat})

    def test_typed_punctuation_is_not_query_syntax(self):
        chat = self._chat("Rain", "kenya had rainfall")
        self.assertEqual(self._found("kenya & | ! ( <-> :* ' \\"), {chat})
        self.assertEqual(self._found("!kenya"), {chat})
        self.assertEqual(self._found("&&& ((("), set())

    def test_inline_images_are_not_indexed(self):
        chat = self._chat("Plot", "see data:image/png;base64,AAAA/kenya+BBBB== done")
        self.assertEqual(self._found("done"), {chat})
        self.assertEqual(self._found("kenya"), set())

    def test_a_server_written_message_is_indexed(self):
        chat = self._chat("Rain", "kenya")
        Chats.upsert_message_to_chat_by_id_and_message_id(
            chat, "m0", {"content": "ghana"}
        )
        self.assertEqual(self._found("kenya"), set())
        self.assertEqual(self._found("ghana"), {chat})

    def test_a_chat_too_big_to_index_whole_still_saves(self):
        # About 120,000 distinct words overflow a tsvector.
        words = " ".join(f"w{n:07d}" for n in range(120_000))
        chat = self._chat("Huge", words, "newestword")
        self.assertEqual(self._found("newestword"), {chat})
        self.assertEqual(self._found("huge"), {chat})
        self.assertEqual(self._found("w0000001"), set())

    def test_a_chat_with_unreadable_text_still_saves(self):
        chat = self._chat("Odd", "nul \u0000 byte")
        self.assertIsNotNone(Chats.get_chat_by_id(chat))
        self.assertEqual(self._found("anything"), set())

    def test_a_chat_without_a_history_still_saves(self):
        chat = Chats.insert_new_chat(
            self.user, ChatForm(chat={"title": "Bare", "history": []})
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        self.assertEqual(self._found("bare"), {chat.id})

    def test_the_best_match_comes_first(self):
        often = self._chat("Outlook", "mediogram mediogram mediogram for Kenya")
        # The newer chat, so time order would put it first.
        once = self._chat("Notes", "one mediogram among many other words here")
        found = [
            chat.id
            for chat in Chats.get_chats_by_user_id_and_search_text(
                self.user, "mediogram"
            )
        ]
        self.assertEqual(found, [often, once])
