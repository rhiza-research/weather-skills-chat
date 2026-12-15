"""A chat's owner shares it with named members of its organization."""

from __future__ import annotations

import asyncio
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from open_webui.models.chats import ChatForm, Chats
from open_webui.models.organizations import OrganizationForm, Organizations
from open_webui.routers import chats as router
from open_webui.utils import chat_realtime
from open_webui.utils.organizations import can_read_chat, can_write_chat


def _user(user_id):
    return SimpleNamespace(id=user_id, role="user")


class ChatSharePeopleTest(unittest.TestCase):
    def setUp(self):
        self.owner = f"owner-{uuid.uuid4()}"
        self.ana = f"ana-{uuid.uuid4()}"
        self.ben = f"ben-{uuid.uuid4()}"
        self.outsider = f"outsider-{uuid.uuid4()}"
        self.org = Organizations.insert_new_organization(
            self.owner, OrganizationForm(name="Team")
        ).id
        self.addCleanup(Organizations.delete_organization, self.org)
        for member in (self.ana, self.ben):
            Organizations.add_member(self.org, member)
        self.emit = AsyncMock()
        p = patch("open_webui.utils.chat_realtime._emit_to_user", self.emit)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(chat_realtime.set_main_loop, None)
        self.chat = Chats.insert_new_chat(
            self.owner, ChatForm(chat={"title": "Notes"}, organization_id=self.org)
        )

    def _share(self, user_ids=None, visibility=None):
        form = router.ChatSharingForm(user_ids=user_ids, visibility=visibility)

        async def run():
            # A visibility change is published from its worker thread through
            # the server's loop; stand this one in and let the publish finish.
            chat_realtime.set_main_loop(asyncio.get_running_loop())
            result = await router.update_chat_sharing_by_id(
                self.chat.id, form, user=_user(self.owner)
            )
            await asyncio.sleep(0.05)
            return result

        return asyncio.run(run())

    def _list_ids(self, user_id):
        return [
            c.id
            for c in Chats.get_chat_title_id_list_by_user_id(
                user_id, organization_id=self.org
            )
        ]

    def _can_read(self, user_id):
        return can_read_chat(_user(user_id), Chats.get_chat_access_row(self.chat.id))

    def _events_for(self, user_id):
        return [c.args[2] for c in self.emit.await_args_list if c.args[0] == user_id]

    def test_only_the_named_person_gets_the_chat(self):
        self.assertFalse(self._can_read(self.ana))

        self.assertEqual(self._share(user_ids=[self.ana])["user_ids"], [self.ana])

        self.assertTrue(self._can_read(self.ana))
        self.assertIn(self.chat.id, self._list_ids(self.ana))
        self.assertFalse(self._can_read(self.ben))
        self.assertNotIn(self.chat.id, self._list_ids(self.ben))
        # Sharing is read-only.
        self.assertFalse(
            can_write_chat(_user(self.ana), Chats.get_chat_access_row(self.chat.id))
        )
        self.assertEqual(self._events_for(self.ana)[-1]["id"], self.chat.id)

    def test_the_owners_folder_does_not_hide_it_from_the_person(self):
        Chats.update_chat_folder_id_by_id_and_user_id(
            self.chat.id, self.owner, "owners-folder"
        )
        self._share(user_ids=[self.ana])

        self.assertIn(self.chat.id, self._list_ids(self.ana))
        self.assertNotIn(self.chat.id, self._list_ids(self.owner))
        self.assertIsNone(self._events_for(self.ana)[-1]["folder_id"])

    def test_unsharing_takes_it_away(self):
        self._share(user_ids=[self.ana, self.ben])
        self._share(user_ids=[self.ben])

        self.assertFalse(self._can_read(self.ana))
        self.assertNotIn(self.chat.id, self._list_ids(self.ana))
        self.assertTrue(self._events_for(self.ana)[-1]["removed"])
        self.assertTrue(self._can_read(self.ben))

    def test_only_members_of_the_organization_can_be_named(self):
        with self.assertRaises(HTTPException) as raised:
            self._share(user_ids=[self.outsider])
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(Chats.get_shared_user_ids(self.chat.id), [])

    def test_only_the_owner_changes_sharing(self):
        form = router.ChatSharingForm(user_ids=[self.ben])
        with self.assertRaises(HTTPException):
            asyncio.run(
                router.update_chat_sharing_by_id(
                    self.chat.id, form, user=_user(self.ana)
                )
            )

    def test_turning_team_sharing_off_keeps_named_people(self):
        self._share(user_ids=[self.ana], visibility="organization")
        self.assertTrue(self._can_read(self.ben))

        self.emit.reset_mock()
        result = self._share(visibility="private")

        self.assertEqual(result["visibility"], "private")
        self.assertEqual(result["user_ids"], [self.ana])
        self.assertTrue(self._can_read(self.ana))
        self.assertFalse(self._can_read(self.ben))
        self.assertNotIn("removed", self._events_for(self.ana)[-1])
        self.assertTrue(self._events_for(self.ben)[-1]["removed"])

    def test_leaving_the_organization_ends_the_share_for_good(self):
        self._share(user_ids=[self.ana])
        Organizations.remove_member(self.org, self.ana)
        self.assertFalse(self._can_read(self.ana))

        Organizations.add_member(self.org, self.ana)
        self.assertFalse(self._can_read(self.ana))
        self.assertNotIn(self.chat.id, self._list_ids(self.ana))

    def test_an_owner_removed_from_the_organization_keeps_only_links(self):
        self._share(user_ids=[self.ana])
        mine = Chats.insert_new_chat(
            self.ana, ChatForm(chat={"title": "Mine"}, organization_id=self.org)
        )
        Organizations.remove_member(self.org, self.ana)

        sharing = asyncio.run(
            router.get_chat_sharing_by_id(mine.id, user=_user(self.ana))
        )
        self.assertTrue(sharing["personal"])
        self.assertEqual(sharing["members"], [])
        for change in ({"user_ids": [self.ben]}, {"visibility": "organization"}):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(
                    router.update_chat_sharing_by_id(
                        mine.id, router.ChatSharingForm(**change), user=_user(self.ana)
                    )
                )
            self.assertEqual(raised.exception.status_code, 403)
        self.assertFalse(Chats.is_shared_with(mine.id, self.ben))
        self.assertEqual(Chats.get_chat_by_id(mine.id).visibility, "private")

    def test_sharing_reports_people_team_and_links(self):
        self._share(user_ids=[self.ana])
        link = Chats.insert_shared_chat_by_chat_id(self.chat.id)
        self.addCleanup(Chats.delete_shared_chat_by_chat_id, self.chat.id)

        sharing = asyncio.run(
            router.get_chat_sharing_by_id(self.chat.id, user=_user(self.owner))
        )

        self.assertEqual(sharing["organization_name"], "Team")
        self.assertFalse(sharing["personal"])
        self.assertIsNone(sharing["organization_logo"])
        self.assertIn("profile_image_url", sharing["members"][0])
        self.assertEqual(
            {m["user_id"] for m in sharing["members"]}, {self.ana, self.ben}
        )
        self.assertEqual(sharing["visibility"], "private")
        self.assertEqual(sharing["user_ids"], [self.ana])
        self.assertEqual([l["id"] for l in sharing["links"]], [link.id])


if __name__ == "__main__":
    unittest.main()
