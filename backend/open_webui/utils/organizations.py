from typing import Optional
import logging

from fastapi import Depends, Header, HTTPException, Request, status
from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS
from open_webui.constants import ERROR_MESSAGES
from open_webui.models.automations import AutomationModel
from open_webui.models.chats import ChatModel, Chats
from open_webui.models.organizations import (
    ORG_KIND_PERSONAL,
    ORG_KIND_PLATFORM,
    PLATFORM_ORG_ID,
    PLATFORM_ROLE_MANAGER,
    ROLE_RANK,
    VISIBILITY_ORGANIZATION,
    VISIBILITY_PRIVATE,
    Organizations,
)
from open_webui.models.users import UserModel
from open_webui.models.workspaces import Workspaces
from open_webui.utils.auth import get_verified_user

log = logging.getLogger(__name__)


def user_organization_ids(user_id: str) -> list[str]:
    return Organizations.user_organization_ids(user_id)


def is_member(organization_id: str, user_id: str) -> bool:
    return Organizations.get_member(organization_id, user_id) is not None


def org_role(organization_id: str, user_id: str) -> Optional[str]:
    member = Organizations.get_member(organization_id, user_id)
    return member.role if member else None


def is_at_least(organization_id: str, user_id: str, role: str) -> bool:
    member = Organizations.get_member(organization_id, user_id)
    if not member:
        return False
    return ROLE_RANK.get(member.role, 0) >= ROLE_RANK.get(role, 0)


def is_owner(organization_id: str, user_id: str) -> bool:
    return is_at_least(organization_id, user_id, "owner")


def is_org_admin(organization_id: str, user_id: str) -> bool:
    return is_at_least(organization_id, user_id, "admin")


def is_platform_admin(user_id: str) -> bool:
    return is_at_least(PLATFORM_ORG_ID, user_id, "admin")


def is_user_manager(user_id: str) -> bool:
    """Platform managers, admins, and owners: may manage users and organizations."""
    return is_at_least(PLATFORM_ORG_ID, user_id, PLATFORM_ROLE_MANAGER)


def manages_members(organization_id: str, user_id: str) -> bool:
    """Platform admins everywhere; managers everywhere but the platform organization."""
    if is_platform_admin(user_id):
        return True
    return organization_id != PLATFORM_ORG_ID and is_user_manager(user_id)


def admin_emails(organization_id: str, exclude: str = "") -> list[str]:
    """Addresses of the organization's owners and admins, and of the platform
    organization's managers, without ``exclude``."""
    skip = (exclude or "").strip().lower()
    out: list[str] = []
    for member in Organizations.get_members(organization_id):
        if (
            ROLE_RANK.get(member.role, 0) < ROLE_RANK["admin"]
            and member.role != PLATFORM_ROLE_MANAGER
        ):
            continue
        addr = (member.email or "").strip().lower()
        if addr and addr != skip and addr not in out:
            out.append(addr)
    return out


def effective_user_role(user: UserModel, organization_id: Optional[str] = None) -> str:
    """Admin is platform-org membership, and only in the platform context."""
    stored = getattr(user, "role", None) or "pending"
    if stored == "pending":
        return "pending"
    if stored == "admin" and not is_platform_admin(user.id):
        try:
            Organizations.ensure_platform()
            if not Organizations.get_member(PLATFORM_ORG_ID, user.id):
                Organizations.add_member(PLATFORM_ORG_ID, user.id, "admin")
        except Exception:
            log.exception("Failed to adopt legacy admin into platform org")
    org_id = (organization_id or "").strip() or user.id
    if org_id == PLATFORM_ORG_ID and is_platform_admin(user.id):
        return "admin"
    return "user"


def apply_effective_user_role(
    user: UserModel, request: Optional[Request] = None
) -> UserModel:
    org_id = None
    if request is not None:
        org_id = request.headers.get("X-Organization-Id")
    user.role = effective_user_role(user, org_id)
    return user


def require_platform_admin(
    user: UserModel, request: Optional[Request] = None, *, manager: bool = False
) -> None:
    """``manager`` also lets platform managers through."""
    allowed = is_user_manager(user.id) if manager else is_platform_admin(user.id)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    if request is None:
        return
    org_id = (request.headers.get("X-Organization-Id") or "").strip()
    if org_id and org_id != PLATFORM_ORG_ID:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )


def is_personal_org(organization_id: str) -> bool:
    org = Organizations.get_organization_by_id(organization_id)
    return bool(org and org.kind == ORG_KIND_PERSONAL)


