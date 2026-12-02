import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Literal, NamedTuple, Optional, overload
from urllib.parse import urlparse

import aiohttp
from aiocache import cached
import requests


from fastapi import Depends, FastAPI, HTTPException, Request, APIRouter
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from open_webui.models.models import Models
from open_webui.config import (
    CACHE_DIR,
)
from open_webui.env import (
    AIOHTTP_CLIENT_TIMEOUT,
    AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST,
    ENABLE_FORWARD_USER_INFO_HEADERS,
    BYPASS_MODEL_ACCESS_CONTROL,
)
from open_webui.models.users import UserModel

from open_webui.constants import ERROR_MESSAGES
from open_webui.env import ENV, SRC_LOG_LEVELS


from open_webui.utils.payload import (
    apply_model_params_to_body_openai,
    apply_model_system_prompt_to_body,
)
from open_webui.utils.misc import (
    convert_logit_bias_input_to_json,
)
from open_webui.utils import cache_keepalive
from open_webui.utils.chat_timing import log_timing
from open_webui.utils.langfuse_tracing import (
    MODEL_CALL_TRACING_APP,
    MODEL_CALL_TRACING_KEY,
    apply_provider_trace_fields,
    model_call_tracing_style,
    tracing_enabled,
)

from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.usage import bind_usage_to_response, resolve_usage_context
from open_webui.utils.access_control import has_access


log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["OPENAI"])


##########################################
#
# Utility functions
#
##########################################


def _openai_headers(url: Optional[str], key: Optional[str], user: UserModel = None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
        # Anthropic's GET /v1/models is the native API and rejects Bearer.
        if url and "anthropic.com" in url:
            headers["x-api-key"] = key
            headers["anthropic-version"] = "2023-06-01"
    if ENABLE_FORWARD_USER_INFO_HEADERS and user:
        headers.update(
            {
                "X-OpenWebUI-User-Name": user.name,
                "X-OpenWebUI-User-Id": user.id,
                "X-OpenWebUI-User-Email": user.email,
                "X-OpenWebUI-User-Role": user.role,
            }
        )
    return headers


async def send_get_request(url, key=None, user: UserModel = None):
    timeout = aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST)
    try:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            async with session.get(
                url,
                headers=_openai_headers(url, key, user),
            ) as response:
                return await response.json()
    except Exception as e:
        # Handle connection error here
        log.error(f"Connection error: {e}")
        return None


async def cleanup_response(
    response: Optional[aiohttp.ClientResponse],
    session: Optional[aiohttp.ClientSession],
):
    if response:
        response.close()
    if session:
        await session.close()


def openai_o1_o3_handler(payload):
    """
    Handle o1, o3 specific parameters
    """
    if "max_tokens" in payload:
        # Remove "max_tokens" from the payload
        payload["max_completion_tokens"] = payload["max_tokens"]
        del payload["max_tokens"]

    # Fix: o1 and o3 do not support the "system" role directly.
    # For older models like "o1-mini" or "o1-preview", use role "user".
    # For newer o1/o3 models, replace "system" with "developer".
    if payload["messages"][0]["role"] == "system":
        model_lower = payload["model"].lower()
        if model_lower.startswith("o1-mini") or model_lower.startswith("o1-preview"):
            payload["messages"][0]["role"] = "user"
        else:
            payload["messages"][0]["role"] = "developer"

    return payload


def _is_anthropic_model(model: Optional[str]) -> bool:
    mid = (model or "").lower()
    return mid.startswith("anthropic/") or mid.startswith("claude") or "/claude" in mid


def _openrouter_prompt_cache_key(
    metadata: Optional[dict] = None, user=None
) -> Optional[str]:
    """Sticky cache key shared across a user's chats for one calendar day.

    Per-chat keys partition the OpenAI cache and hurt reuse of the large
    tools/system prefix. Rotating daily aligns with ``{{CURRENT_DATE}}`` in
    the model system prompt.
    """
    user_id = None
    if user is not None:
        user_id = getattr(user, "id", None)
        if user_id is None and isinstance(user, dict):
            user_id = user.get("id")
    if not user_id and isinstance(metadata, dict):
        user_id = metadata.get("user_id")
    if not user_id:
        return None
    day = datetime.now().strftime("%Y-%m-%d")
    return f"{user_id}:{day}"[:256]


