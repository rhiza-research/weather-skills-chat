"""A workspace is one folder of files shared by the chats and tasks attached to it."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from open_webui.models.automations import AutomationForm, Automations
from open_webui.models.chats import ChatForm, Chats
from open_webui.models.organizations import OrganizationForm, Organizations
from open_webui.models.workspaces import Workspaces
from open_webui.routers import chats as chats_router
from open_webui.routers import workspaces as router
from open_webui.utils import artifacts
from open_webui.utils.organizations import (
    lost_chat_workspace,
    require_chat_files_read,
    require_chat_files_write,
)


def user(id):
    return SimpleNamespace(id=id, role="user")


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.owner = f"owner-{uuid.uuid4()}"
        self.member = f"member-{uuid.uuid4()}"
        self.other = f"other-{uuid.uuid4()}"
        self.org = Organizations.insert_new_organization(
            self.owner, OrganizationForm(name="Team")
        ).id
        self.addCleanup(Organizations.delete_organization, self.org)
        for member in (self.member, self.other):
            Organizations.add_member(self.org, member)
        for p in (
            patch("open_webui.utils.artifacts.ARTIFACTS_DIR", self.root),
            patch("open_webui.utils.chat_realtime.emit_chat_list_to_user", AsyncMock()),
        ):
            p.start()
            self.addCleanup(p.stop)
        artifacts._sandbox_dirnames.clear()
        self.addCleanup(artifacts._sandbox_dirnames.clear)
        self.workspace = Workspaces.insert_new_workspace(self.owner, "Rainfall", self.org)
        self.folder = artifacts.chat_sandbox(self.workspace.id)
        (self.folder / "data").mkdir()
        (self.folder / "data" / "rain.csv").write_text("a,b\n")
        (self.folder / "map.png").write_bytes(b"png")

    def _new_chat(self, as_user):
        chat = asyncio.run(
            chats_router.create_new_chat(
                ChatForm(chat={"title": "New Chat"}, workspace_id=self.workspace.id),
                user=user(as_user),
                organization_id=self.org,
            )
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        return chat

    def test_the_owners_chat_works_in_the_workspace_folder(self):
        chat = self._new_chat(self.owner)

        self.assertEqual(chat.workspace_id, self.workspace.id)
        self.assertEqual(artifacts.chat_sandbox(chat.id), self.folder)
        self.assertFalse((self.root / chat.id).exists())
        artifacts.write_bytes(chat.id, "out.txt", b"x")
        self.assertEqual((self.folder / "out.txt").read_bytes(), b"x")
        note = chat.chat["chatNotes"][0]
        self.assertIn('persistent workspace "Rainfall"', note)
        self.assertIn(
            "2 files (1 image, 1 other file) in 1 folder, 7 bytes outside Zarr stores", note
        )
        self.assertIn("`data/`, `map.png`", note)
        self.assertIn("list_artifacts", note)

        # Deleting the chat leaves the workspace's files.
        self.assertTrue(artifacts.delete_sandbox(chat.id))
        self.assertTrue((self.folder / "map.png").exists())

    def _share(self, everyone=None, people=None, as_user=None):
        return router.update_workspace_sharing(
            self.workspace.id,
            router.WorkspaceSharingForm(organization_access=everyone, user_access=people),
            user=user(as_user or self.owner),
        )

    def _access(self, as_user):
        return router.get_workspace(self.workspace.id, user=user(as_user)).access

    def _rename(self, as_user):
        return router.update_workspace(
            self.workspace.id, router.WorkspaceUpdateForm(name="Rain"), user=user(as_user)
        )

    def _refused(self, status, call, *args, **kwargs):
        with self.assertRaises(HTTPException) as raised:
            call(*args, **kwargs)
        self.assertEqual(raised.exception.status_code, status)

    def test_someone_with_write_access_works_in_the_workspace(self):
        self._share(people={self.member: "write"})
        chat = self._new_chat(self.member)

        self.assertEqual(chat.user_id, self.member)
        self.assertEqual(chat.workspace_id, self.workspace.id)
        self.assertEqual(artifacts.chat_sandbox(chat.id), self.folder)
        self.assertIn('persistent workspace "Rainfall"', chat.chat["chatNotes"][0])

    def test_any_member_creates_a_workspace_and_only_its_owner_manages_it(self):
        created = router.create_workspace(
            router.WorkspaceForm(name="New"), user=user(self.member), organization_id=self.org
        )
        self.assertEqual(created.access, "owner")
        self.assertIsNone(created.organization_access)

        # Writing to a workspace is not managing it.
        self._share(everyone="write")
        self._refused(403, self._rename, self.member)
        self._refused(403, self._share, everyone="none", as_user=self.member)
        self._refused(403, router.get_workspace_sharing, self.workspace.id, user=user(self.member))
        self._refused(403, router.delete_workspace, self.workspace.id, user=user(self.member))
        self.assertEqual(self._rename(self.owner).name, "Rain")

    def test_someone_who_manages_a_workspace_shares_it_and_works_in_it(self):
        self._share(people={self.member: "manage"})
        self.assertEqual(self._access(self.member), "manage")
        self.assertEqual(self._new_chat(self.member).workspace_id, self.workspace.id)

        # They share it with others and keep their own access; the owner is never listed.
        sharing = self._share(
            people={self.member: "manage", self.other: "write", self.owner: "read"},
            as_user=self.member,
        )
        self.assertEqual(
            sharing["user_access"], {self.member: "manage", self.other: "write"}
        )
        self.assertEqual(self._access(self.owner), "owner")
        self.assertEqual(self._share(everyone="read", as_user=self.member)["organization_access"], "read")
        self._refused(403, self._share, everyone="none", as_user=self.other)

        # Renaming and deleting stay with the owner.
        self._refused(403, self._rename, self.member)
        self._refused(403, router.delete_workspace, self.workspace.id, user=user(self.member))

        # Everyone managing it outranks a named person's lower level.
        self._share(everyone="manage", people={self.other: "read"})
        self.assertEqual(self._access(self.other), "manage")

    def test_a_chat_starts_only_in_a_workspace_its_owner_can_write_to(self):
        self._refused(403, self._new_chat, self.member)
        self._refused(404, router.get_workspace, self.workspace.id, user=user(self.member))

        self._share(people={self.member: "read"})
        self.assertEqual(self._access(self.member), "read")
        self._refused(403, self._new_chat, self.member)

    def test_a_chat_outside_a_workspace_names_its_files_into_one(self):
        chat = asyncio.run(
            chats_router.create_new_chat(
                ChatForm(chat={"title": "New Chat"}), user=user(self.member), organization_id=self.org
            )
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        artifacts.write_bytes(chat.id, "out.txt", b"x")
        make = router.create_workspace_from_chat

        # Only the chat's owner, and only once.
        self._refused(403, make, chat.id, router.WorkspaceUpdateForm(name="Kept"), user=user(self.other))
        self._refused(
            403, make, self._new_chat(self.owner).id, router.WorkspaceUpdateForm(name="Kept"), user=user(self.owner)
        )
        workspace = make(chat.id, router.WorkspaceUpdateForm(name="Kept"), user=user(self.member))
        self.addCleanup(Workspaces.delete_workspace, workspace.id)
        self._refused(403, make, chat.id, router.WorkspaceUpdateForm(name="Again"), user=user(self.member))

        # It takes the chat's id, so the files stay where they are.
        self.assertEqual((workspace.id, workspace.name, workspace.access), (chat.id, "Kept", "owner"))
        self.assertEqual(Chats.get_workspace_id(chat.id), workspace.id)
        self.assertEqual(artifacts.chat_sandbox(chat.id), self.root / chat.id)
        self.assertEqual((self.root / chat.id / "out.txt").read_bytes(), b"x")
        self.assertEqual(Workspaces.attached_counts(workspace.id)["chats"], 1)

        # Deleting the chat leaves the workspace's files.
        chats_router._clear_chat_for_delete(chat.id, SimpleNamespace(id=self.member, role="admin"), {})
        self.assertTrue((self.root / chat.id / "out.txt").exists())

    def test_copying_an_attached_chat_copies_the_workspace(self):
        chat = self._new_chat(self.owner)
        artifacts.copy_sandbox(chat.id, "clone-1")
        self.assertEqual((self.root / "clone-1" / "map.png").read_bytes(), b"png")

    def _files(self, as_user):
        """Which of reading and writing the workspace's files the user may do."""
        allowed = []
        for name, check in (("read", require_chat_files_read), ("write", require_chat_files_write)):
            try:
                check(self.workspace.id, user(as_user))
                allowed.append(name)
            except HTTPException:
                pass
        return allowed

    def test_files_are_the_owners_until_shared_to_read_or_to_write(self):
        self.assertEqual(self._files(self.owner), ["read", "write"])
        self.assertEqual(self._files(self.member), [])

        self._share(people={self.member: "read"})
        self.assertEqual(self._files(self.member), ["read"])
        self.assertEqual(self._files(self.other), [])

        # Everyone in the organization; someone also named gets the higher of the two.
        self._share(everyone="write")
        self.assertEqual(self._files(self.other), ["read", "write"])
        self.assertEqual(self._files(self.member), ["read", "write"])
        self._share(everyone="read", people={self.member: "write"})
        self.assertEqual(self._files(self.other), ["read"])
        self.assertEqual(self._files(self.member), ["read", "write"])
        self.assertEqual(self._files("stranger"), [])

        self._share(everyone="none", people={})
        self.assertEqual(self._files(self.member), [])

    def test_sharing_names_members_only_and_lists_the_workspace_for_them(self):
        def listed(as_user):
            rows = router.list_workspaces(user=user(as_user), organization_id=self.org)
            return {row.id: row.access for row in rows}

        self._refused(400, self._share, people={"stranger": "read"})
        sharing = self._share(people={self.member: "read"})
        self.assertEqual(sharing["user_access"], {self.member: "read"})
        self.assertEqual(
            {m["user_id"] for m in sharing["members"]}, {self.member, self.other}
        )
        self.assertEqual(listed(self.owner), {self.workspace.id: "owner"})
        self.assertEqual(listed(self.member), {self.workspace.id: "read"})
        self.assertEqual(listed(self.other), {})

        self.assertEqual(self._share(everyone="write")["organization_access"], "write")
        self.assertEqual(listed(self.other), {self.workspace.id: "write"})

    def test_a_writer_lowered_to_reading_stops_writing_through_their_chat(self):
        self._share(people={self.member: "write"})
        chat = self._new_chat(self.member)
        require_chat_files_write(chat.id, user(self.member))
        self.assertFalse(lost_chat_workspace(user(self.member), chat.id))

        self._share(people={self.member: "read"})
        self.assertTrue(lost_chat_workspace(user(self.member), chat.id))
        self._refused(401, require_chat_files_write, chat.id, user(self.member))
        # The chat is still theirs to read, with the workspace's files.
        require_chat_files_read(chat.id, user(self.member))

    def test_someone_revoked_loses_the_files_of_their_chat_too(self):
        self._share(people={self.member: "write"})
        chat = self._new_chat(self.member)
        # Lowered to reading, they keep reading and sharing what they can read.
        self._share(people={self.member: "read"})
        require_chat_files_read(chat.id, user(self.member))
        chats_router._require_writable_chat(chat.id, user(self.member))

        self._share(people={})
        self._refused(401, require_chat_files_read, chat.id, user(self.member))
        self._refused(
            401, asyncio.run, chats_router.share_chat_by_id(chat.id, user=user(self.member))
        )
        # The chat itself is still theirs.
        self.assertIsNotNone(Chats.get_chat_by_id(chat.id))

        # Others who can read the chat still read its files.
        Chats.update_chat_visibility(chat.id, "organization")
        require_chat_files_read(chat.id, user(self.other))

    def test_leaving_the_organization_ends_the_share_for_good(self):
        self._share(people={self.member: "write"})
        Organizations.remove_member(self.org, self.member)
        self.assertEqual(self._files(self.member), [])

        Organizations.add_member(self.org, self.member)
        self.assertEqual(self._files(self.member), [])

    def _theirs(self, **access):
        """A workspace the member owns, shared by name with these people."""
        workspace = Workspaces.insert_new_workspace(self.member, "Theirs", self.org)
        artifacts.chat_sandbox(workspace.id)
        Workspaces.set_shared_access(
            workspace.id, {getattr(self, who): level for who, level in access.items()}
        )
        return workspace

    def test_a_workspace_goes_to_a_manager_when_its_owner_leaves(self):
        workspace = self._theirs(other="write", owner="manage")

        Organizations.remove_member(self.org, self.member)

        # Managing outranks writing; the new owner no longer needs a share.
        workspace = Workspaces.get_workspace_by_id(workspace.id)
        self.assertEqual(workspace.user_id, self.owner)
        self.assertIsNone(Workspaces.get_share_access(workspace.id, self.owner))
        self.assertEqual(Workspaces.get_share_access(workspace.id, self.other), "write")
        self.assertIsNone(router.workspace_access(user(self.member), workspace))
        self.assertTrue((self.root / workspace.id).exists())

    def test_a_workspace_nobody_can_take_over_is_deleted_when_its_owner_leaves(self):
        shared = self._theirs(other="read")
        mine = self._theirs()

        Organizations.remove_member(self.org, self.member)

        for workspace in (shared, mine):
            self.assertIsNone(Workspaces.get_workspace_by_id(workspace.id))
            self.assertFalse((self.root / workspace.id).exists())
            self.assertTrue((self.root / artifacts.TRASH_DIRNAME / workspace.id).exists())

    def test_the_owner_transfers_a_workspace_only_to_someone_it_is_shared_with(self):
        self._share(people={self.member: "read"})
        transfer = lambda to, as_user=self.owner: router.transfer_workspace(
            self.workspace.id, router.WorkspaceOwnerForm(user_id=to), user=user(as_user)
        )
        self._refused(403, transfer, self.other, as_user=self.member)
        with patch.object(router.Users, "get_user_by_id", lambda id: user(id)):
            self._refused(400, transfer, self.other)
            self._refused(400, transfer, self.owner)
            self.assertTrue(transfer(self.member))

        self.assertEqual(self._access(self.member), "owner")
        self.assertIsNone(Workspaces.get_share_access(self.workspace.id, self.member))
        self._refused(404, self._access, self.owner)

    def test_a_workspace_goes_to_a_writer_when_its_owner_is_deleted(self):
        workspace = self._theirs(other="write")

        Organizations.delete_private_workspace_resources(self.member)

        self.assertEqual(Workspaces.get_workspace_by_id(workspace.id).user_id, self.other)

    def test_deleting_archives_chats_turns_off_tasks_and_trashes_the_files(self):
        chat = self._new_chat(self.owner)
        task = Automations.insert_new_automation(
            self.owner,
            AutomationForm(
                name="Daily",
                prompt="p",
                cron="0 6 * * *",
                organization_id=self.org,
                workspace_id=self.workspace.id,
            ),
        )
        self.addCleanup(Automations.delete_automation, task.id)
        self.assertEqual(
            Workspaces.attached_counts(self.workspace.id), {"chats": 1, "tasks": 1}
        )

        with self.assertRaises(HTTPException):
            router.delete_workspace(self.workspace.id, user=user(self.member))
        with patch(
            "open_webui.utils.automation_scheduler.remove_automation_job"
        ) as remove_job:
            self.assertTrue(router.delete_workspace(self.workspace.id, user=user(self.owner)))

        remove_job.assert_called_once_with(task.id)
        self.assertIsNone(Workspaces.get_workspace_by_id(self.workspace.id))
        chat = Chats.get_chat_by_id(chat.id)
        self.assertTrue(chat.archived)
        self.assertIsNone(chat.workspace_id)
        task = Automations.get_automation_by_id(task.id)
        self.assertFalse(task.enabled)
        # It keeps pointing at the deleted workspace, so a run fails.
        self.assertEqual(task.workspace_id, self.workspace.id)
        self.assertFalse(self.folder.exists())
        self.assertTrue((self.root / artifacts.TRASH_DIRNAME / self.workspace.id).exists())
        # The archived chat no longer resolves to the deleted folder.
        self.assertEqual(artifacts.chat_sandbox(chat.id), self.root / chat.id)

    def test_files_are_served_at_a_readable_address_that_survives_a_rename(self):
        from open_webui.models.workspaces import workspace_address

        self.workspace = Workspaces.update_workspace(
            self.workspace.id, {"name": "Été: Ghana rainfall!"}
        )
        part = self.workspace.id[:13].replace("-", "")
        address = workspace_address(self.workspace)
        self.assertEqual(address, f"ete-ghana-rainfall-{part}")
        served = f"/api/v1/chats/{self.workspace.id}/artifacts/files/data/rain.csv"
        self.assertEqual(
            router.chat_files_path(f"/api/v1/workspaces/{address}/artifacts/files/data/rain.csv"),
            served,
        )
        # Only the id part finds it: the address handed out before a rename still works.
        old = f"/api/v1/workspaces/rainfall-{part}/artifacts/files/data/rain.csv"
        self.assertEqual(router.chat_files_path(old), served)
        self.assertEqual(
            router.chat_files_path(f"/api/v1/workspaces/{address}/artifacts"),
            f"/api/v1/chats/{self.workspace.id}/artifacts",
        )
        # No workspace: passed on unresolved, to be refused like one the caller cannot read.
        self.assertEqual(
            router.chat_files_path("/api/v1/workspaces/nothing-000000000000/artifacts"),
            "/api/v1/chats/nothing-000000000000/artifacts",
        )
        with self.assertRaises(HTTPException):
            require_chat_files_read("nothing-000000000000", user(self.owner))
        # The database refuses a second workspace whose id starts like an existing one's.
        from open_webui.internal.db import get_db
        from open_webui.models.workspaces import Workspace
        from sqlalchemy.exc import IntegrityError

        with get_db() as db:
            db.add(
                Workspace(
                    id=self.workspace.id[:13] + "-4000-8000-000000000001",
                    address_id=part,
                    name="Twin",
                    user_id=self.owner,
                    organization_id=self.org,
                )
            )
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()
        # So creating one takes a new id when that happens.
        clash = uuid.UUID(self.workspace.id[:13] + "-4000-8000-000000000000")
        fresh = uuid.uuid4()
        with patch("open_webui.models.workspaces.uuid.uuid4", side_effect=[clash, fresh]):
            created = Workspaces.insert_new_workspace(self.owner, "Other", self.org)
        self.assertEqual(created.id, str(fresh))
        # The workspace routes themselves are left alone.
        for path in (f"/api/v1/workspaces/{self.workspace.id}", "/api/v1/workspaces/"):
            self.assertIsNone(router.chat_files_path(path))

    def test_a_task_takes_only_a_workspace_its_editor_can_work_in(self):
        from open_webui.routers.automations import _check_workspace

        self.assertEqual(
            _check_workspace(self.workspace.id, self.org, user(self.owner)),
            self.workspace.id,
        )
        self.assertIsNone(_check_workspace(None, self.org, user(self.owner)))
        for org, who in ((self.org, self.member), ("other-org", self.owner)):
            with self.assertRaises(HTTPException):
                _check_workspace(self.workspace.id, org, user(who))
        self._share(everyone="read")
        with self.assertRaises(HTTPException):
            _check_workspace(self.workspace.id, self.org, user(self.member))
        self._share(everyone="write")
        self.assertEqual(
            _check_workspace(self.workspace.id, self.org, user(self.member)),
            self.workspace.id,
        )


