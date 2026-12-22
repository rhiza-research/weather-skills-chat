import asyncio
import json
import logging
import time
from typing import Optional


from open_webui.socket.main import get_event_emitter
from open_webui.models.chats import (
    ChatForm,
    ChatImportForm,
    ChatResponse,
    ChatWriteError,
    Chats,
    ChatTitleIdResponse,
    SHARE_LINK_DEFAULT_DAYS,
    SHARE_LINK_MAX_DAYS,
)
from open_webui.models.tags import TagModel, Tags
from open_webui.models.folders import Folders
from open_webui.models.organizations import Organizations
from open_webui.models.users import Users

from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS, ENABLE_ADMIN_EXPORT
from open_webui.constants import ERROR_MESSAGES
from open_webui.env import SRC_LOG_LEVELS, ENABLE_E2E_FIXTURES
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field


from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.access_control import has_permission
from open_webui.utils.organizations import (
    can_read_chat,
    can_write_chat,
    folder_chat_error,
    get_active_organization_id,
    is_member,
    is_personal_org,
    require_chat_files_read,
    require_chat_read,
    require_chat_write,
    resolve_visibility,
    user_organization_ids,
)

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MODELS"])

router = APIRouter()


def _owner_names(user_ids: list[str]) -> dict[str, str]:
    users = Users.get_users_by_user_ids([uid for uid in user_ids if uid])
    return {u.id: u.name for u in users}


def _attach_owner_names(items: list[ChatTitleIdResponse]) -> list[ChatTitleIdResponse]:
    names = _owner_names([item.user_id for item in items if item.user_id])
    for item in items:
        if item.user_id:
            item.owner_name = names.get(item.user_id) or "Unknown user"
    return items


def _require_readable_chat(chat_id: str, user):
    chat = Chats.get_chat_by_id(chat_id)
    if not can_read_chat(user, chat):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )
    return chat


def _require_writable_chat(chat_id: str, user):
    chat = Chats.get_chat_by_id(chat_id)
    if not can_write_chat(user, chat):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    return chat


############################
# GetChatList
############################


@router.get("/", response_model=list[ChatTitleIdResponse])
@router.get("/list", response_model=list[ChatTitleIdResponse])
def get_session_user_chat_list(
    user=Depends(get_verified_user),
    page: Optional[int] = None,
    organization_id: str = Depends(get_active_organization_id),
):
    if page is not None:
        limit = 60
        skip = (page - 1) * limit

        chats = Chats.get_chat_title_id_list_by_user_id(
            user.id, skip=skip, limit=limit, organization_id=organization_id
        )
    else:
        chats = Chats.get_chat_title_id_list_by_user_id(
            user.id, organization_id=organization_id
        )
    return _attach_owner_names(chats)


class E2EAgeForm(BaseModel):
    days_ago: int


def _require_e2e_fixtures():
    if not ENABLE_E2E_FIXTURES:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )


@router.post("/e2e/clear", response_model=bool)
async def e2e_clear_chats(user=Depends(get_verified_user)):
    _require_e2e_fixtures()
    return await asyncio.to_thread(Chats.delete_chats_by_user_id, user.id)


@router.post("/{id}/e2e/age", response_model=Optional[ChatResponse])
async def e2e_age_chat(id: str, form_data: E2EAgeForm, user=Depends(get_verified_user)):
    _require_e2e_fixtures()
    await asyncio.to_thread(require_chat_write, id, user)
    if form_data.days_ago < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )
    unix = int(time.time()) - form_data.days_ago * 24 * 3600
    updated = await asyncio.to_thread(Chats.set_chat_times, id, unix, unix)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )
    return ChatResponse(**updated.model_dump())


############################
# DeleteAllChats
############################