def enable_prompt_caching(
    url: Optional[str],
    payload: dict,
    metadata: Optional[dict] = None,
    user=None,
) -> dict:
    """Enable prompt caching when applicable.

    OpenRouter connections:
    - ``session_id`` from chat_id for sticky provider routing within a chat
    - ``prompt_cache_key`` = ``{user_id}:{YYYY-MM-DD}`` so tools/system can
      be reused across that user's chats for the day (OpenAI cache routing)

    Anthropic / Claude models, on any connection:
    - Top-level ``cache_control``
    - Explicit ``cache_control`` on the last tool and on the system message

    Copies tools/messages before mutating so shared ``form_data`` lists are
    not permanently altered mid-loop.
    """
    if url and "openrouter.ai" in url:
        chat_id = None
        if isinstance(metadata, dict):
            chat_id = metadata.get("chat_id") or metadata.get("session_id")
        if chat_id:
            payload["session_id"] = str(chat_id)[:256]

        cache_key = _openrouter_prompt_cache_key(metadata, user)
        if cache_key:
            payload["prompt_cache_key"] = cache_key

    if not _is_anthropic_model(payload.get("model")):
        return payload

    payload["cache_control"] = {"type": "ephemeral"}

    tools = payload.get("tools")
    if isinstance(tools, list) and tools:
        tools = [dict(t) if isinstance(t, dict) else t for t in tools]
        last = tools[-1]
        if isinstance(last, dict):
            last = dict(last)
            last["cache_control"] = {"type": "ephemeral"}
            tools[-1] = last
            payload["tools"] = tools

    messages = payload.get("messages")
    if isinstance(messages, list) and messages:
        messages = [dict(m) if isinstance(m, dict) else m for m in messages]
        for idx, msg in enumerate(messages):
            if not isinstance(msg, dict) or msg.get("role") != "system":
                continue
            content = msg.get("content")
            if isinstance(content, str):
                messages[idx] = {
                    **msg,
                    "content": [
                        {
                            "type": "text",
                            "text": content,
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                }
            elif isinstance(content, list) and content:
                blocks = [
                    dict(block) if isinstance(block, dict) else block
                    for block in content
                ]
                for block_idx in range(len(blocks) - 1, -1, -1):
                    block = blocks[block_idx]
                    if isinstance(block, dict) and block.get("type") == "text":
                        blocks[block_idx] = {
                            **block,
                            "cache_control": {"type": "ephemeral"},
                        }
                        break
                messages[idx] = {**msg, "content": blocks}
            break
        payload["messages"] = messages

    return payload


##########################################
#
# API routes
#
##########################################

router = APIRouter()


@router.get("/config")
async def get_config(request: Request, user=Depends(get_admin_user)):
    return {
        "ENABLE_OPENAI_API": request.app.state.config.ENABLE_OPENAI_API,
        "OPENAI_API_BASE_URLS": request.app.state.config.OPENAI_API_BASE_URLS,
        "OPENAI_API_KEYS": request.app.state.config.OPENAI_API_KEYS,
        "OPENAI_API_CONFIGS": request.app.state.config.OPENAI_API_CONFIGS,
    }


class OpenAIConfigForm(BaseModel):
    ENABLE_OPENAI_API: Optional[bool] = None
    OPENAI_API_BASE_URLS: list[str]
    OPENAI_API_KEYS: list[str]
    OPENAI_API_CONFIGS: dict


@router.post("/config/update")
async def update_config(
    request: Request, form_data: OpenAIConfigForm, user=Depends(get_admin_user)
):
    request.app.state.config.ENABLE_OPENAI_API = form_data.ENABLE_OPENAI_API
    request.app.state.config.OPENAI_API_BASE_URLS = form_data.OPENAI_API_BASE_URLS
    request.app.state.config.OPENAI_API_KEYS = form_data.OPENAI_API_KEYS

    # Check if API KEYS length is same than API URLS length
    if len(request.app.state.config.OPENAI_API_KEYS) != len(
        request.app.state.config.OPENAI_API_BASE_URLS
    ):
        if len(request.app.state.config.OPENAI_API_KEYS) > len(
            request.app.state.config.OPENAI_API_BASE_URLS
        ):
            request.app.state.config.OPENAI_API_KEYS = (
                request.app.state.config.OPENAI_API_KEYS[
                    : len(request.app.state.config.OPENAI_API_BASE_URLS)
                ]
            )
        else:
            request.app.state.config.OPENAI_API_KEYS += [""] * (
                len(request.app.state.config.OPENAI_API_BASE_URLS)
                - len(request.app.state.config.OPENAI_API_KEYS)
            )

    request.app.state.config.OPENAI_API_CONFIGS = form_data.OPENAI_API_CONFIGS

    # Remove the API configs that are not in the API URLS
    keys = list(map(str, range(len(request.app.state.config.OPENAI_API_BASE_URLS))))
    request.app.state.config.OPENAI_API_CONFIGS = {
        key: value
        for key, value in request.app.state.config.OPENAI_API_CONFIGS.items()
        if key in keys
    }

    return {
        "ENABLE_OPENAI_API": request.app.state.config.ENABLE_OPENAI_API,
        "OPENAI_API_BASE_URLS": request.app.state.config.OPENAI_API_BASE_URLS,
        "OPENAI_API_KEYS": request.app.state.config.OPENAI_API_KEYS,
        "OPENAI_API_CONFIGS": request.app.state.config.OPENAI_API_CONFIGS,
    }


@router.post("/audio/speech")
async def speech(request: Request, user=Depends(get_verified_user)):
    idx = None
    try:
        idx = request.app.state.config.OPENAI_API_BASE_URLS.index(
            "https://api.openai.com/v1"
        )

        body = await request.body()
        name = hashlib.sha256(body).hexdigest()

        SPEECH_CACHE_DIR = CACHE_DIR / "audio" / "speech"
        SPEECH_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        file_path = SPEECH_CACHE_DIR.joinpath(f"{name}.mp3")
        file_body_path = SPEECH_CACHE_DIR.joinpath(f"{name}.json")

        # Check if the file already exists in the cache
        if file_path.is_file():
            return FileResponse(file_path)

        url = request.app.state.config.OPENAI_API_BASE_URLS[idx]

        r = None
        try:
            r = requests.post(
                url=f"{url}/audio/speech",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {request.app.state.config.OPENAI_API_KEYS[idx]}",
                    **(
                        {
                            "HTTP-Referer": "https://openwebui.com/",
                            "X-Title": "Open WebUI",
                        }
                        if "openrouter.ai" in url
                        else {}
                    ),
                    **(
                        {
                            "X-OpenWebUI-User-Name": user.name,
                            "X-OpenWebUI-User-Id": user.id,
                            "X-OpenWebUI-User-Email": user.email,
                            "X-OpenWebUI-User-Role": user.role,
                        }
                        if ENABLE_FORWARD_USER_INFO_HEADERS
                        else {}
                    ),
                },
                stream=True,
            )

            r.raise_for_status()

            # Save the streaming content to a file
            with open(file_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)

            with open(file_body_path, "w") as f:
                json.dump(json.loads(body.decode("utf-8")), f)

            # Return the saved file
            return FileResponse(file_path)

        except Exception as e:
            log.exception(e)

            detail = None
            if r is not None:
                try:
                    res = r.json()
                    if "error" in res:
                        detail = f"External: {res['error']}"
                except Exception:
                    detail = f"External: {e}"

            raise HTTPException(
                status_code=r.status_code if r else 500,
                detail=detail if detail else "Open WebUI: Server Connection Error",
            )

    except ValueError:
        raise HTTPException(status_code=401, detail=ERROR_MESSAGES.OPENAI_NOT_FOUND)


async def get_all_models_responses(request: Request, user: UserModel) -> list:
    if not request.app.state.config.ENABLE_OPENAI_API:
        return []

    # Check if API KEYS length is same than API URLS length
    num_urls = len(request.app.state.config.OPENAI_API_BASE_URLS)
    num_keys = len(request.app.state.config.OPENAI_API_KEYS)

    if num_keys != num_urls:
        # if there are more keys than urls, remove the extra keys
        if num_keys > num_urls:
            new_keys = request.app.state.config.OPENAI_API_KEYS[:num_urls]
            request.app.state.config.OPENAI_API_KEYS = new_keys
        # if there are more urls than keys, add empty keys
        else:
            request.app.state.config.OPENAI_API_KEYS += [""] * (num_urls - num_keys)

    request_tasks = []
    for idx, url in enumerate(request.app.state.config.OPENAI_API_BASE_URLS):
        if (str(idx) not in request.app.state.config.OPENAI_API_CONFIGS) and (
            url not in request.app.state.config.OPENAI_API_CONFIGS  # Legacy support
        ):
            request_tasks.append(
                send_get_request(
                    f"{url}/models",
                    request.app.state.config.OPENAI_API_KEYS[idx],
                    user=user,
                )
            )
        else:
            api_config = request.app.state.config.OPENAI_API_CONFIGS.get(
                str(idx),
                request.app.state.config.OPENAI_API_CONFIGS.get(
                    url, {}
                ),  # Legacy support
            )

            enable = api_config.get("enable", True)
            model_ids = api_config.get("model_ids", [])

            if enable:
                if len(model_ids) == 0:
                    request_tasks.append(
                        send_get_request(
                            f"{url}/models",
                            request.app.state.config.OPENAI_API_KEYS[idx],
                            user=user,
                        )
                    )
                else:
                    model_list = {
                        "object": "list",
                        "data": [
                            {
                                "id": model_id,
                                "name": model_id,
                                "owned_by": "openai",
                                "openai": {"id": model_id},
                                "urlIdx": idx,
                            }
                            for model_id in model_ids
                        ],
                    }

                    request_tasks.append(
                        asyncio.ensure_future(asyncio.sleep(0, model_list))
                    )
            else:
                request_tasks.append(asyncio.ensure_future(asyncio.sleep(0, None)))

    responses = await asyncio.gather(*request_tasks)

    for idx, response in enumerate(responses):
        if response:
            url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
            api_config = request.app.state.config.OPENAI_API_CONFIGS.get(
                str(idx),
                request.app.state.config.OPENAI_API_CONFIGS.get(
                    url, {}
                ),  # Legacy support
            )

            prefix_id = api_config.get("prefix_id", None)
            tags = api_config.get("tags", [])

            if prefix_id:
                for model in (
                    response if isinstance(response, list) else response.get("data", [])
                ):
                    model["id"] = f"{prefix_id}.{model['id']}"

            if tags:
                for model in (
                    response if isinstance(response, list) else response.get("data", [])
                ):
                    model["tags"] = tags

    log.debug(f"get_all_models:responses() {responses}")
    return responses


async def get_filtered_models(models, user):
    from open_webui.models.org_catalog import RESOURCE_MODEL
    from open_webui.models.organizations import Organizations
    from open_webui.utils.catalog import is_catalog_chat_model, is_usable

    org_ids = Organizations.user_organization_ids(user.id)
    filtered_models = []
    for model in models.get("data", []):
        model_info = Models.get_model_by_id(model["id"])
        if not is_catalog_chat_model(model_info):
            continue
        if any(is_usable(oid, RESOURCE_MODEL, model_info) for oid in org_ids):
            filtered_models.append(model)
    return filtered_models


@cached(ttl=1)
async def get_all_models(request: Request, user: UserModel) -> dict[str, list]:
    log.info("get_all_models()")

    if not request.app.state.config.ENABLE_OPENAI_API:
        return {"data": []}

    responses = await get_all_models_responses(request, user=user)

    def extract_data(response):
        if response and "data" in response:
            return response["data"]
        if isinstance(response, list):
            return response
        return None

    def merge_models_lists(model_lists):
        log.debug(f"merge_models_lists {model_lists}")
        merged_list = []

        for idx, models in enumerate(model_lists):
            if models is not None and "error" not in models:
                name = connection_name(request, idx)
                prefix_id = api_config_for_index(request, idx).get("prefix_id")

                merged_list.extend(
                    [
                        {
                            **model,
                            "name": model.get("name", model["id"]),
                            "owned_by": "openai",
                            "openai": model,
                            "urlIdx": idx,
                            # The model editor lists models as
                            # connection_name/upstream_id.
                            "connection_name": name,
                            "upstream_id": (
                                model["id"].removeprefix(f"{prefix_id}.")
                                if prefix_id
                                else model["id"]
                            ),
                        }
                        for model in models
                        if (model.get("id") or model.get("name"))
                        and (
                            "api.openai.com"
                            not in request.app.state.config.OPENAI_API_BASE_URLS[idx]
                            or not any(
                                name in model["id"]
                                for name in [
                                    "babbage",
                                    "dall-e",
                                    "davinci",
                                    "embedding",
                                    "tts",
                                    "whisper",
                                ]
                            )
                        )
                    ]
                )

        return merged_list

    models = {"data": merge_models_lists(map(extract_data, responses))}
    log.debug(f"models: {models}")

    request.app.state.OPENAI_MODELS = {model["id"]: model for model in models["data"]}
    return models


@router.get("/models")
@router.get("/models/{url_idx}")
async def get_models(
    request: Request, url_idx: Optional[int] = None, user=Depends(get_verified_user)
):
    models = {
        "data": [],
    }

    if url_idx is None:
        models = await get_all_models(request, user=user)
    else:
        url = request.app.state.config.OPENAI_API_BASE_URLS[url_idx]
        key = request.app.state.config.OPENAI_API_KEYS[url_idx]

        r = None
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST)
        ) as session:
            try:
                async with session.get(
                    f"{url}/models",
                    headers=_openai_headers(url, key, user),
                ) as r:
                    if r.status != 200:
                        # Extract response error details if available
                        error_detail = f"HTTP Error: {r.status}"
                        res = await r.json()
                        if "error" in res:
                            error_detail = f"External Error: {res['error']}"
                        raise Exception(error_detail)

                    response_data = await r.json()

                    # Check if we're calling OpenAI API based on the URL
                    if "api.openai.com" in url:
                        # Filter models according to the specified conditions
                        response_data["data"] = [
                            model
                            for model in response_data.get("data", [])
                            if not any(
                                name in model["id"]
                                for name in [
                                    "babbage",
                                    "dall-e",
                                    "davinci",
                                    "embedding",
                                    "tts",
                                    "whisper",
                                ]
                            )
                        ]

                    models = response_data
            except aiohttp.ClientError as e:
                # ClientError covers all aiohttp requests issues
                log.exception(f"Client error: {str(e)}")
                raise HTTPException(
                    status_code=500, detail="Open WebUI: Server Connection Error"
                )
            except Exception as e:
                log.exception(f"Unexpected error: {e}")
                error_detail = f"Unexpected error: {str(e)}"
                raise HTTPException(status_code=500, detail=error_detail)

    if user.role == "user" and not BYPASS_MODEL_ACCESS_CONTROL:
        models["data"] = await get_filtered_models(models, user)

    return models


