"""Folders are personal: My chats folders hold a user's own chats, Shared with me
folders hold chats others shared with them."""

from __future__ import annotations

import asyncio
import importlib.util
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException

import open_webui.config
from open_webui.models.chats import ChatForm, Chats
from open_webui.models.folders import Folders
from open_webui.models.organizations import OrganizationForm, Organizations
from open_webui.routers import chats as chats_router
from open_webui.routers import folders as folders_router
from open_webui.utils.organizations import folder_chat_error


def _folder(**kwargs):
    defaults = {"visibility": "private", "user_id": "me", "organization_id": "org-1"}
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _chat(**kwargs):
    defaults = {"user_id": "me", "organization_id": "org-1"}
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


class FolderChatErrorTest(unittest.TestCase):
    def test_own_chat_fits_my_chats_folder_whoever_it_is_shared_with(self):
        self.assertIsNone(folder_chat_error(_folder(), _chat(), "me"))

    def test_others_chat_fits_shared_with_me_folder(self):
        self.assertIsNone(
            folder_chat_error(_folder(visibility="shared"), _chat(user_id="them"), "me")
        )

    def test_own_chat_cannot_enter_shared_with_me_folder(self):
        error = folder_chat_error(_folder(visibility="shared"), _chat(), "me")
        self.assertIn("My chats", error)

    def test_others_chat_cannot_enter_my_chats_folder(self):
        error = folder_chat_error(_folder(), _chat(user_id="them"), "me")
        self.assertIn("Shared with me", error)

    def test_someone_elses_folder_is_refused(self):
        error = folder_chat_error(_folder(user_id="them"), _chat(), "me")
        self.assertIn("another user", error)

    def test_folder_of_another_organization_is_refused(self):
        error = folder_chat_error(_folder(organization_id="org-2"), _chat(), "me")
        self.assertIn("different organization", error)


def _user(user_id):
    return SimpleNamespace(id=user_id, role="user")