@router.delete("/", response_model=bool)
async def delete_all_user_chats(request: Request, user=Depends(get_verified_user)):

    if user.role == "user" and not has_permission(
        user.id, "chat.delete", request.app.state.config.USER_PERMISSIONS
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    result = await asyncio.to_thread(Chats.delete_chats_by_user_id, user.id)
    return result


############################
# GetUserChatList
############################


@router.get("/list/user/{user_id}", response_model=list[ChatTitleIdResponse])
async def get_user_chat_list_by_user_id(
    user_id: str,
    user=Depends(get_admin_user),
    skip: int = 0,
    limit: int = 50,
):
    if not ENABLE_ADMIN_CHAT_ACCESS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    chats = Chats.get_chat_list_by_user_id(
        user_id, include_archived=True, skip=skip, limit=limit
    )
    return [
        chat
        for chat in chats
        if getattr(chat, "visibility", None) == "organization"
    ]


############################
# CreateNewChat
############################


def _workspace_chat_note(form_data: ChatForm, user) -> str:
    """The note a chat starts with in its workspace, or 403 unless the user can
    work in that workspace and it is in the chat's organization."""
    from open_webui.models.workspaces import Workspaces
    from open_webui.utils.artifacts import workspace_note
    from open_webui.utils.organizations import can_write_workspace

    workspace = Workspaces.get_workspace_by_id(form_data.workspace_id)
    if not can_write_workspace(user, workspace) or (
        workspace.organization_id != form_data.organization_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    try:
        return workspace_note(workspace.id, workspace.name)
    except Exception:
        log.exception("Failed to list workspace %s for the new chat's note", workspace.id)
        return f'This chat works in the persistent workspace "{workspace.name}".'


@router.post("/new", response_model=Optional[ChatResponse])
async def create_new_chat(
    form_data: ChatForm,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    try:
        if not form_data.organization_id:
            form_data.organization_id = organization_id
        if form_data.organization_id and not is_member(
            form_data.organization_id, user.id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
            )
        form_data.visibility = resolve_visibility(
            form_data.organization_id, form_data.visibility
        )
        if form_data.workspace_id:
            form_data.chat["chatNotes"] = [
                await asyncio.to_thread(_workspace_chat_note, form_data, user)
            ]
        chat = await asyncio.to_thread(
            Chats.insert_new_chat, user.id, form_data, workspace_id=form_data.workspace_id
        )
        return ChatResponse(**chat.model_dump())
    except HTTPException:
        raise
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# ImportChat
############################


@router.post("/import", response_model=Optional[ChatResponse])
async def import_chat(
    form_data: ChatImportForm,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    try:
        if not form_data.organization_id:
            form_data.organization_id = organization_id
        if not is_member(form_data.organization_id, user.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
            )
        form_data.visibility = resolve_visibility(
            form_data.organization_id, form_data.visibility
        )
        chat = await asyncio.to_thread(Chats.import_chat, user.id, form_data)
        if chat:
            tags = chat.meta.get("tags", [])
            for tag_id in tags:
                tag_id = tag_id.replace(" ", "_").lower()
                tag_name = " ".join([word.capitalize() for word in tag_id.split("_")])
                if (
                    tag_id != "none"
                    and Tags.get_tag_by_name_and_user_id(tag_name, user.id) is None
                ):
                    Tags.insert_new_tag(tag_name, user.id)

        return ChatResponse(**chat.model_dump())
    except HTTPException:
        raise
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# WelcomeChat
############################


class WelcomeChatForm(BaseModel):
    # The model the user's new chats start with, so a follow-up in the copy can send.
    models: list[str] = Field(default_factory=list, max_length=8)
    # The interface language, such as fr-CA, for a translated copy when there is one.
    language: str = Field(default="", max_length=35)


@router.post("/welcome", response_model=Optional[ChatResponse])
async def welcome_chat(
    form_data: WelcomeChatForm,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    """The user's copy of the welcome tour's example chat, made if they don't have one."""
    from open_webui.utils.welcome_chat import ensure_welcome_chat

    chat = await asyncio.to_thread(
        ensure_welcome_chat, user.id, organization_id, form_data.models, form_data.language
    )
    if chat is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )
    return ChatResponse(**chat.model_dump())


############################
# GetChats
############################


@router.get("/search", response_model=list[ChatTitleIdResponse])
async def search_user_chats(
    text: str,
    page: Optional[int] = None,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    if page is None:
        page = 1

    limit = 60
    skip = (page - 1) * limit

    chat_list = [
        ChatTitleIdResponse(**chat.model_dump())
        for chat in Chats.get_chats_by_user_id_and_search_text(
            user.id,
            text,
            skip=skip,
            limit=limit,
            organization_id=organization_id,
        )
    ]
    _attach_owner_names(chat_list)

    # Delete tag if no chat is found
    words = text.strip().split(" ")
    if page == 1 and len(words) == 1 and words[0].startswith("tag:"):
        tag_id = words[0].replace("tag:", "")
        if len(chat_list) == 0:
            if Tags.get_tag_by_name_and_user_id(tag_id, user.id):
                log.debug(f"deleting tag: {tag_id}")
                Tags.delete_tag_by_name_and_user_id(tag_id, user.id)

    return chat_list


############################
# Recent chats for the in-memory cache
############################


@router.get("/recent")
def get_recent_chats(
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    from types import SimpleNamespace

    refs = Chats.get_recent_workspace_chat_refs(
        user.id,
        organization_id,
        include_shared=not is_personal_org(organization_id),
    )
    rows = []
    for ref in refs:
        probe = SimpleNamespace(
            id=ref["id"],
            user_id=ref["user_id"],
            organization_id=ref["organization_id"],
            visibility=ref["visibility"],
        )
        if not can_read_chat(user, probe):
            continue
        rows.append(
            {
                "id": ref["id"],
                "updated_at": ref["updated_at"],
                "revision": ref["revision"],
            }
        )
    return rows


class HistoryPatchForm(BaseModel):
    upsert: dict = {}
    delete: list[str] = []
    expected_revision: Optional[int] = None


############################
# GetChatsByFolderId
############################


@router.get("/folder/{folder_id}", response_model=list[ChatResponse])
async def get_chats_by_folder_id(folder_id: str, user=Depends(get_verified_user)):
    folder = Folders.get_folder_by_id(folder_id)
    # Folders are personal.
    if folder is None or folder.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    folder_ids = [folder.id, *[child.id for child in Folders.descendant_folders(folder)]]

    return [
        ChatResponse(**chat.model_dump())
        for chat in Chats.get_chats_in_folders(folder_ids, user.id, folder.visibility)
    ]


############################
# GetPinnedChats
############################


@router.get("/pinned", response_model=list[ChatTitleIdResponse])
def get_user_pinned_chats(
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    return _attach_owner_names(
        [
            ChatTitleIdResponse(**chat.model_dump())
            for chat in Chats.get_pinned_chats_by_user_id(user.id, organization_id)
        ]
    )


############################
# GetChats
############################


@router.get("/all", response_model=list[ChatResponse])
async def get_user_chats(user=Depends(get_verified_user)):
    return [
        ChatResponse(**chat.model_dump())
        for chat in Chats.get_chats_by_user_id(user.id)
    ]


############################
# GetArchivedChats
############################


@router.get("/all/archived", response_model=list[ChatResponse])
async def get_user_archived_chats(user=Depends(get_verified_user)):
    return [
        ChatResponse(**chat.model_dump())
        for chat in Chats.get_archived_chats_by_user_id(user.id)
    ]


############################
# GetAllTags
############################


@router.get("/all/tags", response_model=list[TagModel])
def get_all_user_tags(user=Depends(get_verified_user)):
    try:
        tags = Tags.get_tags_by_user_id(user.id)
        return tags
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# GetAllChatsInDB
############################


@router.get("/all/db", response_model=list[ChatResponse])
async def get_all_user_chats_in_db(user=Depends(get_admin_user)):
    if not ENABLE_ADMIN_EXPORT:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    return [ChatResponse(**chat.model_dump()) for chat in Chats.get_chats()]


############################
# GetArchivedChats
############################


@router.get("/archived", response_model=list[ChatTitleIdResponse])
async def get_archived_session_user_chat_list(
    user=Depends(get_verified_user),
    skip: int = 0,
    limit: int = 50,
    organization_id: str = Depends(get_active_organization_id),
):
    return Chats.get_archived_chat_list_by_user_id(
        user.id, organization_id, skip, limit
    )


############################
# ArchiveAllChats
############################


@router.post("/archive/all", response_model=bool)
async def archive_all_chats(
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    return await asyncio.to_thread(
        Chats.archive_all_chats_by_user_id, user.id, organization_id
    )


############################
# GetSharedChatById
############################


@router.get("/share/{share_id}", response_model=Optional[ChatResponse])
async def get_shared_chat_by_id(share_id: str, user=Depends(get_verified_user)):
    if user.role == "pending":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )

    if user.role == "user" or (user.role == "admin" and not ENABLE_ADMIN_CHAT_ACCESS):
        chat = Chats.get_chat_by_share_id(share_id)
    elif user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS:
        chat = Chats.get_chat_by_id(share_id)

    if chat:
        return ChatResponse(**chat.model_dump())

    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


############################
# GetChatsByTags
############################


class TagForm(BaseModel):
    name: str


class TagFilterForm(TagForm):
    skip: Optional[int] = 0
    limit: Optional[int] = 50


@router.post("/tags", response_model=list[ChatTitleIdResponse])
async def get_user_chat_list_by_tag_name(
    form_data: TagFilterForm, user=Depends(get_verified_user)
):
    chats = Chats.get_chat_list_by_user_id_and_tag_name(
        user.id, form_data.name, form_data.skip, form_data.limit
    )
    if len(chats) == 0:
        Tags.delete_tag_by_name_and_user_id(form_data.name, user.id)

    return chats


############################
# GetChatById
############################


@router.get("/{id}", response_model=Optional[ChatResponse])
def get_chat_by_id(id: str, user=Depends(get_verified_user)):
    chat = _require_readable_chat(id, user)
    response = ChatResponse(
        **chat.model_dump(), pinned=Chats.is_chat_pinned(id, user.id)
    )
    if chat.user_id != user.id:
        # The owner's folders are theirs; a reader sees their own filing.
        response.folder_id = Chats.get_folder_placements(id).get(user.id)
    return response


############################
# UpdateChatById
############################


@router.post("/{id}", response_model=Optional[ChatResponse])
async def update_chat_by_id(
    id: str, form_data: ChatForm, user=Depends(get_verified_user)
):
    await asyncio.to_thread(require_chat_write, id, user)
    try:
        chat = await asyncio.to_thread(Chats.update_chat_fields, id, form_data.chat)
    except ChatWriteError as exc:
        raise HTTPException(
            status_code=(
                status.HTTP_409_CONFLICT
                if exc.busy
                else status.HTTP_500_INTERNAL_SERVER_ERROR
            ),
            detail=exc.message,
        ) from exc
    if chat is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The chat could not be saved. Please try again.",
        )
    return ChatResponse(**chat.model_dump())


@router.post("/{id}/history")
async def patch_chat_history(
    id: str, form_data: HistoryPatchForm, user=Depends(get_verified_user)
):
    chat = await asyncio.to_thread(require_chat_write, id, user)
    if chat is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    updated, state = Chats.apply_history_patch(
        id,
        form_data.upsert or {},
        form_data.delete or [],
        form_data.expected_revision,
    )
    if state == "conflict":
        from open_webui.utils.chat_realtime import chat_revision, schedule_chat_committed

        schedule_chat_committed(id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Another user has edited the chat. Please try again.",
                "revision": chat_revision(updated) if updated else 0,
            },
        )
    if state == "error":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The chat could not be saved. Please try again.",
        )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The chat could not be saved. Please try again.",
        )
    return ChatResponse(**updated.model_dump())


############################
# UpdateChatMessageById
############################
class MessageForm(BaseModel):
    content: str


@router.post("/{id}/messages/{message_id}", response_model=Optional[ChatResponse])
async def update_chat_message_by_id(
    id: str, message_id: str, form_data: MessageForm, user=Depends(get_verified_user)
):
    await asyncio.to_thread(require_chat_write, id, user)

    chat = await asyncio.to_thread(
        Chats.upsert_message_to_chat_by_id_and_message_id,
        id,
        message_id,
        {
            "content": form_data.content,
        },
    )

    event_emitter = get_event_emitter(
        {
            "user_id": user.id,
            "chat_id": id,
            "message_id": message_id,
        },
        False,
    )

    if event_emitter:
        await event_emitter(
            {
                "type": "chat:message",
                "data": {
                    "chat_id": id,
                    "message_id": message_id,
                    "content": form_data.content,
                },
            }
        )

    return ChatResponse(**chat.model_dump())


############################
# CompactChatAtMessage
############################


@router.post("/{id}/messages/{message_id}/compact")
async def compact_chat_at_message(
    request: Request,
    id: str,
    message_id: str,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    """Summarize the chat up to this reply; the model gets the summary from then on."""
    from open_webui.utils.chat_compaction import compact

    await asyncio.to_thread(require_chat_write, id, user)
    return await compact(
        request,
        user,
        id,
        message_id,
        notify={"user_id": user.id},
        organization_id=organization_id,
        check_reply=True,
    )


############################
# SendChatMessageEventById
############################
class EventForm(BaseModel):
    type: str
    data: dict


@router.post("/{id}/messages/{message_id}/event", response_model=Optional[bool])
async def send_chat_message_event_by_id(
    id: str, message_id: str, form_data: EventForm, user=Depends(get_verified_user)
):
    await asyncio.to_thread(require_chat_write, id, user)

    event_emitter = get_event_emitter(
        {
            "user_id": user.id,
            "chat_id": id,
            "message_id": message_id,
        }
    )

    try:
        if event_emitter:
            await event_emitter(form_data.model_dump())
        else:
            return False
        return True
    except:
        return False


############################
# DeleteChatById
############################


def _clear_chat_for_delete(id: str, user, user_permissions):
    """Check the delete is allowed, then drop the chat's tags, automation links
    and files, and return the chat. Reads the database and walks the files on
    JuiceFS: run in a thread.
    """
    if user.role != "admin" and not has_permission(
        user.id, "chat.delete", user_permissions
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )

    chat = _require_writable_chat(id, user)
    for tag in chat.meta.get("tags", []):
        if Chats.count_chats_by_tag_name_and_user_id(tag, user.id) == 1:
            Tags.delete_tag_by_name_and_user_id(tag, user.id)

    try:
        from open_webui.models.automations import AutomationRuns

        AutomationRuns.clear_chat_id(id)
    except Exception:
        pass

    try:
        from open_webui.utils.artifacts import delete_sandbox

        # A chat made into a workspace shares its id, and so its folder, with it.
        if not chat.workspace_id:
            delete_sandbox(id)
    except Exception:
        log.exception("Failed to delete chat artifacts")
    return chat


@router.delete("/{id}", response_model=bool)
async def delete_chat_by_id(request: Request, id: str, user=Depends(get_verified_user)):
    chat = await asyncio.to_thread(
        _clear_chat_for_delete, id, user, request.app.state.config.USER_PERMISSIONS
    )

    from open_webui.utils.chat_realtime import publish_chat_removed

    try:
        deleted = (
            await asyncio.to_thread(Chats.delete_chat_by_id, id)
            if user.role == "admin"
            else await asyncio.to_thread(
                Chats.delete_chat_by_id_and_user_id, id, user.id
            )
        )
    except Exception:
        log.exception("Failed to delete chat")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The chat could not be deleted. Please try again.",
        )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The chat could not be deleted. Please try again.",
        )
    await publish_chat_removed(chat)
    return deleted


############################
# GetPinnedStatusById
############################


@router.get("/{id}/pinned", response_model=Optional[bool])
def get_pinned_status_by_id(id: str, user=Depends(get_verified_user)):
    _require_readable_chat(id, user)
    return Chats.is_chat_pinned(id, user.id)


############################
# PinChatById
############################


@router.post("/{id}/pin", response_model=Optional[ChatResponse])
async def pin_chat_by_id(id: str, user=Depends(get_verified_user)):
    """Pin or unpin the chat in this user's sidebar only. Reading it is enough."""
    from open_webui.utils.chat_realtime import emit_chat_list_to_user

    chat = await asyncio.to_thread(_require_readable_chat, id, user)
    pinned = not await asyncio.to_thread(Chats.is_chat_pinned, id, user.id)
    await asyncio.to_thread(Chats.set_chat_pinned, id, user.id, pinned)
    await emit_chat_list_to_user(user.id, chat, pinned=pinned)
    return ChatResponse(**chat.model_dump(), pinned=pinned)


############################
# CloneChat
############################


class CloneForm(BaseModel):
    title: Optional[str] = None
    # Another organization of the user's to clone into; defaults to the chat's own.
    organization_id: Optional[str] = None


@router.post("/{id}/clone", response_model=Optional[ChatResponse])
async def clone_chat_by_id(
    form_data: CloneForm, id: str, user=Depends(get_verified_user)
):
    chat = await asyncio.to_thread(_require_readable_chat, id, user)
    target_org = form_data.organization_id or chat.organization_id
    if target_org != chat.organization_id and (
        chat.user_id != user.id
        or target_org not in await asyncio.to_thread(user_organization_ids, user.id)
    ):
        # Only the owner may take a chat out of its organization, and only into one they belong to.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    updated_chat = {
        **chat.chat,
        "originalChatId": chat.id,
        "branchPointMessageId": chat.chat["history"]["currentId"],
        "title": form_data.title if form_data.title else f"Clone of {chat.title}",
    }
    if getattr(chat, "workspace_id", None):
        # The clone is not attached: its files are a copy of the workspace's.
        updated_chat["chatNotes"] = [
            *(chat.chat.get("chatNotes") or []),
            "This chat is a clone. It has its own copy of the workspace's files, "
            "and changes here do not reach the workspace.",
        ]

    source_id = chat.id
    chat = await asyncio.to_thread(
        Chats.insert_new_chat,
        user.id,
        ChatForm(
            **{
                "chat": updated_chat,
                "organization_id": target_org,
                "visibility": "private",
            }
        ),
    )
    await _copy_artifacts_in_background(source_id, chat.id)
    return ChatResponse(**chat.model_dump())


# Copies running in the background; a reference keeps each task alive.
_artifact_copies: set[asyncio.Task] = set()


async def _copy_artifacts_in_background(source_id: str, chat_id: str) -> None:
    """Start copying a chat's files into a new chat and return at once.

    Until the copy is done, ``GET /{id}/artifacts/copy`` reports "copying"
    and the new chat does not send.
    """
    from open_webui.utils.artifacts import copy_sandbox, mark_copy_started

    # Written before returning, so the new chat never looks done too early.
    await asyncio.to_thread(mark_copy_started, chat_id)
    task = asyncio.create_task(asyncio.to_thread(copy_sandbox, source_id, chat_id))
    _artifact_copies.add(task)
    task.add_done_callback(_artifact_copy_done)


def _artifact_copy_done(task: asyncio.Task) -> None:
    _artifact_copies.discard(task)
    if not task.cancelled():
        # copy_sandbox logged any failure and left a "failed" marker.
        task.exception()


############################
# NewChatWithArtifacts
############################


@router.post("/{id}/new-with-artifacts", response_model=Optional[ChatResponse])
async def new_chat_with_artifacts(id: str, user=Depends(get_verified_user)):
    """Start an empty chat that gets a copy of this chat's files.

    Like a clone, the chat is returned at once and its files are copied in
    the background. The model is told what the files are on every turn of the
    new chat (a ``chatNotes`` entry), so it does not have to rediscover them.
    """
    from open_webui.utils.artifacts import artifact_carryover_note

    source = await asyncio.to_thread(_require_readable_chat, id, user)
    try:
        note = await asyncio.to_thread(artifact_carryover_note, source.id, source.title)
    except Exception:
        log.exception("Failed to list artifacts for the new chat's note")
        note = f'This chat has been started from the chat "{source.title}".'
    chat = await asyncio.to_thread(
        Chats.insert_new_chat,
        user.id,
        ChatForm(
            chat={
                "title": "New Chat",
                "models": source.chat.get("models", []),
                "params": source.chat.get("params", {}),
                "history": {"messages": {}, "currentId": None},
                "messages": [],
                "tags": [],
                "timestamp": int(time.time() * 1000),
                "chatNotes": [note],
            },
            organization_id=source.organization_id,
            visibility="private",
        ),
    )
    if chat is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The chat could not be created. Please try again.",
        )
    await _copy_artifacts_in_background(source.id, chat.id)
    return ChatResponse(**chat.model_dump())


