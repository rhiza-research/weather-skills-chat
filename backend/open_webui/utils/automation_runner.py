import asyncio
import contextlib
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException, status

from open_webui.env import BYPASS_MODEL_ACCESS_CONTROL, SRC_LOG_LEVELS
from open_webui.models.automations import (
    DEFAULT_RUN_TIMEOUT_MINUTES,
    AutomationRuns,
    Automations,
)
from open_webui.models.chats import ChatForm, Chats
from open_webui.models.usage import UsageLimitExceeded
from open_webui.models.users import Users
from open_webui.tasks import create_task, get_task
from open_webui.utils.chat import generate_chat_completion as chat_completion_handler
from open_webui.utils.langfuse_tracing import (
    begin_chat_trace,
    chat_trace_ended,
    end_chat_trace,
    message_from_completion,
)
from open_webui.utils.middleware import process_chat_payload, process_chat_response
from open_webui.utils.models import check_model_access, remember_catalog_model
from open_webui.utils.usage import check_usage_caps

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])


# What report_task_result recorded, by run id, until the run finishes: the
# status and summary, and the picture for the task when the report named one.
_reports: dict[str, tuple[str, str]] = {}
_report_images: dict[str, bytes] = {}


def record_report(
    run_id: str, status: str, summary: str, image: Optional[bytes] = None
) -> None:
    """Keep the model's latest report for a run. A later report replaces it."""
    _reports[run_id] = (status, summary)
    if image is None:
        _report_images.pop(run_id, None)
    else:
        _report_images[run_id] = image


class RunTimedOut(Exception):
    """A run took longer than its task's time limit."""

    def __init__(self, seconds: float):
        minutes = round(seconds / 60)
        super().__init__(
            f"Timed out after {minutes} minute{'' if minutes == 1 else 's'}"
        )


def finish_run(run_id: str, error: Optional[str] = None, stopped: bool = False):
    """End a run as stopped if the user stopped it, error if it broke, else as
    the model reported, else unknown.

    A reported image becomes the task's picture only when the run ends as the
    model reported or as unknown.
    """
    reported = _reports.pop(run_id, None)
    image = _report_images.pop(run_id, None)
    if stopped:
        return AutomationRuns.update_run(run_id, status="stopped", finished=True)
    if error is not None:
        return AutomationRuns.update_run(
            run_id, status="error", error=error, finished=True
        )
    status, summary = reported or ("unknown", None)
    run = AutomationRuns.update_run(
        run_id, status=status, summary=summary, finished=True
    )
    if run and image is not None:
        Automations.set_image(run.automation_id, image)
    return run


def _new_message(role: str, content: str, model: Optional[str] = None) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "parentId": None,
        "childrenIds": [],
        "role": role,
        "content": content,
        "timestamp": int(time.time()),
        **({"model": model} if role == "assistant" else {}),
    }


async def _notify_chat_created(user_ids: list[str], chat_id: str, title: str) -> None:
    """Tell connected clients to refresh their chat list (automation-created chats)."""
    try:
        from open_webui.socket.main import USER_POOL, sio

        payload = {
            "chat_id": chat_id,
            "message_id": None,
            "data": {
                "type": "chat:list",
                "data": {"id": chat_id, "title": title},
            },
        }
        seen = set()
        for user_id in user_ids:
            if not user_id or user_id in seen:
                continue
            seen.add(user_id)
            for sid in list(USER_POOL.get(user_id, []) or []):
                await sio.emit("chat-events", payload, to=sid)
    except Exception:
        log.exception("Failed to notify clients of new automation chat")


async def _emit_run_event(user_ids: list[str], payload: dict) -> None:
    from open_webui.socket.main import USER_POOL, sio

    for user_id in user_ids:
        for sid in list(USER_POOL.get(user_id, []) or []):
            await sio.emit("automation:run", payload, to=sid)


async def notify_run(automation, run) -> None:
    """Tell everyone who can see a task that one of its runs started or ended."""
    try:
        user_ids = [automation.user_id]
        if automation.visibility == "organization" and automation.organization_id:
            from open_webui.models.organizations import Organizations

            members = await asyncio.to_thread(
                Organizations.get_members, automation.organization_id
            )
            user_ids.extend(m.user_id for m in members or [])
        await _emit_run_event(
            [user_id for user_id in dict.fromkeys(user_ids) if user_id],
            {
                "automation_id": automation.id,
                "organization_id": automation.organization_id,
                "run": run.model_dump(),
            },
        )
    except Exception:
        log.exception("Failed to notify clients of an automation run")


