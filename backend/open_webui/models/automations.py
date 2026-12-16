import logging
import time
import uuid
from typing import Optional
from zoneinfo import ZoneInfo

from open_webui.env import SRC_LOG_LEVELS
from open_webui.internal.db import Base, JSONField, get_db
from open_webui.models.tools import Tools
from open_webui.utils.skill_version import tool_ids_with_skill_names
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import BigInteger, Boolean, Column, Integer, LargeBinary, Text, func, or_

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MODELS"])


# A run's time limit, in minutes, when its task sets none, and the most a
# task may set.
DEFAULT_RUN_TIMEOUT_MINUTES = 60
MAX_RUN_TIMEOUT_MINUTES = 24 * 60
# The server running a run stamps it this often. A running run whose stamp is
# older than RUN_STALE_SECONDS has lost its server and will never finish.
RUN_HEARTBEAT_SECONDS = 30
RUN_STALE_SECONDS = 120


class Automation(Base):
    __tablename__ = "automation"

    id = Column(Text, unique=True, primary_key=True)
    name = Column(Text, nullable=False)
    prompt = Column(Text, nullable=False)
    model = Column(Text, nullable=True)
    cron = Column(Text, nullable=True)
    # The time zone the schedule runs in; UTC when empty.
    timezone = Column(Text, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    user_id = Column(Text, nullable=False)
    organization_id = Column(Text, nullable=False)
    visibility = Column(Text, nullable=False, default="private")
    source_chat_id = Column(Text, nullable=True)
    # Skills by name, other tools by ID. Each run uses the newest copy of a
    # skill usable in the organization. Null offers every usable tool.
    tool_ids = Column(JSONField, nullable=True)
    features = Column(JSONField, nullable=True)
    # When the task's picture last changed, or null when it has none.
    image_updated_at = Column(BigInteger, nullable=True)
    # How long a run may take before it is stopped as an error; null uses
    # the default.
    timeout_minutes = Column(Integer, nullable=True)
    # Tool runner size of the task's runs; None is the default size.
    runner_type = Column(Text, nullable=True)
    # The user who last changed the task; user_id created it.
    updated_by = Column(Text, nullable=True)
    created_at = Column(BigInteger)
    updated_at = Column(BigInteger)


class AutomationImage(Base):
    """A task's picture, kept apart so listing tasks does not load it."""

    __tablename__ = "automation_image"

    automation_id = Column(Text, primary_key=True)
    data = Column(LargeBinary, nullable=False)
    updated_at = Column(BigInteger)


class AutomationRun(Base):
    __tablename__ = "automation_run"

    id = Column(Text, unique=True, primary_key=True)
    automation_id = Column(Text, nullable=False)
    chat_id = Column(Text, nullable=True)
    # running, then success or failure as the model reported it, unknown when
    # it did not report, or error when the run itself broke.
    status = Column(Text, nullable=False)
    error = Column(Text, nullable=True)
    summary = Column(Text, nullable=True)
    started_at = Column(BigInteger)
    finished_at = Column(BigInteger)
    triggered_by = Column(Text, nullable=True)
    # When the server running it last said it still was. See RUN_STALE_SECONDS.
    heartbeat_at = Column(BigInteger, nullable=True)


class AutomationUserState(Base):
    """One user's view of a task: pinned in their sidebar, and the last run seen.

    No row means pinned with nothing seen.
    """

    __tablename__ = "automation_user_state"

    user_id = Column(Text, primary_key=True)
    automation_id = Column(Text, primary_key=True, index=True)
    pinned = Column(Boolean, nullable=False, default=True)
    seen_run_id = Column(Text, nullable=True)
    updated_at = Column(BigInteger)


class AutomationModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    prompt: str
    model: Optional[str] = None
    cron: Optional[str] = None
    timezone: Optional[str] = None
    enabled: bool = True
    user_id: str
    organization_id: Optional[str] = None
    visibility: str = "private"
    source_chat_id: Optional[str] = None
    tool_ids: Optional[list[str]] = None
    features: Optional[dict] = None
    image_updated_at: Optional[int] = None
    timeout_minutes: Optional[int] = None
    runner_type: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: int
    updated_at: int


class AutomationRunModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    automation_id: str
    chat_id: Optional[str] = None
    status: str
    error: Optional[str] = None
    summary: Optional[str] = None
    started_at: Optional[int] = None
    finished_at: Optional[int] = None
    triggered_by: Optional[str] = None
    chat_title: Optional[str] = None
    chat_user_id: Optional[str] = None
    chat_visibility: Optional[str] = None
    chat_archived: Optional[bool] = None


def known_timezone(value: Optional[str]) -> Optional[str]:
    """An IANA time zone name, such as Africa/Nairobi, or None for UTC."""
    if not value:
        return None
    try:
        ZoneInfo(value)
    except Exception:
        raise ValueError(f"Unknown time zone: {value}")
    return value


class AutomationForm(BaseModel):
    name: str
    prompt: str
    model: Optional[str] = None
    cron: Optional[str] = None
    timezone: Optional[str] = None
    enabled: bool = True
    organization_id: Optional[str] = None
    visibility: Optional[str] = None
    source_chat_id: Optional[str] = None
    tool_ids: Optional[list[str]] = None
    features: Optional[dict] = None
    timeout_minutes: Optional[int] = None
    runner_type: Optional[str] = None

    _timezone = field_validator("timezone")(known_timezone)


class AutomationUpdateForm(BaseModel):
    name: Optional[str] = None
    prompt: Optional[str] = None
    model: Optional[str] = None
    cron: Optional[str] = None
    timezone: Optional[str] = None
    enabled: Optional[bool] = None
    organization_id: Optional[str] = None
    visibility: Optional[str] = None
    tool_ids: Optional[list[str]] = None
    features: Optional[dict] = None
    timeout_minutes: Optional[int] = None
    runner_type: Optional[str] = None

    _timezone = field_validator("timezone")(known_timezone)


def _with_skill_names(tool_ids: Optional[list[str]]) -> Optional[list[str]]:
    if tool_ids is None:
        return None
    return tool_ids_with_skill_names(tool_ids, Tools.get_tool_catalog())


class AutomationTable:
    def insert_new_automation(
        self, user_id: str, form_data: AutomationForm
    ) -> Optional[AutomationModel]:
        now = int(time.time())
        with get_db() as db:
            automation = Automation(
                id=str(uuid.uuid4()),
                name=form_data.name.strip(),
                prompt=form_data.prompt,
                model=form_data.model,
                cron=form_data.cron,
                timezone=form_data.timezone,
                enabled=form_data.enabled,
                user_id=user_id,
                organization_id=form_data.organization_id or user_id,
                visibility=(
                    "private"
                    if (form_data.organization_id or user_id) == user_id
                    else (form_data.visibility or "private")
                ),
                source_chat_id=form_data.source_chat_id,
                tool_ids=_with_skill_names(form_data.tool_ids),
                features=form_data.features,
                timeout_minutes=form_data.timeout_minutes,
                runner_type=form_data.runner_type or None,
                updated_by=user_id,
                created_at=now,
                updated_at=now,
            )
            db.add(automation)
            db.commit()
            db.refresh(automation)
            return AutomationModel.model_validate(automation)

    def get_automation_by_id(self, id: str) -> Optional[AutomationModel]:
        with get_db() as db:
            row = db.query(Automation).filter_by(id=id).first()
            return AutomationModel.model_validate(row) if row else None

    def get_automations_for_user(
        self, user_id: str, organization_id: Optional[str] = None
    ) -> list[AutomationModel]:
        organization_id = organization_id or user_id
        with get_db() as db:
            return [
                AutomationModel.model_validate(row)
                for row in db.query(Automation)
                .filter(
                    Automation.organization_id == organization_id,
                    or_(
                        Automation.visibility == "organization",
                        Automation.user_id == user_id,
                    ),
                )
                .order_by(Automation.updated_at.desc())
                .all()
            ]

    def get_enabled_scheduled(self) -> list[AutomationModel]:
        with get_db() as db:
            return [
                AutomationModel.model_validate(row)
                for row in db.query(Automation)
                .filter(Automation.enabled == True, Automation.cron.isnot(None))  # noqa: E712
                .all()
            ]

    def update_automation(
        self,
        id: str,
        form_data: AutomationUpdateForm,
        updated_by: Optional[str] = None,
    ) -> Optional[AutomationModel]:
        updates = form_data.model_dump(exclude_unset=True)
        if updated_by:
            updates["updated_by"] = updated_by
        if "tool_ids" in updates:
            updates["tool_ids"] = _with_skill_names(updates["tool_ids"])
        if "name" in updates and updates["name"] is not None:
            updates["name"] = updates["name"].strip()
        updates["updated_at"] = int(time.time())
        with get_db() as db:
            db.query(Automation).filter_by(id=id).update(updates)
            db.commit()
        return self.get_automation_by_id(id)

    def delete_automation(self, id: str) -> bool:
        from open_webui.models.chats import Chat

        with get_db() as db:
            # Archived rather than returned to the chat list; unarchiving one
            # puts it back there.
            db.query(Chat).filter_by(automation_id=id).update(
                {"archived": True, "automation_id": None}, synchronize_session=False
            )
            db.query(AutomationRun).filter_by(automation_id=id).delete()
            db.query(AutomationUserState).filter_by(automation_id=id).delete()
            db.query(AutomationImage).filter_by(automation_id=id).delete()
            deleted = db.query(Automation).filter_by(id=id).delete()
            db.commit()
            return deleted > 0


    def set_image(self, id: str, data: Optional[bytes]) -> None:
        """Replace the task's picture, or remove it when data is None."""
        now = int(time.time())
        with get_db() as db:
            db.query(AutomationImage).filter_by(automation_id=id).delete()
            if data is not None:
                db.add(AutomationImage(automation_id=id, data=data, updated_at=now))
            db.query(Automation).filter_by(id=id).update(
                {"image_updated_at": now if data is not None else None}
            )
            db.commit()

    def get_image(self, id: str) -> Optional[bytes]:
        with get_db() as db:
            row = db.query(AutomationImage).filter_by(automation_id=id).first()
            return row.data if row else None


class AutomationRunTable:
    def insert_run(
        self,
        automation_id: str,
        status: str = "running",
        chat_id: Optional[str] = None,
        triggered_by: Optional[str] = None,
        error: Optional[str] = None,
    ) -> Optional[AutomationRunModel]:
        now = int(time.time())
        with get_db() as db:
            run = AutomationRun(
                id=str(uuid.uuid4()),
                automation_id=automation_id,
                chat_id=chat_id,
                status=status,
                error=error,
                started_at=now,
                finished_at=None if status == "running" else now,
                triggered_by=triggered_by,
                heartbeat_at=now,
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            return AutomationRunModel.model_validate(run)

    def get_run_by_id(self, id: str) -> Optional[AutomationRunModel]:
        with get_db() as db:
            row = db.query(AutomationRun).filter_by(id=id).first()
            return AutomationRunModel.model_validate(row) if row else None

    def update_run(
        self,
        id: str,
        status: Optional[str] = None,
        chat_id: Optional[str] = None,
        error: Optional[str] = None,
        summary: Optional[str] = None,
        finished: bool = False,
    ) -> Optional[AutomationRunModel]:
        updates = {}
        if status is not None:
            updates["status"] = status
        if chat_id is not None:
            updates["chat_id"] = chat_id
        if error is not None:
            updates["error"] = error
        if summary is not None:
            updates["summary"] = summary
        if finished:
            updates["finished_at"] = int(time.time())
        with get_db() as db:
            if updates:
                db.query(AutomationRun).filter_by(id=id).update(updates)
                db.commit()
            row = db.query(AutomationRun).filter_by(id=id).first()
            return AutomationRunModel.model_validate(row) if row else None

    def get_runs(
        self, automation_id: str, skip: int = 0, limit: int = 50
    ) -> list[AutomationRunModel]:
        with get_db() as db:
            rows = (
                db.query(AutomationRun)
                .filter_by(automation_id=automation_id)
                .order_by(AutomationRun.started_at.desc())
                .offset(skip)
                .limit(limit)
                .all()
            )
            return [AutomationRunModel.model_validate(row) for row in rows]

    def get_latest_runs(self, automation_ids: list[str]) -> dict[str, AutomationRunModel]:
        """Each task's most recent run, by task id. Tasks never run are left out."""
        if not automation_ids:
            return {}
        with get_db() as db:
            newest = (
                db.query(
                    AutomationRun.automation_id,
                    func.max(AutomationRun.started_at).label("started_at"),
                )
                .filter(AutomationRun.automation_id.in_(automation_ids))
                .group_by(AutomationRun.automation_id)
                .subquery()
            )
            rows = (
                db.query(AutomationRun)
                .join(
                    newest,
                    (AutomationRun.automation_id == newest.c.automation_id)
                    & (AutomationRun.started_at == newest.c.started_at),
                )
                .all()
            )
            return {
                row.automation_id: AutomationRunModel.model_validate(row) for row in rows
            }

    def touch_run(self, id: str) -> None:
        """The server running this run is still running it."""
        with get_db() as db:
            db.query(AutomationRun).filter_by(id=id, status="running").update(
                {"heartbeat_at": int(time.time())}
            )
            db.commit()

    def mark_interrupted(self, stale_before: int) -> list[AutomationRunModel]:
        """End as errors the running runs last stamped before stale_before,
        and return them. Their server stopped, so they will never finish.

        A run from before runs were stamped has no stamp and counts as stale.
        """
        with get_db() as db:
            rows = (
                db.query(AutomationRun)
                .filter(
                    AutomationRun.status == "running",
                    or_(
                        AutomationRun.heartbeat_at.is_(None),
                        AutomationRun.heartbeat_at < stale_before,
                    ),
                )
                .all()
            )
            for row in rows:
                row.status = "error"
                row.error = "Interrupted by a server restart"
                row.finished_at = int(time.time())
            db.commit()
            return [AutomationRunModel.model_validate(row) for row in rows]

    def clear_chat_id(self, chat_id: str) -> None:
        with get_db() as db:
            db.query(AutomationRun).filter_by(chat_id=chat_id).update({"chat_id": None})
            db.commit()


class AutomationUserStateTable:
    def get_states(
        self, user_id: str, automation_ids: list[str]
    ) -> dict[str, AutomationUserState]:
        if not automation_ids:
            return {}
        with get_db() as db:
            rows = (
                db.query(AutomationUserState)
                .filter(
                    AutomationUserState.user_id == user_id,
                    AutomationUserState.automation_id.in_(automation_ids),
                )
                .all()
            )
            for row in rows:
                db.expunge(row)
            return {row.automation_id: row for row in rows}

    def set_state(
        self,
        user_id: str,
        automation_id: str,
        pinned: Optional[bool] = None,
        seen_run_id: Optional[str] = None,
    ) -> None:
        with get_db() as db:
            row = (
                db.query(AutomationUserState)
                .filter_by(user_id=user_id, automation_id=automation_id)
                .first()
            )
            if row is None:
                row = AutomationUserState(
                    user_id=user_id, automation_id=automation_id, pinned=True
                )
                db.add(row)
            if pinned is not None:
                row.pinned = pinned
            if seen_run_id is not None:
                row.seen_run_id = seen_run_id
            row.updated_at = int(time.time())
            db.commit()


Automations = AutomationTable()
AutomationRuns = AutomationRunTable()
AutomationUserStates = AutomationUserStateTable()