############################
# CloneSharedChatById
############################


@router.post("/{id}/clone/shared", response_model=Optional[ChatResponse])
async def clone_shared_chat_by_id(
    id: str,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):

    if user.role == "admin":
        chat = await asyncio.to_thread(Chats.get_chat_by_id, id)
    else:
        chat = await asyncio.to_thread(Chats.get_chat_by_share_id, id)

    if chat:
        updated_chat = {
            **chat.chat,
            "originalChatId": chat.id,
            "branchPointMessageId": chat.chat["history"]["currentId"],
            "title": f"Clone of {chat.title}",
        }

        source_id = chat.id
        chat = await asyncio.to_thread(
            Chats.insert_new_chat,
            user.id,
            ChatForm(
                chat=updated_chat,
                organization_id=organization_id,
                visibility="private",
            ),
        )
        await _copy_artifacts_in_background(source_id, chat.id)
        return ChatResponse(**chat.model_dump())
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# ArchiveChat
############################


@router.post("/{id}/archive", response_model=Optional[ChatResponse])
async def archive_chat_by_id(id: str, user=Depends(get_verified_user)):
    chat = await asyncio.to_thread(require_chat_write, id, user)
    if chat:
        chat = await asyncio.to_thread(Chats.toggle_chat_archive_by_id, id)

        # Delete tags if chat is archived
        if chat.archived:
            for tag_id in chat.meta.get("tags", []):
                if Chats.count_chats_by_tag_name_and_user_id(tag_id, user.id) == 0:
                    log.debug(f"deleting tag: {tag_id}")
                    Tags.delete_tag_by_name_and_user_id(tag_id, user.id)
        else:
            for tag_id in chat.meta.get("tags", []):
                tag = Tags.get_tag_by_name_and_user_id(tag_id, user.id)
                if tag is None:
                    log.debug(f"inserting tag: {tag_id}")
                    tag = Tags.insert_new_tag(tag_id, user.id)

        return ChatResponse(**chat.model_dump())
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# ShareChatById
############################


