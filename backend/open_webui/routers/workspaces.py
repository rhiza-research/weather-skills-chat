import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status

from open_webui.constants import ERROR_MESSAGES
from open_webui.env import SRC_LOG_LEVELS
from open_webui.models.users import Users
from open_webui.models.workspaces import (
    WorkspaceForm,
    WorkspaceModel,
    Workspaces,
    WorkspaceUpdateForm,
    workspace_address,
)
from open_webui.utils.auth import get_verified_user
from open_webui.utils.organizations import (
    can_manage_workspace,
    can_write_workspace,
    get_active_organization_id,
    is_member,
    is_org_admin,
    resolve_visibility,
)

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

router = APIRouter()

NAME_MAX = 100


class WorkspaceListItem(WorkspaceModel):
    owner_name: Optional[str] = None
    chats: int = 0
    tasks: int = 0
    # Whether the viewer may rename and delete it.
    can_manage: bool = False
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
    return WorkspaceListItem(
        **workspace.model_dump(),
        owner_name=owner.name if owner else None,
        **Workspaces.attached_counts(workspace.id),
        can_manage=can_manage_workspace(user, workspace),
        address=workspace_address(workspace),
    )


def _usable(id: str, user) -> WorkspaceModel:
    """The workspace, or 404 unless the user can work in it."""
    workspace = Workspaces.get_workspace_by_id(id)
    if not can_write_workspace(user, workspace):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    return workspace


def _managed(id: str, user) -> WorkspaceModel:
    workspace = _usable(id, user)
    if not can_manage_workspace(user, workspace):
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

    """A private workspace for any member, or for an organization admin, one
    shared with the organization."""
    organization_id = form_data.organization_id or organization_id
    visibility = resolve_visibility(organization_id, form_data.visibility)
    if not is_member(organization_id, user.id) or (
        visibility == "organization" and not is_org_admin(organization_id, user.id)
    ):
        raise _forbidden()
    workspace = Workspaces.insert_new_workspace(
        user.id, _name(form_data.name), organization_id, visibility
    )
    chat_sandbox(workspace.id)
    return _item(workspace, user)


@router.get("/{id}", response_model=WorkspaceListItem)
def get_workspace(id: str, user=Depends(get_verified_user)):
    return _item(_usable(id, user), user)


@router.post("/{id}/update", response_model=WorkspaceListItem)
def update_workspace(
    id: str, form_data: WorkspaceUpdateForm, user=Depends(get_verified_user)
):
    _managed(id, user)
    return _item(Workspaces.update_workspace(id, {"name": _name(form_data.name)}), user)


@router.delete("/{id}", response_model=bool)
def delete_workspace(id: str, user=Depends(get_verified_user)):
    """Move the workspace's files to the trash, archive its chats and turn
    off its tasks' scheduled runs."""
    from open_webui.utils.artifacts import _sandbox_dirnames, delete_sandbox
    from open_webui.utils.automation_scheduler import remove_automation_job

    _managed(id, user)
    for task_id in Workspaces.delete_workspace(id):
        remove_automation_job(task_id)
    # Its chats now resolve to their own, empty folders.
    _sandbox_dirnames.clear()
    try:
        delete_sandbox(id)
    except Exception:
        log.exception("Failed to delete the files of workspace %s", id)
    return True
