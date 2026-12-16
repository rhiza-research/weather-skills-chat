"""One server schedules at a time, and keeps its jobs in step with the tasks."""

import asyncio
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from open_webui.utils import automation_scheduler as sched

DATABASE_URL = os.environ.get("DATABASE_URL", "")


def _task(id="t1", cron="0 6 * * 1", timezone="UTC", enabled=True):
    return SimpleNamespace(id=id, cron=cron, timezone=timezone, enabled=enabled)


class _Scheduler(unittest.TestCase):
    def setUp(self):
        # Never started: its jobs wait as pending, which is all these read.
        sched.scheduler.remove_all_jobs()
        self.addCleanup(sched.scheduler.remove_all_jobs)
        p = patch.object(sched, "_leading", False)
        p.start()
        self.addCleanup(p.stop)

    def _jobs(self):
        return {job.id: job.name for job in sched.scheduler.get_jobs()}


class LeadingTest(_Scheduler):
    def test_a_server_that_does_not_lead_schedules_nothing(self):
        sched._apply_tick(False, [_task()])
        self.assertEqual(self._jobs(), {})

    def test_the_leader_schedules_the_tasks_and_the_upkeep(self):
        sched._apply_tick(True, [_task()])
        self.assertEqual(self._jobs()["automation:t1"], "0 6 * * 1 UTC")
        self.assertIn("share-link-cleanup", self._jobs())

    def test_losing_the_lead_drops_every_job(self):
        sched._apply_tick(True, [_task()])
        sched._apply_tick(False, [])
        self.assertEqual(self._jobs(), {})


class RereadTest(_Scheduler):
    def setUp(self):
        super().setUp()
        sched._apply_tick(True, [_task()])

    def test_an_unchanged_task_keeps_its_job(self):
        before = sched.scheduler.get_job("automation:t1")
        sched._apply_tick(True, [_task()])
        self.assertIs(sched.scheduler.get_job("automation:t1"), before)

    def test_a_changed_schedule_replaces_the_job(self):
        sched._apply_tick(True, [_task(cron="30 7 * * *", timezone="Africa/Nairobi")])
        self.assertEqual(self._jobs()["automation:t1"], "30 7 * * * Africa/Nairobi")

    def test_a_task_no_longer_listed_loses_its_job_and_upkeep_stays(self):
        sched._apply_tick(True, [_task(id="t2")])
        self.assertNotIn("automation:t1", self._jobs())
        self.assertIn("automation:t2", self._jobs())
        self.assertIn("share-link-cleanup", self._jobs())

    def test_the_tick_loop_reads_then_schedules(self):
        async def one_tick():
            ticking = asyncio.create_task(sched._keep_ticking())
            await asyncio.sleep(0.2)
            ticking.cancel()

        read = (True, [], [_task(id="t3")])
        with patch.object(sched, "_read_tick", return_value=read):
            asyncio.run(one_tick())
        self.assertEqual(list(self._jobs()), ["share-link-cleanup", "automation:t3"])


@unittest.skipUnless(DATABASE_URL.startswith("postgresql"), "advisory locks need Postgres")
class LockTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(sched._release_lock)
        # No pool: closing must end the session, or a lock it took stays held.
        self.other = create_engine(DATABASE_URL, poolclass=NullPool).connect()
        self.addCleanup(self.other.close)

    def _other(self, call):
        held = self.other.execute(
            text(f"SELECT {call}(:key)"), {"key": sched.SCHEDULER_LOCK_KEY}
        ).scalar()
        self.other.commit()
        return held

    def test_only_one_server_holds_the_lock(self):
        self.assertTrue(self._other("pg_try_advisory_lock"))
        self.assertFalse(sched._holds_lock())
        self._other("pg_advisory_unlock")
        self.assertTrue(sched._holds_lock())
        self.assertTrue(sched._holds_lock())
        self.assertFalse(self._other("pg_try_advisory_lock"))

    def test_releasing_frees_it_for_another_server(self):
        self.assertTrue(sched._holds_lock())
        sched._release_lock()
        self.assertTrue(self._other("pg_try_advisory_lock"))

    def test_a_dropped_connection_ends_the_hold(self):
        self.assertTrue(sched._holds_lock())
        pid = sched._lock_conn.execute(text("SELECT pg_backend_pid()")).scalar()
        sched._lock_conn.commit()
        self.other.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        self.other.commit()
        # The server ends the session a moment after it is told to.
        deadline = time.monotonic() + 5
        while not self._other("pg_try_advisory_lock"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertFalse(sched._holds_lock())


if __name__ == "__main__":
    unittest.main()