class ShareChatForm(BaseModel):
    expires_in_days: int = Field(SHARE_LINK_DEFAULT_DAYS, ge=1, le=SHARE_LINK_MAX_DAYS)


@router.post("/{id}/share", response_model=Optional[ChatResponse])
async def share_chat_by_id(
    id: str,
    form_data: Optional[ShareChatForm] = None,
    user=Depends(get_verified_user),
):
    chat = _require_writable_chat(id, user)
    # A share link copies the chat's files, as sharing the chat shows them.
    await asyncio.to_thread(require_chat_files_read, id, user)
    if chat:
        days = (form_data or ShareChatForm()).expires_in_days
        shared_chat = await asyncio.to_thread(
            Chats.insert_shared_chat_by_chat_id,
            chat.id,
            int(time.time()) + days * 86400,
        )
        if not shared_chat:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=ERROR_MESSAGES.DEFAULT(),
            )
        return ChatResponse(**shared_chat.model_dump())

    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )


class ShareLinkResponse(BaseModel):
    id: str
    created_at: int
    expires_at: Optional[int] = None


class ChatSharingForm(BaseModel):
    visibility: Optional[str] = None
    user_ids: Optional[list[str]] = None


class ChatSharingMember(BaseModel):
    user_id: str
    name: Optional[str] = None
    email: Optional[str] = None
    profile_image_url: Optional[str] = None