class TaskRunWorkspaceTest(unittest.IsolatedAsyncioTestCase):
    """A task's run works in its workspace when the person running it can, else on a copy."""

    def setUp(self):
        from open_webui.utils import automation_runner

        self.runner = automation_runner
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.owner = f"owner-{uuid.uuid4()}"
        self.member = f"member-{uuid.uuid4()}"
        self.org = f"org-{uuid.uuid4()}"
        self.workspace = Workspaces.insert_new_workspace(self.owner, "Rainfall", self.org)
        Workspaces.update_workspace(self.workspace.id, {"organization_access": "write"})
        self.task = Automations.insert_new_automation(
            self.owner,
            AutomationForm(
                name="Daily",
                prompt="Make the map.",
                model="m",
                organization_id=self.org,
                visibility="organization",
                workspace_id=self.workspace.id,
            ),
        )
        self.addCleanup(Automations.delete_automation, self.task.id)
        self.addCleanup(Workspaces.delete_workspace, self.workspace.id)
        self.chat = SimpleNamespace(id=f"chat-{uuid.uuid4()}")
        self.stream = AsyncMock()
        for p in (
            patch("open_webui.utils.artifacts.ARTIFACTS_DIR", Path(self.tmp.name).resolve()),
            patch("open_webui.utils.organizations.is_member", return_value=True),
            patch.object(
                automation_runner.Users,
                "get_user_by_id",
                side_effect=lambda id: SimpleNamespace(id=id, name="U", role="admin"),
            ),
            patch.object(automation_runner, "remember_catalog_model", return_value={"id": "m"}),
            patch.object(automation_runner, "check_usage_caps"),
            patch.object(automation_runner.Chats, "insert_new_chat", return_value=self.chat),
            patch.object(automation_runner, "_notify_chat_created", AsyncMock()),
            patch.object(automation_runner, "_stream_automation_chat", self.stream),
            patch("open_webui.utils.artifacts.copy_sandbox"),
            patch("open_webui.utils.chat_realtime.save_final_reply", AsyncMock()),
        ):
            p.start()
            self.addCleanup(p.stop)
        artifacts._sandbox_dirnames.clear()

    async def _run(self, triggered_by):
        await self.runner.execute_automation(MagicMock(), self.task.id, triggered_by)
        call = self.runner.Chats.insert_new_chat.call_args
        return call.args[1].chat, call.kwargs, self.stream.call_args.kwargs["prompt"]

    async def test_the_owners_run_works_in_the_workspace(self):
        chat, kwargs, prompt = await self._run("schedule")

        self.assertEqual(kwargs["workspace_id"], self.workspace.id)
        self.assertIn('persistent workspace "Rainfall"', chat["chatNotes"][0])
        # The first turn sends the note the way later turns do, after the prompt.
        self.assertEqual(prompt, f"Make the map.\n\n{chat['chatNotes'][0]}")
        artifacts.copy_sandbox.assert_not_called()

    async def test_a_run_by_someone_who_can_write_works_in_the_workspace(self):
        chat, kwargs, prompt = await self._run(self.member)

        self.assertEqual(kwargs["workspace_id"], self.workspace.id)
        artifacts.copy_sandbox.assert_not_called()

    async def test_a_run_fails_when_its_workspace_was_deleted(self):
        Workspaces.delete_workspace(self.workspace.id)

        with self.assertRaisesRegex(ValueError, "workspace was deleted"):
            await self._run("schedule")
        self.runner.Chats.insert_new_chat.assert_not_called()

    async def test_a_run_by_someone_who_can_only_read_works_on_a_copy(self):
        Workspaces.update_workspace(self.workspace.id, {"organization_access": "read"})
        chat, kwargs, prompt = await self._run(self.member)

        self.assertIsNone(kwargs["workspace_id"])
        self.assertIn('a copy of the workspace "Rainfall"', prompt)
        artifacts.copy_sandbox.assert_called_once_with(self.workspace.id, self.chat.id)


if __name__ == "__main__":
    unittest.main()
