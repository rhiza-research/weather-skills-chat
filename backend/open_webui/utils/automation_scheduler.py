"""Runs scheduled tasks and the app's periodic clean-up jobs.

With several servers on one Postgres database, only one schedules at a time:
the one holding the scheduler lock. The others keep an empty scheduler and
take over when the lock frees. On SQLite the one server always schedules.
"""

import asyncio
import logging
import time
from datetime import datetime
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from starlette.requests import Request

from open_webui.env import SRC_LOG_LEVELS
from open_webui.internal.db import SQLALCHEMY_DATABASE_URL, engine
from open_webui.models.automations import (
    RUN_STALE_SECONDS,
    AutomationRuns,
    Automations,
)
from open_webui.utils.automation_runner import execute_automation, notify_run
from open_webui.utils.schedule import apscheduler_day_of_week

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

scheduler = AsyncIOScheduler()
_app = None

# How often a server checks the lock, and the scheduling one re-reads the
# tasks. A task changed on another server is rescheduled within this long,
# and so is a takeover after the scheduling server stops.
TICK_SECONDS = 10
# The Postgres advisory lock the scheduling server holds. Any fixed number no
# other lock uses.
SCHEDULER_LOCK_KEY = 0x77737363  # "wssc"
# The connection holding the lock. The lock lasts as long as its session, so
# it frees by itself when this server dies.
_lock_engine = None
_lock_conn = None
# Whether this server is the one scheduling.
_leading = False
_tick_task: Optional[asyncio.Task] = None
# Counts task changes made on this server, so a tick that read the tasks
# before a change does not undo it.
_edits = 0
# Tasks whose schedule could not be read, by the schedule already reported.
_invalid: dict[str, str] = {}


def _job_id(automation_id: str) -> str:
    return f"automation:{automation_id}"


def _make_request():
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/automations/run",
        "raw_path": b"/api/v1/automations/run",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 80),
        "app": _app,
    }
    request = Request(scope)
    return request


async def _run_job(automation_id: str):
    try:
        request = _make_request()
        await execute_automation(request, automation_id, "schedule")
    except Exception:
        log.exception("Scheduled automation %s failed", automation_id)


def cron_trigger(cron: str, timezone=None) -> CronTrigger:
    """CronTrigger.from_crontab, with day-of-week read as cron reads it.

    APScheduler 3 numbers weekdays from Monday, even in crontab expressions
    (agronholm/apscheduler#286, fixed only in 4.0), so the field is
    translated to day names first.
    """
    *fields, day_of_week = cron.split()
    return CronTrigger.from_crontab(
        " ".join([*fields, apscheduler_day_of_week(day_of_week)]), timezone=timezone
    )


def _schedule(automation) -> None:
    """Make the task's job match its schedule."""
    job_id = _job_id(automation.id)
    job = scheduler.get_job(job_id)
    if not automation.enabled or not automation.cron:
        if job:
            scheduler.remove_job(job_id)
        return
    schedule = f"{automation.cron} {automation.timezone or 'UTC'}"
    # Replacing a job as it comes due would skip that run.
    if job and job.name == schedule:
        return
    if job:
        scheduler.remove_job(job_id)
    try:
        trigger = cron_trigger(automation.cron, timezone=automation.timezone or "UTC")
    except Exception:
        if _invalid.get(automation.id) != schedule:
            _invalid[automation.id] = schedule
            log.exception("Invalid cron for automation %s: %s", automation.id, automation.cron)
        return
    _invalid.pop(automation.id, None)
    scheduler.add_job(
        _run_job,
        trigger=trigger,
        id=job_id,
        name=schedule,
        args=[automation.id],
        replace_existing=True,
        misfire_grace_time=300,
    )


def sync_automation_job(automation) -> None:
    """A task was created or changed on this server.

    The scheduling server applies it at once; made on another server, it is
    picked up by the scheduling one's next tick.
    """
    global _edits
    _edits += 1
    if _leading:
        _schedule(automation)


def remove_automation_job(automation_id: str) -> None:
    global _edits
    _edits += 1
    job_id = _job_id(automation_id)
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)


async def _sync_newsletter() -> None:
    from open_webui.utils.newsletter import get_provider, sync_newsletter

    try:
        added = await sync_newsletter(get_provider())
        if added:
            log.info("Added %d users to the newsletter", added)
    except Exception:
        log.exception("Newsletter sync failed")


async def _delete_expired_share_links() -> None:
    from open_webui.models.chats import Chats
    from open_webui.utils.artifacts import empty_trash

    try:
        deleted = await asyncio.to_thread(Chats.delete_expired_shared_chats)
        if deleted:
            log.info("Deleted %d expired share links", deleted)
    except Exception:
        log.exception("Failed to delete expired share links")
    try:
        emptied = await asyncio.to_thread(empty_trash)
        if emptied:
            log.info("Deleted %d folders from the artifacts trash", emptied)
    except Exception:
        log.exception("Failed to empty the artifacts trash")