class ConnectionVerificationForm(BaseModel):
    url: str
    key: str


@router.post("/verify")
async def verify_connection(
    form_data: ConnectionVerificationForm, user=Depends(get_admin_user)
):
    url = form_data.url
    key = form_data.key

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST)
    ) as session:
        try:
            async with session.get(
                f"{url}/models",
                headers=_openai_headers(url, key, user),
            ) as r:
                if r.status != 200:
                    # Extract response error details if available
                    error_detail = f"HTTP Error: {r.status}"
                    res = await r.json()
                    if "error" in res:
                        error_detail = f"External Error: {res['error']}"
                    raise Exception(error_detail)

                response_data = await r.json()
                return response_data

        except aiohttp.ClientError as e:
            # ClientError covers all aiohttp requests issues
            log.exception(f"Client error: {str(e)}")
            raise HTTPException(
                status_code=500, detail="Open WebUI: Server Connection Error"
            )
        except Exception as e:
            log.exception(f"Unexpected error: {e}")
            error_detail = f"Unexpected error: {str(e)}"
            raise HTTPException(status_code=500, detail=error_detail)


def connection_index_for_model(request: Request, model_id: str) -> Optional[int]:
    """Which configured connection should serve this base model id.

    An empty model allowlist accepts any id. A connection with a prefix lists
    its models as ``{prefix}.{id}``, so it serves only ids with its prefix, and
    such an id goes to it before any unprefixed connection. Among equals the
    last matching connection wins, matching the previous full-catalog merge.
    """
    if not model_id:
        return None
    urls = request.app.state.config.OPENAI_API_BASE_URLS or []
    configs = request.app.state.config.OPENAI_API_CONFIGS or {}
    found = None
    found_by_prefix = None
    for idx, url in enumerate(urls):
        api_config = configs.get(str(idx), configs.get(url, {})) or {}
        if not api_config.get("enable", True):
            continue
        prefix_id = api_config.get("prefix_id")
        bare = model_id
        if prefix_id:
            if not model_id.startswith(f"{prefix_id}."):
                continue
            bare = model_id[len(prefix_id) + 1 :]
        allowed = api_config.get("model_ids") or []
        if allowed and bare not in allowed and model_id not in allowed:
            continue
        if prefix_id:
            found_by_prefix = idx
        else:
            found = idx
    return found_by_prefix if found_by_prefix is not None else found


