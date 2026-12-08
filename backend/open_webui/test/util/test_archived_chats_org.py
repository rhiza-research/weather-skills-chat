"""Archived chats are listed and archived per active organization."""

import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import open_webui.config  # noqa: F401  Runs the migrations.
from fastapi import HTTPException
from open_webui.models.chats import ChatForm, Chats
from open_webui.routers.organizations import archive_organization_chats


class ArchivedChatsOrgTest(unittest.TestCase):
    def setUp(self):
        self.user = f"user-{uuid.uuid4()}"
        self.org = f"org-{uuid.uuid4()}"
        self.personal = self._chat(None)
        self.team = self._chat(self.org)

    def _chat(self, organization_id, user=None, visibility=None):
        chat = Chats.insert_new_chat(
            user or self.user,
            ChatForm(
                chat={"title": "Rain"},
                organization_id=organization_id,
                visibility=visibility,
            ),
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        return chat

    def _archived(self, organization_id):
        return {
            c.id
            for c in Chats.get_archived_chat_list_by_user_id(self.user, organization_id)
        }

    def test_archive_all_and_list_stay_in_the_active_org(self):
        self.assertTrue(Chats.archive_all_chats_by_user_id(self.user, self.org))

        self.assertEqual(self._archived(self.org), {self.team.id})
        self.assertEqual(self._archived(self.user), set())

    def test_archive_all_leaves_other_members_shared_chats(self):
        shared = self._chat(self.org, f"user-{uuid.uuid4()}", "organization")
        Chats.archive_all_chats_by_user_id(self.user, self.org)

        self.assertTrue(Chats.get_chat_by_id(self.team.id).archived)
        self.assertFalse(Chats.get_chat_by_id(shared.id).archived)

    def test_org_admin_archives_only_shared_chats(self):
        shared = self._chat(self.org, f"user-{uuid.uuid4()}", "organization")
        with patch("open_webui.routers.organizations.is_at_least", return_value=True):
            archive_organization_chats(self.org, SimpleNamespace(id=self.user))

        self.assertTrue(Chats.get_chat_by_id(shared.id).archived)
        self.assertFalse(Chats.get_chat_by_id(self.team.id).archived)
        self.assertFalse(Chats.get_chat_by_id(self.personal.id).archived)

    def test_member_cannot_archive_shared_chats(self):
        shared = self._chat(self.org, f"user-{uuid.uuid4()}", "organization")
        with self.assertRaises(HTTPException) as raised:
            archive_organization_chats(self.org, SimpleNamespace(id=self.user))

        self.assertEqual(raised.exception.status_code, 403)
        self.assertFalse(Chats.get_chat_by_id(shared.id).archived)

    def test_each_org_lists_only_its_own_archived_chats(self):
        Chats.archive_all_chats_by_user_id(self.user, self.org)
        Chats.archive_all_chats_by_user_id(self.user, self.user)

        self.assertEqual(self._archived(self.org), {self.team.id})
        self.assertEqual(self._archived(self.user), {self.personal.id})


if __name__ == "__main__":
    unittest.main()
