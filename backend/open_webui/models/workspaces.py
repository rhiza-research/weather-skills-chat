import re
import time
import unicodedata
import uuid
from typing import Optional

from open_webui.internal.db import Base, get_db
from pydantic import BaseModel, ConfigDict
from sqlalchemy import BigInteger, Column, Text, exists, or_
from sqlalchemy.exc import IntegrityError


class Workspace(Base):
    """A named folder of files that outlives the chats attached to it.

    Its files are in ``ARTIFACTS_DIR/<id>``, beside the chats' folders. Its
    owner works in it and shares it: with named people (WorkspaceShare) and
    with everyone in its organization (organization_access), each to read its
    files or to write to it as well.
    """

    __tablename__ = "chat_workspace"

    id = Column(Text, primary_key=True)
    # The part of the id its address carries. Unique, so an address names one workspace.
    address_id = Column(Text, nullable=False, unique=True)
    name = Column(Text, nullable=False)
    user_id = Column(Text, nullable=False)
    organization_id = Column(Text, nullable=False, index=True)
    # What every member of the organization may do: None, "read", "write" or "manage".
    organization_access = Column(Text, nullable=True)
    created_at = Column(BigInteger)
    updated_at = Column(BigInteger)


class WorkspaceShare(Base):
    """A person the workspace is shared with, to "read", "write" or "manage"."""

    __tablename__ = "chat_workspace_share"

    workspace_id = Column(Text, primary_key=True)
    user_id = Column(Text, primary_key=True, index=True)
    access = Column(Text, nullable=False)
    created_at = Column(BigInteger)


class WorkspaceModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    user_id: str
    organization_id: str
    organization_access: Optional[str] = None
    created_at: int
    updated_at: int


def address_id(id: str) -> str:
    """The part of a workspace's id its address carries: the first 12 hex
    digits, which is the id, a UUID, up to its second hyphen."""
    return id[:13].replace("-", "")


def workspace_address(workspace) -> str:
    """The readable name a workspace's files are served under: its name, then
    the start of its id. Only the id part finds the workspace, so an address
    handed out keeps working after a rename."""
    name = unicodedata.normalize("NFKD", workspace.name).encode("ascii", "ignore")
    name = re.sub(r"[^a-z0-9]+", "-", name.decode().lower()).strip("-")
    return f"{name or 'workspace'}-{address_id(workspace.id)}"


class WorkspaceForm(BaseModel):
    name: str
    organization_id: Optional[str] = None


class WorkspaceUpdateForm(BaseModel):
    name: str


