"""What the sidebar's Scheduled tasks section reads and writes."""

from __future__ import annotations

import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from open_webui.internal.db import get_db
from open_webui.models.automations import (
    AutomationForm,
    AutomationRun,
    AutomationRuns,
    Automations,
    AutomationUserStates,
)
from open_webui.models.chats import ChatForm, Chats
from open_webui.routers import automations as router
from open_webui.utils import automation_runner, automation_scheduler


class _Tasks(unittest.TestCase):
    def setUp(self):
        self.owner = f"owner-{uuid.uuid4()}"
        self.member = f"member-{uuid.uuid4()}"
        self.org = f"org-{uuid.uuid4()}"
        for target in (
            "open_webui.utils.organizations.is_member",
            "open_webui.routers.automations.is_member",
        ):
            p = patch(target, return_value=True)
            p.start()
            self.addCleanup(p.stop)

    def _task(self, name="Daily map", visibility="organization", user_id=None):
        task = Automations.insert_new_automation(
            user_id or self.owner,
            AutomationForm(
                name=name,
                prompt="Make the map.",
                organization_id=self.org,
                visibility=visibility,
            ),
        )
        self.addCleanup(Automations.delete_automation, task.id)
        return task

    def _user(self, user_id):
        return SimpleNamespace(id=user_id, role="user")


class LatestRunTest(_Tasks):
    def test_latest_run_per_task(self):
        a, b = self._task("A"), self._task("B")
        older = AutomationRuns.insert_run(a.id, status="success")
        with get_db() as db:
            db.query(AutomationRun).filter_by(id=older.id).update(
                {"started_at": older.started_at - 60}
            )
            db.commit()
        newer = AutomationRuns.insert_run(a.id, status="running")
        latest = AutomationRuns.get_latest_runs([a.id, b.id])
        self.assertEqual(latest[a.id].id, newer.id)
        self.assertNotIn(b.id, latest)


class ListForSidebarTest(_Tasks):
    def test_tasks_come_with_last_run_and_the_viewers_state(self):
        mine = self._task("Mine", visibility="private")
        shared = self._task("Shared", user_id=self.member)
        run = AutomationRuns.insert_run(mine.id, status="failure")

        items = {
            item.id: item
            for item in router.list_automations(
                user=self._user(self.owner), organization_id=self.org
            )
        }

        self.assertEqual(items[mine.id].last_run.id, run.id)
        self.assertIsNone(items[shared.id].last_run)
        # Everything visible starts pinned, shared tasks included.
        self.assertTrue(items[mine.id].pinned)
        self.assertTrue(items[shared.id].pinned)
        self.assertIsNone(items[mine.id].seen_run_id)

    def test_pin_and_seen_are_per_user(self):
        task = self._task()
        run = AutomationRuns.insert_run(task.id, status="success")
        router.set_pinned(task.id, router.PinForm(pinned=False), user=self._user(self.member))
        router.mark_seen(task.id, router.SeenForm(run_id=run.id), user=self._user(self.member))

        def item(user_id):
            return next(
                i
                for i in router.list_automations(
                    user=self._user(user_id), organization_id=self.org
                )
                if i.id == task.id
            )

        self.assertFalse(item(self.member).pinned)
        self.assertEqual(item(self.member).seen_run_id, run.id)
        self.assertTrue(item(self.owner).pinned)
        self.assertIsNone(item(self.owner).seen_run_id)

    def test_cannot_pin_a_task_you_cannot_see(self):
        private = self._task(visibility="private")
        with self.assertRaises(HTTPException):
            router.set_pinned(
                private.id, router.PinForm(pinned=False), user=self._user(self.member)
            )

    def test_deleting_a_task_drops_its_state(self):
        task = Automations.insert_new_automation(
            self.owner, AutomationForm(name="Gone", prompt="p", organization_id=self.org)
        )
        AutomationUserStates.set_state(self.owner, task.id, pinned=False)
        Automations.delete_automation(task.id)
        self.assertEqual(AutomationUserStates.get_states(self.owner, [task.id]), {})