def fallback_model_error(
    request: Request, base_model_id: Optional[str], fallback_model_id: Optional[str]
) -> Optional[str]:
    """Why a model cannot use this backup, or None when it can.

    A backup must be served by a connection other than the model's own, or a
    failing provider would be retried with itself.
    """
    if not fallback_model_id:
        return None
    fallback_idx = connection_index_for_model(request, fallback_model_id)
    if fallback_idx is None:
        return "The fallback model is not served by any connection."
    if fallback_idx == connection_index_for_model(request, base_model_id):
        return "The fallback model must come from a different connection than the base model."
    return None


def base_model_id_for(model_info, model_id: str) -> str:
    """The upstream model id a wrapper model forwards to, else ``model_id``."""
    if model_info and model_info.base_model_id:
        return model_info.base_model_id
    return model_id


_CONTEXT_WINDOW_TTL = 3600
_context_windows: dict = {"at": float("-inf"), "by_id": {}}


async def context_window_for(request: Request, user, model_id: str) -> Optional[int]:
    """The model's context window in tokens from the provider's model list.

    The list is fetched at most once an hour per process; a failed fetch keeps
    the previous list.
    """
    if time.monotonic() - _context_windows["at"] > _CONTEXT_WINDOW_TTL:
        _context_windows["at"] = time.monotonic()
        try:
            models = (await get_all_models(request, user=user))["data"]
        except Exception:
            log.warning("Could not fetch model list for context windows", exc_info=True)
            models = []
        by_id = {m["id"]: m["context_length"] for m in models if m.get("context_length")}
        if by_id:
            _context_windows["by_id"] = by_id
    base_model_id = base_model_id_for(Models.get_model_by_id(model_id), model_id)
    return _context_windows["by_id"].get(base_model_id)


