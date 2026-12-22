import logging
import json
import threading
from contextlib import contextmanager
import time
import uuid
from typing import Optional

from open_webui.internal.db import Base, get_db
from open_webui.models.tags import TagModel, Tag, Tags
from open_webui.env import SRC_LOG_LEVELS

from pydantic import BaseModel, ConfigDict
from sqlalchemy import BigInteger, Boolean, Column, String, Text, JSON
from sqlalchemy import or_, func, select, and_, text, literal_column
from sqlalchemy.sql import exists

####################
# Chat DB Schema
####################

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MODELS"])


class Chat(Base):
    __tablename__ = "chat"

    id = Column(String, primary_key=True)
    user_id = Column(String)
    title = Column(Text)
    chat = Column(JSON)

    created_at = Column(BigInteger)
    updated_at = Column(BigInteger)

    share_id = Column(Text, unique=True, nullable=True)
    archived = Column(Boolean, default=False)

    meta = Column(JSON, server_default="{}")
    folder_id = Column(Text, nullable=True)
    organization_id = Column(Text, nullable=False)
    visibility = Column(Text, nullable=False, default="private")
    # The scheduled task whose run made this chat.
    automation_id = Column(Text, nullable=True)
    # The workspace whose folder holds this chat's files, set when the chat is
    # created and cleared only when that workspace is deleted.
    workspace_id = Column(Text, nullable=True, index=True)


class ChatPin(Base):
    """A chat pinned in one user's sidebar. Pins are per user, so a member can
    pin a chat shared with their organization without changing it."""

    __tablename__ = "chat_pin"

    user_id = Column(Text, primary_key=True)
    chat_id = Column(Text, primary_key=True, index=True)
    created_at = Column(BigInteger)


class ChatShare(Base):
    """A person the chat's owner shared it with. They can read it, not change
    it. Rows outlive a deleted chat, as pins do; they then grant nothing."""

    __tablename__ = "chat_share"

    chat_id = Column(Text, primary_key=True)
    user_id = Column(Text, primary_key=True, index=True)
    created_at = Column(BigInteger)


class ChatFolder(Base):
    """Where one user filed a chat someone else owns: one of their "shared"
    folders. The owner's own filing is chat.folder_id."""

    __tablename__ = "chat_folder"

    user_id = Column(Text, primary_key=True)
    chat_id = Column(Text, primary_key=True)
    folder_id = Column(Text, nullable=False, index=True)
    created_at = Column(BigInteger)


class ChatModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    title: str
    chat: dict

    created_at: int  # timestamp in epoch
    updated_at: int  # timestamp in epoch

    share_id: Optional[str] = None
    archived: bool = False

    meta: dict = {}
    folder_id: Optional[str] = None
    organization_id: Optional[str] = None
    visibility: str = "private"
    automation_id: Optional[str] = None
    workspace_id: Optional[str] = None


class ChatAccessRow(BaseModel):
    id: str
    user_id: str
    organization_id: Optional[str] = None
    visibility: str = "private"


CHAT_CONFLICT_MESSAGE = "Another user has edited the chat. Please try again."

# A share link lasts this many days unless its creator picks another length.
SHARE_LINK_DEFAULT_DAYS = 7
SHARE_LINK_MAX_DAYS = 365
CHAT_BUSY_MESSAGE = (
    "This chat is being edited by another window. Please try again shortly."
)
CHAT_SAVE_FAILED_MESSAGE = "The chat could not be saved. Please try again."


class ChatWriteError(Exception):
    def __init__(self, message: str, *, busy: bool = False):
        super().__init__(message)
        self.message = message
        self.busy = busy


# How long a chat write waits for another write to the same chat to finish.
# A save from the browser fails fast with "busy" so the user can try again; a
# save the server makes for itself (a reply, its status, its title) waits
# longer. Writes run in worker threads, so waiting never stalls the server.
BROWSER_WRITE_WAIT_S = 3.0
SERVER_WRITE_WAIT_S = 15.0

# How writes to one chat take turns depends on the database:
# - Postgres: the row lock (SELECT ... FOR UPDATE). It holds across every
#   process and pod, so nothing in this process is involved.
# - SQLite: there is no row lock, so writes take turns on these in-process
#   locks. That is only correct with a single app process, which is the only
#   way SQLite is supported.
_CHAT_WRITE_LOCKS = tuple(threading.RLock() for _ in range(64))


def _chat_write_lock(chat_id: str):
    return _CHAT_WRITE_LOCKS[hash(chat_id) % len(_CHAT_WRITE_LOCKS)]


####################
# Forms
####################


class ChatForm(BaseModel):
    chat: dict
    organization_id: Optional[str] = None
    visibility: Optional[str] = None
    # Start the chat in this workspace; honoured by the new-chat route only.
    workspace_id: Optional[str] = None


class ChatImportForm(ChatForm):
    meta: Optional[dict] = {}
    pinned: Optional[bool] = False
    folder_id: Optional[str] = None


class ChatTitleMessagesForm(BaseModel):
    title: str
    messages: list[dict]


class ChatTitleForm(BaseModel):
    title: str


class ChatResponse(BaseModel):
    id: str
    user_id: str
    title: str
    chat: dict
    updated_at: int  # timestamp in epoch
    created_at: int  # timestamp in epoch
    share_id: Optional[str] = None  # id of the chat to be shared
    archived: bool
    pinned: Optional[bool] = False
    meta: dict = {}
    folder_id: Optional[str] = None
    organization_id: Optional[str] = None
    visibility: str = "private"
    automation_id: Optional[str] = None
    workspace_id: Optional[str] = None


class ChatTitleIdResponse(BaseModel):
    id: str
    title: str
    updated_at: int
    created_at: int
    organization_id: Optional[str] = None
    visibility: Optional[str] = None
    user_id: Optional[str] = None
    owner_name: Optional[str] = None
    automation_id: Optional[str] = None


def _shared_with(user_id: str):
    return exists().where(ChatShare.chat_id == Chat.id, ChatShare.user_id == user_id)


def _filed_by(user_id: str):
    return exists().where(ChatFolder.chat_id == Chat.id, ChatFolder.user_id == user_id)


def _chat_visible_filter(user_id: str, organization_id: str):
    return and_(
        Chat.organization_id == organization_id,
        or_(
            Chat.visibility == "organization",
            Chat.user_id == user_id,
            _shared_with(user_id),
        ),
    )


def _snapshot_chat_files(chat_id: str, snapshot_id: str) -> None:
    """Give a share link its own copy of the chat's files, frozen like its messages."""
    try:
        from open_webui.utils.artifacts import copy_sandbox, delete_sandbox

        delete_sandbox(snapshot_id)
        copy_sandbox(chat_id, snapshot_id)
    except Exception:
        log.exception("Failed to snapshot files of chat %s for its share link", chat_id)


def _delete_snapshot_files(snapshot_ids: list[str]) -> list[str]:
    """Delete the links' files; the ids whose files are gone."""
    from open_webui.utils.artifacts import delete_sandbox

    gone = []
    for snapshot_id in snapshot_ids:
        try:
            if delete_sandbox(snapshot_id):
                gone.append(snapshot_id)
        except Exception:
            log.exception("Failed to delete share link files %s", snapshot_id)
    return gone