def resolve_visibility(organization_id: str, visibility: Optional[str]) -> str:
    if is_personal_org(organization_id) or organization_id == "":
        return VISIBILITY_PRIVATE
    if visibility == VISIBILITY_ORGANIZATION:
        return VISIBILITY_ORGANIZATION
    return VISIBILITY_PRIVATE


def folder_chat_error(folder, chat, user_id: str) -> Optional[str]:
    """Why the user cannot file this chat in this folder, or None when they can.
    Folders are the user's own: their chats go in My chats folders ("private"),
    others' chats in Shared with me folders ("shared")."""
    if folder is None or chat is None:
        return "Folder not found"
    if getattr(folder, "user_id", None) != user_id:
        return "That folder belongs to another user."
    if getattr(folder, "organization_id", None) != getattr(chat, "organization_id", None):
        return "That folder belongs to a different organization."
    shared_folder = getattr(folder, "visibility", None) == "shared"
    if chat.user_id == user_id and shared_folder:
        return "Your own chats go in My chats folders."
    if chat.user_id != user_id and not shared_folder:
        return "Chats shared with you go in Shared with me folders."
    return None


def can_read_chat(user: UserModel, chat: Optional[ChatModel]) -> bool:
    if chat is None:
        return False
    if chat.user_id == user.id:
        return True
    if not is_member(chat.organization_id, user.id) and not (
        ENABLE_ADMIN_CHAT_ACCESS
        and getattr(user, "role", None) == "admin"
        and chat.visibility == VISIBILITY_ORGANIZATION
    ):
        return False
    if chat.visibility == VISIBILITY_ORGANIZATION:
        return True
    return Chats.is_shared_with(chat.id, user.id)


def can_write_chat(user: UserModel, chat: Optional[ChatModel]) -> bool:
    if chat is None:
        return False
    return chat.user_id == user.id


# For routes. Both load only the chat's owner, organization and visibility;
# the whole chat can be megabytes.
def require_chat_read(chat_id: str, user: UserModel):
    """The chat's access row, or 401 when the user cannot read the chat."""
    chat = Chats.get_chat_access_row(chat_id)
    if not can_read_chat(user, chat):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )
    return chat


def require_chat_files_read(chat_id: str, user: UserModel) -> None:
    """require_chat_read for a chat's files. A share link's frozen copy is
    readable by anyone who can open the link, as its messages are."""
    if Chats.is_live_share(chat_id):
        return
    chat = Chats.get_chat_access_row(chat_id)
    # A workspace's files are served under its own id, like a chat's.
    if chat is None and workspace_access(user, Workspaces.get_workspace_by_id(chat_id)):
        return
    if not can_read_chat(user, chat) or (
        chat.user_id == user.id and lost_chat_workspace(user, chat_id, write=False)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=ERROR_MESSAGES.NOT_FOUND
        )


def workspace_access(user: UserModel, workspace) -> Optional[str]:
    """What the user may do with a workspace: "owner" (rename and delete it),
    "manage" (share it), "write" (start chats and tasks in it, upload), "read"
    (open its files), or None. Each level includes the ones after it. It is
    shared with named members and with the organization."""
    if workspace is None:
        return None
    if workspace.user_id == user.id:
        return "owner"
    if not is_member(workspace.organization_id, user.id):
        return None
    levels = {
        workspace.organization_access,
        Workspaces.get_share_access(workspace.id, user.id),
    }
    return next((level for level in ("manage", "write", "read") if level in levels), None)


def delete_workspace_and_files(id: str) -> None:
    """Delete the workspace, move its files to the trash, archive its chats and
    turn off its tasks' scheduled runs."""
    from open_webui.utils.artifacts import _sandbox_dirnames, delete_sandbox
    from open_webui.utils.automation_scheduler import remove_automation_job

    for task_id in Workspaces.delete_workspace(id):
        remove_automation_job(task_id)
    # Its chats now resolve to their own, empty folders.
    _sandbox_dirnames.clear()
    try:
        delete_sandbox(id)
    except Exception:
        log.exception("Failed to delete the files of workspace %s", id)


def hand_over_workspaces(user_id: str, organization_id: Optional[str] = None) -> None:
    """Hand a departing member's workspaces on, and delete those with no one."""
    for id in Workspaces.hand_over(user_id, organization_id):
        delete_workspace_and_files(id)


def can_write_workspace(user: UserModel, workspace) -> bool:
    return workspace_access(user, workspace) in ("owner", "manage", "write")