class ChatSharingResponse(BaseModel):
    organization_name: str
    organization_logo: Optional[str] = None
    # A personal organization has nobody to share with; only links work there.
    personal: bool
    visibility: str
    user_ids: list[str]
    # The people it can be shared with: the organization's other members.
    members: list[ChatSharingMember]
    links: list[ShareLinkResponse]
    # Whoever can read a chat in a workspace can read the workspace's files.
    in_workspace: bool = False


def _chat_sharing(id: str) -> dict:
    chat = Chats.get_chat_access_row(id)
    org = Organizations.get_organization_by_id(chat.organization_id)
    members = Organizations.get_members(chat.organization_id)
    # An owner removed from the organization keeps the chat and its links, but
    # no longer sees its members: links only, as in a personal organization.
    links_only = is_personal_org(chat.organization_id) or all(
        m.user_id != chat.user_id for m in members
    )
    return {
        "organization_name": org.name if org else "",
        "organization_logo": org.logo if org else None,
        "personal": links_only,
        "visibility": chat.visibility,
        "user_ids": Chats.get_shared_user_ids(id),
        "members": (
            []
            if links_only
            else [m.model_dump() for m in members if m.user_id != chat.user_id]
        ),
        "links": Chats.get_live_shares_by_chat_id(id),
        "in_workspace": bool(Chats.get_workspace_id(id)),
    }