def api_config_for_index(request: Request, idx: int) -> dict:
    configs = request.app.state.config.OPENAI_API_CONFIGS or {}
    if str(idx) in configs:
        config = configs.get(str(idx))
    else:
        # Legacy support
        config = configs.get(request.app.state.config.OPENAI_API_BASE_URLS[idx])
    return config or {}


def connection_name(request: Request, idx: int) -> str:
    """A connection's name as an admin set it, else its URL's host."""
    name = (api_config_for_index(request, idx).get("name") or "").strip()
    if name:
        return name
    url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
    return urlparse(url).hostname or url


def model_call_tracing_style_for_model(request: Request, model_id: str) -> str:
    """Tracing style of the connection that generate_chat_completion will use.

    Resolves the model to its connection the same way generate_chat_completion
    does. The model lookup is skipped while tracing is off or no connection
    sets a provider style.
    """
    if not tracing_enabled():
        return MODEL_CALL_TRACING_APP
    configs = request.app.state.config.OPENAI_API_CONFIGS or {}
    if all(
        model_call_tracing_style(config) == MODEL_CALL_TRACING_APP
        for config in configs.values()
        if isinstance(config, dict)
    ):
        return MODEL_CALL_TRACING_APP
    base_model_id = base_model_id_for(Models.get_model_by_id(model_id), model_id)
    idx = connection_index_for_model(request, base_model_id)
    if idx is None:
        return MODEL_CALL_TRACING_APP
    return model_call_tracing_style(api_config_for_index(request, idx))


def provider_trace_style(metadata: Optional[dict], api_config: dict) -> str:
    """The provider style to send fields for, else "app".

    utils.chat carries the style it decided in the call metadata. A provider
    style applies only when the connection that serves the call is configured
    with the same style, so a client-supplied value alone adds nothing.
    """
    carried = model_call_tracing_style(
        metadata if isinstance(metadata, dict) else None, warn_unknown=False
    )
    if carried != MODEL_CALL_TRACING_APP and carried == model_call_tracing_style(
        api_config
    ):
        return carried
    return MODEL_CALL_TRACING_APP


class ProviderCall(NamedTuple):
    url: str
    key: str
    payload: str
    chat_id: Optional[str]
    url_idx: int
    # The model's backup when this call goes to its own provider, else None.
    fallback_model_id: Optional[str]
    # The connection's name as users see it in errors.
    provider: str = ""
    # When this is a chat's own reply call, not a task such as titling: its
    # usage context, which its cache keep-alives are recorded with.
    reply_usage: Optional[dict] = None
    # Whether the call carries prompt cache markers.
    cached: bool = False

    # loguru's exception tracebacks print this repr, so it must not show the key.
    def __repr__(self) -> str:
        fields = self._asdict()
        fields["key"] = f"...{self.key[-4:]}" if len(self.key) > 8 else "***"
        return f"ProviderCall({', '.join(f'{k}={v!r}' for k, v in fields.items())})"