def _accessible_tool_ids(user, organization_id: Optional[str] = None) -> list[str]:
    """Tool/skill IDs the user can use in this organization.

    Skill listing follows org-admin enablement (catalog default only seeds
    that toggle). Chat can still send explicit IDs.
    """
    from open_webui.models.tools import Tools
    from open_webui.utils.access_control import user_owns_or_has_access
    from open_webui.utils.tools import accessible_skill_records

    usable_skill_ids = {
        record["id"] for record in accessible_skill_records(user, organization_id)
    }

    ids: list[str] = []
    for tool in Tools.get_tool_catalog():
        manifest = (tool.meta.manifest if tool.meta else None) or {}
        if manifest.get("kind") == "skill":
            if tool.id not in usable_skill_ids:
                continue
        elif not user_owns_or_has_access(
            user.id, tool.user_id, tool.access_control, "read", user.role
        ):
            continue
        ids.append(tool.id)
    return ids


def _resolve_tool_ids(automation, model: Optional[dict], user=None) -> Optional[list[str]]:
    if automation.tool_ids is not None:
        # Skill names, which payload prep resolves to the newest copy in the
        # automation's organization, as it does for a chat.
        return list(automation.tool_ids)
    # Default: every tool/skill the owner can use in this organization.
    if user is not None:
        ids = _accessible_tool_ids(
            user, getattr(automation, "organization_id", None)
        )
        return ids or None
    # Legacy: fall back to the model's stored tool list if present.
    if model:
        tool_ids = (model.get("info") or {}).get("meta", {}).get("toolIds")
        if isinstance(tool_ids, list) and tool_ids:
            return [str(t) for t in tool_ids if t]
    return None


def readable_files_note(features) -> str:
    """What a run is told about the files it may read, when the task allows only some."""
    if not isinstance(features, dict) or features.get("read_artifacts"):
        return ""
    patterns = [
        p for p in features.get("read_artifact_paths") or [] if isinstance(p, str) and p
    ]
    if not patterns:
        return ""
    return (
        "\n\nWith read_artifact, this run may read only the files in its chat "
        "that match these Unix glob patterns, where * and ? stay within one "
        "folder and ** spans folders: "
        + ", ".join(f"`{p}`" for p in patterns)
        + "."
    )


async def _stream_automation_chat(
    request,
    *,
    run_id: str,
    chat_id: str,
    assistant_id: str,
    user,
    model: dict,
    model_id: str,
    prompt: str,
    tool_ids: Optional[list[str]],
    features: dict,
    organization_id: Optional[str] = None,
    organization_name: Optional[str] = None,
    timeout_s: Optional[float] = None,
) -> bool:
    """Run the chat middleware + streaming tool loop for an automation chat.

    Returns whether the user stopped the reply. Raises RunTimedOut, after
    cancelling the reply, when the run takes longer than timeout_s, and
    RuntimeError when the reply used every tool round.
    """
    form_data = {
        "model": model_id,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "tool_ids": tool_ids,
        "features": features,
        "params": {"function_calling": "native"},
        "chat_id": chat_id,
        "id": assistant_id,
        # Fake session so process_chat_response takes the streaming path;
        # events still fan out to the user's real socket sessions via USER_POOL.
        "session_id": f"automation:{run_id}",
    }

    metadata = {
        "user_id": user.id,
        "chat_id": form_data.pop("chat_id", None),
        "message_id": form_data.pop("id", None),
        "session_id": form_data.pop("session_id", None),
        "tool_ids": form_data.get("tool_ids", None),
        "tool_servers": None,
        "files": None,
        "features": form_data.get("features", None),
        "variables": None,
        "model": model,
        "direct": False,
        "function_calling": "native",
        "headless": True,
        "automation_run_id": run_id,
        "organization_id": organization_id,
        "organization_name": organization_name,
        "usage_source": "automation",
    }
    request.state.metadata = metadata
    form_data["metadata"] = metadata

    begin_chat_trace(user=user, metadata=metadata, form_data=form_data)
    deadline = asyncio.timeout(timeout_s)
    reply = None
    try:
        async with deadline:
            form_data, metadata, events = await process_chat_payload(
                request, form_data, user, metadata, model
            )

            response = await chat_completion_handler(request, form_data, user)
            result = await process_chat_response(
                request, response, form_data, user, metadata, model, events, None
            )

            # Streaming path schedules the tool loop as a background task — wait for it.
            if isinstance(result, dict) and result.get("task_id"):
                reply = get_task(result["task_id"])
                if reply is not None:
                    await reply
    except BaseException as e:
        # A TimeoutError from inside the run, such as a provider's, is not
        # the time limit; only an expired deadline is.
        if isinstance(e, TimeoutError) and deadline.expired():
            # The reply runs in its own task, which the deadline does not cancel.
            if reply is not None and not reply.done():
                reply.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reply
            e = RunTimedOut(timeout_s)
        if chat_trace_ended():
            log.debug(
                "Automation run failed after its trace ended: %r", e, exc_info=True
            )
        end_chat_trace(
            error="cancelled" if isinstance(e, asyncio.CancelledError) else e
        )
        if isinstance(e, RunTimedOut):
            raise e
        raise
    # The tool loop task ends the root span with its reply, and this call only
    # clears the trace from this context. With no task awaited it ends the
    # root unless something already did: on the non-streaming path with the
    # model's reply, and when get_task returns None (the task finished and
    # left the registry) with no output, since the reply is in the task.
    end_chat_trace(
        output=(
            message_from_completion(result)
            if isinstance(result, dict) and not result.get("task_id")
            else None
        )
    )

    from open_webui.utils.chat_realtime import save_final_reply

    await save_final_reply(chat_id, assistant_id, {"done": True})
    if limit := metadata.get("tool_round_limit"):
        raise RuntimeError(f"Stopped at the limit of {limit} tool rounds before finishing")
    # The reply loop marks the metadata when the user stopped it.
    return bool(metadata.get("cancelled"))