@router.get("/{id}/sharing", response_model=ChatSharingResponse)
async def get_chat_sharing_by_id(id: str, user=Depends(get_verified_user)):
    await asyncio.to_thread(require_chat_write, id, user)
    return await asyncio.to_thread(_chat_sharing, id)


def _share_with_users(chat, user_ids: list[str]) -> list[str]:
    """Share the chat with these members of its organization. Returns the
    people it is no longer shared with."""
    members = {m.user_id for m in Organizations.get_members(chat.organization_id)}
    user_ids = [uid for uid in dict.fromkeys(user_ids) if uid != chat.user_id]
    if not members.issuperset(user_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A chat can only be shared with members of its organization",
        )
    return Chats.set_shared_user_ids(chat.id, user_ids)


@router.post("/{id}/sharing", response_model=ChatSharingResponse)
async def update_chat_sharing_by_id(
    id: str, form_data: ChatSharingForm, user=Depends(get_verified_user)
):
    """Who in the chat's organization can read it: named people, everyone, or
    both. Share links are made and deleted one at a time, by their own routes."""
    chat = await asyncio.to_thread(require_chat_write, id, user)
    await asyncio.to_thread(require_chat_files_read, id, user)
    if is_personal_org(chat.organization_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot share chats in the personal organization",
        )
    # Someone removed from the organization no longer shares into it.
    if not await asyncio.to_thread(is_member, chat.organization_id, user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    if form_data.user_ids is not None:
        from open_webui.utils.chat_realtime import publish_chat_shared

        unshared = await asyncio.to_thread(_share_with_users, chat, form_data.user_ids)
        await publish_chat_shared(id, unshared)
    if form_data.visibility is not None:
        visibility = resolve_visibility(chat.organization_id, form_data.visibility)
        if not await asyncio.to_thread(Chats.update_chat_visibility, id, visibility):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT()
            )
    return await asyncio.to_thread(_chat_sharing, id)


