import logging
import time
import uuid
from typing import Optional

from open_webui.internal.db import Base, get_db
from open_webui.models.chats import Chats

from open_webui.env import SRC_LOG_LEVELS
from pydantic import BaseModel, ConfigDict
from sqlalchemy import BigInteger, Column, Text, JSON, Boolean
from open_webui.utils.access_control import get_permissions


log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MODELS"])

# A folder belongs to one user. "private" folders hold their own chats, under My
# chats; "shared" folders hold chats others shared with them, under Shared with me.
FOLDER_PRIVATE = "private"
FOLDER_SHARED = "shared"


####################
# Folder DB Schema
####################


class Folder(Base):
    __tablename__ = "folder"
    id = Column(Text, primary_key=True)
    parent_id = Column(Text, nullable=True)
    user_id = Column(Text)
    organization_id = Column(Text, nullable=False)
    visibility = Column(Text, nullable=False, default="private")
    name = Column(Text)
    items = Column(JSON, nullable=True)
    meta = Column(JSON, nullable=True)
    is_expanded = Column(Boolean, default=False)
    created_at = Column(BigInteger)
    updated_at = Column(BigInteger)


class FolderModel(BaseModel):
    id: str
    parent_id: Optional[str] = None
    user_id: str
    organization_id: Optional[str] = None
    visibility: str = "private"
    name: str
    items: Optional[dict] = None
    meta: Optional[dict] = None
    is_expanded: bool = False
    created_at: int
    updated_at: int

    model_config = ConfigDict(from_attributes=True)


####################
# Forms
####################


class FolderForm(BaseModel):
    name: str
    visibility: Optional[str] = None
    model_config = ConfigDict(extra="allow")