class WorkspaceTable:
    def insert_new_workspace(
        self, user_id: str, name: str, organization_id: str, id: Optional[str] = None
    ) -> WorkspaceModel:
        """id, when given, is a chat's: its folder becomes the workspace's."""
        now = int(time.time())
        with get_db() as db:
            attempts = 1 if id else 3
            while True:
                workspace_id = id or str(uuid.uuid4())
                row = Workspace(
                    id=workspace_id,
                    address_id=address_id(workspace_id),
                    name=name,
                    user_id=user_id,
                    organization_id=organization_id,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                try:
                    db.commit()
                    break
                except IntegrityError:
                    # Another workspace's id starts the same: the database
                    # refused it, so take a new id.
                    db.rollback()
                    attempts -= 1
                    if not attempts:
                        raise
            db.refresh(row)
            return WorkspaceModel.model_validate(row)

    def get_workspace_by_id(self, id: str) -> Optional[WorkspaceModel]:
        with get_db() as db:
            row = db.query(Workspace).filter_by(id=id).first()
            return WorkspaceModel.model_validate(row) if row else None

    def get_id_by_address(self, address: str) -> Optional[str]:
        """The id of the workspace a workspace_address names, by its id part."""
        with get_db() as db:
            row = (
                db.query(Workspace.id)
                .filter_by(address_id=address.rsplit("-", 1)[-1])
                .first()
            )
        return row[0] if row else None

    def get_workspaces_for_user(
        self, user_id: str, organization_id: str
    ) -> list[WorkspaceModel]:
        """The organization's workspaces the user owns or can at least read."""
        with get_db() as db:
            return [
                WorkspaceModel.model_validate(row)
                for row in db.query(Workspace)
                .filter(
                    Workspace.organization_id == organization_id,
                    or_(
                        Workspace.organization_access.isnot(None),
                        Workspace.user_id == user_id,
                        exists().where(
                            WorkspaceShare.workspace_id == Workspace.id,
                            WorkspaceShare.user_id == user_id,
                        ),
                    ),
                )
                .order_by(Workspace.updated_at.desc())
                .all()
            ]

    def get_shared_access(self, id: str) -> dict[str, str]:
        """The people the workspace is shared with by name, and what each may do."""
        with get_db() as db:
            rows = db.query(WorkspaceShare.user_id, WorkspaceShare.access)
            return dict(rows.filter_by(workspace_id=id).all())

    def get_share_access(self, id: str, user_id: str) -> Optional[str]:
        with get_db() as db:
            share = db.get(WorkspaceShare, (id, user_id))
            return share.access if share else None

    def set_shared_access(self, id: str, access: dict[str, str]) -> None:
        """Share the workspace with exactly these people, each to "read", "write" or "manage"."""
        with get_db() as db:
            rows = {
                row.user_id: row
                for row in db.query(WorkspaceShare).filter_by(workspace_id=id).all()
            }
            for user_id, row in rows.items():
                if user_id not in access:
                    db.delete(row)
            now = int(time.time())
            for user_id, level in access.items():
                if user_id in rows:
                    rows[user_id].access = level
                else:
                    db.add(
                        WorkspaceShare(
                            workspace_id=id, user_id=user_id, access=level, created_at=now
                        )
                    )
            db.commit()

    def set_owner(self, id: str, user_id: str) -> None:
        """Make someone the owner, who no longer needs a share."""
        with get_db() as db:
            db.query(Workspace).filter_by(id=id).update(
                {"user_id": user_id, "updated_at": int(time.time())}
            )
            db.query(WorkspaceShare).filter_by(workspace_id=id, user_id=user_id).delete()
            db.commit()

    def update_workspace(self, id: str, updates: dict) -> Optional[WorkspaceModel]:
        with get_db() as db:
            db.query(Workspace).filter_by(id=id).update(
                {**updates, "updated_at": int(time.time())}
            )
            db.commit()
        return self.get_workspace_by_id(id)

    def attached_counts(self, id: str) -> dict:
        """How many chats (not archived) and scheduled tasks are attached."""
        from open_webui.models.automations import Automation
        from open_webui.models.chats import Chat

        with get_db() as db:
            return {
                "chats": db.query(Chat)
                .filter(Chat.workspace_id == id, Chat.archived.isnot(True))
                .count(),
                "tasks": db.query(Automation).filter_by(workspace_id=id).count(),
            }

    def hand_over(self, user_id: str, organization_id: Optional[str] = None) -> list[str]:
        """Give each workspace the user owns to the first person it was shared
        with to manage, else the first to write. Returns the ids with no one."""
        orphans = []
        with get_db() as db:
            owned = db.query(Workspace).filter_by(user_id=user_id)
            if organization_id:
                owned = owned.filter_by(organization_id=organization_id)
            for workspace in owned.all():
                shares = (
                    db.query(WorkspaceShare)
                    .filter_by(workspace_id=workspace.id)
                    .order_by(WorkspaceShare.created_at)
                    .all()
                )
                heir = next(
                    (s for level in ("manage", "write") for s in shares if s.access == level),
                    None,
                )
                if heir:
                    workspace.user_id = heir.user_id
                    db.delete(heir)
                else:
                    orphans.append(workspace.id)
            db.commit()
        return orphans

    def delete_workspace(self, id: str) -> list[str]:
        """Delete the workspace row, archive its chats and turn off its tasks'
        scheduled runs. Returns the tasks' ids, whose jobs the caller removes.

        The chats are detached, so they never resolve to the deleted folder
        again. The tasks keep their workspace_id, so a run fails instead of
        starting on files of its own.
        """
        from open_webui.models.automations import Automation
        from open_webui.models.chats import Chat

        with get_db() as db:
            task_ids = [
                row[0] for row in db.query(Automation.id).filter_by(workspace_id=id).all()
            ]
            db.query(Chat).filter_by(workspace_id=id).update(
                {"archived": True, "workspace_id": None}, synchronize_session=False
            )
            db.query(Automation).filter_by(workspace_id=id).update(
                {"enabled": False}, synchronize_session=False
            )
            db.query(WorkspaceShare).filter_by(workspace_id=id).delete()
            db.query(Workspace).filter_by(id=id).delete()
            db.commit()
        return task_ids


Workspaces = WorkspaceTable()