def _first_model_id(*model_lists: Optional[str]) -> Optional[str]:
    """First id in the first non-empty comma-separated model list."""
    for models in model_lists:
        for model_id in (models or "").split(","):
            if model_id.strip():
                return model_id.strip()
    return None


async def _task_runner_type(automation):
    """The tool runner size the task names, or None for the default.

    Choosing the size on the task counts as the approval a chat asks for.
    A size the organization can no longer use leaves the default.
    """
    from open_webui.env import tool_runner_enabled

    if not automation.runner_type or not tool_runner_enabled():
        return None
    try:
        from open_webui.utils.runner_types import find
        from open_webui.utils.skill_k8s_sandbox import runner_types_for_org

        rtype = find(await runner_types_for_org(automation.organization_id), automation.runner_type)
        if rtype is None:
            log.info(
                "scheduled task %s runner size %s is not available; using the default",
                automation.id,
                automation.runner_type,
            )
        return rtype
    except Exception:
        log.warning("could not set the runner size for task %s", automation.id, exc_info=True)
        return None


async def execute_automation(
    request, automation_id: str, triggered_by: str, *, wait: bool = True
):
    """Create an automation chat and run it like /api/chat/completions (streaming).

    When wait=False (manual "Run now"), returns immediately with chat_id so the
    client can open the chat and receive live socket stream events.
    """
    automation = Automations.get_automation_by_id(automation_id)
    if not automation:
        raise ValueError("Automation not found")

    owner_id = automation.user_id
    if triggered_by and triggered_by != "schedule":
        owner_id = triggered_by

    user = Users.get_user_by_id(owner_id)
    if not user:
        raise ValueError("Automation owner not found")

    from open_webui.models.organizations import Organizations

    org_id = automation.organization_id or owner_id
    org = Organizations.get_organization_by_id(org_id)
    model_id = automation.model
    if not model_id:
        model_id = _first_model_id(
            org and org.default_models, request.app.state.config.DEFAULT_MODELS
        )
    model = remember_catalog_model(request, model_id)
    if model is None:
        raise ValueError(f"Model not found: {model_id}")

    if not BYPASS_MODEL_ACCESS_CONTROL and user.role == "user":
        check_model_access(user, model)

    try:
        check_usage_caps(org_id, owner_id)
    except UsageLimitExceeded as e:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=e.detail
        ) from e

    # Someone who can write to the workspace runs in it. Anyone else who can
    # run the task (a shared task on a workspace not shared with them for
    # writing) gets a copy, as they can already read its files through the
    # task's shared run chats.
    workspace = None
    in_workspace = False
    if automation.workspace_id:
        from open_webui.models.workspaces import Workspaces
        from open_webui.utils.organizations import can_write_workspace

        workspace = Workspaces.get_workspace_by_id(automation.workspace_id)
        if workspace is None:
            raise ValueError("This task's workspace was deleted.")
        in_workspace = can_write_workspace(user, workspace)

    run = AutomationRuns.insert_run(
        automation.id, status="running", triggered_by=triggered_by
    )
    title = f"{automation.name} — {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
    features = automation.features if isinstance(automation.features, dict) else {}
    prompt = automation.prompt + readable_files_note(features)
    user_message = _new_message("user", prompt)
    rtype = await _task_runner_type(automation)
    if rtype is not None:
        from open_webui.utils.chat_turns import RUNNER_SIZE_KEY, runner_size_note
        from open_webui.utils.skill_k8s_sandbox import (
            runner_catalog,
            switch_runner_type,
            switched_size_line,
        )

        # The run's first message tells the model its size, as a chat's does
        # after a switch (chat_turns.messages_for_model).
        size = switched_size_line(rtype)
        if size:
            user_message[RUNNER_SIZE_KEY] = size
            prompt = f"{prompt}\n\n{runner_size_note(None, size)}"
    workspace_notes = []
    if workspace is not None:
        from open_webui.utils.artifacts import workspace_note

        # Sent after the prompt on every turn, as chat_turns.messages_for_model does.
        workspace_notes = [
            await asyncio.to_thread(
                workspace_note, workspace.id, workspace.name, not in_workspace
            )
        ]
        prompt = f"{prompt}\n\n{workspace_notes[0]}"
    assistant = _new_message("assistant", "", model_id)
    assistant["parentId"] = user_message["id"]
    user_message["childrenIds"] = [assistant["id"]]
    history = {
        "messages": {
            user_message["id"]: user_message,
            assistant["id"]: assistant,
        },
        "currentId": assistant["id"],
    }
    chat_blob = {
        "title": title,
        "models": [model_id],
        "history": history,
        "messages": [user_message, assistant],
        **({"chatNotes": workspace_notes} if workspace_notes else {}),
    }

    try:
        chat = await asyncio.to_thread(
            Chats.insert_new_chat,
            owner_id,
            ChatForm(
                chat=chat_blob,
                organization_id=automation.organization_id,
                visibility=automation.visibility,
            ),
            automation_id=automation.id,
            workspace_id=workspace.id if in_workspace else None,
        )
        if not chat:
            raise ValueError("Failed to create chat")
        run = AutomationRuns.update_run(run.id, chat_id=chat.id)
        await notify_run(automation, run)
        if rtype is not None:
            switch_runner_type(chat.id, rtype, await runner_catalog())

        notify_ids = [owner_id]
        if automation.visibility == "organization" and automation.organization_id:
            try:
                from open_webui.models.organizations import Organizations

                notify_ids.extend(
                    m.user_id
                    for m in (Organizations.get_members(automation.organization_id) or [])
                )
            except Exception:
                log.exception("Failed to resolve organization members for chat notify")
        await _notify_chat_created(notify_ids, chat.id, title)

        # Builds the tool catalog and the owner's skill records: about 1 s in prod.
        tool_ids = await asyncio.to_thread(_resolve_tool_ids, automation, model, user)

        timeout_minutes = automation.timeout_minutes or DEFAULT_RUN_TIMEOUT_MINUTES

        async def _complete():
            try:
                if workspace is not None and not in_workspace:
                    from open_webui.utils.artifacts import copy_sandbox

                    await asyncio.to_thread(copy_sandbox, workspace.id, chat.id)
                stopped = await _stream_automation_chat(
                    request,
                    run_id=run.id,
                    chat_id=chat.id,
                    assistant_id=assistant["id"],
                    user=user,
                    model=model,
                    model_id=model_id,
                    prompt=prompt,
                    tool_ids=tool_ids,
                    features=features,
                    organization_id=org_id,
                    organization_name=org.name if org else None,
                    timeout_s=timeout_minutes * 60,
                )
                await notify_run(automation, finish_run(run.id, stopped=stopped))
            except asyncio.CancelledError:
                # Stop on a Run now cancels this task along with the reply.
                await notify_run(automation, finish_run(run.id, stopped=True))
                if wait:
                    raise
            except Exception as e:
                log.exception("Automation run failed")
                if isinstance(e, HTTPException) and isinstance(e.detail, str):
                    error_content = e.detail
                elif isinstance(e, UsageLimitExceeded):
                    error_content = e.detail
                else:
                    error_content = str(e)
                await notify_run(automation, finish_run(run.id, error=error_content))
                from open_webui.utils.chat_realtime import save_final_reply

                await save_final_reply(
                    chat.id,
                    assistant["id"],
                    {"done": True, "error": {"content": error_content}},
                )
                if wait:
                    raise

        if wait:
            await _complete()
            return AutomationRuns.get_run_by_id(run.id)

        create_task(_complete(), id=chat.id)
        return run
    except Exception as e:
        log.exception("Automation run failed")
        await notify_run(automation, finish_run(run.id, error=str(e)))
        raise