@router.delete("/{id}/shares/{share_id}", response_model=bool)
async def delete_share_link_by_id(
    id: str, share_id: str, user=Depends(get_verified_user)
):
    await asyncio.to_thread(require_chat_write, id, user)
    return await asyncio.to_thread(Chats.delete_shared_chat_by_chat_id, id, share_id)


############################
# DeletedSharedChatById
############################


@router.delete("/{id}/share", response_model=Optional[bool])
async def delete_shared_chat_by_id(id: str, user=Depends(get_verified_user)):
    chat = _require_writable_chat(id, user)
    if chat:
        # Removes every link to the chat, not only the newest one.
        result = await asyncio.to_thread(Chats.delete_shared_chat_by_chat_id, id)
        update_result = await asyncio.to_thread(
            Chats.update_chat_share_id_by_id, id, None
        )

        return result and update_result != None
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )


############################
# UpdateChatFolderIdById
############################


class ChatFolderIdForm(BaseModel):
    folder_id: Optional[str] = None


@router.post("/{id}/folder", response_model=Optional[ChatResponse])
async def update_chat_folder_id_by_id(
    id: str, form_data: ChatFolderIdForm, user=Depends(get_verified_user)
):
    """File the chat in one of the user's folders, or unfile it. Anyone who can
    read a chat can file it; only the owner's filing changes the chat."""
    chat = await asyncio.to_thread(require_chat_read, id, user)
    if form_data.folder_id:
        folder = await asyncio.to_thread(Folders.get_folder_by_id, form_data.folder_id)
        if folder is None or folder.user_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=ERROR_MESSAGES.NOT_FOUND,
            )
        error = folder_chat_error(folder, chat, user.id)
        if error:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error)
    if chat.user_id == user.id:
        chat = await asyncio.to_thread(
            Chats.update_chat_folder_id_by_id_and_user_id,
            id,
            user.id,
            form_data.folder_id,
        )
        return ChatResponse(**chat.model_dump())

    from open_webui.utils.chat_realtime import emit_chat_list_to_user

    await asyncio.to_thread(
        Chats.set_folder_placement, id, user.id, form_data.folder_id
    )
    item = await asyncio.to_thread(Chats.get_chat_list_item, id)
    await emit_chat_list_to_user(user.id, item)
    # The reader's filing; the transcript is left out.
    return ChatResponse(**item.model_copy(update={"folder_id": form_data.folder_id}).model_dump())