def prepare_provider_call(
    request: Request,
    form_data: dict,
    user,
    bypass_filter: bool,
    upstream_model_id: Optional[str] = None,
) -> ProviderCall:
    """Check the model and build the provider request for one model call.

    With ``upstream_model_id`` the call is built for that model instead of
    the model's base model, keeping the model's own prompt and parameters.
    That is how a call is resent to the model's backup.

    Synchronous: it reads the model row and the user's organizations, and
    serializes the whole conversation. Callers on the event loop run it in a
    thread. Raises HTTPException when the user cannot use the model.
    """
    payload = {**form_data}
    # The style travels only in metadata, which is never sent upstream.
    metadata = payload.pop("metadata", None)
    payload.pop(MODEL_CALL_TRACING_KEY, None)
    chat_id = (metadata or {}).get("chat_id") if isinstance(metadata, dict) else None

    model_id = form_data.get("model")
    t_db = time.perf_counter()
    model_info = Models.get_model_by_id(model_id)
    log_timing(
        "db.Models.get_model_by_id",
        time.perf_counter() - t_db,
        model_id=model_id,
        chat_id=chat_id,
    )

    # Check model info and override the payload
    if model_info:
        if model_info.base_model_id:
            model_id = base_model_id_for(model_info, model_id)
            payload["model"] = model_id

        params = model_info.params.model_dump()
        payload = apply_model_params_to_body_openai(params, payload)
        payload = apply_model_system_prompt_to_body(params, payload, metadata, user)

        # Check if user has access to the catalog model
        if not bypass_filter:
            from open_webui.models.org_catalog import RESOURCE_MODEL
            from open_webui.models.organizations import Organizations
            from open_webui.utils.catalog import is_usable

            org_ids = Organizations.user_organization_ids(user.id)
            if not any(is_usable(oid, RESOURCE_MODEL, model_info) for oid in org_ids):
                raise HTTPException(
                    status_code=403,
                    detail="Model not found",
                )
    elif not bypass_filter:
        if user.role != "admin":
            raise HTTPException(
                status_code=403,
                detail="Model not found",
            )

    fallback_model_id = None
    if upstream_model_id:
        model_id = upstream_model_id
        payload["model"] = model_id
    elif model_info:
        meta = getattr(model_info, "meta", None)
        fallback_model_id = getattr(meta, "fallback_model_id", None) or None

    t_models = time.perf_counter()
    idx = connection_index_for_model(request, model_id)
    log_timing(
        "openai.connection_for_model",
        time.perf_counter() - t_models,
        chat_id=chat_id,
        model_id=model_id,
        url_idx=idx,
    )
    if idx is None:
        raise HTTPException(
            status_code=404,
            detail="Model not found",
        )
    model = {"id": model_id, "owned_by": "openai", "urlIdx": idx}

    # Get the API config for the model
    api_config = api_config_for_index(request, idx)

    prefix_id = api_config.get("prefix_id", None)
    if prefix_id:
        payload["model"] = payload["model"].replace(f"{prefix_id}.", "")

    # Add user info to the payload if the model is a pipeline
    if "pipeline" in model and model.get("pipeline"):
        payload["user"] = {
            "name": user.name,
            "id": user.id,
            "email": user.email,
            "role": user.role,
        }

    url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
    key = request.app.state.config.OPENAI_API_KEYS[idx]

    # Fix: o1,o3 does not support the "max_tokens" parameter, Modify "max_tokens" to "max_completion_tokens"
    is_o1_o3 = payload["model"].lower().startswith(("o1", "o3-"))
    if is_o1_o3:
        payload = openai_o1_o3_handler(payload)
    elif "api.openai.com" not in url:
        # Remove "max_completion_tokens" from the payload for backward compatibility
        if "max_completion_tokens" in payload:
            payload["max_tokens"] = payload["max_completion_tokens"]
            del payload["max_completion_tokens"]

    if "max_tokens" in payload and "max_completion_tokens" in payload:
        del payload["max_tokens"]

    # Convert the modified body back to JSON
    if "logit_bias" in payload:
        payload["logit_bias"] = json.loads(
            convert_logit_bias_input_to_json(payload["logit_bias"])
        )

    payload = enable_prompt_caching(url, payload, metadata, user)
    cached = "cache_control" in payload
    payload = apply_provider_trace_fields(
        payload,
        provider_trace_style(metadata, api_config),
        user=user,
        metadata=metadata,
    )

    t_dump = time.perf_counter()
    payload = json.dumps(payload)
    log_timing(
        "openai.json_dumps_payload",
        time.perf_counter() - t_dump,
        chat_id=chat_id,
        payload_bytes=len(payload),
    )

    return ProviderCall(
        url,
        key,
        payload,
        chat_id,
        idx,
        fallback_model_id,
        connection_name(request, idx),
        (
            resolve_usage_context(request, form_data, user)
            if chat_id and not metadata.get("task")
            else None
        ),
        cached,
    )


# A model with a backup has its call resent to the backup whenever its provider
# fails before replying: no connection, a timeout, or any error status.
# Providers disagree on what a status means (OpenRouter reports a spent key
# limit as 403) and the backup has its own key, account and models, so even a
# rejected request gets one more try there.
PROVIDER_CONNECT_TIMEOUT_S = 10
# After a failure of the provider itself, calls for models with a backup go to
# the backup first for this long. Models without a backup keep calling the
# provider.
PROVIDER_DOWN_S = 60
# Statuses that reject one request rather than show the provider failing.
REQUEST_ERROR_STATUSES = (400, 404, 413, 422)
# A model without a backup has a call that hit a provider server error resent
# once to the same provider after this wait.
PROVIDER_RETRY_DELAY_S = 1
# Longest provider error message shown to the user as the provider wrote it.
PROVIDER_MESSAGE_MAX_CHARS = 500
_HTML_RE = re.compile(r"<\s*(!doctype|html|head|body)\b", re.IGNORECASE)

# Provider URL -> time.monotonic() until which it counts as down.
_provider_down_until: dict[str, float] = {}


def _provider_failed(status_code: int) -> bool:
    return status_code not in REQUEST_ERROR_STATUSES


