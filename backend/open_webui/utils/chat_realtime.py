"""Websocket fan-out for sidebar rows, artifact lists, runner samples, and chat versions.

Streamed reply parts (status, usage, sources, files) are batched here. They
do not bump the revision watchers compare, and they do not emit
``chat:updated``.
"""

import asyncio
from typing import Optional
import logging
import time

from open_webui.env import (
    SRC_LOG_LEVELS,
    WEBSOCKET_MANAGER,
    WEBSOCKET_REDIS_URL,
    WEBSOCKET_SENTINEL_HOSTS,
    WEBSOCKET_SENTINEL_PORT,
)
from open_webui.models.chats import Chats
from open_webui.models.users import UserModel, Users
from open_webui.socket.main import SESSION_POOL, USER_POOL, sio
from open_webui.utils.organizations import can_read_chat
from open_webui.utils.redis import get_sentinels_from_env

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["SOCKET"])

STATUS_FLUSH_SECONDS = 2.0
ARTIFACT_DEBOUNCE_SECONDS = 0.4
RUNNER_SAMPLE_SECONDS = 1.5
# The client caches at most 16 chats plus the one on screen. Each id costs
# an access check, so a socket cannot ask for more than this.
MAX_WATCHED_CHATS = 20

if WEBSOCKET_MANAGER == "redis":
    from open_webui.socket.utils import RedisDict

    _sentinels = get_sentinels_from_env(WEBSOCKET_SENTINEL_HOSTS, WEBSOCKET_SENTINEL_PORT)
    WATCHES = RedisDict(
        "open-webui:chat_watches",
        redis_url=WEBSOCKET_REDIS_URL,
        redis_sentinels=_sentinels,
    )
    WATCH_INDEX = RedisDict(
        "open-webui:chat_watch_index",
        redis_url=WEBSOCKET_REDIS_URL,
        redis_sentinels=_sentinels,
    )
    ACTIVE_INDEX = RedisDict(
        "open-webui:chat_active_index",
        redis_url=WEBSOCKET_REDIS_URL,
        redis_sentinels=_sentinels,
    )
else:
    WATCHES = {}
    WATCH_INDEX = {}
    ACTIVE_INDEX = {}

# Streamed reply parts waiting to be written, per (chat, message).
_pending_updates: dict[tuple[str, str], dict] = {}
_update_tasks: dict[tuple[str, str], asyncio.Task] = {}
_artifact_tasks: dict[str, asyncio.Task] = {}
_runner_tasks: dict[str, asyncio.Task] = {}
# The server's event loop. Chat writes run in worker threads, and the
# broadcasts they schedule must still run on this loop.
_main_loop: Optional[asyncio.AbstractEventLoop] = None
_artifact_dirty: set[str] = set()


def chat_revision(chat) -> int:
    meta = getattr(chat, "meta", None) or {}
    if not isinstance(meta, dict):
        return 0
    try:
        return int(meta.get("revision") or 0)
    except (TypeError, ValueError):
        return 0


def touch_revision(chat_item) -> int:
    meta = dict(chat_item.meta or {})
    revision = int(meta.get("revision") or 0) + 1
    meta["revision"] = revision
    chat_item.meta = meta
    chat_item.updated_at = int(time.time())
    return revision


def list_row(chat) -> dict:
    owner = ""
    try:
        user = Users.get_user_by_id(chat.user_id)
        owner = user.name if user else ""
    except Exception:
        owner = ""
    return {
        "id": chat.id,
        "title": chat.title,
        "updated_at": chat.updated_at,
        "created_at": chat.created_at,
        "folder_id": chat.folder_id,
        "visibility": chat.visibility,
        "organization_id": chat.organization_id,
        "user_id": chat.user_id,
        "owner_name": owner,
        "archived": bool(chat.archived),
        "automation_id": getattr(chat, "automation_id", None),
        "revision": chat_revision(chat),
    }


def _user_for_sid(sid: str):
    session = SESSION_POOL.get(sid)
    if not session:
        return None
    if isinstance(session, dict) and session.get("id"):
        try:
            return UserModel.model_validate(session)
        except Exception:
            return Users.get_user_by_id(session["id"])
    return None


def _index_add(index, key: str, sid: str) -> None:
    current = list(index.get(key) or [])
    if sid not in current:
        current.append(sid)
        index[key] = current


def _index_remove(index, key: str, sid: str) -> None:
    current = [item for item in list(index.get(key) or []) if item != sid]
    if current:
        index[key] = current
    elif key in index:
        del index[key]


def clear_watch(sid: str) -> None:
    previous = WATCHES.get(sid)
    if not previous:
        return
    for chat_id in previous.get("ids") or []:
        _index_remove(WATCH_INDEX, chat_id, sid)
    if previous.get("active"):
        _index_remove(ACTIVE_INDEX, previous["active"], sid)
    if sid in WATCHES:
        del WATCHES[sid]


def drop_chat_watch(sid: str, chat_id: str) -> None:
    previous = WATCHES.get(sid)
    if not previous:
        _index_remove(WATCH_INDEX, chat_id, sid)
        _index_remove(ACTIVE_INDEX, chat_id, sid)
        return
    ids = [item for item in (previous.get("ids") or []) if item != chat_id]
    active = previous.get("active")
    if active == chat_id:
        active = None
    _index_remove(WATCH_INDEX, chat_id, sid)
    _index_remove(ACTIVE_INDEX, chat_id, sid)
    if ids or active:
        WATCHES[sid] = {"user_id": previous.get("user_id"), "ids": ids, "active": active}
    elif sid in WATCHES:
        del WATCHES[sid]


def set_watch(sid: str, user_id: str, chat_ids: list[str], active: str | None) -> None:
    clear_watch(sid)
    ids = list(dict.fromkeys(chat_ids))
    WATCHES[sid] = {"user_id": user_id, "ids": ids, "active": active}
    for chat_id in ids:
        _index_add(WATCH_INDEX, chat_id, sid)
    if active:
        _index_add(ACTIVE_INDEX, active, sid)


def watcher_session_ids(chat_id: str | None) -> list[str]:
    """Sessions caching this chat, including the one that has it on screen."""
    if not chat_id:
        return []
    return list(WATCH_INDEX.get(chat_id) or [])


def active_session_ids(chat_id: str | None) -> list[str]:
    """Sessions that have this chat on screen."""
    if not chat_id:
        return []
    return list(ACTIVE_INDEX.get(chat_id) or [])


def _access_row(chat_id: str):
    row = Chats.get_chat_access_row(chat_id)
    if row is not None:
        return row
    return Chats.get_chat_by_id(chat_id)


async def _can_read(user, chat) -> bool:
    """can_read_chat off the loop. The owner needs no lookup; anyone else does."""
    if user is None or chat is None:
        return False
    if chat.user_id == user.id:
        return True
    return await asyncio.to_thread(can_read_chat, user, chat)


async def _emit_if_allowed(sid: str, chat, event: str, payload: dict) -> bool:
    user = _user_for_sid(sid)
    if not await _can_read(user, chat):
        drop_chat_watch(sid, chat.id)
        try:
            await sio.emit("chat:evict", {"id": chat.id}, to=sid)
        except Exception:
            log.debug("chat evict failed", exc_info=True)
        return False
    await sio.emit(event, payload, to=sid)
    return True


async def _emit_to_user(user_id: str, event: str, payload: dict) -> None:
    if not user_id:
        return
    for sid in list(USER_POOL.get(user_id) or []):
        try:
            await sio.emit(event, payload, to=sid)
        except Exception:
            log.debug("emit to user failed", exc_info=True)


async def emit_chat_list(
    chat, row: dict | None = None, *, previous_visibility: str | None = None
) -> None:
    payload = row or list_row(chat)
    await _emit_to_user(chat.user_id, "chat:list", payload)
    was_org = previous_visibility == "organization"
    is_org = getattr(chat, "visibility", None) == "organization"
    # Everyone else sees the chat in their own folder, or unfiled; the
    # owner's folders are the owner's.
    placements = await asyncio.to_thread(Chats.get_folder_placements, chat.id)

    def for_reader(user_id: str, extra: dict | None = None) -> dict:
        return {**payload, "folder_id": placements.get(user_id), **(extra or {})}

    # People the chat is shared with by name.
    shared = (
        [] if is_org else await asyncio.to_thread(Chats.get_shared_user_ids, chat.id)
    )
    for user_id in shared:
        await _emit_to_user(user_id, "chat:list", for_reader(user_id))
    if not is_org and not was_org:
        return
    gone = {"removed": True} if was_org and not is_org else None
    from open_webui.models.organizations import Organizations

    try:
        members = Organizations.get_members(chat.organization_id)
    except Exception:
        log.debug("organization members lookup failed", exc_info=True)
        return
    for member in members:
        user_id = getattr(member, "user_id", None)
        if user_id and user_id != chat.user_id and user_id not in shared:
            await _emit_to_user(user_id, "chat:list", for_reader(user_id, gone))


async def publish_chat_shared(chat_id: str, unshared: list[str]) -> None:
    """The chat's owner changed who it is shared with by name. It appears in
    those people's lists, and leaves the lists and open tabs of ``unshared``."""
    chat = await asyncio.to_thread(Chats.get_chat_by_id, chat_id)
    if chat is None:
        return
    row = await asyncio.to_thread(list_row, chat)
    await emit_chat_list(chat, row)
    if chat.visibility == "organization":
        # They still read it as members of the organization.
        return
    for user_id in unshared:
        await _emit_to_user(user_id, "chat:list", {**row, "removed": True})
        await recheck_watches(user_id)


async def emit_chat_list_to_user(
    user_id: str, chat, *, pinned: bool | None = None
) -> None:
    """Pins and filing by readers are per user, so only that user's tabs hear
    the chat move. A reader's row carries their own folder, not the owner's."""
    row = await asyncio.to_thread(list_row, chat)
    if chat.user_id != user_id:
        placements = await asyncio.to_thread(Chats.get_folder_placements, chat.id)
        row["folder_id"] = placements.get(user_id)
    if pinned is not None:
        row["pinned"] = pinned
    await _emit_to_user(user_id, "chat:list", row)


async def emit_chat_updated(chat) -> None:
    payload = {
        "id": chat.id,
        "updated_at": chat.updated_at,
        "revision": chat_revision(chat),
    }
    for sid in list(WATCH_INDEX.get(chat.id) or []):
        try:
            await _emit_if_allowed(sid, chat, "chat:updated", payload)
        except Exception:
            log.debug("chat:updated failed", exc_info=True)
    await _emit_to_user(chat.user_id, "chat:updated", payload)


async def emit_chat_turn(
    user_id: str,
    chat_id: str,
    session_id: str | None,
    user_message: dict | None,
    assistant_message: dict | None,
) -> None:
    """Tell subscribers the new user and assistant messages. No document fetch."""
    assistant_id = (assistant_message or {}).get("id")
    if not chat_id or not assistant_id:
        return
    from open_webui.socket.main import get_event_emitter

    emitter = get_event_emitter(
        {
            "user_id": user_id,
            "chat_id": chat_id,
            "message_id": assistant_id,
            "session_id": session_id,
        },
        update_db=False,
    )
    await emitter(
        {
            "type": "chat:turn",
            "data": {
                "user_message": user_message,
                "assistant_message": assistant_message,
            },
        }
    )


async def publish_chat_committed(
    chat_id: str, previous_visibility: str | None = None
) -> None:
    chat = Chats.get_chat_by_id(chat_id)
    if chat is None:
        return
    row = list_row(chat)
    await emit_chat_list(chat, row, previous_visibility=previous_visibility)
    await emit_chat_updated(chat)


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Record the server's event loop. Called once at startup."""
    global _main_loop
    _main_loop = loop


def _hand_to_main_loop(fn, *args) -> bool:
    """From a worker thread, run ``fn(*args)`` on the server's event loop.

    False when there is no running server loop to hand it to.
    """
    loop = _main_loop
    if loop is None or loop.is_closed() or not loop.is_running():
        return False
    loop.call_soon_threadsafe(fn, *args)
    return True


def schedule_chat_committed(
    chat_id: str, previous_visibility: str | None = None
) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # A chat write in a worker thread. The broadcast runs on the loop.
        if not _hand_to_main_loop(
            schedule_chat_committed, chat_id, previous_visibility
        ):
            log.debug("no event loop to publish chat %s", chat_id)
        return

    async def _run():
        try:
            await publish_chat_committed(
                chat_id, previous_visibility=previous_visibility
            )
        except Exception:
            log.debug("publish chat failed", exc_info=True)

    loop.create_task(_run())


async def publish_chat_removed(chat) -> None:
    row = list_row(chat)
    row["removed"] = True
    await emit_chat_list(chat, row)
    for sid in list(WATCH_INDEX.get(chat.id) or []):
        try:
            await sio.emit("chat:evict", {"id": chat.id}, to=sid)
            drop_chat_watch(sid, chat.id)
        except Exception:
            log.debug("evict on delete failed", exc_info=True)


async def recheck_watches(user_id: str | None = None) -> None:
    """Re-run the subscribe-time access check after access changed.

    Stream events trust the watch index instead of checking access per
    event, so every action that can take read access away calls this:
    removing a member, deleting an organization, deleting a user. With a
    user id only that user's sessions are checked; without one, every
    session is. A chat that fails the check is dropped from the session's
    watch and the tab is told to evict it.
    """
    watches = list(WATCHES.items())

    # The user, chat and membership reads run on a worker thread.
    def lost_access() -> list[tuple[str, str]]:
        users: dict = {}
        rows: dict = {}
        lost = []
        for sid, watch in watches:
            owner_id = (watch or {}).get("user_id")
            if user_id is not None and owner_id != user_id:
                continue
            if owner_id not in users:
                users[owner_id] = Users.get_user_by_id(owner_id) if owner_id else None
            user = users[owner_id]
            chat_ids = list(dict.fromkeys([*(watch.get("ids") or []), watch.get("active")]))
            for chat_id in chat_ids:
                if not chat_id:
                    continue
                if chat_id not in rows:
                    rows[chat_id] = Chats.get_chat_access_row(chat_id)
                if user is not None and can_read_chat(user, rows[chat_id]):
                    continue
                lost.append((sid, chat_id))
        return lost

    for sid, chat_id in await asyncio.to_thread(lost_access):
        drop_chat_watch(sid, chat_id)
        try:
            await sio.emit("chat:evict", {"id": chat_id}, to=sid)
        except Exception:
            log.debug("chat evict failed", exc_info=True)


async def emit_chat_runner(chat_id: str, payload: dict) -> None:
    chat = await asyncio.to_thread(_access_row, chat_id)
    if chat is None:
        return
    body = {**payload, "id": chat_id}
    seen = set()
    for sid in list(WATCH_INDEX.get(chat_id) or []) + list(USER_POOL.get(chat.user_id) or []):
        if sid in seen:
            continue
        seen.add(sid)
        try:
            await _emit_if_allowed(sid, chat, "chat:runner", body)
        except Exception:
            log.debug("chat:runner failed", exc_info=True)