class FolderTable:
    def insert_new_folder(
        self,
        user_id: str,
        name: str,
        parent_id: Optional[str] = None,
        organization_id: Optional[str] = None,
        visibility: str = "private",
    ) -> Optional[FolderModel]:
        organization_id = organization_id or user_id
        # Nobody shares with you in your personal organization.
        if organization_id == user_id or visibility != FOLDER_SHARED:
            visibility = FOLDER_PRIVATE
        with get_db() as db:
            id = str(uuid.uuid4())
            folder = FolderModel(
                **{
                    "id": id,
                    "user_id": user_id,
                    "organization_id": organization_id,
                    "visibility": visibility,
                    "name": name,
                    "parent_id": parent_id,
                    "created_at": int(time.time()),
                    "updated_at": int(time.time()),
                }
            )
            try:
                result = Folder(**folder.model_dump())
                db.add(result)
                db.commit()
                db.refresh(result)
                if result:
                    return FolderModel.model_validate(result)
                else:
                    return None
            except Exception as e:
                log.exception(f"Error inserting a new folder: {e}")
                return None

    def get_folder_by_id(self, id: str) -> Optional[FolderModel]:
        try:
            with get_db() as db:
                folder = db.get(Folder, id)
                if not folder:
                    return None
                return FolderModel.model_validate(folder)
        except Exception:
            return None

    def get_folder_by_id_and_user_id(
        self, id: str, user_id: str
    ) -> Optional[FolderModel]:
        folder = self.get_folder_by_id(id)
        if folder and folder.user_id == user_id:
            return folder
        return None

    def get_folder_by_parent_visibility_and_name(
        self,
        parent_id: Optional[str],
        name: str,
        visibility: str,
        user_id: str,
        organization_id: str,
    ) -> Optional[FolderModel]:
        try:
            with get_db() as db:
                folder = (
                    db.query(Folder)
                    .filter(
                        Folder.parent_id == parent_id,
                        Folder.name.ilike(name),
                        Folder.visibility == visibility,
                        Folder.user_id == user_id,
                        Folder.organization_id == organization_id,
                    )
                    .first()
                )
                if not folder:
                    return None
                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"get_folder_by_parent_visibility_and_name: {e}")
            return None

    def descendant_folders(self, folder: FolderModel) -> list[FolderModel]:
        """Child folders in the same tree: the owner's, of the same kind."""
        found: list[FolderModel] = []
        with get_db() as db:
            stack = [folder.id]
            while stack:
                parent_id = stack.pop()
                query = db.query(Folder).filter(
                    Folder.parent_id == parent_id,
                    Folder.visibility == folder.visibility,
                    Folder.user_id == folder.user_id,
                )
                for child in query.all():
                    model = FolderModel.model_validate(child)
                    found.append(model)
                    stack.append(model.id)
        return found

    def get_children_folders_by_id_and_user_id(
        self, id: str, user_id: str
    ) -> Optional[FolderModel]:
        try:
            with get_db() as db:
                folders = []

                def get_children(folder):
                    children = self.get_folders_by_parent_id_and_user_id(
                        folder.id, user_id
                    )
                    for child in children:
                        get_children(child)
                        folders.append(child)

                folder = db.query(Folder).filter_by(id=id, user_id=user_id).first()
                if not folder:
                    return None

                get_children(folder)
                return folders
        except Exception:
            return None

    def get_folders_by_user_id(
        self, user_id: str, organization_id: Optional[str] = None
    ) -> list[FolderModel]:
        organization_id = organization_id or user_id
        with get_db() as db:
            return [
                FolderModel.model_validate(folder)
                for folder in db.query(Folder)
                .filter(
                    Folder.organization_id == organization_id,
                    Folder.user_id == user_id,
                )
                .all()
            ]

    def get_folder_by_parent_id_and_user_id_and_name(
        self, parent_id: Optional[str], user_id: str, name: str
    ) -> Optional[FolderModel]:
        try:
            with get_db() as db:
                # Check if folder exists
                folder = (
                    db.query(Folder)
                    .filter_by(parent_id=parent_id, user_id=user_id)
                    .filter(Folder.name.ilike(name))
                    .first()
                )

                if not folder:
                    return None

                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"get_folder_by_parent_id_and_user_id_and_name: {e}")
            return None

    def get_folders_by_parent_id_and_user_id(
        self, parent_id: Optional[str], user_id: str
    ) -> list[FolderModel]:
        with get_db() as db:
            return [
                FolderModel.model_validate(folder)
                for folder in db.query(Folder)
                .filter_by(parent_id=parent_id, user_id=user_id)
                .all()
            ]

    def update_folder_parent_id_by_id_and_user_id(
        self,
        id: str,
        user_id: str,
        parent_id: str,
    ) -> Optional[FolderModel]:
        try:
            with get_db() as db:
                folder = db.query(Folder).filter_by(id=id).first()

                if not folder:
                    return None

                folder.parent_id = parent_id
                folder.updated_at = int(time.time())

                db.commit()

                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"update_folder: {e}")
            return

    def update_folder_name_by_id_and_user_id(
        self, id: str, user_id: str, name: str
    ) -> Optional[FolderModel]:
        try:
            with get_db() as db:
                folder = db.query(Folder).filter_by(id=id).first()

                if not folder:
                    return None

                existing_folder = (
                    db.query(Folder)
                    .filter(
                        Folder.id != id,
                        Folder.name == name,
                        Folder.parent_id == folder.parent_id,
                        Folder.visibility == folder.visibility,
                        Folder.user_id == folder.user_id,
                    )
                    .first()
                )

                if existing_folder:
                    return None

                folder.name = name
                folder.updated_at = int(time.time())

                db.commit()

                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"update_folder: {e}")
            return

    def update_folder_is_expanded_by_id_and_user_id(
        self, id: str, user_id: str, is_expanded: bool
    ) -> Optional[FolderModel]:
        try:
            with get_db() as db:
                folder = db.query(Folder).filter_by(id=id).first()

                if not folder:
                    return None

                folder.is_expanded = is_expanded
                folder.updated_at = int(time.time())

                db.commit()

                return FolderModel.model_validate(folder)
        except Exception as e:
            log.error(f"update_folder: {e}")
            return

    def delete_folder_by_id_and_user_id(
        self, id: str, user_id: str, delete_chats=True
    ) -> bool:
        try:
            folder = self.get_folder_by_id(id)
            if not folder:
                return False

            descendants = self.descendant_folders(folder)
            folder_ids = [folder.id, *[child.id for child in descendants]]

            # A shared folder holds other people's chats: removing it only
            # puts them back in Shared with me.
            if folder.visibility == FOLDER_SHARED:
                Chats.clear_folder_placements(folder_ids)
            elif delete_chats:
                for folder_id in folder_ids:
                    Chats.delete_chats_by_user_id_and_folder_id(user_id, folder_id)
            else:
                Chats.clear_chat_folder_ids(folder_ids)

            with get_db() as db:
                db.query(Folder).filter(Folder.id.in_(folder_ids)).delete(
                    synchronize_session=False
                )
                db.commit()
                return True
        except Exception as e:
            log.error(f"delete_folder: {e}")
            return False


Folders = FolderTable()