def provider_error_detail(status: Optional[int], body, provider: str) -> str:
    """The error a user sees when a model call fails.

    A provider's own message is kept only for a request it refused (402 out of
    credits, 429 rate limited, ...) and only when it is short plain text. A
    server error, an HTML error page or a long body gets a short line naming
    the provider instead; the raw body stays in the logs.
    """
    name = f"The model provider ({provider})" if provider else "The model provider"
    if status is None:
        return f"{name} could not be reached. Try again in a moment."
    if status >= 500:
        return f"{name} had a temporary error. Try again in a moment."
    message = body.get("error") if isinstance(body, dict) else None
    if isinstance(message, dict):
        message = message.get("message")
    if (
        isinstance(message, str)
        and message.strip()
        and len(message) <= PROVIDER_MESSAGE_MAX_CHARS
        and not _HTML_RE.search(message)
    ):
        return message
    return f"{name} returned an error ({status})."


def provider_error_text(body) -> str:
    """The provider's error, truncated, for logs: only its `error` field from
    a JSON body, never the rest of the body."""
    if isinstance(body, dict):
        body = body.get("error", "")
        if not isinstance(body, str):
            body = json.dumps(body, ensure_ascii=False)
    return str(body)[:PROVIDER_MESSAGE_MAX_CHARS]


def _reply_backups(request) -> Optional[set]:
    """Models whose calls in this reply have switched to their backup.

    Every model call for one reply, its tool rounds included, gets the same
    request, so the set lives on request.state.
    """
    state = getattr(request, "state", None)
    if state is None:
        return None
    backups = getattr(state, "provider_backups", None)
    if backups is None:
        backups = set()
        state.provider_backups = backups
    return backups


@router.post("/chat/completions")
async def generate_chat_completion(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
    bypass_filter: Optional[bool] = False,
):
    if BYPASS_MODEL_ACCESS_CONTROL:
        bypass_filter = True

    call = await asyncio.to_thread(
        prepare_provider_call, request, form_data, user, bypass_filter
    )
    if not call.fallback_model_id:
        try:
            return await _send_provider_call(call, user)
        except HTTPException as e:
            if e.status_code < 500:
                raise
            log.warning(
                "Provider %s failed with %s for %s chat_id=%s, retrying once",
                call.url,
                e.status_code,
                form_data.get("model"),
                call.chat_id,
            )
            await asyncio.sleep(PROVIDER_RETRY_DELAY_S)
            return await _send_provider_call(call, user)

    model_id = form_data.get("model")
    backups = _reply_backups(request)
    order = [None, call.fallback_model_id]
    if (backups is not None and model_id in backups) or (
        time.monotonic() < _provider_down_until.get(call.url, 0)
    ):
        order.reverse()

    primary_error = None
    backup_error = None
    for upstream_model_id in order:
        attempt = call
        if upstream_model_id:
            try:
                attempt = await asyncio.to_thread(
                    prepare_provider_call,
                    request,
                    form_data,
                    user,
                    bypass_filter,
                    upstream_model_id=upstream_model_id,
                )
            except HTTPException as e:
                log.warning(
                    "Fallback model %s for %s cannot be used: %s",
                    upstream_model_id,
                    model_id,
                    e.detail,
                )
                continue
        try:
            response = await _send_provider_call(attempt, user)
        except HTTPException as e:
            if _provider_failed(e.status_code):
                _provider_down_until[attempt.url] = time.monotonic() + PROVIDER_DOWN_S
            log.warning(
                "Provider %s failed with %s for %s chat_id=%s: %s",
                attempt.url,
                e.status_code,
                model_id,
                attempt.chat_id,
                getattr(e, "provider_error", ""),
            )
            if upstream_model_id:
                backup_error = e
            else:
                primary_error = e
            continue

        _provider_down_until.pop(attempt.url, None)
        if backups is not None:
            if upstream_model_id:
                backups.add(model_id)
            else:
                backups.discard(model_id)
        return response

    raise primary_error or backup_error


def resent_payload(
    call: ProviderCall,
    max_tokens: int,
    generation_name: str,
    extra_messages=(),
    stream: bool = False,
) -> str:
    """The call's request again, with messages added after it.

    The request up to those messages is unchanged, so it reads the call's
    prompt cache.
    """
    body = json.loads(call.payload)
    if extra_messages:
        body["messages"] = [*body.get("messages", []), *extra_messages]
    body.pop("stream_options", None)
    body.pop("max_completion_tokens", None)
    body.update(stream=stream, max_tokens=max_tokens)
    if stream:
        body["stream_options"] = {"include_usage": True}
    if isinstance(body.get("trace"), dict):
        body["trace"]["generation_name"] = generation_name
    return json.dumps(body)


def _cache_keepalive_sender(call: ProviderCall, user):
    """Re-sends the call capped at one output token, which reads its prompt
    cache, and records the usage under the source ``cache_keepalive``."""

    async def send():
        # 1, not 0: OpenRouter drops a cap of 0 and generates the whole reply.
        payload = resent_payload(call, 1, "cache-keepalive")
        response = await _send_provider_call(
            call._replace(payload=payload, reply_usage=None), user
        )
        cache_keepalive.touch(call.chat_id)
        await bind_usage_to_response(
            response, {**call.reply_usage, "source": "cache_keepalive"}
        )

    return send


