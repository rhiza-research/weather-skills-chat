"""Pinning a chat is per user, and a member can pin a chat shared with their organization."""

from __future__ import annotations

import asyncio
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from open_webui.models.chats import ChatForm, Chats
from open_webui.routers import chats as router


class ChatPinTest(unittest.TestCase):
    def setUp(self):
        self.owner = f"owner-{uuid.uuid4()}"
        self.member = f"member-{uuid.uuid4()}"
        self.org = f"org-{uuid.uuid4()}"
        for p in (
            patch("open_webui.utils.organizations.is_member", return_value=True),
            patch("open_webui.utils.chat_realtime.emit_chat_list_to_user", AsyncMock()),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.chat = Chats.insert_new_chat(
            self.owner,
            ChatForm(
                chat={"title": "Shared"},
                organization_id=self.org,
                visibility="organization",
            ),
        )
        self.addCleanup(Chats.delete_chat_by_id, self.chat.id)

    def _pin(self, user_id):
        user = SimpleNamespace(id=user_id, role="user")
        return asyncio.run(router.pin_chat_by_id(self.chat.id, user=user))

    def _pinned_ids(self, user_id):
        return [c.id for c in Chats.get_pinned_chats_by_user_id(user_id, self.org)]

    def _list_ids(self, user_id):
        return [
            c.id
            for c in Chats.get_chat_title_id_list_by_user_id(
                user_id, organization_id=self.org
            )
        ]

    def test_a_member_pins_a_shared_chat_for_themselves_only(self):
        self.assertTrue(self._pin(self.member).pinned)

        self.assertEqual(self._pinned_ids(self.member), [self.chat.id])
        # Pinning is a second place to find the chat; it stays in the list.
        self.assertIn(self.chat.id, self._list_ids(self.member))
        # The owner's sidebar is unchanged, and so is the chat.
        self.assertEqual(self._pinned_ids(self.owner), [])
        self.assertIn(self.chat.id, self._list_ids(self.owner))
        self.assertEqual(
            Chats.get_chat_by_id(self.chat.id).updated_at, self.chat.updated_at
        )

        self.assertFalse(self._pin(self.member).pinned)
        self.assertEqual(self._pinned_ids(self.member), [])

    def test_the_owners_pin_does_not_pin_it_for_members(self):
        self._pin(self.owner)
        self.assertEqual(self._pinned_ids(self.owner), [self.chat.id])
        self.assertEqual(self._pinned_ids(self.member), [])
        self.assertIn(self.chat.id, self._list_ids(self.member))

    def test_making_the_chat_private_hides_a_members_pin(self):
        self._pin(self.member)
        Chats.update_chat_visibility(self.chat.id, "private")

        self.assertEqual(self._pinned_ids(self.member), [])
        with self.assertRaises(HTTPException):
            self._pin(self.member)

    def test_list_and_pinned_rows_carry_the_chats_revision(self):
        """chat:list rows carry it too, so the sidebar can tell which copy is newer."""
        self._pin(self.owner)
        user = SimpleNamespace(id=self.owner, role="user")
        listed = Chats.get_chat_title_id_list_by_user_id(
            self.owner, organization_id=self.org
        )
        pinned = router.get_user_pinned_chats(user=user, organization_id=self.org)
        self.assertEqual([c.revision for c in listed], [1])
        self.assertEqual([c.revision for c in pinned], [1])


if __name__ == "__main__":
    unittest.main()
