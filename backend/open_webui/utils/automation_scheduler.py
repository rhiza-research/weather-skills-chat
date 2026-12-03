import asyncio
import logging
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from starlette.requests import Request

from open_webui.env import SRC_LOG_LEVELS
from open_webui.models.automations import AutomationRuns, Automations
from open_webui.utils.automation_runner import execute_automation
from open_webui.utils.schedule import apscheduler_day_of_week

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

scheduler = AsyncIOScheduler()
_app = None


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


def sync_automation_job(automation) -> None:
    job_id = _job_id(automation.id)
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
    if not automation.enabled or not automation.cron:
        return
    try:
        trigger = cron_trigger(automation.cron, timezone=automation.timezone or "UTC")
    except Exception:
        log.exception("Invalid cron for automation %s: %s", automation.id, automation.cron)
        return
    scheduler.add_job(
        _run_job,
        trigger=trigger,
        id=job_id,
        args=[automation.id],
        replace_existing=True,
        misfire_grace_time=300,
    )


def remove_automation_job(automation_id: str) -> None:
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


def start_scheduler(app) -> None:
    global _app
    _app = app
    if not scheduler.running:
        scheduler.start()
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
    # A run left running by a restart will never finish. This holds only while
    # one process runs tasks: with more, another one may still be running it.
    interrupted = AutomationRuns.mark_interrupted()
    if interrupted:
        log.info("Marked %d interrupted automation runs as errors", interrupted)
    for automation in Automations.get_enabled_scheduled():
        sync_automation_job(automation)


def shutdown_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