def _release_lock() -> None:
    global _lock_conn
    conn, _lock_conn = _lock_conn, None
    if conn is not None:
        try:
            conn.close()
        except Exception:
            log.debug("Closing the scheduler lock connection failed", exc_info=True)


def _holds_lock() -> bool:
    """Whether this server holds the scheduler lock, taking it when it is free."""
    global _lock_engine, _lock_conn
    if engine.dialect.name != "postgresql":
        return True
    try:
        if _lock_conn is not None:
            # The lock lives and dies with this connection.
            _lock_conn.execute(text("SELECT 1"))
            _lock_conn.commit()
            return True
        if _lock_engine is None:
            # Its own engine with no pool: closing the connection must end the
            # session, and the lock is not one of the app's pooled connections.
            _lock_engine = create_engine(SQLALCHEMY_DATABASE_URL, poolclass=NullPool)
        conn = _lock_engine.connect()
        taken = conn.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
        ).scalar()
        conn.commit()
        if not taken:
            conn.close()
            return False
        _lock_conn = conn
        return True
    except Exception:
        log.warning("Scheduler lock check failed", exc_info=True)
        _release_lock()
        return False


def _read_tick():
    """The database half of a tick: whether this server schedules, and if so
    the runs it found dead and the tasks to schedule."""
    if not _holds_lock():
        return False, [], []
    dead = []
    for run in AutomationRuns.mark_interrupted(int(time.time()) - RUN_STALE_SECONDS):
        dead.append((Automations.get_automation_by_id(run.automation_id), run))
    return True, dead, Automations.get_enabled_scheduled()


def _apply_tick(leading: bool, automations: list) -> None:
    """The scheduler half of a tick. Runs on the event loop."""
    global _leading
    if leading and not _leading:
        log.info("This server now runs the scheduled tasks")
        _add_upkeep_jobs()
    elif _leading and not leading:
        # Runs already going carry on; only what is yet to start is dropped.
        log.warning("This server no longer runs the scheduled tasks")
        scheduler.remove_all_jobs()
    _leading = leading
    if not leading:
        return
    wanted = {_job_id(automation.id) for automation in automations}
    for job in scheduler.get_jobs():
        if job.id.startswith("automation:") and job.id not in wanted:
            scheduler.remove_job(job.id)
    for automation in automations:
        _schedule(automation)


async def _tick() -> None:
    edits = _edits
    leading, dead, automations = await asyncio.to_thread(_read_tick)
    if dead:
        log.info("Marked %d interrupted automation runs as errors", len(dead))
    for automation, run in dead:
        if automation is not None:
            await notify_run(automation, run)
    if leading and edits != _edits:
        # A task changed here while the tasks were being read: what was read
        # may be older than what is scheduled. The next tick reads again.
        return
    _apply_tick(leading, automations)


async def _keep_ticking() -> None:
    while True:
        await asyncio.sleep(TICK_SECONDS)
        try:
            await _tick()
        except Exception:
            log.exception("Scheduler tick failed")


def _add_upkeep_jobs() -> None:
    scheduler.add_job(
        _delete_expired_share_links,
        trigger="interval",
        hours=1,
        id="share-link-cleanup",
        replace_existing=True,
    )
    from open_webui.utils.newsletter import get_provider

    if get_provider():
        # Daily: a new user waits at most a day, and each run reads every
        # contact the provider holds. The first run is at startup, so turning
        # the sync on does not wait for 03:00.
        scheduler.add_job(
            _sync_newsletter,
            trigger="cron",
            hour=3,
            id="newsletter-sync",
            replace_existing=True,
            next_run_time=datetime.now(scheduler.timezone),
            # The loop is busy while the app starts; without this a run that
            # starts over a second late is skipped.
            misfire_grace_time=None,
        )


def start_scheduler(app) -> None:
    global _app, _leading, _tick_task
    _app = app
    _leading = False
    if not scheduler.running:
        scheduler.start()
    # The first tick runs here, so a lone server has its tasks scheduled
    # before it takes requests.
    leading, dead, automations = _read_tick()
    if dead:
        log.info("Marked %d interrupted automation runs as errors", len(dead))
    _apply_tick(leading, automations)
    try:
        _tick_task = asyncio.get_running_loop().create_task(_keep_ticking())
    except RuntimeError:
        # No event loop (a script or a test): nothing to keep in step.
        _tick_task = None


def shutdown_scheduler() -> None:
    global _leading, _tick_task
    if _tick_task is not None:
        _tick_task.cancel()
        _tick_task = None
    _leading = False
    if scheduler.running:
        scheduler.shutdown(wait=False)
    # Frees the lock now, so another server takes over at its next tick.
    _release_lock()