def can_share_workspace(user: UserModel, workspace) -> bool:
    return workspace_access(user, workspace) in ("owner", "manage")


def lost_chat_workspace(user: UserModel, chat_id: str, write: bool = True) -> bool:
    """Whether the chat works in a workspace the user may no longer write to
    (read, with write=False): its owner stopped sharing it with them, lowered
    them to reading, or they left the organization."""
    workspace_id = Chats.get_workspace_id(chat_id)
    if not workspace_id:
        return False
    workspace = Workspaces.get_workspace_by_id(workspace_id)
    if write:
        return not can_write_workspace(user, workspace)
    return not workspace_access(user, workspace)


def require_chat_files_write(chat_id: str, user: UserModel) -> None:
    """401 unless the user owns the chat and can still write to its workspace,
    or can write to the workspace with this id."""
    chat = Chats.get_chat_access_row(chat_id)
    if chat is None and can_write_workspace(
        user, Workspaces.get_workspace_by_id(chat_id)
    ):
        return
    if not can_write_chat(user, chat) or lost_chat_workspace(user, chat_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )


def require_chat_write(chat_id: str, user: UserModel):
    """The chat's access row, or 401 when the user cannot change the chat."""
    chat = Chats.get_chat_access_row(chat_id)
    if not can_write_chat(user, chat):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    return chat


def can_read_org_resource(user: UserModel, resource) -> bool:
    if resource is None:
        return False
    if getattr(resource, "user_id", None) == user.id:
        return True
    organization_id = getattr(resource, "organization_id", None)
    visibility = getattr(resource, "visibility", VISIBILITY_PRIVATE)
    if visibility == VISIBILITY_ORGANIZATION and organization_id:
        return is_member(organization_id, user.id)
    return False


def can_write_org_resource(user: UserModel, resource) -> bool:
    if resource is None:
        return False
    if getattr(resource, "user_id", None) == user.id:
        return True
    organization_id = getattr(resource, "organization_id", None)
    visibility = getattr(resource, "visibility", VISIBILITY_PRIVATE)
    return bool(
        visibility == VISIBILITY_ORGANIZATION
        and organization_id
        and is_org_admin(organization_id, user.id)
    )


def can_manage_automation(
    user: UserModel, automation: Optional[AutomationModel]
) -> bool:
    if automation is None:
        return False
    if automation.user_id == user.id:
        return True
    return is_org_admin(automation.organization_id, user.id) and (
        automation.visibility == VISIBILITY_ORGANIZATION
    )


def can_view_automation(
    user: UserModel, automation: Optional[AutomationModel]
) -> bool:
    if automation is None:
        return False
    if can_manage_automation(user, automation):
        return True
    if automation.user_id == user.id:
        return True
    return (
        automation.visibility == VISIBILITY_ORGANIZATION
        and is_member(automation.organization_id, user.id)
    )


def get_active_organization_id(
    x_organization_id: Optional[str] = Header(None, alias="X-Organization-Id"),
    user: UserModel = Depends(get_verified_user),
) -> str:
    requested = (x_organization_id or "").strip()
    if not requested or requested == user.id:
        org = Organizations.ensure_personal(user.id)
        if not org.active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Organization is not active",
            )
        return org.id

    org, member = Organizations.get_organization_for_member(requested, user.id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    if not member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    if not org.active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Organization is not active",
        )
    return org.id


def chat_organization_id(chat, user: UserModel, active_organization_id: str) -> str:
    """Organization a saved chat's messages run in.

    A chat belongs to the organization it was created in, whichever one the
    browser has active. Keeps the active organization when there is no saved
    chat or the user is no longer a member of an active chat organization.
    """
    chat_org_id = getattr(chat, "organization_id", None)
    if not chat_org_id or chat_org_id == active_organization_id:
        return active_organization_id
    org, member = Organizations.get_organization_for_member(chat_org_id, user.id)
    if org and member and org.active:
        return chat_org_id
    return active_organization_id


def request_organization_id(request) -> Optional[str]:
    """Organization a chat request runs in.

    The chat route and automations put it in request.state.metadata. The
    X-Organization-Id header is the fallback for requests without it.
    """
    metadata = getattr(getattr(request, "state", None), "metadata", None)
    if isinstance(metadata, dict) and metadata.get("organization_id"):
        return metadata["organization_id"]
    headers = getattr(request, "headers", None)
    raw = headers.get("X-Organization-Id") if headers is not None else None
    if not isinstance(raw, str):
        return None
    return raw.strip() or None