def schedule_runner_metrics(chat_id: str) -> None:
    """Sample the open chat's runner and push status plus metrics while it is on screen."""
    from open_webui.env import tool_runner_enabled

    if not chat_id or chat_id == "local" or not tool_runner_enabled():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        if not _hand_to_main_loop(schedule_runner_metrics, chat_id):
            log.debug("no event loop for runner metrics %s", chat_id)
        return
    existing = _runner_tasks.get(chat_id)
    if existing and not existing.done():
        return

    async def _run():
        from open_webui.env import tool_runner_enabled as still_enabled
        from open_webui.utils.skill_k8s_sandbox import (
            public_runner_state,
            runner_metrics,
            runner_size_public,
            runner_status,
        )

        try:
            while active_session_ids(chat_id):
                if not still_enabled():
                    break
                try:
                    status = await runner_status(chat_id)
                    state = public_runner_state(status.get("state"))
                    payload = {
                        "id": chat_id,
                        "state": state,
                        "metrics": None,
                        "size": runner_size_public(chat_id),
                    }
                    if state == "ready":
                        try:
                            payload["metrics"] = await runner_metrics(chat_id)
                        except Exception:
                            log.debug("runner metrics failed", exc_info=True)
                    await emit_chat_runner(chat_id, payload)
                except Exception:
                    log.debug("runner sample failed", exc_info=True)
                await asyncio.sleep(RUNNER_SAMPLE_SECONDS)
        finally:
            _runner_tasks.pop(chat_id, None)
            if active_session_ids(chat_id) and still_enabled():
                schedule_runner_metrics(chat_id)

    _runner_tasks[chat_id] = loop.create_task(_run())


async def emit_chat_artifacts(chat_id: str, files: list) -> None:
    chat = await asyncio.to_thread(_access_row, chat_id)
    if chat is None:
        return
    payload = {"id": chat_id, "files": files}
    seen = set()
    for sid in list(WATCH_INDEX.get(chat_id) or []) + list(USER_POOL.get(chat.user_id) or []):
        if sid in seen:
            continue
        seen.add(sid)
        try:
            await _emit_if_allowed(sid, chat, "chat:artifacts", payload)
        except Exception:
            log.debug("chat:artifacts failed", exc_info=True)


def schedule_artifacts(chat_id: str) -> None:
    if not chat_id or chat_id == "local":
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        if not _hand_to_main_loop(schedule_artifacts, chat_id):
            log.debug("no event loop to list artifacts for chat %s", chat_id)
        return
    existing = _artifact_tasks.get(chat_id)
    if existing and not existing.done():
        _artifact_dirty.add(chat_id)
        return

    async def _run():
        try:
            while True:
                await asyncio.sleep(ARTIFACT_DEBOUNCE_SECONDS)
                from open_webui.utils.artifacts import list_artifacts_async

                files = await list_artifacts_async(chat_id)
                await emit_chat_artifacts(chat_id, files)
                if chat_id not in _artifact_dirty:
                    break
                _artifact_dirty.discard(chat_id)
        except Exception:
            log.debug("artifact emit failed", exc_info=True)
        finally:
            _artifact_tasks.pop(chat_id, None)
            _artifact_dirty.discard(chat_id)

    _artifact_tasks[chat_id] = loop.create_task(_run())


def schedule_message_update(chat_id: str, message_id: str, kind: str, data) -> None:
    """Queue one streamed reply part. Written within STATUS_FLUSH_SECONDS,
    or sooner as part of the reply's final save (save_final_reply)."""
    if not chat_id or chat_id == "local" or not message_id or data is None:
        return
    from open_webui.utils.message_updates import add_to_pending

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # The batch belongs to the event loop; a worker thread hands it over.
        if _hand_to_main_loop(schedule_message_update, chat_id, message_id, kind, data):
            return
        # No server loop at all (a script): write this part now.
        pending: dict = {}
        add_to_pending(pending, kind, data)
        Chats.merge_message_updates(chat_id, message_id, pending)
        return
    key = (chat_id, message_id)
    add_to_pending(_pending_updates.setdefault(key, {}), kind, data)
    task = _update_tasks.get(key)
    if task is not None and not task.done():
        return

    async def _later():
        try:
            await asyncio.sleep(STATUS_FLUSH_SECONDS)
            await asyncio.to_thread(flush_message_updates_now, chat_id, message_id)
        except asyncio.CancelledError:
            return
        except Exception:
            log.debug("message update flush failed", exc_info=True)

    _update_tasks[key] = loop.create_task(_later())