############################
# GetChatTagsById
############################


@router.get("/{id}/tags", response_model=list[TagModel])
def get_chat_tags_by_id(id: str, user=Depends(get_verified_user)):
    chat = _require_readable_chat(id, user)
    if chat:
        tags = chat.meta.get("tags", [])
        return Tags.get_tags_by_ids_and_user_id(tags, user.id)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


############################
# AddChatTagById
############################


@router.post("/{id}/tags", response_model=list[TagModel])
async def add_tag_by_id_and_tag_name(
    id: str, form_data: TagForm, user=Depends(get_verified_user)
):
    chat = _require_writable_chat(id, user)
    if chat:
        tags = chat.meta.get("tags", [])
        tag_id = form_data.name.replace(" ", "_").lower()

        if tag_id == "none":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Tag name cannot be 'None'"),
            )

        if tag_id not in tags:
            await asyncio.to_thread(
                Chats.add_chat_tag_by_id_and_user_id_and_tag_name,
                id,
                user.id,
                form_data.name,
            )

        chat = Chats.get_chat_by_id(id)
        tags = chat.meta.get("tags", [])
        return Tags.get_tags_by_ids_and_user_id(tags, user.id)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.DEFAULT()
        )


############################
# DeleteChatTagById
############################


@router.delete("/{id}/tags", response_model=list[TagModel])
async def delete_tag_by_id_and_tag_name(
    id: str, form_data: TagForm, user=Depends(get_verified_user)
):
    chat = _require_writable_chat(id, user)
    if chat:
        await asyncio.to_thread(
            Chats.delete_tag_by_id_and_user_id_and_tag_name, id, user.id, form_data.name
        )

        if Chats.count_chats_by_tag_name_and_user_id(form_data.name, user.id) == 0:
            Tags.delete_tag_by_name_and_user_id(form_data.name, user.id)

        chat = Chats.get_chat_by_id(id)
        tags = chat.meta.get("tags", [])
        return Tags.get_tags_by_ids_and_user_id(tags, user.id)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


############################
# DeleteAllTagsById
############################


@router.delete("/{id}/tags/all", response_model=Optional[bool])
async def delete_all_tags_by_id(id: str, user=Depends(get_verified_user)):
    chat = _require_writable_chat(id, user)
    if chat:
        await asyncio.to_thread(Chats.delete_all_tags_by_id_and_user_id, id, user.id)

        for tag in chat.meta.get("tags", []):
            if Chats.count_chats_by_tag_name_and_user_id(tag, user.id) == 0:
                Tags.delete_tag_by_name_and_user_id(tag, user.id)

        return True
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )
