import logging
import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status

from open_webui.constants import ERROR_MESSAGES
from open_webui.env import SRC_LOG_LEVELS
from open_webui.models.organizations import Organizations
from open_webui.models.users import Users
from open_webui.models.workspaces import (
    WorkspaceForm,
    WorkspaceModel,
    Workspaces,
    WorkspaceUpdateForm,
    workspace_address,
)
from open_webui.utils.auth import get_verified_user
from pydantic import BaseModel

from open_webui.utils.organizations import (
    delete_workspace_and_files,
    get_active_organization_id,
    is_member,
    can_share_workspace,
    is_personal_org,
    workspace_access,
)

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

router = APIRouter()

NAME_MAX = 100


class WorkspaceListItem(WorkspaceModel):
    owner_name: Optional[str] = None
    chats: int = 0
    tasks: int = 0
    # What the viewer may do: "owner", "manage", "write" or "read" (see workspace_access).
    access: str = "read"
    # How many people it is shared with by name. Only those who can share it are told.
    people: int = 0
    # Its files are served at /api/v1/workspaces/<address>/artifacts.
    address: str = ""


_FILES_PATH = re.compile(r"/api/v1/workspaces/([^/]+)(/artifacts(?:/.*)?)")


def chat_files_path(path: str) -> Optional[str]:
    """The chat file route that serves /api/v1/workspaces/<address>/artifacts...,
    or None for any other path. The chat file routes take a workspace's id in
    place of a chat's. An address that names no workspace is passed on as it
    is, so it is refused the way a workspace the caller cannot read is."""
    match = _FILES_PATH.fullmatch(path)
    if not match:
        return None
    address, rest = match.groups()
    return f"/api/v1/chats/{Workspaces.get_id_by_address(address) or address}{rest}"


def _name(value: Optional[str]) -> str:
    name = (value or "").strip()
    if not name or len(name) > NAME_MAX:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A workspace needs a name of at most {NAME_MAX} characters.",
        )
    return name


def _item(workspace: WorkspaceModel, user) -> WorkspaceListItem:
    owner = Users.get_user_by_id(workspace.user_id)
    access = workspace_access(user, workspace)
    return WorkspaceListItem(
        **workspace.model_dump(),
        owner_name=owner.name if owner else None,
        **Workspaces.attached_counts(workspace.id),
        access=access,
        people=(
            len(Workspaces.get_shared_access(workspace.id))
            if access in ("owner", "manage")
            else 0
        ),
        address=workspace_address(workspace),
    )


def _readable(id: str, user) -> WorkspaceModel:
    """The workspace, or 404 unless the user can at least read it."""
    workspace = Workspaces.get_workspace_by_id(id)
    if not workspace_access(user, workspace):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    return workspace


def _owned(id: str, user) -> WorkspaceModel:
    """The workspace, for its owner: the one who renames and deletes it."""
    workspace = _readable(id, user)
    if workspace.user_id != user.id:
        raise _forbidden()
    return workspace


def _shareable(id: str, user) -> WorkspaceModel:
    """The workspace, for its owner and the people who manage it."""
    workspace = _readable(id, user)
    if not can_share_workspace(user, workspace):
        raise _forbidden()
    return workspace


def _forbidden():
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.ACCESS_PROHIBITED
    )


@router.get("/", response_model=list[WorkspaceListItem])
def list_workspaces(
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    return [
        _item(w, user)
        for w in Workspaces.get_workspaces_for_user(user.id, organization_id)
    ]


@router.post("/", response_model=WorkspaceListItem)
def create_workspace(
    form_data: WorkspaceForm,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    from open_webui.utils.artifacts import chat_sandbox

    """A workspace for any member. Only they can use it until they share it."""
    organization_id = form_data.organization_id or organization_id
    if not is_member(organization_id, user.id):
        raise _forbidden()
    workspace = Workspaces.insert_new_workspace(
        user.id, _name(form_data.name), organization_id
    )
    chat_sandbox(workspace.id)
    return _item(workspace, user)


@router.post("/chat/{chat_id}", response_model=WorkspaceListItem)
def create_workspace_from_chat(
    chat_id: str, form_data: WorkspaceUpdateForm, user=Depends(get_verified_user)
):
    """Make the files of a chat not in a workspace into one, named and owned by
    the chat's owner. It takes the chat's id, so its folder is the one the files
    are already in and no copy is made."""
    from open_webui.models.chats import Chats
    from open_webui.utils.artifacts import chat_sandbox

    chat = Chats.get_chat_by_id(chat_id)
    if (
        not chat
        or chat.user_id != user.id
        or chat.workspace_id
        or not is_member(chat.organization_id, user.id)
    ):
        raise _forbidden()
    workspace = Workspaces.insert_new_workspace(
        user.id, _name(form_data.name), chat.organization_id, id=chat.id
    )
    chat_sandbox(workspace.id)
    Chats.set_workspace_id(chat.id, workspace.id)
    return _item(workspace, user)


@router.get("/{id}", response_model=WorkspaceListItem)
def get_workspace(id: str, user=Depends(get_verified_user)):
    return _item(_readable(id, user), user)


@router.post("/{id}/update", response_model=WorkspaceListItem)
def update_workspace(
    id: str, form_data: WorkspaceUpdateForm, user=Depends(get_verified_user)
):
    _owned(id, user)
    return _item(Workspaces.update_workspace(id, {"name": _name(form_data.name)}), user)


Access = Literal["read", "write", "manage"]


class WorkspaceSharingForm(BaseModel):
    # What everyone in the organization may do; "none" stops sharing with them.
    organization_access: Optional[Literal["none", "read", "write", "manage"]] = None
    # Exactly the people it is shared with by name, and what each may do.
    user_access: Optional[dict[str, Access]] = None


class WorkspaceSharingMember(BaseModel):
    user_id: str
    name: Optional[str] = None
    email: Optional[str] = None
    profile_image_url: Optional[str] = None


class WorkspaceSharingResponse(BaseModel):
    organization_name: str
    organization_logo: Optional[str] = None
    # A personal organization has nobody to share with.
    personal: bool
    organization_access: Optional[str] = None
    user_access: dict[str, str]
    # The people it can be shared with: the organization's other members.
    members: list[WorkspaceSharingMember]


def _sharing(workspace: WorkspaceModel) -> dict:
    org = Organizations.get_organization_by_id(workspace.organization_id)
    return {
        "organization_name": org.name if org else "",
        "organization_logo": org.logo if org else None,
        "personal": is_personal_org(workspace.organization_id),
        "organization_access": workspace.organization_access,
        "user_access": Workspaces.get_shared_access(workspace.id),
        "members": [
            m.model_dump()
            for m in Organizations.get_members(workspace.organization_id)
            if m.user_id != workspace.user_id
        ],
    }


@router.get("/{id}/sharing", response_model=WorkspaceSharingResponse)
def get_workspace_sharing(id: str, user=Depends(get_verified_user)):
    return _sharing(_shareable(id, user))


@router.post("/{id}/sharing", response_model=WorkspaceSharingResponse)
def update_workspace_sharing(
    id: str, form_data: WorkspaceSharingForm, user=Depends(get_verified_user)
):
    """Who in the workspace's organization can read it, write to it or manage
    its sharing: named people, everyone, or both. Someone given both gets the
    higher of the two."""
    workspace = _shareable(id, user)
    if is_personal_org(workspace.organization_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot share workspaces in the personal organization",
        )
    if form_data.user_access is not None:
        members = {m.user_id for m in Organizations.get_members(workspace.organization_id)}
        user_access = {
            uid: level
            for uid, level in form_data.user_access.items()
            if uid != workspace.user_id
        }
        if not members.issuperset(user_access):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A workspace can only be shared with members of its organization",
            )
        Workspaces.set_shared_access(id, user_access)
    if form_data.organization_access is not None:
        level = form_data.organization_access
        workspace = Workspaces.update_workspace(
            id, {"organization_access": None if level == "none" else level}
        )
    return _sharing(workspace)


class WorkspaceOwnerForm(BaseModel):
    user_id: str


@router.post("/{id}/owner", response_model=bool)
def transfer_workspace(
    id: str, form_data: WorkspaceOwnerForm, user=Depends(get_verified_user)
):
    """Transfer the workspace to someone it is shared with. Its former owner
    keeps only what everyone in the organization may do."""
    workspace = _owned(id, user)
    heir = Users.get_user_by_id(form_data.user_id)
    if not heir or heir.id == user.id or not workspace_access(heir, workspace):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A workspace can only be transferred to someone it is shared with",
        )
    Workspaces.set_owner(id, heir.id)
    return True


@router.delete("/{id}", response_model=bool)
def delete_workspace(id: str, user=Depends(get_verified_user)):
    """Move the workspace's files to the trash, archive its chats and turn
    off its tasks' scheduled runs."""
    _owned(id, user)
    delete_workspace_and_files(id)
    return True