def flush_message_updates_now(chat_id: str, message_id: str) -> None:
    key = (chat_id, message_id)
    updates = _pending_updates.pop(key, None)
    _update_tasks.pop(key, None)
    if not updates:
        return
    Chats.merge_message_updates(chat_id, message_id, updates)


REPLY_SAVE_FAILED_MESSAGE = (
    "There was an error saving the response from the server. Please retry"
)
# Pauses between attempts at a reply's final save; one more attempt than pauses.
FINAL_SAVE_RETRY_SECONDS = (0.5, 2.0)


async def save_final_reply(chat_id: str, message_id: str, patch: dict) -> Optional[int]:
    """Save a finished reply, with its pending streamed parts, retrying a few times.

    Returns the chat revision the save produced, which the client adopts from
    the completion event; 0 when nothing was written because there is no
    saved chat or message to write to. Never raises. None means every attempt
    failed; the caller tells the user with REPLY_SAVE_FAILED_MESSAGE instead
    of reporting a failed generation.
    """
    if not chat_id or chat_id == "local" or not message_id:
        return 0
    key = (chat_id, message_id)
    task = _update_tasks.pop(key, None)
    if task is not None and task is not asyncio.current_task() and not task.done():
        task.cancel()
    # Kept across attempts, so a failed attempt does not drop them.
    updates = _pending_updates.pop(key, None)
    attempts = len(FINAL_SAVE_RETRY_SECONDS) + 1
    for attempt in range(attempts):
        try:
            chat = await asyncio.to_thread(
                Chats.save_reply, chat_id, message_id, patch, updates
            )
            return chat_revision(chat) if chat is not None else 0
        except Exception:
            log.warning(
                "Saving reply failed (attempt %s of %s) chat_id=%s message_id=%s",
                attempt + 1,
                attempts,
                chat_id,
                message_id,
                exc_info=True,
            )
            if attempt < len(FINAL_SAVE_RETRY_SECONDS):
                await asyncio.sleep(FINAL_SAVE_RETRY_SECONDS[attempt])
    log.error(
        "Reply not saved after %s attempts chat_id=%s message_id=%s",
        attempts,
        chat_id,
        message_id,
    )
    return None


def register() -> None:
    @sio.on("chat:watch")
    async def chat_watch(sid, data):
        user = _user_for_sid(sid)
        if user is None:
            return {"ids": []}
        requested = data.get("ids") if isinstance(data, dict) else []
        if not isinstance(requested, list):
            requested = []
        active = data.get("active") if isinstance(data, dict) else None
        candidates = [
            chat_id
            for chat_id in dict.fromkeys(
                item for item in requested if isinstance(item, str)
            )
            if chat_id and chat_id != "local"
        ]
        # The chat on screen is checked first so the cap never drops it.
        if isinstance(active, str) and active in candidates:
            candidates.remove(active)
            candidates.insert(0, active)
        # Up to MAX_WATCHED_CHATS chat and membership reads, on a worker thread.
        def readable_ids() -> list[str]:
            return [
                chat_id
                for chat_id in candidates[:MAX_WATCHED_CHATS]
                if can_read_chat(user, Chats.get_chat_access_row(chat_id))
            ]

        allowed = await asyncio.to_thread(readable_ids)
        active_id = active if isinstance(active, str) and active in allowed else None
        set_watch(sid, user.id, allowed, active_id)
        if active_id:
            schedule_runner_metrics(active_id)
        return {"ids": allowed, "active": active_id}