class PersonalFoldersTest(unittest.TestCase):
    def setUp(self):
        self.owner = f"owner-{uuid.uuid4()}"
        self.reader = f"reader-{uuid.uuid4()}"
        self.org = Organizations.insert_new_organization(
            self.owner, OrganizationForm(name="Team")
        ).id
        self.addCleanup(Organizations.delete_organization, self.org)
        Organizations.add_member(self.org, self.reader)
        for p in (
            patch("open_webui.utils.chat_realtime._emit_to_user", AsyncMock()),
            patch("open_webui.models.chats.ChatTable._schedule_visible_commit"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.chat = Chats.insert_new_chat(
            self.owner,
            ChatForm(
                chat={"title": "Team notes"},
                organization_id=self.org,
                visibility="organization",
            ),
        )
        self.owners_folder = Folders.insert_new_folder(
            self.owner, "Mine", organization_id=self.org
        )
        self.readers_folder = Folders.insert_new_folder(
            self.reader, "From the team", organization_id=self.org, visibility="shared"
        )

    def _file(self, user_id, folder_id):
        return asyncio.run(
            chats_router.update_chat_folder_id_by_id(
                self.chat.id,
                chats_router.ChatFolderIdForm(folder_id=folder_id),
                user=_user(user_id),
            )
        )

    def _unfiled(self, user_id):
        return [
            c.id
            for c in Chats.get_chat_title_id_list_by_user_id(
                user_id, organization_id=self.org
            )
        ]

    def _folder_chats(self, user_id):
        folders = Folders.get_folders_by_user_id(user_id, organization_id=self.org)
        items = folders_router._folder_chat_items_by_folder(folders, _user(user_id))
        return {folder_id: [c["id"] for c in chats] for folder_id, chats in items.items()}

    def test_each_user_sees_only_their_own_folders(self):
        self.assertEqual(
            [f.id for f in Folders.get_folders_by_user_id(self.reader, self.org)],
            [self.readers_folder.id],
        )
        with self.assertRaises(HTTPException):
            asyncio.run(
                folders_router.get_folder_by_id(self.owners_folder.id, user=_user(self.reader))
            )

    def test_owner_and_reader_file_the_same_chat_apart(self):
        self._file(self.owner, self.owners_folder.id)
        self.assertIn(self.chat.id, self._unfiled(self.reader))

        response = self._file(self.reader, self.readers_folder.id)

        self.assertEqual(response.folder_id, self.readers_folder.id)
        self.assertEqual(Chats.get_chat_by_id(self.chat.id).folder_id, self.owners_folder.id)
        self.assertNotIn(self.chat.id, self._unfiled(self.reader))
        self.assertEqual(
            self._folder_chats(self.reader), {self.readers_folder.id: [self.chat.id]}
        )
        self.assertEqual(
            self._folder_chats(self.owner), {self.owners_folder.id: [self.chat.id]}
        )
        seen = chats_router.get_chat_by_id(self.chat.id, user=_user(self.reader))
        self.assertEqual(seen.folder_id, self.readers_folder.id)

    def test_a_reader_cannot_file_into_my_chats_or_change_the_owners_filing(self):
        readers_own = Folders.insert_new_folder(self.reader, "Mine", organization_id=self.org)
        with self.assertRaises(HTTPException) as raised:
            self._file(self.reader, readers_own.id)
        self.assertIn("Shared with me", raised.exception.detail)
        with self.assertRaises(HTTPException):
            self._file(self.reader, self.owners_folder.id)
        self.assertIsNone(Chats.get_chat_by_id(self.chat.id).folder_id)

    def test_sharing_change_keeps_the_owners_folder(self):
        self._file(self.owner, self.owners_folder.id)
        Chats.update_chat_visibility(self.chat.id, "private")
        self.assertEqual(Chats.get_chat_by_id(self.chat.id).folder_id, self.owners_folder.id)

    def test_a_chat_no_longer_shared_leaves_the_readers_folder(self):
        self._file(self.reader, self.readers_folder.id)
        Chats.update_chat_visibility(self.chat.id, "private")
        self.assertEqual(self._folder_chats(self.reader), {})

    def test_someone_removed_from_the_organization_reads_nothing_in_their_folder(self):
        self._file(self.reader, self.readers_folder.id)
        Organizations.remove_member(self.org, self.reader)

        chats = asyncio.run(
            chats_router.get_chats_by_folder_id(
                self.readers_folder.id, user=_user(self.reader)
            )
        )
        self.assertEqual(chats, [])

        Organizations.add_member(self.org, self.reader)
        self.assertEqual(
            self._folder_chats(self.reader), {self.readers_folder.id: [self.chat.id]}
        )

    def test_deleting_a_shared_folder_unfiles_without_deleting_chats(self):
        self._file(self.reader, self.readers_folder.id)
        self.assertTrue(
            Folders.delete_folder_by_id_and_user_id(self.readers_folder.id, self.reader)
        )
        self.assertIsNotNone(Chats.get_chat_by_id(self.chat.id))
        self.assertIn(self.chat.id, self._unfiled(self.reader))

    def test_a_personal_organization_has_no_shared_folders(self):
        folder = Folders.insert_new_folder(
            self.owner, "x", organization_id=self.owner, visibility="shared"
        )
        self.assertEqual(folder.visibility, "private")


class PersonalFoldersMigrationTest(unittest.TestCase):
    """Team folders become each member's own copies."""

    def _migrate(self, conn):
        name = "personal_folders"
        path = next(
            Path(open_webui.config.__file__).parent.glob(f"migrations/versions/*_{name}.py")
        )
        spec = importlib.util.spec_from_file_location(name, path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()

    def test_each_member_gets_the_folders_that_held_chats_for_them(self):
        engine = sa.create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "CREATE TABLE folder (id TEXT PRIMARY KEY, parent_id TEXT, user_id TEXT,"
                    " organization_id TEXT, visibility TEXT, name TEXT, items TEXT, meta TEXT,"
                    " is_expanded BOOLEAN, created_at BIGINT, updated_at BIGINT)"
                )
            )
            conn.execute(
                sa.text(
                    "CREATE TABLE chat (id TEXT PRIMARY KEY, user_id TEXT, folder_id TEXT,"
                    " visibility TEXT)"
                )
            )
            conn.execute(
                sa.text("CREATE TABLE organization_member (organization_id TEXT, user_id TEXT)")
            )
            conn.execute(
                sa.text("INSERT INTO organization_member VALUES ('org', 'ana'), ('org', 'ben')")
            )
            conn.execute(
                sa.text(
                    "INSERT INTO folder VALUES"
                    " ('team', NULL, 'ana', 'org', 'organization', 'Team', NULL, NULL, 1, 1, 1),"
                    " ('sub', 'team', 'ana', 'org', 'organization', 'Sub', NULL, NULL, 0, 1, 1),"
                    " ('empty', NULL, 'ana', 'org', 'organization', 'Empty', NULL, NULL, 0, 1, 1),"
                    " ('anas', NULL, 'ana', 'org', 'private', 'Private', NULL, NULL, 0, 1, 1)"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO chat VALUES"
                    " ('ana-chat', 'ana', 'sub', 'organization'),"
                    " ('gone-chat', 'left-the-org', 'team', 'organization'),"
                    " ('private-chat', 'ana', 'anas', 'private')"
                )
            )

            self._migrate(conn)

            folders = {
                (row.user_id, row.visibility, row.name): row
                for row in conn.execute(sa.text("SELECT * FROM folder")).all()
            }
            chats = dict(conn.execute(sa.text("SELECT id, folder_id FROM chat")).all())
            placements = {
                (row.user_id, row.chat_id): row.folder_id
                for row in conn.execute(sa.text("SELECT * FROM chat_folder")).all()
            }

        self.assertEqual(
            set(folders),
            {
                ("ana", "private", "Private"),
                ("ana", "private", "Team"),
                ("ana", "private", "Sub"),
                ("ana", "shared", "Team"),
                ("ben", "shared", "Team"),
                ("ben", "shared", "Sub"),
            },
        )
        # Nesting is kept, inside each user's own copies.
        self.assertEqual(
            folders[("ben", "shared", "Sub")].parent_id, folders[("ben", "shared", "Team")].id
        )
        self.assertEqual(
            folders[("ana", "private", "Sub")].parent_id, folders[("ana", "private", "Team")].id
        )
        # The owner's chat is in their own copy, the other member's filing is theirs.
        self.assertEqual(chats["ana-chat"], folders[("ana", "private", "Sub")].id)
        self.assertEqual(
            placements,
            {
                ("ben", "ana-chat"): folders[("ben", "shared", "Sub")].id,
                ("ana", "gone-chat"): folders[("ana", "shared", "Team")].id,
                ("ben", "gone-chat"): folders[("ben", "shared", "Team")].id,
            },
        )
        # A chat whose owner left the organization is unfiled for them.
        self.assertIsNone(chats["gone-chat"])
        self.assertEqual(chats["private-chat"], "anas")


if __name__ == "__main__":
    unittest.main()
