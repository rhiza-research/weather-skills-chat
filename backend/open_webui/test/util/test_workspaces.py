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
from open_webui.models.workspaces import Workspaces
from open_webui.routers import chats as chats_router
from open_webui.routers import workspaces as router
from open_webui.utils import artifacts
from open_webui.utils.organizations import (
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
        self.admin = f"admin-{uuid.uuid4()}"
        self.org = f"org-{uuid.uuid4()}"
        members = {self.owner, self.member, self.admin}

        def is_member(org, uid):
            return org == self.org and uid in members

        def is_org_admin(org, uid):
            return org == self.org and uid == self.admin

        for p in (
            patch("open_webui.utils.artifacts.ARTIFACTS_DIR", self.root),
            # The routers import the checks by name.
            *(
                patch(f"open_webui.{module}.is_member", is_member)
                for module in ("utils.organizations", "routers.chats", "routers.workspaces")
            ),
            *(
                patch(f"open_webui.{module}.is_org_admin", is_org_admin)
                for module in ("utils.organizations", "routers.workspaces")
            ),
            patch("open_webui.utils.organizations.is_personal_org", return_value=False),
            patch("open_webui.utils.chat_realtime.emit_chat_list_to_user", AsyncMock()),
        ):
            p.start()
            self.addCleanup(p.stop)
        artifacts._sandbox_dirnames.clear()
        self.addCleanup(artifacts._sandbox_dirnames.clear)
        self.workspace = Workspaces.insert_new_workspace(
            self.owner, "Rainfall", self.org, "private"
        )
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

    def _share(self):
        Workspaces.update_workspace(self.workspace.id, {"visibility": "organization"})

    def _create(self, as_user, visibility):
        workspace = router.create_workspace(
            router.WorkspaceForm(name="New", visibility=visibility),
            user=user(as_user),
            organization_id=self.org,
        )
        self.addCleanup(Workspaces.delete_workspace, workspace.id)
        return workspace

    def _rename(self, as_user):
        return router.update_workspace(
            self.workspace.id, router.WorkspaceUpdateForm(name="Rain"), user=user(as_user)
        )

    def _forbidden(self, call, *args):
        with self.assertRaises(HTTPException) as raised:
            call(*args)
        self.assertEqual(raised.exception.status_code, 403)

    def test_a_member_works_in_a_shared_workspace(self):
        self._share()
        chat = self._new_chat(self.member)

        self.assertEqual(chat.user_id, self.member)
        self.assertEqual(chat.workspace_id, self.workspace.id)
        self.assertEqual(artifacts.chat_sandbox(chat.id), self.folder)
        self.assertIn('persistent workspace "Rainfall"', chat.chat["chatNotes"][0])

    def test_only_an_organization_admin_creates_a_shared_workspace(self):
        self.assertEqual(self._create(self.member, None).visibility, "private")
        self._forbidden(self._create, self.member, "organization")
        shared = self._create(self.admin, "organization")
        self.assertEqual(shared.visibility, "organization")
        self.assertTrue(shared.can_manage)

    def test_the_owner_manages_a_private_workspace_and_admins_a_shared_one(self):
        self.assertEqual(self._rename(self.owner).name, "Rain")
        self._share()
        # Shared, it holds other members' work: even its creator needs to be an admin.
        for who in (self.owner, self.member):
            self._forbidden(self._rename, who)
            self._forbidden(lambda: router.delete_workspace(self.workspace.id, user=user(who)))
        self.assertTrue(self._rename(self.admin).can_manage)
        chat = self._new_chat(self.member)

        self.assertTrue(router.delete_workspace(self.workspace.id, user=user(self.admin)))
        self.assertTrue(Chats.get_chat_by_id(chat.id).archived)
        self.assertFalse(self.folder.exists())

    def test_a_chat_starts_only_in_a_workspace_its_owner_can_work_in(self):
        self._forbidden(self._new_chat, self.member)
        with self.assertRaises(HTTPException) as raised:
            router.get_workspace(self.workspace.id, user=user(self.member))
        self.assertEqual(raised.exception.status_code, 404)

    def test_copying_an_attached_chat_copies_the_workspace(self):
        chat = self._new_chat(self.owner)
        artifacts.copy_sandbox(chat.id, "clone-1")
        self.assertEqual((self.root / "clone-1" / "map.png").read_bytes(), b"png")

    def test_files_are_the_owners_until_shared_then_every_members(self):
        require_chat_files_read(self.workspace.id, user(self.owner))
        require_chat_files_write(self.workspace.id, user(self.owner))
        with self.assertRaises(HTTPException):
            require_chat_files_read(self.workspace.id, user(self.member))

        with self.assertRaises(HTTPException):
            require_chat_files_write(self.workspace.id, user(self.member))

        self._share()
        require_chat_files_read(self.workspace.id, user(self.member))
        require_chat_files_write(self.workspace.id, user(self.member))
        for check in (require_chat_files_read, require_chat_files_write):
            with self.assertRaises(HTTPException):
                check(self.workspace.id, user("stranger"))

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
        self.assertIsNone(task.workspace_id)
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
            created = Workspaces.insert_new_workspace(self.owner, "Other", self.org, "private")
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
        self._share()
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
        self.workspace = Workspaces.insert_new_workspace(
            self.owner, "Rainfall", self.org, "organization"
        )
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

    async def test_another_members_run_works_in_a_shared_workspace(self):
        chat, kwargs, prompt = await self._run(self.member)

        self.assertEqual(kwargs["workspace_id"], self.workspace.id)
        artifacts.copy_sandbox.assert_not_called()

    async def test_another_members_run_of_a_private_workspaces_task_works_on_a_copy(self):
        Workspaces.update_workspace(self.workspace.id, {"visibility": "private"})
        chat, kwargs, prompt = await self._run(self.member)

        self.assertIsNone(kwargs["workspace_id"])
        self.assertIn('a copy of the workspace "Rainfall"', prompt)
        artifacts.copy_sandbox.assert_called_once_with(self.workspace.id, self.chat.id)


if __name__ == "__main__":
    unittest.main()