class ChatTable:

    @staticmethod
    def _has_row_locks(db) -> bool:
        dialect = getattr(getattr(db, "bind", None), "dialect", None)
        return dialect is not None and dialect.name == "postgresql"

    def _lock_chat_row(self, db, id: str, wait_s: float):
        if self._has_row_locks(db):
            db.execute(text(f"SET LOCAL lock_timeout = '{int(wait_s * 1000)}ms'"))
            return (
                db.query(Chat).filter(Chat.id == id).with_for_update().first()
            )
        return db.get(Chat, id)

    @contextmanager
    def _locked_chat(self, id: str, wait_s: float = BROWSER_WRITE_WAIT_S):
        """A session holding this chat for writing: (db, chat row or None).

        Call it from a worker thread, never from the event loop: it can wait
        up to ``wait_s`` for another write to the same chat.
        """
        with get_db() as db:
            if self._has_row_locks(db):
                yield db, self._lock_chat_row(db, id, wait_s)
                return
            lock = _chat_write_lock(id)
            if not lock.acquire(timeout=wait_s):
                raise ChatWriteError(CHAT_BUSY_MESSAGE, busy=True)
            try:
                yield db, self._lock_chat_row(db, id, wait_s)
            finally:
                lock.release()

    def _write_locked_chat(
        self,
        id: str,
        apply,
        *,
        expected_revision: Optional[int] = None,
        bump_revision: bool = True,
        check_revision: bool = False,
        wait_s: float = SERVER_WRITE_WAIT_S,
    ) -> tuple[Optional[ChatModel], str]:
        from sqlalchemy.exc import OperationalError

        from open_webui.utils.chat_realtime import chat_revision

        try:
            with self._locked_chat(id, wait_s) as (db, chat_item):
                if chat_item is None:
                    return None, "missing"
                current = chat_revision(chat_item)
                if (
                    check_revision
                    and expected_revision is not None
                    and int(expected_revision) != current
                ):
                    return ChatModel.model_validate(chat_item), "conflict"
                chat = json.loads(json.dumps(chat_item.chat or {}))
                result = apply(chat, chat_item)
                if result is None:
                    return ChatModel.model_validate(chat_item), "ok"
                new_chat, changed = result
                if not changed:
                    return ChatModel.model_validate(chat_item), "ok"
                chat_item.chat = new_chat
                if isinstance(new_chat, dict) and "title" in new_chat:
                    chat_item.title = new_chat["title"]
                if bump_revision:
                    self._touch_visible(chat_item)
                db.commit()
                db.refresh(chat_item)
                model = ChatModel.model_validate(chat_item)
            if bump_revision:
                self._schedule_visible_commit(id)
            return model, "ok"
        except OperationalError as exc:
            log.exception("chat write lock failed")
            raise ChatWriteError(CHAT_BUSY_MESSAGE, busy=True) from exc
        except ChatWriteError:
            raise
        except Exception as exc:
            log.exception("chat write failed")
            raise ChatWriteError(CHAT_SAVE_FAILED_MESSAGE) from exc

    def get_chat_revision(self, id: str) -> int:
        """The chat's revision, read from ``meta`` alone. 0 when the chat is gone."""
        from open_webui.utils.chat_realtime import chat_revision
        from types import SimpleNamespace

        with get_db() as db:
            meta = db.query(Chat.meta).filter(Chat.id == id).scalar()
        return chat_revision(SimpleNamespace(meta=meta))

    def get_chat_list_item(self, id: str) -> Optional[ChatModel]:
        """The chat without its transcript (``chat`` is empty), for list rows."""
        from sqlalchemy.orm import defer

        with get_db() as db:
            chat = db.query(Chat).options(defer(Chat.chat)).filter(Chat.id == id).first()
            if chat is None:
                return None
            fields = {
                column.name: getattr(chat, column.name)
                for column in Chat.__table__.columns
                if column.name != "chat"
            }
            return ChatModel.model_validate({**fields, "chat": {}})

    def get_chat_access_row(self, id: str) -> Optional[ChatAccessRow]:
        from sqlalchemy.orm import defer, load_only

        with get_db() as db:
            chat = (
                db.query(Chat)
                .options(
                    load_only(
                        Chat.id, Chat.user_id, Chat.organization_id, Chat.visibility
                    ),
                    defer(Chat.chat),
                )
                .filter(Chat.id == id)
                .first()
            )
            if chat is None:
                return None
            return ChatAccessRow(
                id=chat.id,
                user_id=chat.user_id,
                organization_id=chat.organization_id,
                visibility=chat.visibility or "private",
            )

    def get_workspace_id(self, id: str) -> Optional[str]:
        """The workspace the chat is attached to, or None."""
        with get_db() as db:
            return db.query(Chat.workspace_id).filter(Chat.id == id).scalar()

    def set_workspace_id(self, id: str, workspace_id: str) -> None:
        with get_db() as db:
            db.query(Chat).filter(Chat.id == id).update({"workspace_id": workspace_id})
            db.commit()

    def insert_new_chat(
        self,
        user_id: str,
        form_data: ChatForm,
        automation_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
    ) -> Optional[ChatModel]:
        from open_webui.utils.chat_timing import log_timing

        t0 = time.perf_counter()
        organization_id = form_data.organization_id or user_id
        visibility = form_data.visibility or "private"
        if organization_id == user_id:
            visibility = "private"
        with get_db() as db:
            id = str(uuid.uuid4())
            chat = ChatModel(
                **{
                    "id": id,
                    "user_id": user_id,
                    "title": (
                        form_data.chat["title"]
                        if "title" in form_data.chat
                        else "New Chat"
                    ),
                    "chat": form_data.chat,
                    "organization_id": organization_id,
                    "visibility": visibility,
                    "automation_id": automation_id,
                    "workspace_id": workspace_id,
                    "created_at": int(time.time()),
                    "updated_at": int(time.time()),
                    "meta": {"revision": 1},
                }
            )

            result = Chat(**chat.model_dump())
            db.add(result)
            db.commit()
            db.refresh(result)
            db_s = time.perf_counter() - t0
            juice_s = None
            if result:
                try:
                    from open_webui.utils.artifacts import chat_sandbox

                    t_fs = time.perf_counter()
                    chat_sandbox(result.id)
                    juice_s = time.perf_counter() - t_fs
                except Exception:
                    pass
            log_timing(
                "db.Chats.insert_new_chat",
                time.perf_counter() - t0,
                chat_id=getattr(result, "id", None),
                db_s=f"{db_s:.3f}",
                juicefs_sandbox_s=f"{juice_s:.3f}" if juice_s is not None else None,
                chat_json_bytes=len(json.dumps(form_data.chat or {}, default=str)),
            )
            created = ChatModel.model_validate(result) if result else None
            if created:
                self._schedule_visible_commit(created.id)
            return created

    def import_chat(
        self, user_id: str, form_data: ChatImportForm
    ) -> Optional[ChatModel]:
        with get_db() as db:
            id = str(uuid.uuid4())
            chat = ChatModel(
                **{
                    "id": id,
                    "user_id": user_id,
                    "title": (
                        form_data.chat["title"]
                        if "title" in form_data.chat
                        else "New Chat"
                    ),
                    "chat": form_data.chat,
                    "meta": form_data.meta,
                    "folder_id": form_data.folder_id,
                    "organization_id": form_data.organization_id or user_id,
                    "visibility": (
                        "private"
                        if (form_data.organization_id or user_id) == user_id
                        else (form_data.visibility or "private")
                    ),
                    "created_at": int(time.time()),
                    "updated_at": int(time.time()),
                }
            )

            result = Chat(**chat.model_dump())
            db.add(result)
            if form_data.pinned:
                db.add(ChatPin(user_id=user_id, chat_id=id, created_at=int(time.time())))
            db.commit()
            db.refresh(result)
            if result:
                try:
                    from open_webui.utils.artifacts import chat_sandbox

                    chat_sandbox(result.id)
                except Exception:
                    pass
            return ChatModel.model_validate(result) if result else None

    def _schedule_visible_commit(
        self, chat_id: str, previous_visibility: str | None = None
    ) -> None:
        try:
            from open_webui.utils.chat_realtime import schedule_chat_committed

            schedule_chat_committed(chat_id, previous_visibility=previous_visibility)
        except Exception:
            log.debug("schedule chat commit failed", exc_info=True)

    def _touch_visible(self, chat_item) -> None:
        from open_webui.utils.chat_realtime import touch_revision

        touch_revision(chat_item)

    def update_chat_by_id(
        self, id: str, chat: dict, *, bump_revision: bool = True
    ) -> Optional[ChatModel]:
        from open_webui.utils.chat_timing import log_timing

        t0 = time.perf_counter()

        def apply(_current, _item):
            return chat, True

        result, state = self._write_locked_chat(
            id, apply, bump_revision=bump_revision, check_revision=False
        )
        log_timing(
            "db.Chats.update_chat_by_id",
            time.perf_counter() - t0,
            chat_id=id,
            chat_json_bytes=len(json.dumps(chat or {}, default=str)),
        )
        if state == "missing":
            return None
        return result

    def set_chat_times(
        self, id: str, created_at: int, updated_at: int
    ) -> Optional[ChatModel]:
        """Stamp timestamps without a visible commit (used by e2e fixtures)."""
        with self._locked_chat(id) as (db, chat_item):
            if chat_item is None:
                return None
            chat_item.created_at = created_at
            chat_item.updated_at = updated_at
            db.commit()
            db.refresh(chat_item)
            return ChatModel.model_validate(chat_item)

    def update_chat_fields(
        self,
        id: str,
        fields: dict,
        *,
        bump_revision: bool = True,
        wait_s: float = BROWSER_WRITE_WAIT_S,
    ) -> Optional[ChatModel]:
        """Set top-level fields of the stored chat, keeping everything else.

        The merge happens on the copy read under the lock, so a reply saved a
        moment earlier is not erased.
        """

        def apply(current, _item):
            return {**current, **(fields or {})}, True

        result, state = self._write_locked_chat(
            id, apply, bump_revision=bump_revision, wait_s=wait_s
        )
        return None if state == "missing" else result

    def update_chat_title_by_id(self, id: str, title: str) -> Optional[ChatModel]:
        # Title is sidebar metadata. It must not move the transcript revision
        # the next turn sends, or a follow-up races this write.
        return self.update_chat_fields(
            id, {"title": title}, bump_revision=False, wait_s=SERVER_WRITE_WAIT_S
        )

    def update_chat_tags_by_id(
        self, id: str, tags: list[str], user
    ) -> Optional[ChatModel]:
        chat = self.get_chat_by_id(id)
        if chat is None:
            return None

        self.delete_all_tags_by_id_and_user_id(id, user.id)

        for tag in chat.meta.get("tags", []):
            if self.count_chats_by_tag_name_and_user_id(tag, user.id) == 0:
                Tags.delete_tag_by_name_and_user_id(tag, user.id)

        for tag_name in tags:
            if tag_name.lower() == "none":
                continue

            self.add_chat_tag_by_id_and_user_id_and_tag_name(id, user.id, tag_name)
        return self.get_chat_by_id(id)

    def get_chat_title_by_id(self, id: str) -> Optional[str]:
        chat = self.get_chat_by_id(id)
        if chat is None:
            return None

        return chat.chat.get("title", "New Chat")

    def get_messages_by_chat_id(self, id: str) -> Optional[dict]:
        chat = self.get_chat_by_id(id)
        if chat is None:
            return None

        return chat.chat.get("history", {}).get("messages", {}) or {}

    def get_message_by_id_and_message_id(
        self, id: str, message_id: str
    ) -> Optional[dict]:
        chat = self.get_chat_by_id(id)
        if chat is None:
            return None

        return chat.chat.get("history", {}).get("messages", {}).get(message_id, {})

    def upsert_message_to_chat_by_id_and_message_id(
        self,
        id: str,
        message_id: str,
        message: dict,
        *,
        bump_revision: bool = True,
        wait_s: float = SERVER_WRITE_WAIT_S,
    ) -> Optional[ChatModel]:
        def apply(chat, _item):
            history = chat.get("history", {})
            messages = history.get("messages", {})
            if message_id in messages:
                messages[message_id] = {
                    **messages[message_id],
                    **message,
                }
            else:
                messages[message_id] = message
            history["messages"] = messages
            history["currentId"] = message_id
            chat["history"] = history
            return chat, True

        result, state = self._write_locked_chat(
            id, apply, bump_revision=bump_revision, check_revision=False, wait_s=wait_s
        )
        return None if state == "missing" else result

    def set_message_compaction(
        self,
        id: str,
        message_id: str,
        compaction: Optional[dict],
        *,
        children: Optional[list] = None,
        bump_revision: bool = True,
    ) -> Optional[int]:
        """Set or clear (None) a message's ``compaction``. Returns the chat's
        revision after the write, or None when nothing was written.

        With ``children``, writes only while the message still has exactly
        those replies, so a turn sent meanwhile wins over the compaction.
        """
        from open_webui.utils.chat_realtime import chat_revision

        written = False

        def apply(chat, _item):
            nonlocal written
            message = (chat.get("history") or {}).get("messages", {}).get(message_id)
            if not isinstance(message, dict):
                return None
            if children is not None and list(message.get("childrenIds") or []) != children:
                return None
            if compaction is None:
                message.pop("compaction", None)
            else:
                message["compaction"] = compaction
            written = True
            return chat, True

        model, _ = self._write_locked_chat(id, apply, bump_revision=bump_revision)
        return chat_revision(model) if written else None

    def append_message_content(
        self, id: str, message_id: str, text: str
    ) -> Optional[ChatModel]:
        """Add text to the end of a stored message, read and written under the lock."""

        def apply(chat, _item):
            history = chat.get("history", {})
            messages = history.get("messages", {})
            message = messages.get(message_id)
            if not isinstance(message, dict) or not text:
                return chat, False
            messages[message_id] = {
                **message,
                "content": f"{message.get('content') or ''}{text}",
            }
            history["messages"] = messages
            chat["history"] = history
            return chat, True

        result, state = self._write_locked_chat(id, apply, bump_revision=False)
        return None if state == "missing" else result

    def save_reply(
        self, id: str, message_id: str, patch: dict, updates: Optional[dict] = None
    ) -> Optional[ChatModel]:
        """The final save of a reply: its pending streamed parts and its text
        in one write. Raises ChatWriteError when the chat cannot be written."""
        from open_webui.utils.message_updates import apply_to_message

        def apply(chat, _item):
            history = chat.get("history", {})
            messages = history.get("messages", {})
            current = messages.get(message_id)
            base = current if isinstance(current, dict) else {}
            if updates:
                base = apply_to_message(base, updates)
            messages[message_id] = {**base, **patch}
            history["messages"] = messages
            history["currentId"] = message_id
            chat["history"] = history
            return chat, True

        result, state = self._write_locked_chat(id, apply)
        return None if state == "missing" else result

    def merge_message_updates(
        self, id: str, message_id: str, updates: dict
    ) -> Optional[ChatModel]:
        """Write a batch of streamed reply parts into the stored message.

        The row is re-read under its lock, so content written since the batch
        was collected is kept. Does not move the watcher revision.
        """
        if not updates:
            return self.get_chat_by_id(id)
        from open_webui.utils.message_updates import apply_to_message

        def apply(chat, _item):
            history = chat.get("history", {})
            messages = history.get("messages", {})
            message = messages.get(message_id)
            if not isinstance(message, dict):
                return chat, False
            messages[message_id] = apply_to_message(message, updates)
            history["messages"] = messages
            chat["history"] = history
            return chat, True

        result, state = self._write_locked_chat(
            id, apply, bump_revision=False, check_revision=False
        )
        return None if state == "missing" else result

    def add_message_status_to_chat_by_id_and_message_id(
        self, id: str, message_id: str, status: dict
    ) -> Optional[ChatModel]:
        return self.merge_message_updates(
            id, message_id, {"status": status} if status else {}
        )

    def append_turn(
        self,
        id: str,
        user_message: dict,
        assistant_message: dict,
        expected_revision: Optional[int],
    ) -> tuple[Optional[ChatModel], str]:
        """Insert the client-minted user and assistant messages if they are new.

        Returns ``(chat, "ok" | "conflict" | "missing" | "error")``. A conflict
        leaves the row unchanged.
        """

        def apply(chat, _item):
            history = chat.get("history") or {}
            messages = history.get("messages") or {}
            user_id = user_message.get("id")
            assistant_id = assistant_message.get("id")
            parent_id = user_message.get("parentId")
            if parent_id and parent_id not in messages:
                raise ChatWriteError("The parent message for this turn is missing.")
            changed = False

            if user_id and user_id not in messages:
                stored_user = dict(user_message)
                children = list(stored_user.get("childrenIds") or [])
                if assistant_id and assistant_id not in children:
                    children.append(assistant_id)
                stored_user["childrenIds"] = children
                stored_user.setdefault("role", "user")
                messages[user_id] = stored_user
                changed = True
                if parent_id:
                    parent = dict(messages[parent_id])
                    parent_children = list(parent.get("childrenIds") or [])
                    if user_id not in parent_children:
                        parent_children.append(user_id)
                        parent["childrenIds"] = parent_children
                        messages[parent_id] = parent
            elif user_id and user_id in messages:
                stored_user = dict(messages[user_id])
                incoming_content = user_message.get("content")
                if incoming_content and incoming_content != stored_user.get("content"):
                    stored_user["content"] = incoming_content
                    changed = True
                if user_message.get("files"):
                    stored_user["files"] = user_message.get("files")
                    changed = True
                if assistant_id:
                    children = list(stored_user.get("childrenIds") or [])
                    if assistant_id not in children:
                        children.append(assistant_id)
                        stored_user["childrenIds"] = children
                        changed = True
                messages[user_id] = stored_user

            if assistant_id and assistant_id not in messages:
                stored_assistant = dict(assistant_message)
                stored_assistant.setdefault("role", "assistant")
                stored_assistant.setdefault("content", "")
                stored_assistant.setdefault("childrenIds", [])
                stored_assistant["parentId"] = user_id
                messages[assistant_id] = stored_assistant
                changed = True

            if assistant_id and history.get("currentId") != assistant_id:
                history["currentId"] = assistant_id
                changed = True
            if not changed:
                return chat, False
            history["messages"] = messages
            chat["history"] = history
            return chat, True

        try:
            return self._write_locked_chat(
                id,
                apply,
                expected_revision=expected_revision,
                check_revision=True,
                wait_s=BROWSER_WRITE_WAIT_S,
            )
        except ChatWriteError as exc:
            if "parent message" in str(exc).lower():
                return self.get_chat_by_id(id), "invalid"
            return None, "error"

    def apply_history_patch(
        self,
        id: str,
        upsert: dict,
        delete_ids: list,
        expected_revision: Optional[int],
    ) -> tuple[Optional[ChatModel], str]:
        """Merge a few messages into the stored tree."""

        def apply(chat, _item):
            history = chat.get("history") or {}
            messages = history.get("messages") or {}
            delete_set = set(delete_ids or [])
            current_id = history.get("currentId")
            deleted = {
                message_id: messages.pop(message_id, None) or {}
                for message_id in delete_set
            }
            for message in messages.values():
                if isinstance(message, dict) and message.get("childrenIds"):
                    message["childrenIds"] = [
                        child
                        for child in message.get("childrenIds") or []
                        if child not in delete_set
                    ]
            if current_id in delete_set:
                # Deleting a user message also deletes its replies, and the
                # current message is usually one of them. Climb past every
                # deleted message to the nearest one that is still stored.
                cursor = current_id
                seen = set()
                while cursor in deleted and cursor not in seen:
                    seen.add(cursor)
                    cursor = deleted[cursor].get("parentId")
                history["currentId"] = cursor if cursor in messages else None
            for message_id, message in (upsert or {}).items():
                if not isinstance(message, dict):
                    continue
                if message_id in messages and isinstance(messages[message_id], dict):
                    messages[message_id] = {**messages[message_id], **message}
                else:
                    messages[message_id] = message
            history["messages"] = messages
            chat["history"] = history
            return chat, True

        try:
            return self._write_locked_chat(
                id,
                apply,
                expected_revision=expected_revision,
                check_revision=True,
                wait_s=BROWSER_WRITE_WAIT_S,
            )
        except ChatWriteError:
            return None, "error"

    def get_recent_workspace_chat_refs(
        self,
        user_id: str,
        organization_id: str,
        *,
        days: int = 7,
        limit: int = 5,
        include_shared: bool = True,
    ) -> list[dict]:
        """Ids and revisions for the recent window, without the transcript JSON."""
        from sqlalchemy.orm import defer

        from open_webui.utils.chat_realtime import chat_revision

        cutoff = int(time.time()) - days * 24 * 60 * 60

        def listed(db):
            return db.query(Chat).options(defer(Chat.chat))

        with get_db() as db:
            own = (
                listed(db)
                .filter(
                    Chat.user_id == user_id,
                    Chat.organization_id == organization_id,
                    Chat.archived == False,  # noqa: E712
                    Chat.updated_at >= cutoff,
                )
                .order_by(Chat.updated_at.desc())
                .limit(limit)
                .all()
            )
            shared = []
            if include_shared:
                shared = (
                    listed(db)
                    .filter(
                        Chat.organization_id == organization_id,
                        or_(Chat.visibility == "organization", _shared_with(user_id)),
                        Chat.user_id != user_id,
                        Chat.archived == False,  # noqa: E712
                        Chat.updated_at >= cutoff,
                    )
                    .order_by(Chat.updated_at.desc())
                    .limit(limit)
                    .all()
                )
            seen = set()
            refs = []
            for chat in [*own, *shared]:
                if chat.id in seen:
                    continue
                seen.add(chat.id)
                refs.append(
                    {
                        "id": chat.id,
                        "updated_at": chat.updated_at,
                        "revision": chat_revision(chat),
                        "user_id": chat.user_id,
                        "organization_id": chat.organization_id,
                        "visibility": chat.visibility or "private",
                    }
                )
            return refs

    def insert_shared_chat_by_chat_id(
        self, chat_id: str, expires_at: Optional[int] = None
    ) -> Optional[ChatModel]:
        """A new share link: its own frozen copy of the chat, readable until
        expires_at. Earlier links are left as they are."""
        with get_db() as db:
            chat = db.get(Chat, chat_id)
            if chat is None:
                return None
            # Snapshot keeps the source organization so the row is valid, but stays
            # private so it does not appear in anyone's chat list.
            shared_chat = ChatModel(
                **{
                    "id": str(uuid.uuid4()),
                    "user_id": f"shared-{chat_id}",
                    "title": chat.title,
                    "chat": chat.chat,
                    "created_at": chat.created_at,
                    "updated_at": int(time.time()),
                    "organization_id": chat.organization_id,
                    "visibility": "private",
                    "meta": {"expires_at": expires_at} if expires_at else {},
                }
            )
            db.add(Chat(**shared_chat.model_dump()))
            # share_id names the newest link.
            db.query(Chat).filter_by(id=chat_id).update({"share_id": shared_chat.id})
            db.commit()
        _snapshot_chat_files(chat_id, shared_chat.id)
        return shared_chat

    def get_live_shares_by_chat_id(self, chat_id: str) -> list[dict]:
        """The chat's share links that have not expired, newest first. A link's
        snapshot keeps the chat's created_at, so updated_at is when it was made."""
        now = int(time.time())
        with get_db() as db:
            rows = (
                db.query(Chat.id, Chat.updated_at, Chat.meta)
                .filter_by(user_id=f"shared-{chat_id}")
                .order_by(Chat.updated_at.desc())
                .all()
            )
        links = [
            {
                "id": row.id,
                "created_at": row.updated_at,
                "expires_at": (row.meta or {}).get("expires_at"),
            }
            for row in rows
        ]
        return [l for l in links if l["expires_at"] is None or l["expires_at"] > now]

    def expire_shares(self, chat_id: str, share_id: Optional[str] = None) -> list[str]:
        """Stop the chat's share links working now, or only share_id, and
        return their ids. The hourly cleanup deletes them if nothing else does."""
        now = int(time.time())
        with get_db() as db:
            query = db.query(Chat).filter_by(user_id=f"shared-{chat_id}")
            if share_id:
                query = query.filter_by(id=share_id)
            snapshot_ids = []
            for row in query:
                row.meta = {**(row.meta or {}), "expires_at": now}
                snapshot_ids.append(row.id)
            db.commit()
        return snapshot_ids

    def delete_shared_chat_by_chat_id(
        self, chat_id: str, share_id: Optional[str] = None
    ) -> bool:
        """Delete the chat's share links, or only share_id when given."""
        try:
            self._delete_shared_chats(self.expire_shares(chat_id, share_id))
        except Exception:
            return False
        return True

    def delete_expired_shared_chats(self) -> int:
        """Delete share links past their expiry, with their files."""
        now = int(time.time())
        with get_db() as db:
            rows = db.query(Chat.id, Chat.meta).filter(Chat.user_id.like("shared-%"))
            expired = [
                row.id
                for row in rows
                if (row.meta or {}).get("expires_at", now + 1) <= now
            ]
        self._delete_shared_chats(expired)
        return len(expired)

    def _delete_shared_chats(self, snapshot_ids: list[str]) -> None:
        if not snapshot_ids:
            return
        # Callers expire the links first. A row goes only once its files are
        # gone, so the hourly cleanup retries any delete that stops part way
        # rather than leaving files nothing points to.
        gone = _delete_snapshot_files(snapshot_ids)
        with get_db() as db:
            db.query(Chat).filter(Chat.id.in_(gone)).delete(
                synchronize_session=False
            )
            db.query(Chat).filter(Chat.share_id.in_(snapshot_ids)).update(
                {"share_id": None}, synchronize_session=False
            )
            db.commit()

    def update_chat_share_id_by_id(
        self, id: str, share_id: Optional[str]
    ) -> Optional[ChatModel]:
        try:
            with self._locked_chat(id) as (db, chat):
                chat.share_id = share_id
                db.commit()
                db.refresh(chat)
                return ChatModel.model_validate(chat)
        except Exception:
            return None

    def is_chat_pinned(self, id: str, user_id: str) -> bool:
        with get_db() as db:
            return db.get(ChatPin, (user_id, id)) is not None

    def set_chat_pinned(self, id: str, user_id: str, pinned: bool) -> None:
        with get_db() as db:
            pin = db.get(ChatPin, (user_id, id))
            if pinned and pin is None:
                db.add(ChatPin(user_id=user_id, chat_id=id, created_at=int(time.time())))
            elif not pinned and pin is not None:
                db.delete(pin)
            db.commit()

    def get_shared_user_ids(self, chat_id: str) -> list[str]:
        """The people the chat is shared with by name."""
        with get_db() as db:
            rows = db.query(ChatShare.user_id).filter_by(chat_id=chat_id).all()
            return [row[0] for row in rows]

    def is_shared_with(self, chat_id: str, user_id: str) -> bool:
        with get_db() as db:
            return db.get(ChatShare, (chat_id, user_id)) is not None

    def set_shared_user_ids(self, chat_id: str, user_ids: list[str]) -> list[str]:
        """Share the chat with exactly these people. Returns those it is no
        longer shared with."""
        wanted = set(user_ids)
        with get_db() as db:
            rows = db.query(ChatShare).filter_by(chat_id=chat_id).all()
            current = {row.user_id for row in rows}
            for row in rows:
                if row.user_id not in wanted:
                    db.delete(row)
            now = int(time.time())
            for user_id in wanted - current:
                db.add(ChatShare(chat_id=chat_id, user_id=user_id, created_at=now))
            db.commit()
            return sorted(current - wanted)

    def toggle_chat_archive_by_id(self, id: str) -> Optional[ChatModel]:
        try:
            with self._locked_chat(id) as (db, chat):
                chat.archived = not chat.archived
                self._touch_visible(chat)
                db.commit()
                db.refresh(chat)
                result = ChatModel.model_validate(chat)
            self._schedule_visible_commit(id)
            return result
        except Exception:
            return None

    def archive_all_chats_by_user_id(self, user_id: str, organization_id: str) -> bool:
        try:
            with get_db() as db:
                db.query(Chat).filter_by(
                    user_id=user_id, organization_id=organization_id
                ).update({"archived": True})
                db.commit()
                return True
        except Exception:
            return False

    def archive_shared_chats_by_organization_id(self, organization_id: str) -> bool:
        try:
            with get_db() as db:
                db.query(Chat).filter_by(
                    organization_id=organization_id, visibility="organization"
                ).update({"archived": True})
                db.commit()
                return True
        except Exception:
            return False

    def get_archived_chat_list_by_user_id(
        self, user_id: str, organization_id: str, skip: int = 0, limit: int = 50
    ) -> list[ChatModel]:
        with get_db() as db:
            all_chats = (
                db.query(Chat)
                .filter(_chat_visible_filter(user_id, organization_id))
                .filter_by(archived=True)
                .order_by(Chat.updated_at.desc())
                .all()
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_chat_list_by_user_id(
        self,
        user_id: str,
        include_archived: bool = False,
        skip: int = 0,
        limit: int = 50,
        organization_id: Optional[str] = None,
    ) -> list[ChatModel]:
        organization_id = organization_id or user_id
        with get_db() as db:
            query = db.query(Chat).filter(_chat_visible_filter(user_id, organization_id))
            if not include_archived:
                query = query.filter_by(archived=False)

            query = query.order_by(Chat.updated_at.desc())

            if skip:
                query = query.offset(skip)
            if limit:
                query = query.limit(limit)

            all_chats = query.all()
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_chat_title_id_list_by_user_id(
        self,
        user_id: str,
        include_archived: bool = False,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
        organization_id: Optional[str] = None,
    ) -> list[ChatTitleIdResponse]:
        from open_webui.utils.chat_timing import log_timing

        organization_id = organization_id or user_id
        t0 = time.perf_counter()
        with get_db() as db:
            query = (
                db.query(Chat)
                .filter(_chat_visible_filter(user_id, organization_id))
                # Unfiled for this user: their own chats outside their
                # folders, and others' chats they have not filed.
                .filter(
                    or_(
                        and_(Chat.user_id == user_id, Chat.folder_id.is_(None)),
                        and_(Chat.user_id != user_id, ~_filed_by(user_id)),
                    )
                )
            )
            # Scheduled-task runs are listed under their task instead.
            query = query.filter(Chat.automation_id.is_(None))

            if not include_archived:
                query = query.filter_by(archived=False)

            query = query.order_by(Chat.updated_at.desc()).with_entities(
                Chat.id,
                Chat.title,
                Chat.updated_at,
                Chat.created_at,
                Chat.organization_id,
                Chat.visibility,
                Chat.user_id,
            )

            if skip:
                query = query.offset(skip)
            if limit:
                query = query.limit(limit)

            all_chats = query.all()

            log_timing(
                "db.Chats.get_chat_title_id_list",
                time.perf_counter() - t0,
                n=len(all_chats),
                skip=skip,
                limit=limit,
            )

            # result has to be destrctured from sqlalchemy `row` and mapped to a dict since the `ChatModel`is not the returned dataclass.
            return [
                ChatTitleIdResponse.model_validate(
                    {
                        "id": chat[0],
                        "title": chat[1],
                        "updated_at": chat[2],
                        "created_at": chat[3],
                        "organization_id": chat[4],
                        "visibility": chat[5],
                        "user_id": chat[6],
                    }
                )
                for chat in all_chats
            ]

    def get_chat_title_id_list_by_organization_id(
        self,
        user_id: str,
        organization_id: str,
        include_archived: bool = False,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> list[ChatTitleIdResponse]:
        return self.get_chat_title_id_list_by_user_id(
            user_id,
            include_archived=include_archived,
            skip=skip,
            limit=limit,
            organization_id=organization_id,
        )

    def count_chats_by_organization_id(
        self, organization_id: str, include_archived: bool = True
    ) -> int:
        with get_db() as db:
            query = db.query(Chat).filter_by(organization_id=organization_id)
            if not include_archived:
                query = query.filter_by(archived=False)
            return query.count()

    def update_chat_visibility(
        self, id: str, visibility: str
    ) -> Optional[ChatModel]:
        try:
            with self._locked_chat(id) as (db, chat):
                previous_visibility = chat.visibility
                chat.visibility = visibility
                self._touch_visible(chat)
                db.commit()
                db.refresh(chat)
                result = ChatModel.model_validate(chat)
            self._schedule_visible_commit(id, previous_visibility=previous_visibility)
            return result
        except Exception:
            return None

    def get_chat_list_by_chat_ids(
        self, chat_ids: list[str], skip: int = 0, limit: int = 50
    ) -> list[ChatModel]:
        with get_db() as db:
            all_chats = (
                db.query(Chat)
                .filter(Chat.id.in_(chat_ids))
                .filter_by(archived=False)
                .order_by(Chat.updated_at.desc())
                .all()
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_chat_by_id(self, id: str) -> Optional[ChatModel]:
        from open_webui.utils.chat_timing import log_timing

        t0 = time.perf_counter()
        try:
            with get_db() as db:
                chat = db.get(Chat, id)
                result = ChatModel.model_validate(chat)
            payload = result.chat if result else None
            log_timing(
                "db.Chats.get_chat_by_id",
                time.perf_counter() - t0,
                chat_id=id,
                chat_json_bytes=len(json.dumps(payload or {}, default=str)),
            )
            return result
        except Exception:
            return None

    def is_live_share(self, id: str) -> bool:
        """Whether id is a share link that exists and has not expired. Links
        made before share links expired have no expiry."""
        with get_db() as db:
            row = (
                db.query(Chat.meta)
                .filter(Chat.id == id, Chat.user_id.like("shared-%"))
                .first()
            )
        if row is None:
            return False
        expires_at = (row.meta or {}).get("expires_at")
        return expires_at is None or expires_at > time.time()

    def get_chat_by_share_id(self, id: str) -> Optional[ChatModel]:
        try:
            return self.get_chat_by_id(id) if self.is_live_share(id) else None
        except Exception:
            return None

    def get_chat_by_id_and_user_id(self, id: str, user_id: str) -> Optional[ChatModel]:
        try:
            with get_db() as db:
                chat = db.query(Chat).filter_by(id=id, user_id=user_id).first()
                return ChatModel.model_validate(chat)
        except Exception:
            return None

    def get_chats(self, skip: int = 0, limit: int = 50) -> list[ChatModel]:
        with get_db() as db:
            all_chats = (
                db.query(Chat)
                # .limit(limit).offset(skip)
                .order_by(Chat.updated_at.desc())
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_chats_by_user_id(self, user_id: str) -> list[ChatModel]:
        with get_db() as db:
            all_chats = (
                db.query(Chat)
                .filter_by(user_id=user_id)
                .order_by(Chat.updated_at.desc())
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_pinned_chats_by_user_id(
        self, user_id: str, organization_id: Optional[str] = None
    ) -> list[ChatModel]:
        organization_id = organization_id or user_id
        with get_db() as db:
            all_chats = (
                db.query(Chat)
                .filter(_chat_visible_filter(user_id, organization_id))
                .filter(
                    exists().where(
                        ChatPin.chat_id == Chat.id, ChatPin.user_id == user_id
                    )
                )
                .filter_by(archived=False)
                .order_by(Chat.updated_at.desc())
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_archived_chats_by_user_id(self, user_id: str) -> list[ChatModel]:
        with get_db() as db:
            all_chats = (
                db.query(Chat)
                .filter_by(user_id=user_id, archived=True)
                .order_by(Chat.updated_at.desc())
            )
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def get_chats_by_user_id_and_search_text(
        self,
        user_id: str,
        search_text: str,
        include_archived: bool = False,
        skip: int = 0,
        limit: int = 60,
        organization_id: Optional[str] = None,
    ) -> list[ChatModel]:
        """
        Filters chats based on a search query using Python, allowing pagination using skip and limit.
        """
        search_text = search_text.lower().strip()
        organization_id = organization_id or user_id

        if not search_text:
            return self.get_chat_list_by_user_id(
                user_id, include_archived, skip, limit, organization_id=organization_id
            )

        search_text_words = search_text.split(" ")

        # search_text might contain 'tag:tag_name' format so we need to extract the tag_name, split the search_text and remove the tags
        tag_ids = [
            word.replace("tag:", "").replace(" ", "_").lower()
            for word in search_text_words
            if word.startswith("tag:")
        ]

        search_text_words = [
            word for word in search_text_words if not word.startswith("tag:")
        ]

        search_text = " ".join(search_text_words)

        with get_db() as db:
            query = db.query(Chat).filter(_chat_visible_filter(user_id, organization_id))

            if not include_archived:
                query = query.filter(Chat.archived == False)

            query = query.order_by(Chat.updated_at.desc())

            # Check if the database dialect is either 'sqlite' or 'postgresql'
            dialect_name = db.bind.dialect.name
            if dialect_name == "sqlite":
                # SQLite case: using JSON1 extension for JSON searching
                query = query.filter(
                    (
                        Chat.title.ilike(
                            f"%{search_text}%"
                        )  # Case-insensitive search in title
                        | text(
                            """
                            EXISTS (
                                SELECT 1
                                FROM json_each(Chat.chat, '$.history.messages') AS message
                                WHERE LOWER(message.value->>'content') LIKE '%' || :search_text || '%'
                            )
                            """
                        )
                    ).params(search_text=search_text)
                )

                # Check if there are any tags to filter, it should have all the tags
                if "none" in tag_ids:
                    query = query.filter(
                        text(
                            """
                            NOT EXISTS (
                                SELECT 1
                                FROM json_each(Chat.meta, '$.tags') AS tag
                            )
                            """
                        )
                    )
                elif tag_ids:
                    query = query.filter(
                        and_(
                            *[
                                text(
                                    f"""
                                    EXISTS (
                                        SELECT 1
                                        FROM json_each(Chat.meta, '$.tags') AS tag
                                        WHERE tag.value = :tag_id_{tag_idx}
                                    )
                                    """
                                ).params(**{f"tag_id_{tag_idx}": tag_id})
                                for tag_idx, tag_id in enumerate(tag_ids)
                            ]
                        )
                    )

            elif dialect_name == "postgresql":
                # Migration a9b0c1d2e3f4 builds search_tsv (title and every
                # message) and chat_search_query. A search of tags alone has
                # no text to match.
                if search_text.strip():
                    tsv = literal_column("chat.search_tsv")
                    tsquery = func.chat_search_query(search_text)
                    # Best match first, scored as in find_visible_chats; the
                    # newest of equal matches first.
                    query = (
                        query.filter(tsv.op("@@")(tsquery))
                        .order_by(None)
                        .order_by(
                            func.ts_rank_cd(tsv, tsquery, 1).desc(),
                            Chat.updated_at.desc(),
                        )
                    )

                # Check if there are any tags to filter, it should have all the tags
                if "none" in tag_ids:
                    query = query.filter(
                        text(
                            """
                            NOT EXISTS (
                                SELECT 1
                                FROM json_array_elements_text(Chat.meta->'tags') AS tag
                            )
                            """
                        )
                    )
                elif tag_ids:
                    query = query.filter(
                        and_(
                            *[
                                text(
                                    f"""
                                    EXISTS (
                                        SELECT 1
                                        FROM json_array_elements_text(Chat.meta->'tags') AS tag
                                        WHERE tag = :tag_id_{tag_idx}
                                    )
                                    """
                                ).params(**{f"tag_id_{tag_idx}": tag_id})
                                for tag_idx, tag_id in enumerate(tag_ids)
                            ]
                        )
                    )
            else:
                raise NotImplementedError(
                    f"Unsupported dialect: {db.bind.dialect.name}"
                )

            # Perform pagination at the SQL level
            all_chats = query.offset(skip).limit(limit).all()

            log.info(f"The number of chats: {len(all_chats)}")

            # Validate and return chats
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def find_visible_chats(
        self,
        user_id: str,
        organization_id: str,
        search_text: str = "",
        since: Optional[int] = None,
        until: Optional[int] = None,
        limit: int = 10,
        exclude_id: Optional[str] = None,
    ) -> list[dict]:
        """Unarchived chats the user can see, each as
        {id, title, created_at, updated_at, score}.

        With text, the chats that match it as they do in
        get_chats_by_user_id_and_search_text, best match first. Without, the
        newest first. since and until (epoch seconds) keep the chats that were
        in use in that span: updated at or after since, created by until.
        """
        search_text = search_text.strip()
        in_span = []
        if since is not None:
            in_span.append(Chat.updated_at >= since)
        if until is not None:
            in_span.append(Chat.created_at <= until)

        with get_db() as db:
            indexed = db.bind.dialect.name == "postgresql"
            if indexed or not search_text:
                score = literal_column("0.0")
                query = db.query(Chat.id, Chat.title, Chat.created_at, Chat.updated_at)
                if search_text:
                    tsv = literal_column("chat.search_tsv")
                    tsquery = func.chat_search_query(search_text)
                    # 1: divide by the log of the chat's length, so a long
                    # chat does not win on size alone.
                    score = func.ts_rank_cd(tsv, tsquery, 1)
                    query = query.filter(tsv.op("@@")(tsquery)).order_by(score.desc())
                rows = (
                    query.add_columns(score.label("score"))
                    .filter(
                        _chat_visible_filter(user_id, organization_id),
                        Chat.archived == False,
                        Chat.id != (exclude_id or ""),
                        *in_span,
                    )
                    .order_by(Chat.updated_at.desc())
                    .limit(limit)
                    .all()
                )
                return [
                    {
                        "id": row.id,
                        "title": row.title,
                        "created_at": row.created_at,
                        "updated_at": row.updated_at,
                        "score": float(row.score),
                    }
                    for row in rows
                ]

        # shortcut: sqlite has no index, so only the 50 newest matches are
        # scored, by how often the text occurs. Postgres scores every match.
        needle = search_text.lower()
        ranked = []
        for chat in self.get_chats_by_user_id_and_search_text(
            user_id, needle, limit=50, organization_id=organization_id
        ):
            if (
                chat.id == exclude_id
                or (since is not None and chat.updated_at < since)
                or (until is not None and chat.created_at > until)
            ):
                continue
            messages = (chat.chat.get("history") or {}).get("messages") or {}
            body = " ".join(
                [chat.title or ""]
                + [str(m.get("content") or "") for m in messages.values()]
            ).lower()
            ranked.append(
                {
                    "id": chat.id,
                    "title": chat.title,
                    "created_at": chat.created_at,
                    "updated_at": chat.updated_at,
                    "score": float(body.count(needle)),
                }
            )
        ranked.sort(key=lambda chat: -chat["score"])
        return ranked[:limit]

    def get_chats_by_folder_id_and_user_id(
        self, folder_id: str, user_id: str
    ) -> list[ChatModel]:
        return self.get_chats_in_folders([folder_id], user_id, "private")

    def get_chats_in_folders(
        self, folder_ids: list[str], user_id: str, visibility: str
    ) -> list[ChatModel]:
        """The chats in the user's folders. ``visibility`` is the folders' kind:
        "private" folders hold the user's own chats, "shared" folders hold
        others' chats the user filed and can still read, each with folder_id
        set to the user's folder."""
        if not folder_ids:
            return []
        with get_db() as db:
            if visibility != "shared":
                query = db.query(Chat).filter(
                    Chat.folder_id.in_(folder_ids), Chat.user_id == user_id
                )
                query = query.filter_by(archived=False).order_by(Chat.updated_at.desc())
                return [ChatModel.model_validate(chat) for chat in query.all()]
            from open_webui.models.organizations import OrganizationMember

            rows = (
                db.query(Chat, ChatFolder.folder_id)
                .join(ChatFolder, ChatFolder.chat_id == Chat.id)
                .filter(
                    ChatFolder.user_id == user_id,
                    ChatFolder.folder_id.in_(folder_ids),
                    Chat.user_id != user_id,
                    Chat.archived == False,  # noqa: E712
                    or_(Chat.visibility == "organization", _shared_with(user_id)),
                    # The folder and its filings outlive the user's membership.
                    exists().where(
                        OrganizationMember.organization_id == Chat.organization_id,
                        OrganizationMember.user_id == user_id,
                    ),
                )
                .order_by(Chat.updated_at.desc())
                .all()
            )
            return [
                ChatModel.model_validate(chat).model_copy(update={"folder_id": folder_id})
                for chat, folder_id in rows
            ]

    def get_folder_placements(self, chat_id: str) -> dict[str, str]:
        """Who filed this chat, which they do not own, in which of their folders."""
        with get_db() as db:
            rows = db.query(ChatFolder.user_id, ChatFolder.folder_id).filter_by(
                chat_id=chat_id
            )
            return {user_id: folder_id for user_id, folder_id in rows.all()}

    def set_folder_placement(
        self, chat_id: str, user_id: str, folder_id: Optional[str]
    ) -> None:
        """File a chat someone else owns in one of the user's folders, or
        unfile it with folder_id None."""
        with get_db() as db:
            row = db.get(ChatFolder, (user_id, chat_id))
            if folder_id is None:
                if row is not None:
                    db.delete(row)
            elif row is None:
                db.add(
                    ChatFolder(
                        user_id=user_id,
                        chat_id=chat_id,
                        folder_id=folder_id,
                        created_at=int(time.time()),
                    )
                )
            else:
                row.folder_id = folder_id
            db.commit()

    def clear_folder_placements(self, folder_ids: list[str]) -> None:
        """Unfile every chat in these shared folders."""
        if not folder_ids:
            return
        with get_db() as db:
            db.query(ChatFolder).filter(ChatFolder.folder_id.in_(folder_ids)).delete(
                synchronize_session=False
            )
            db.commit()

    def clear_chat_folder_ids(self, folder_ids: list[str]) -> None:
        if not folder_ids:
            return
        with get_db() as db:
            db.query(Chat).filter(Chat.folder_id.in_(folder_ids)).update(
                {Chat.folder_id: None}, synchronize_session=False
            )
            db.commit()

    def get_chats_by_folder_ids_and_user_id(
        self, folder_ids: list[str], user_id: str
    ) -> list[ChatModel]:
        return self.get_chats_in_folders(folder_ids, user_id, "private")

    def update_chat_folder_id_by_id_and_user_id(
        self, id: str, user_id: str, folder_id: str
    ) -> Optional[ChatModel]:
        try:
            with self._locked_chat(id) as (db, chat):
                chat.folder_id = folder_id
                self._touch_visible(chat)
                db.commit()
                db.refresh(chat)
                result = ChatModel.model_validate(chat)
            self._schedule_visible_commit(id)
            return result
        except Exception:
            return None

    def get_chat_tags_by_id_and_user_id(self, id: str, user_id: str) -> list[TagModel]:
        with get_db() as db:
            chat = db.get(Chat, id)
            tags = chat.meta.get("tags", [])
            return [Tags.get_tag_by_name_and_user_id(tag, user_id) for tag in tags]

    def get_chat_list_by_user_id_and_tag_name(
        self, user_id: str, tag_name: str, skip: int = 0, limit: int = 50
    ) -> list[ChatModel]:
        with get_db() as db:
            query = db.query(Chat).filter_by(user_id=user_id)
            tag_id = tag_name.replace(" ", "_").lower()

            log.info(f"DB dialect name: {db.bind.dialect.name}")
            if db.bind.dialect.name == "sqlite":
                # SQLite JSON1 querying for tags within the meta JSON field
                query = query.filter(
                    text(
                        f"EXISTS (SELECT 1 FROM json_each(Chat.meta, '$.tags') WHERE json_each.value = :tag_id)"
                    )
                ).params(tag_id=tag_id)
            elif db.bind.dialect.name == "postgresql":
                # PostgreSQL JSON query for tags within the meta JSON field (for `json` type)
                query = query.filter(
                    text(
                        "EXISTS (SELECT 1 FROM json_array_elements_text(Chat.meta->'tags') elem WHERE elem = :tag_id)"
                    )
                ).params(tag_id=tag_id)
            else:
                raise NotImplementedError(
                    f"Unsupported dialect: {db.bind.dialect.name}"
                )

            all_chats = query.all()
            log.debug(f"all_chats: {all_chats}")
            return [ChatModel.model_validate(chat) for chat in all_chats]

    def add_chat_tag_by_id_and_user_id_and_tag_name(
        self, id: str, user_id: str, tag_name: str
    ) -> Optional[ChatModel]:
        tag = Tags.get_tag_by_name_and_user_id(tag_name, user_id)
        if tag is None:
            tag = Tags.insert_new_tag(tag_name, user_id)
        try:
            with self._locked_chat(id) as (db, chat):

                tag_id = tag.id
                if tag_id not in chat.meta.get("tags", []):
                    chat.meta = {
                        **chat.meta,
                        "tags": list(set(chat.meta.get("tags", []) + [tag_id])),
                    }

                db.commit()
                db.refresh(chat)
                return ChatModel.model_validate(chat)
        except Exception:
            return None

    def count_chats_by_tag_name_and_user_id(self, tag_name: str, user_id: str) -> int:
        with get_db() as db:  # Assuming `get_db()` returns a session object
            query = db.query(Chat).filter_by(user_id=user_id, archived=False)

            # Normalize the tag_name for consistency
            tag_id = tag_name.replace(" ", "_").lower()

            if db.bind.dialect.name == "sqlite":
                # SQLite JSON1 support for querying the tags inside the `meta` JSON field
                query = query.filter(
                    text(
                        f"EXISTS (SELECT 1 FROM json_each(Chat.meta, '$.tags') WHERE json_each.value = :tag_id)"
                    )
                ).params(tag_id=tag_id)

            elif db.bind.dialect.name == "postgresql":
                # PostgreSQL JSONB support for querying the tags inside the `meta` JSON field
                query = query.filter(
                    text(
                        "EXISTS (SELECT 1 FROM json_array_elements_text(Chat.meta->'tags') elem WHERE elem = :tag_id)"
                    )
                ).params(tag_id=tag_id)

            else:
                raise NotImplementedError(
                    f"Unsupported dialect: {db.bind.dialect.name}"
                )

            # Get the count of matching records
            count = query.count()

            # Debugging output for inspection
            log.info(f"Count of chats for tag '{tag_name}': {count}")

            return count

    def delete_tag_by_id_and_user_id_and_tag_name(
        self, id: str, user_id: str, tag_name: str
    ) -> bool:
        try:
            with self._locked_chat(id) as (db, chat):
                tags = chat.meta.get("tags", [])
                tag_id = tag_name.replace(" ", "_").lower()

                tags = [tag for tag in tags if tag != tag_id]
                chat.meta = {
                    **chat.meta,
                    "tags": list(set(tags)),
                }
                db.commit()
                return True
        except Exception:
            return False

    def delete_all_tags_by_id_and_user_id(self, id: str, user_id: str) -> bool:
        try:
            with self._locked_chat(id) as (db, chat):
                chat.meta = {
                    **chat.meta,
                    "tags": [],
                }
                db.commit()

                return True
        except Exception:
            return False

    def delete_chat_by_id(self, id: str) -> bool:
        try:
            with get_db() as db:
                db.query(Chat).filter_by(id=id).delete()
                db.commit()

                return True and self.delete_shared_chat_by_chat_id(id)
        except Exception:
            return False

    def delete_chat_by_id_and_user_id(self, id: str, user_id: str) -> bool:
        try:
            with get_db() as db:
                db.query(Chat).filter_by(id=id, user_id=user_id).delete()
                db.commit()

                return True and self.delete_shared_chat_by_chat_id(id)
        except Exception:
            return False

    def delete_chats_by_user_id(self, user_id: str) -> bool:
        try:
            with get_db() as db:
                self.delete_shared_chats_by_user_id(user_id)
                db.query(Chat).filter_by(
                    user_id=user_id, organization_id=user_id
                ).delete()
                db.query(Chat).filter_by(user_id=user_id, visibility="private").delete()
                db.commit()
                return True
        except Exception:
            return False

    def delete_chats_by_user_id_and_folder_id(
        self, user_id: str, folder_id: str
    ) -> bool:
        try:
            with get_db() as db:
                db.query(Chat).filter_by(user_id=user_id, folder_id=folder_id).delete()
                db.commit()

                return True
        except Exception:
            return False

    def delete_shared_chats_by_user_id(self, user_id: str) -> bool:
        try:
            with get_db() as db:
                chats_by_user = db.query(Chat).filter_by(user_id=user_id).all()
                shared_chat_ids = [f"shared-{chat.id}" for chat in chats_by_user]
                snapshot_ids = [
                    row.id
                    for row in db.query(Chat.id).filter(Chat.user_id.in_(shared_chat_ids))
                ]

                db.query(Chat).filter(Chat.user_id.in_(shared_chat_ids)).delete()
                db.commit()
        except Exception:
            return False
        _delete_snapshot_files(snapshot_ids)
        return True


Chats = ChatTable()