async def resend_last_call(
    chat_id: str,
    user,
    message_id: str,
    extra_messages: list,
    max_tokens: int,
    usage_context: dict,
    stream: bool = False,
):
    """Re-send the chat's last reply call with messages added after it.

    Only while that call is for message_id and its prompt cache is alive;
    otherwise None. The caller has checked that user may make the call; its
    usage is recorded with usage_context. Returns the reply (a stream with
    stream) and the size of the request sent.
    """
    call = cache_keepalive.warm_call(chat_id)
    if call is None or (call.reply_usage or {}).get("message_id") != message_id:
        return None
    payload = await asyncio.to_thread(
        resent_payload, call, max_tokens, "chat-compaction", extra_messages, stream
    )
    response = await _send_provider_call(
        call._replace(payload=payload, reply_usage=None), user
    )
    cache_keepalive.touch(chat_id)
    return await bind_usage_to_response(response, usage_context), len(payload)


async def _send_provider_call(call: ProviderCall, user):
    """Send one model call to its provider and return the reply or stream.

    Raises HTTPException with the provider's status, or 500 when it could
    not be reached.
    """
    if call.reply_usage is not None:
        cache_keepalive.restart(
            call.chat_id,
            _cache_keepalive_sender(call, user) if call.cached else None,
            call.reply_usage["source"],
            last_call=call if call.cached else None,
        )

    # No local for the key: loguru tracebacks print local values, but not call.key.
    url, payload, chat_id = call.url, call.payload, call.chat_id

    r = None
    session = None
    streaming = False
    response = None

    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(
                total=AIOHTTP_CLIENT_TIMEOUT, sock_connect=PROVIDER_CONNECT_TIMEOUT_S
            ),
        )

        t_post = time.perf_counter()
        r = await session.request(
            method="POST",
            url=f"{url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {call.key}",
                "Content-Type": "application/json",
                **(
                    {
                        "HTTP-Referer": "https://weather-skills.sheerwater.rhizaresearch.org/",
                        "X-Title": "Weather Skills",
                    }
                    if "openrouter.ai" in url
                    else {}
                ),
                **(
                    {
                        "X-OpenWebUI-User-Name": user.name,
                        "X-OpenWebUI-User-Id": user.id,
                        "X-OpenWebUI-User-Email": user.email,
                        "X-OpenWebUI-User-Role": user.role,
                    }
                    if ENABLE_FORWARD_USER_INFO_HEADERS
                    else {}
                ),
            },
        )
        log_timing(
            "openai.provider_post_until_headers",
            time.perf_counter() - t_post,
            chat_id=chat_id,
            status=r.status,
            sse="text/event-stream" in (r.headers.get("Content-Type") or ""),
        )

        # Check if response is SSE
        if "text/event-stream" in r.headers.get("Content-Type", ""):
            streaming = True
            return StreamingResponse(
                r.content,
                status_code=r.status,
                headers=dict(r.headers),
                background=BackgroundTask(
                    cleanup_response, response=r, session=session
                ),
            )
        else:
            try:
                response = await r.json()
            except Exception as e:
                log.error(e)
                response = await r.text()

            if r.status >= 400:
                log.error(
                    "Upstream chat completion %s from %s cf-ray=%s chat_id=%s: %s",
                    r.status,
                    url,
                    r.headers.get("cf-ray"),
                    chat_id,
                    provider_error_text(response),
                )

            r.raise_for_status()
            return response
    except Exception as e:
        log.exception(e)
        error = HTTPException(
            status_code=r.status if r else 500,
            detail=provider_error_detail(
                r.status if r and r.status >= 400 else None, response, call.provider
            ),
        )
        # Read by the fallback warning and the Langfuse error span.
        error.provider_error = (
            provider_error_text(response) if r and r.status >= 400 else ""
        )
        raise error
    finally:
        if not streaming and session:
            if r:
                r.close()
            await session.close()


@router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy(path: str, request: Request, user=Depends(get_verified_user)):
    """
    Deprecated: proxy all requests to OpenAI API
    """

    body = await request.body()

    idx = 0
    url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
    key = request.app.state.config.OPENAI_API_KEYS[idx]

    r = None
    session = None
    streaming = False

    try:
        session = aiohttp.ClientSession(trust_env=True)
        r = await session.request(
            method=request.method,
            url=f"{url}/{path}",
            data=body,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                **(
                    {
                        "X-OpenWebUI-User-Name": user.name,
                        "X-OpenWebUI-User-Id": user.id,
                        "X-OpenWebUI-User-Email": user.email,
                        "X-OpenWebUI-User-Role": user.role,
                    }
                    if ENABLE_FORWARD_USER_INFO_HEADERS
                    else {}
                ),
            },
        )
        r.raise_for_status()

        # Check if response is SSE
        if "text/event-stream" in r.headers.get("Content-Type", ""):
            streaming = True
            return StreamingResponse(
                r.content,
                status_code=r.status,
                headers=dict(r.headers),
                background=BackgroundTask(
                    cleanup_response, response=r, session=session
                ),
            )
        else:
            response_data = await r.json()
            return response_data

    except Exception as e:
        log.exception(e)

        detail = None
        if r is not None:
            try:
                res = await r.json()
                log.error(res)
                if "error" in res:
                    detail = f"External: {res['error']['message'] if 'message' in res['error'] else res['error']}"
            except Exception:
                detail = f"External: {e}"
        raise HTTPException(
            status_code=r.status if r else 500,
            detail=detail if detail else "Open WebUI: Server Connection Error",
        )
    finally:
        if not streaming and session:
            if r:
                r.close()
            await session.close()