class RunChatsTest(_Tasks, unittest.IsolatedAsyncioTestCase):
    """Run chats leave the chat list and are listed under their task."""

    def _chat(self, title, automation_id=None):
        chat = Chats.insert_new_chat(
            self.owner,
            ChatForm(
                chat={"title": title, "messages": []},
                organization_id=self.org,
                visibility="organization",
            ),
            automation_id=automation_id,
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        return chat

    def _run_chat(self, task, title):
        """A chat made by a run of the task, as the runner makes it."""
        chat = self._chat(title, automation_id=task.id)
        AutomationRuns.insert_run(task.id, status="success", chat_id=chat.id)
        return chat

    def _listed(self, user_id):
        return [
            c.id
            for c in Chats.get_chat_title_id_list_by_user_id(
                user_id, organization_id=self.org
            )
        ]

    def test_run_chats_leave_the_chat_list(self):
        task = self._task()
        plain = self._chat("Plain chat")
        run_chat = self._run_chat(task, "Daily map run")

        for user_id in (self.owner, self.member):
            self.assertEqual(self._listed(user_id), [plain.id])
        found = Chats.get_chats_by_user_id_and_search_text(
            self.owner, "daily map run", organization_id=self.org
        )
        self.assertEqual([c.id for c in found], [run_chat.id])

    def test_a_pinned_run_chat_stays_pinned(self):
        task = self._task()
        run_chat = self._run_chat(task, "Pinned run")
        Chats.set_chat_pinned(run_chat.id, self.owner, True)
        pinned = Chats.get_pinned_chats_by_user_id(self.owner, organization_id=self.org)
        self.assertEqual([c.id for c in pinned], [run_chat.id])

    def test_deleting_a_task_archives_its_run_chats(self):
        task = Automations.insert_new_automation(
            self.owner, AutomationForm(name="Gone", prompt="p", organization_id=self.org)
        )
        plain = self._chat("Plain chat")
        run_chat = self._run_chat(task, "Orphan run")
        Automations.delete_automation(task.id)
        self.assertTrue(Chats.get_chat_by_id(run_chat.id).archived)
        # Unarchived, it is an ordinary chat again.
        self.assertIsNone(Chats.get_chat_by_id(run_chat.id).automation_id)
        self.assertFalse(Chats.get_chat_by_id(plain.id).archived)
        self.assertEqual(self._listed(self.owner), [plain.id])

    async def test_recent_runs_carry_their_chat(self):
        task = self._task()
        chats = [self._chat(f"Run {i}") for i in range(3)]
        for i, chat in enumerate(chats):
            run = AutomationRuns.insert_run(task.id, status="success", chat_id=chat.id)
            with get_db() as db:
                db.query(AutomationRun).filter_by(id=run.id).update(
                    {"started_at": run.started_at + i}
                )
                db.commit()
        Chats.toggle_chat_archive_by_id(chats[0].id)

        runs = await router.list_runs(task.id, limit=2, user=self._user(self.member))

        self.assertEqual([r.chat_id for r in runs], [chats[2].id, chats[1].id])
        self.assertEqual(runs[0].chat_title, "Run 2")
        self.assertEqual(runs[0].chat_user_id, self.owner)
        self.assertEqual(runs[0].chat_visibility, "organization")
        self.assertFalse(runs[0].chat_archived)
        everything = await router.list_runs(task.id, limit=50, user=self._user(self.owner))
        self.assertTrue(everything[-1].chat_archived)


    async def test_runs_hide_chats_the_viewer_cannot_read(self):
        task = self._task()
        private = Chats.insert_new_chat(
            self.owner,
            ChatForm(chat={"title": "From when it was private"}, organization_id=self.org),
        )
        self.addCleanup(Chats.delete_chat_by_id, private.id)
        AutomationRuns.insert_run(task.id, status="success", chat_id=private.id)

        (seen,) = await router.list_runs(task.id, limit=5, user=self._user(self.member))
        self.assertIsNone(seen.chat_id)
        self.assertIsNone(seen.chat_title)
        (mine,) = await router.list_runs(task.id, limit=5, user=self._user(self.owner))
        self.assertEqual(mine.chat_id, private.id)


class StartupSweepTest(_Tasks):
    def _stamp(self, run, heartbeat_at):
        with get_db() as db:
            db.query(AutomationRun).filter_by(id=run.id).update(
                {"heartbeat_at": heartbeat_at}
            )
            db.commit()

    def test_runs_whose_server_stopped_become_errors(self):
        task = self._task()
        stuck = AutomationRuns.insert_run(task.id, status="running")
        self._stamp(stuck, stuck.started_at - 10 * 60)
        # From before runs were stamped.
        unstamped = AutomationRuns.insert_run(task.id, status="running")
        self._stamp(unstamped, None)
        # Another server may still be running this one.
        alive = AutomationRuns.insert_run(task.id, status="running")
        done = AutomationRuns.insert_run(task.id, status="success")
        # What the scheduling server reads on each tick.
        self.addCleanup(automation_scheduler._release_lock)
        _, dead, _ = automation_scheduler._read_tick()
        self.assertLessEqual({stuck.id, unstamped.id}, {run.id for _, run in dead})
        for run in (stuck, unstamped):
            run = AutomationRuns.get_run_by_id(run.id)
            self.assertEqual(run.status, "error")
            self.assertTrue(run.error)
            self.assertIsNotNone(run.finished_at)
        self.assertEqual(AutomationRuns.get_run_by_id(alive.id).status, "running")
        self.assertEqual(AutomationRuns.get_run_by_id(done.id).status, "success")

    def test_a_stamped_run_is_not_taken_for_dead(self):
        task = self._task()
        run = AutomationRuns.insert_run(task.id, status="running")
        self._stamp(run, run.started_at - 10 * 60)
        AutomationRuns.touch_run(run.id)
        self.assertEqual(AutomationRuns.mark_interrupted(run.started_at - 60), [])
        self.assertEqual(AutomationRuns.get_run_by_id(run.id).status, "running")


class RunEventsTest(_Tasks, unittest.IsolatedAsyncioTestCase):
    async def test_start_and_finish_are_sent_to_everyone_who_sees_the_task(self):
        task = self._task()
        run = AutomationRuns.insert_run(task.id, status="running")
        emitted = []

        async def emit(user_ids, payload):
            emitted.append((sorted(user_ids), payload))

        members = [SimpleNamespace(user_id=self.owner), SimpleNamespace(user_id=self.member)]
        with patch.object(automation_runner, "_emit_run_event", emit), patch(
            "open_webui.models.organizations.Organizations.get_members",
            return_value=members,
        ):
            await automation_runner.notify_run(task, run)

        (user_ids, payload), = emitted
        self.assertEqual(user_ids, sorted([self.owner, self.member]))
        self.assertEqual(payload["automation_id"], task.id)
        self.assertEqual(payload["organization_id"], self.org)
        self.assertEqual(payload["run"]["id"], run.id)
        self.assertEqual(payload["run"]["status"], "running")

    async def test_a_private_task_tells_only_its_owner(self):
        task = self._task(visibility="private")
        run = AutomationRuns.insert_run(task.id, status="running")
        emit = AsyncMock()
        with patch.object(automation_runner, "_emit_run_event", emit):
            await automation_runner.notify_run(task, run)
        self.assertEqual(emit.call_args.args[0], [self.owner])


if __name__ == "__main__":
    unittest.main()
