import asyncio
import gc
import inspect
import json
import logging
import mimetypes
import os
import shutil
import sys
import threading
import time
import random

from contextlib import asynccontextmanager
from urllib.parse import urlencode, parse_qs, urlparse
from pydantic import BaseModel
from sqlalchemy import text

from dataclasses import dataclass
from typing import Optional
from aiocache import cached
import aiohttp
import requests


from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
    applications,
    BackgroundTasks,
)

from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html

from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import Response, StreamingResponse


from open_webui.utils import logger
from open_webui.utils.precompressed_static import ImageCachedStaticFiles, PrecompressedStaticFiles
from open_webui.utils.pyodide_assets import (
    PyodidePackageStaticFiles,
    should_spa_fallback,
)
from open_webui.utils.audit import AuditLevel, AuditLoggingMiddleware
from open_webui.utils.gzip_json import GZipJSONMiddleware
from open_webui.utils.app_email import smtp_is_configured
from open_webui.utils.logger import start_logger
from open_webui.socket.main import (
    app as socket_app,
    get_event_emitter,
    periodic_usage_pool_cleanup,
)
from open_webui.routers import (
    audio,
    images,
    openai,
    retrieval,
    pipelines,
    tasks,
    auths,
    chats,
    folders,
    configs,
    groups,
    organizations,
    invitations,
    automations,
    artifacts,
    shares,
    tool_runner,
    secrets,
    preferences,
    skills,
    files,
    functions,
    memories,
    models,
    knowledge,
    prompts,
    evaluations,
    tools,
    users,
    usage,
    utils,
)

from open_webui.routers.retrieval import (
    get_embedding_function,
    get_ef,
    get_rf,
)

from open_webui.internal.db import Session, engine, get_db

from open_webui.models.functions import Functions
from open_webui.models.models import Models
from open_webui.models.users import UserModel, Users
from open_webui.models.chats import Chats
from open_webui.models.organizations import Organizations

from open_webui.config import (
    LICENSE_KEY,
    # Ollama
    ENABLE_OLLAMA_API,
    OLLAMA_BASE_URLS,
    OLLAMA_API_CONFIGS,
    # OpenAI
    ENABLE_OPENAI_API,
    ONEDRIVE_CLIENT_ID,
    OPENAI_API_BASE_URLS,
    OPENAI_API_KEYS,
    OPENAI_API_CONFIGS,
    # Direct Connections
    ENABLE_DIRECT_CONNECTIONS,
    # Tool Server Configs
    TOOL_SERVER_CONNECTIONS,
    # Code Execution
    ENABLE_CODE_EXECUTION,
    CODE_EXECUTION_ENGINE,
    CODE_EXECUTION_JUPYTER_URL,
    CODE_EXECUTION_JUPYTER_AUTH,
    CODE_EXECUTION_JUPYTER_AUTH_TOKEN,
    CODE_EXECUTION_JUPYTER_AUTH_PASSWORD,
    CODE_EXECUTION_JUPYTER_TIMEOUT,
    ENABLE_CODE_INTERPRETER,
    CODE_INTERPRETER_ENGINE,
    CODE_INTERPRETER_PROMPT_TEMPLATE,
    RENDERING_PROMPT,
    CODE_INTERPRETER_JUPYTER_URL,
    CODE_INTERPRETER_JUPYTER_AUTH,
    CODE_INTERPRETER_JUPYTER_AUTH_TOKEN,
    CODE_INTERPRETER_JUPYTER_AUTH_PASSWORD,
    CODE_INTERPRETER_JUPYTER_TIMEOUT,
    EMAIL_TOOL_SMTP_HOST,
    EMAIL_TOOL_SMTP_PORT,
    EMAIL_TOOL_SMTP_USERNAME,
    EMAIL_TOOL_SMTP_PASSWORD,
    EMAIL_TOOL_SMTP_USE_TLS,
    EMAIL_TOOL_FROM_EMAIL,
    # Image
    AUTOMATIC1111_API_AUTH,
    AUTOMATIC1111_BASE_URL,
    AUTOMATIC1111_CFG_SCALE,
    AUTOMATIC1111_SAMPLER,
    AUTOMATIC1111_SCHEDULER,
    COMFYUI_BASE_URL,
    COMFYUI_API_KEY,
    COMFYUI_WORKFLOW,
    COMFYUI_WORKFLOW_NODES,
    ENABLE_IMAGE_GENERATION,
    ENABLE_IMAGE_PROMPT_GENERATION,
    IMAGE_GENERATION_ENGINE,
    IMAGE_GENERATION_MODEL,
    IMAGE_SIZE,
    IMAGE_STEPS,
    IMAGES_OPENAI_API_BASE_URL,
    IMAGES_OPENAI_API_KEY,
    IMAGES_GEMINI_API_BASE_URL,
    IMAGES_GEMINI_API_KEY,
    # Audio
    AUDIO_STT_ENGINE,
    AUDIO_STT_MODEL,
    AUDIO_STT_OPENAI_API_BASE_URL,
    AUDIO_STT_OPENAI_API_KEY,
    AUDIO_STT_AZURE_API_KEY,
    AUDIO_STT_AZURE_REGION,
    AUDIO_STT_AZURE_LOCALES,
    AUDIO_TTS_API_KEY,
    AUDIO_TTS_ENGINE,
    AUDIO_TTS_MODEL,
    AUDIO_TTS_OPENAI_API_BASE_URL,
    AUDIO_TTS_OPENAI_API_KEY,
    AUDIO_TTS_SPLIT_ON,
    AUDIO_TTS_VOICE,
    AUDIO_TTS_AZURE_SPEECH_REGION,
    AUDIO_TTS_AZURE_SPEECH_OUTPUT_FORMAT,
    PLAYWRIGHT_WS_URL,
    PLAYWRIGHT_TIMEOUT,
    FIRECRAWL_API_BASE_URL,
    FIRECRAWL_API_KEY,
    WEB_LOADER_ENGINE,
    WHISPER_MODEL,
    WHISPER_VAD_FILTER,
    DEEPGRAM_API_KEY,
    WHISPER_MODEL_AUTO_UPDATE,
    WHISPER_MODEL_DIR,
    # Retrieval
    RAG_TEMPLATE,
    DEFAULT_RAG_TEMPLATE,
    RAG_FULL_CONTEXT,
    BYPASS_EMBEDDING_AND_RETRIEVAL,
    RAG_EMBEDDING_MODEL,
    RAG_EMBEDDING_MODEL_AUTO_UPDATE,
    RAG_EMBEDDING_MODEL_TRUST_REMOTE_CODE,
    RAG_RERANKING_MODEL,
    RAG_RERANKING_MODEL_AUTO_UPDATE,
    RAG_RERANKING_MODEL_TRUST_REMOTE_CODE,
    RAG_EMBEDDING_ENGINE,
    RAG_EMBEDDING_BATCH_SIZE,
    RAG_RELEVANCE_THRESHOLD,
    RAG_FILE_MAX_COUNT,
    RAG_FILE_MAX_SIZE,
    RAG_OPENAI_API_BASE_URL,
    RAG_OPENAI_API_KEY,
    RAG_OLLAMA_BASE_URL,
    RAG_OLLAMA_API_KEY,
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    CONTENT_EXTRACTION_ENGINE,
    TIKA_SERVER_URL,
    DOCLING_SERVER_URL,
    DOCUMENT_INTELLIGENCE_ENDPOINT,
    DOCUMENT_INTELLIGENCE_KEY,
    MISTRAL_OCR_API_KEY,
    RAG_TOP_K,
    RAG_TOP_K_RERANKER,
    RAG_TEXT_SPLITTER,
    TIKTOKEN_ENCODING_NAME,
    PDF_EXTRACT_IMAGES,
    YOUTUBE_LOADER_LANGUAGE,
    YOUTUBE_LOADER_PROXY_URL,
    # Retrieval (Web Search)
    ENABLE_WEB_SEARCH,
    WEB_SEARCH_TOOL_DESCRIPTION,
    WEB_SEARCH_ENGINE,
    BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL,
    WEB_SEARCH_RESULT_COUNT,
    WEB_SEARCH_CONCURRENT_REQUESTS,
    WEB_SEARCH_TRUST_ENV,
    WEB_SEARCH_DOMAIN_FILTER_LIST,
    JINA_API_KEY,
    SEARCHAPI_API_KEY,
    SEARCHAPI_ENGINE,
    SERPAPI_API_KEY,
    SERPAPI_ENGINE,
    SEARXNG_QUERY_URL,
    SERPER_API_KEY,
    SERPLY_API_KEY,
    SERPSTACK_API_KEY,
    SERPSTACK_HTTPS,
    TAVILY_API_KEY,
    TAVILY_EXTRACT_DEPTH,
    BING_SEARCH_V7_ENDPOINT,
    BING_SEARCH_V7_SUBSCRIPTION_KEY,
    BRAVE_SEARCH_API_KEY,
    EXA_API_KEY,
    PERPLEXITY_API_KEY,
    SOUGOU_API_SID,
    SOUGOU_API_SK,
    KAGI_SEARCH_API_KEY,
    MOJEEK_SEARCH_API_KEY,
    BOCHA_SEARCH_API_KEY,
    GOOGLE_PSE_API_KEY,
    GOOGLE_PSE_ENGINE_ID,
    GOOGLE_DRIVE_CLIENT_ID,
    GOOGLE_DRIVE_API_KEY,
    ONEDRIVE_CLIENT_ID,
    ENABLE_RAG_HYBRID_SEARCH,
    ENABLE_RAG_LOCAL_WEB_FETCH,
    ENABLE_WEB_LOADER_SSL_VERIFICATION,
    ENABLE_GOOGLE_DRIVE_INTEGRATION,
    ENABLE_ONEDRIVE_INTEGRATION,
    UPLOAD_DIR,
    # WebUI
    WEBUI_AUTH,
    WEBUI_NAME,
    WEBUI_BANNERS,
    WEBHOOK_URL,
    ADMIN_EMAIL,
    SHOW_ADMIN_DETAILS,
    JWT_EXPIRES_IN,
    ENABLE_SIGNUP,
    ENABLE_LOGIN_FORM,
    ENABLE_API_KEY,
    ENABLE_API_KEY_ENDPOINT_RESTRICTIONS,
    API_KEY_ALLOWED_ENDPOINTS,
    ENABLE_CHANNELS,
    ENABLE_COMMUNITY_SHARING,
    ENABLE_MESSAGE_RATING,
    ENABLE_EVALUATION_ARENA_MODELS,
    USER_PERMISSIONS,
    DEFAULT_USER_ROLE,
    DEFAULT_PROMPT_SUGGESTIONS,
    DEFAULT_MODELS,
    DEFAULT_ARENA_MODEL,
    MODEL_ORDER_LIST,
    EVALUATION_ARENA_MODELS,
    # WebUI (OAuth)
    ENABLE_OAUTH_SIGNUP,
    OAUTH_MERGE_ACCOUNTS_BY_EMAIL,
    OAUTH_ALLOWED_DOMAINS,
    ENABLE_OAUTH_ROLE_MANAGEMENT,
    OAUTH_ROLES_CLAIM,
    OAUTH_EMAIL_CLAIM,
    OAUTH_PICTURE_CLAIM,
    OAUTH_USERNAME_CLAIM,
    OAUTH_ALLOWED_ROLES,
    OAUTH_ADMIN_ROLES,
    # WebUI (LDAP)
    ENABLE_LDAP,
    LDAP_SERVER_LABEL,
    LDAP_SERVER_HOST,
    LDAP_SERVER_PORT,
    LDAP_ATTRIBUTE_FOR_MAIL,
    LDAP_ATTRIBUTE_FOR_USERNAME,
    LDAP_SEARCH_FILTERS,
    LDAP_SEARCH_BASE,
    LDAP_APP_DN,
    LDAP_APP_PASSWORD,
    LDAP_USE_TLS,
    LDAP_CA_CERT_FILE,
    LDAP_CIPHERS,
    # Misc
    ENV,
    CACHE_DIR,
    STATIC_DIR,
    FRONTEND_BUILD_DIR,
    CORS_ALLOW_ORIGIN,
    DEFAULT_LOCALE,
    OAUTH_PROVIDERS,
    WEBUI_URL,
    # Admin
    ENABLE_ADMIN_CHAT_ACCESS,
    ENABLE_ADMIN_EXPORT,
    # Tasks
    TASK_MODEL,
    TASK_MODEL_EXTERNAL,
    ENABLE_TAGS_GENERATION,
    ENABLE_TITLE_GENERATION,
    ENABLE_SEARCH_QUERY_GENERATION,
    ENABLE_RETRIEVAL_QUERY_GENERATION,
    ENABLE_AUTOCOMPLETE_GENERATION,
    TITLE_GENERATION_PROMPT_TEMPLATE,
    TAGS_GENERATION_PROMPT_TEMPLATE,
    IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE,
    TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE,
    QUERY_GENERATION_PROMPT_TEMPLATE,
    AUTOCOMPLETE_GENERATION_PROMPT_TEMPLATE,
    AUTOCOMPLETE_GENERATION_INPUT_MAX_LENGTH,
    AppConfig,
    reset_config,
)
from open_webui.env import (
    AUDIT_EXCLUDED_PATHS,
    AUDIT_LOG_LEVEL,
    CHANGELOG,
    REDIS_URL,
    REDIS_SENTINEL_HOSTS,
    REDIS_SENTINEL_PORT,
    GLOBAL_LOG_LEVEL,
    MAX_BODY_LOG_SIZE,
    SAFE_MODE,
    SRC_LOG_LEVELS,
    VERSION,
    WEBUI_BUILD_HASH,
    WEBUI_HELP_EMAIL,
    WEBUI_IMAGE_TAG,
    WEBUI_SECRET_KEY,
    WEBUI_SESSION_COOKIE_SAME_SITE,
    WEBUI_SESSION_COOKIE_SECURE,
    WEBUI_AUTH_TRUSTED_EMAIL_HEADER,
    WEBUI_AUTH_TRUSTED_NAME_HEADER,
    ENABLE_WEBSOCKET_SUPPORT,
    BYPASS_MODEL_ACCESS_CONTROL,
    RESET_CONFIG_ON_START,
    OFFLINE_MODE,
    ENABLE_OTEL,
    EXTERNAL_PWA_MANIFEST_URL,
    tool_runner_enabled,
)


from open_webui.utils.models import (
    get_all_base_models,
    listed_base_model,
    get_catalog_chat_models,
    remember_catalog_model,
    check_model_access,
)
from open_webui.utils.chat import (
    generate_chat_completion as chat_completion_handler,
    chat_completed as chat_completed_handler,
    chat_action as chat_action_handler,
)
from open_webui.utils.middleware import (
    WaitingResponseHeartbeat,
    model_call_error_message,
    reply_error,
    process_chat_payload,
    process_chat_response,
    emit_chat_title_if_needed,
)
from open_webui.utils.chat_timing import StageClock, log_timing
from open_webui.utils.langfuse_tracing import (
    end_chat_trace,
    begin_chat_trace,
    get_client as get_langfuse_client,
    shutdown_langfuse,
)
from open_webui.env import (
    LANGFUSE_ENABLED,
    LOOP_WATCHDOG_ENABLED,
    LOOP_WATCHDOG_STALL_MS,
)
from open_webui.utils.loop_watchdog import LoopWatchdog
from open_webui.utils.access_control import visible_in_organization
from open_webui.utils.catalog import (
    can_create_private,
    can_manage_public,
)
from open_webui.models.org_catalog import RESOURCE_MODEL
from open_webui.utils.organizations import (
    can_write_chat,
    chat_organization_id,
    get_active_organization_id,
)
from open_webui.constants import ERROR_MESSAGES
from open_webui.models.usage import UsageLimitExceeded
from open_webui.utils.usage import check_usage_caps

from open_webui.utils.auth import (
    get_license_data,
    get_http_authorization_cred,
    get_admin_user,
    get_verified_user,
)
from open_webui.utils.oauth import OAuthManager
from open_webui.utils.security_headers import SecurityHeadersMiddleware

from open_webui.tasks import (
    chat_id_for_task,
    create_task,
    list_task_ids_by_chat_id,
    stop_task,
)  # Import from tasks.py

from open_webui.utils.redis import get_sentinels_from_env


if SAFE_MODE:
    print("SAFE MODE ENABLED")
    Functions.deactivate_all_functions()

logging.basicConfig(stream=sys.stdout, level=GLOBAL_LOG_LEVEL)
log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])


class SPAStaticFiles(PrecompressedStaticFiles):
    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except (HTTPException, StarletteHTTPException) as ex:
            if ex.status_code == 404:
                if should_spa_fallback(path):
                    return await super().get_response("index.html", scope)
                raise ex
            raise ex


print(
    rf"""
 ██████╗ ██████╗ ███████╗███╗   ██╗    ██╗    ██╗███████╗██████╗ ██╗   ██╗██╗
██╔═══██╗██╔══██╗██╔════╝████╗  ██║    ██║    ██║██╔════╝██╔══██╗██║   ██║██║
██║   ██║██████╔╝█████╗  ██╔██╗ ██║    ██║ █╗ ██║█████╗  ██████╔╝██║   ██║██║
██║   ██║██╔═══╝ ██╔══╝  ██║╚██╗██║    ██║███╗██║██╔══╝  ██╔══██╗██║   ██║██║
╚██████╔╝██║     ███████╗██║ ╚████║    ╚███╔███╔╝███████╗██████╔╝╚██████╔╝██║
 ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝     ╚══╝╚══╝ ╚══════╝╚═════╝  ╚═════╝ ╚═╝


v{VERSION} - building the best open-source AI user interface.
{f"Commit: {WEBUI_BUILD_HASH}" if WEBUI_BUILD_HASH != "dev-build" else ""}
https://github.com/open-webui/open-webui
"""
)


_retrieval_models_lock = threading.Lock()


def ensure_retrieval_models(app_ref: Optional[FastAPI] = None) -> None:
    """Load local embedding/reranking models once (thread-safe, local cache only when AUTO_UPDATE=false)."""
    target = app_ref or app
    with _retrieval_models_lock:
        if getattr(target.state, "_retrieval_models_ready", False):
            return
        try:
            target.state.ef = get_ef(
                target.state.config.RAG_EMBEDDING_ENGINE,
                target.state.config.RAG_EMBEDDING_MODEL,
                RAG_EMBEDDING_MODEL_AUTO_UPDATE,
            )
            target.state.rf = get_rf(
                target.state.config.RAG_RERANKING_MODEL,
                RAG_RERANKING_MODEL_AUTO_UPDATE,
            )
        except Exception as e:
            log.error(f"Error loading retrieval models: {e}")

        embedding_fn = get_embedding_function(
            target.state.config.RAG_EMBEDDING_ENGINE,
            target.state.config.RAG_EMBEDDING_MODEL,
            target.state.ef,
            (
                target.state.config.RAG_OPENAI_API_BASE_URL
                if target.state.config.RAG_EMBEDDING_ENGINE == "openai"
                else target.state.config.RAG_OLLAMA_BASE_URL
            ),
            (
                target.state.config.RAG_OPENAI_API_KEY
                if target.state.config.RAG_EMBEDDING_ENGINE == "openai"
                else target.state.config.RAG_OLLAMA_API_KEY
            ),
            target.state.config.RAG_EMBEDDING_BATCH_SIZE,
        )
        target.state._embedding_function_impl = embedding_fn
        target.state.EMBEDDING_FUNCTION = embedding_fn
        target.state._retrieval_models_ready = True
        log.info(
            "Retrieval models ready (embedding auto_update=%s)",
            RAG_EMBEDDING_MODEL_AUTO_UPDATE,
        )


def _embedding_function_proxy(query, prefix=None, user=None):
    """Wait for / trigger embedding load on first RAG use if startup bg load isn't done yet."""
    ensure_retrieval_models()
    return app.state._embedding_function_impl(query, prefix=prefix, user=user)


def _resync_skill_packs(app_ref: FastAPI) -> None:
    try:
        from open_webui.utils.skills import resync_all_skill_pack_tools

        result = resync_all_skill_pack_tools(app_ref.state.TOOLS)
        log.info(
            "Skill pack tool resync on startup: synced=%s errors=%s",
            len(result.get("synced") or []),
            len(result.get("errors") or []),
        )
    except Exception:
        log.exception("Skill pack tool resync on startup failed")


def _preload_document_loaders() -> None:
    """Load what parsing an office file first loads, so it is frozen too.

    read_artifact and file uploads parse xlsx, pptx, epub, rst and xml with
    unstructured. Its first use imports about 150k objects and fills
    langdetect's language profiles (about 90k lists). Loaded after the freeze,
    every full GC pass would rescan them.
    """
    import openpyxl  # noqa: F401
    import unstructured.partition.epub  # noqa: F401
    import unstructured.partition.pptx  # noqa: F401
    import unstructured.partition.rst  # noqa: F401
    import unstructured.partition.xlsx  # noqa: F401
    import unstructured.partition.xml  # noqa: F401
    import xlrd  # noqa: F401
    from unstructured.partition.common.lang import detect_languages

    detect_languages("This must be called to load language detection.")


async def _freeze_after(loads) -> None:
    """Freeze what startup built, so full GC passes stop rescanning it.

    Frozen objects are still freed by reference counting; only the cycle
    collector skips them. Collect first so no garbage gets frozen.
    """
    for result in await asyncio.gather(*loads, return_exceptions=True):
        if isinstance(result, BaseException):
            log.error("Startup load failed", exc_info=result)
    gc.collect()
    gc.freeze()
    log.info("gc froze %d startup objects", gc.get_freeze_count())


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_logger()
    from open_webui.utils.chat_realtime import set_main_loop

    # Chat writes run in worker threads; their broadcasts run on this loop.
    set_main_loop(asyncio.get_running_loop())
    watchdog = None
    if LOOP_WATCHDOG_ENABLED:
        watchdog = LoopWatchdog(stall_s=LOOP_WATCHDOG_STALL_MS / 1000)
        watchdog.start()
    if RESET_CONFIG_ON_START:
        reset_config()

    from open_webui.utils.bootstrap import bootstrap_admin_user, provision_from_env

    bootstrap_admin_user()
    # Before yield, so a failure stops startup and requests wait for it.
    await asyncio.to_thread(provision_from_env, app.state.TOOLS)

    if LICENSE_KEY:
        get_license_data(app, LICENSE_KEY)

    asyncio.create_task(periodic_usage_pool_cleanup())
    from open_webui.utils.automation_scheduler import (
        shutdown_scheduler,
        start_scheduler,
    )

    start_scheduler(app)
    # Don't block HTTP listen on HF/model load or skill module imports.
    asyncio.create_task(
        _freeze_after(
            [
                asyncio.to_thread(ensure_retrieval_models, app),
                asyncio.to_thread(_resync_skill_packs, app),
                asyncio.to_thread(_preload_document_loaders),
            ]
        )
    )
    # Importing the Langfuse SDK and building its client takes about half a
    # second. Do it here, off the loop and before serving, not in the first
    # chat turn.
    await asyncio.to_thread(get_langfuse_client)
    yield
    shutdown_langfuse()
    shutdown_scheduler()
    if watchdog:
        await watchdog.stop()


app = FastAPI(
    title="Weather Skills",
    docs_url="/docs" if ENV == "dev" else None,
    openapi_url="/openapi.json" if ENV == "dev" else None,
    redoc_url=None,
    lifespan=lifespan,
)

oauth_manager = OAuthManager(app)

app.state.config = AppConfig(
    redis_url=REDIS_URL,
    redis_sentinels=get_sentinels_from_env(REDIS_SENTINEL_HOSTS, REDIS_SENTINEL_PORT),
)

app.state.WEBUI_NAME = WEBUI_NAME
app.state.LICENSE_METADATA = None


########################################
#
# OPENTELEMETRY
#
########################################

if ENABLE_OTEL:
    from open_webui.utils.telemetry.setup import setup as setup_opentelemetry

    setup_opentelemetry(app=app, db_engine=engine)


########################################
#
# OLLAMA
#
########################################


app.state.config.ENABLE_OLLAMA_API = ENABLE_OLLAMA_API
app.state.config.OLLAMA_BASE_URLS = OLLAMA_BASE_URLS
app.state.config.OLLAMA_API_CONFIGS = OLLAMA_API_CONFIGS

app.state.OLLAMA_MODELS = {}

########################################
#
# OPENAI
#
########################################

app.state.config.ENABLE_OPENAI_API = ENABLE_OPENAI_API
app.state.config.OPENAI_API_BASE_URLS = OPENAI_API_BASE_URLS
app.state.config.OPENAI_API_KEYS = OPENAI_API_KEYS
app.state.config.OPENAI_API_CONFIGS = OPENAI_API_CONFIGS

app.state.OPENAI_MODELS = {}

########################################
#
# TOOL SERVERS
#
########################################

app.state.config.TOOL_SERVER_CONNECTIONS = TOOL_SERVER_CONNECTIONS
app.state.TOOL_SERVERS = []

########################################
#
# DIRECT CONNECTIONS
#
########################################

app.state.config.ENABLE_DIRECT_CONNECTIONS = ENABLE_DIRECT_CONNECTIONS

########################################
#
# WEBUI
#
########################################

app.state.config.WEBUI_URL = WEBUI_URL
app.state.config.ENABLE_SIGNUP = ENABLE_SIGNUP
app.state.config.ENABLE_LOGIN_FORM = ENABLE_LOGIN_FORM

app.state.config.ENABLE_API_KEY = ENABLE_API_KEY
app.state.config.ENABLE_API_KEY_ENDPOINT_RESTRICTIONS = (
    ENABLE_API_KEY_ENDPOINT_RESTRICTIONS
)
app.state.config.API_KEY_ALLOWED_ENDPOINTS = API_KEY_ALLOWED_ENDPOINTS

app.state.config.JWT_EXPIRES_IN = JWT_EXPIRES_IN

app.state.config.SHOW_ADMIN_DETAILS = SHOW_ADMIN_DETAILS
app.state.config.ADMIN_EMAIL = ADMIN_EMAIL


app.state.config.DEFAULT_MODELS = DEFAULT_MODELS
app.state.config.DEFAULT_PROMPT_SUGGESTIONS = DEFAULT_PROMPT_SUGGESTIONS
app.state.config.DEFAULT_USER_ROLE = DEFAULT_USER_ROLE

app.state.config.USER_PERMISSIONS = USER_PERMISSIONS
app.state.config.WEBHOOK_URL = WEBHOOK_URL
app.state.config.BANNERS = WEBUI_BANNERS
app.state.config.MODEL_ORDER_LIST = MODEL_ORDER_LIST


app.state.config.ENABLE_CHANNELS = ENABLE_CHANNELS
app.state.config.ENABLE_COMMUNITY_SHARING = ENABLE_COMMUNITY_SHARING
app.state.config.ENABLE_MESSAGE_RATING = ENABLE_MESSAGE_RATING

app.state.config.ENABLE_EVALUATION_ARENA_MODELS = ENABLE_EVALUATION_ARENA_MODELS
app.state.config.EVALUATION_ARENA_MODELS = EVALUATION_ARENA_MODELS

app.state.config.ENABLE_OAUTH_SIGNUP = ENABLE_OAUTH_SIGNUP
app.state.config.OAUTH_MERGE_ACCOUNTS_BY_EMAIL = OAUTH_MERGE_ACCOUNTS_BY_EMAIL
app.state.config.OAUTH_ALLOWED_DOMAINS = OAUTH_ALLOWED_DOMAINS

app.state.config.OAUTH_USERNAME_CLAIM = OAUTH_USERNAME_CLAIM
app.state.config.OAUTH_PICTURE_CLAIM = OAUTH_PICTURE_CLAIM
app.state.config.OAUTH_EMAIL_CLAIM = OAUTH_EMAIL_CLAIM

app.state.config.ENABLE_OAUTH_ROLE_MANAGEMENT = ENABLE_OAUTH_ROLE_MANAGEMENT
app.state.config.OAUTH_ROLES_CLAIM = OAUTH_ROLES_CLAIM
app.state.config.OAUTH_ALLOWED_ROLES = OAUTH_ALLOWED_ROLES
app.state.config.OAUTH_ADMIN_ROLES = OAUTH_ADMIN_ROLES

app.state.config.ENABLE_LDAP = ENABLE_LDAP
app.state.config.LDAP_SERVER_LABEL = LDAP_SERVER_LABEL
app.state.config.LDAP_SERVER_HOST = LDAP_SERVER_HOST
app.state.config.LDAP_SERVER_PORT = LDAP_SERVER_PORT
app.state.config.LDAP_ATTRIBUTE_FOR_MAIL = LDAP_ATTRIBUTE_FOR_MAIL
app.state.config.LDAP_ATTRIBUTE_FOR_USERNAME = LDAP_ATTRIBUTE_FOR_USERNAME
app.state.config.LDAP_APP_DN = LDAP_APP_DN
app.state.config.LDAP_APP_PASSWORD = LDAP_APP_PASSWORD
app.state.config.LDAP_SEARCH_BASE = LDAP_SEARCH_BASE
app.state.config.LDAP_SEARCH_FILTERS = LDAP_SEARCH_FILTERS
app.state.config.LDAP_USE_TLS = LDAP_USE_TLS
app.state.config.LDAP_CA_CERT_FILE = LDAP_CA_CERT_FILE
app.state.config.LDAP_CIPHERS = LDAP_CIPHERS


app.state.AUTH_TRUSTED_EMAIL_HEADER = WEBUI_AUTH_TRUSTED_EMAIL_HEADER
app.state.AUTH_TRUSTED_NAME_HEADER = WEBUI_AUTH_TRUSTED_NAME_HEADER
app.state.EXTERNAL_PWA_MANIFEST_URL = EXTERNAL_PWA_MANIFEST_URL

app.state.USER_COUNT = None
app.state.TOOLS = {}
app.state.FUNCTIONS = {}

########################################
#
# RETRIEVAL
#
########################################


app.state.config.TOP_K = RAG_TOP_K
app.state.config.TOP_K_RERANKER = RAG_TOP_K_RERANKER
app.state.config.RELEVANCE_THRESHOLD = RAG_RELEVANCE_THRESHOLD
app.state.config.FILE_MAX_SIZE = RAG_FILE_MAX_SIZE
app.state.config.FILE_MAX_COUNT = RAG_FILE_MAX_COUNT


app.state.config.RAG_FULL_CONTEXT = RAG_FULL_CONTEXT
app.state.config.BYPASS_EMBEDDING_AND_RETRIEVAL = BYPASS_EMBEDDING_AND_RETRIEVAL
app.state.config.ENABLE_RAG_HYBRID_SEARCH = ENABLE_RAG_HYBRID_SEARCH
app.state.config.ENABLE_WEB_LOADER_SSL_VERIFICATION = ENABLE_WEB_LOADER_SSL_VERIFICATION

app.state.config.CONTENT_EXTRACTION_ENGINE = CONTENT_EXTRACTION_ENGINE
app.state.config.TIKA_SERVER_URL = TIKA_SERVER_URL
app.state.config.DOCLING_SERVER_URL = DOCLING_SERVER_URL
app.state.config.DOCUMENT_INTELLIGENCE_ENDPOINT = DOCUMENT_INTELLIGENCE_ENDPOINT
app.state.config.DOCUMENT_INTELLIGENCE_KEY = DOCUMENT_INTELLIGENCE_KEY
app.state.config.MISTRAL_OCR_API_KEY = MISTRAL_OCR_API_KEY

app.state.config.TEXT_SPLITTER = RAG_TEXT_SPLITTER
app.state.config.TIKTOKEN_ENCODING_NAME = TIKTOKEN_ENCODING_NAME

app.state.config.CHUNK_SIZE = CHUNK_SIZE
app.state.config.CHUNK_OVERLAP = CHUNK_OVERLAP

app.state.config.RAG_EMBEDDING_ENGINE = RAG_EMBEDDING_ENGINE
app.state.config.RAG_EMBEDDING_MODEL = RAG_EMBEDDING_MODEL
app.state.config.RAG_EMBEDDING_BATCH_SIZE = RAG_EMBEDDING_BATCH_SIZE
app.state.config.RAG_RERANKING_MODEL = RAG_RERANKING_MODEL
app.state.config.RAG_TEMPLATE = RAG_TEMPLATE

app.state.config.RAG_OPENAI_API_BASE_URL = RAG_OPENAI_API_BASE_URL
app.state.config.RAG_OPENAI_API_KEY = RAG_OPENAI_API_KEY

app.state.config.RAG_OLLAMA_BASE_URL = RAG_OLLAMA_BASE_URL
app.state.config.RAG_OLLAMA_API_KEY = RAG_OLLAMA_API_KEY

app.state.config.PDF_EXTRACT_IMAGES = PDF_EXTRACT_IMAGES

app.state.config.YOUTUBE_LOADER_LANGUAGE = YOUTUBE_LOADER_LANGUAGE
app.state.config.YOUTUBE_LOADER_PROXY_URL = YOUTUBE_LOADER_PROXY_URL


app.state.config.ENABLE_WEB_SEARCH = ENABLE_WEB_SEARCH
app.state.config.WEB_SEARCH_TOOL_DESCRIPTION = WEB_SEARCH_TOOL_DESCRIPTION
app.state.config.WEB_SEARCH_ENGINE = WEB_SEARCH_ENGINE
app.state.config.WEB_SEARCH_DOMAIN_FILTER_LIST = WEB_SEARCH_DOMAIN_FILTER_LIST
app.state.config.WEB_SEARCH_RESULT_COUNT = WEB_SEARCH_RESULT_COUNT
app.state.config.WEB_SEARCH_CONCURRENT_REQUESTS = WEB_SEARCH_CONCURRENT_REQUESTS
app.state.config.WEB_LOADER_ENGINE = WEB_LOADER_ENGINE
app.state.config.WEB_SEARCH_TRUST_ENV = WEB_SEARCH_TRUST_ENV
app.state.config.BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL = (
    BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL
)

app.state.config.ENABLE_GOOGLE_DRIVE_INTEGRATION = ENABLE_GOOGLE_DRIVE_INTEGRATION
app.state.config.ENABLE_ONEDRIVE_INTEGRATION = ENABLE_ONEDRIVE_INTEGRATION
app.state.config.SEARXNG_QUERY_URL = SEARXNG_QUERY_URL
app.state.config.GOOGLE_PSE_API_KEY = GOOGLE_PSE_API_KEY
app.state.config.GOOGLE_PSE_ENGINE_ID = GOOGLE_PSE_ENGINE_ID
app.state.config.BRAVE_SEARCH_API_KEY = BRAVE_SEARCH_API_KEY
app.state.config.KAGI_SEARCH_API_KEY = KAGI_SEARCH_API_KEY
app.state.config.MOJEEK_SEARCH_API_KEY = MOJEEK_SEARCH_API_KEY
app.state.config.BOCHA_SEARCH_API_KEY = BOCHA_SEARCH_API_KEY
app.state.config.SERPSTACK_API_KEY = SERPSTACK_API_KEY
app.state.config.SERPSTACK_HTTPS = SERPSTACK_HTTPS
app.state.config.SERPER_API_KEY = SERPER_API_KEY
app.state.config.SERPLY_API_KEY = SERPLY_API_KEY
app.state.config.TAVILY_API_KEY = TAVILY_API_KEY
app.state.config.SEARCHAPI_API_KEY = SEARCHAPI_API_KEY
app.state.config.SEARCHAPI_ENGINE = SEARCHAPI_ENGINE
app.state.config.SERPAPI_API_KEY = SERPAPI_API_KEY
app.state.config.SERPAPI_ENGINE = SERPAPI_ENGINE
app.state.config.JINA_API_KEY = JINA_API_KEY
app.state.config.BING_SEARCH_V7_ENDPOINT = BING_SEARCH_V7_ENDPOINT
app.state.config.BING_SEARCH_V7_SUBSCRIPTION_KEY = BING_SEARCH_V7_SUBSCRIPTION_KEY
app.state.config.EXA_API_KEY = EXA_API_KEY
app.state.config.PERPLEXITY_API_KEY = PERPLEXITY_API_KEY
app.state.config.SOUGOU_API_SID = SOUGOU_API_SID
app.state.config.SOUGOU_API_SK = SOUGOU_API_SK


app.state.config.PLAYWRIGHT_WS_URL = PLAYWRIGHT_WS_URL
app.state.config.PLAYWRIGHT_TIMEOUT = PLAYWRIGHT_TIMEOUT
app.state.config.FIRECRAWL_API_BASE_URL = FIRECRAWL_API_BASE_URL
app.state.config.FIRECRAWL_API_KEY = FIRECRAWL_API_KEY
app.state.config.TAVILY_EXTRACT_DEPTH = TAVILY_EXTRACT_DEPTH

app.state.EMBEDDING_FUNCTION = _embedding_function_proxy
app.state._embedding_function_impl = None
app.state.ef = None
app.state.rf = None
app.state._retrieval_models_ready = False

app.state.YOUTUBE_LOADER_TRANSLATION = None

########################################
#
# CODE EXECUTION
#
########################################

app.state.config.ENABLE_CODE_EXECUTION = ENABLE_CODE_EXECUTION
app.state.config.CODE_EXECUTION_ENGINE = CODE_EXECUTION_ENGINE
app.state.config.CODE_EXECUTION_JUPYTER_URL = CODE_EXECUTION_JUPYTER_URL
app.state.config.CODE_EXECUTION_JUPYTER_AUTH = CODE_EXECUTION_JUPYTER_AUTH
app.state.config.CODE_EXECUTION_JUPYTER_AUTH_TOKEN = CODE_EXECUTION_JUPYTER_AUTH_TOKEN
app.state.config.CODE_EXECUTION_JUPYTER_AUTH_PASSWORD = (
    CODE_EXECUTION_JUPYTER_AUTH_PASSWORD
)
app.state.config.CODE_EXECUTION_JUPYTER_TIMEOUT = CODE_EXECUTION_JUPYTER_TIMEOUT

app.state.config.ENABLE_CODE_INTERPRETER = ENABLE_CODE_INTERPRETER
app.state.config.CODE_INTERPRETER_ENGINE = CODE_INTERPRETER_ENGINE
app.state.config.CODE_INTERPRETER_PROMPT_TEMPLATE = CODE_INTERPRETER_PROMPT_TEMPLATE
app.state.config.RENDERING_PROMPT = RENDERING_PROMPT

app.state.config.CODE_INTERPRETER_JUPYTER_URL = CODE_INTERPRETER_JUPYTER_URL
app.state.config.CODE_INTERPRETER_JUPYTER_AUTH = CODE_INTERPRETER_JUPYTER_AUTH
app.state.config.CODE_INTERPRETER_JUPYTER_AUTH_TOKEN = (
    CODE_INTERPRETER_JUPYTER_AUTH_TOKEN
)
app.state.config.CODE_INTERPRETER_JUPYTER_AUTH_PASSWORD = (
    CODE_INTERPRETER_JUPYTER_AUTH_PASSWORD
)
app.state.config.CODE_INTERPRETER_JUPYTER_TIMEOUT = CODE_INTERPRETER_JUPYTER_TIMEOUT
app.state.config.EMAIL_TOOL_SMTP_HOST = EMAIL_TOOL_SMTP_HOST
app.state.config.EMAIL_TOOL_SMTP_PORT = EMAIL_TOOL_SMTP_PORT
app.state.config.EMAIL_TOOL_SMTP_USERNAME = EMAIL_TOOL_SMTP_USERNAME
app.state.config.EMAIL_TOOL_SMTP_PASSWORD = EMAIL_TOOL_SMTP_PASSWORD
app.state.config.EMAIL_TOOL_SMTP_USE_TLS = EMAIL_TOOL_SMTP_USE_TLS
app.state.config.EMAIL_TOOL_FROM_EMAIL = EMAIL_TOOL_FROM_EMAIL

########################################
#
# IMAGES
#
########################################

app.state.config.IMAGE_GENERATION_ENGINE = IMAGE_GENERATION_ENGINE
app.state.config.ENABLE_IMAGE_GENERATION = ENABLE_IMAGE_GENERATION
app.state.config.ENABLE_IMAGE_PROMPT_GENERATION = ENABLE_IMAGE_PROMPT_GENERATION

app.state.config.IMAGES_OPENAI_API_BASE_URL = IMAGES_OPENAI_API_BASE_URL
app.state.config.IMAGES_OPENAI_API_KEY = IMAGES_OPENAI_API_KEY

app.state.config.IMAGES_GEMINI_API_BASE_URL = IMAGES_GEMINI_API_BASE_URL
app.state.config.IMAGES_GEMINI_API_KEY = IMAGES_GEMINI_API_KEY

app.state.config.IMAGE_GENERATION_MODEL = IMAGE_GENERATION_MODEL

app.state.config.AUTOMATIC1111_BASE_URL = AUTOMATIC1111_BASE_URL
app.state.config.AUTOMATIC1111_API_AUTH = AUTOMATIC1111_API_AUTH
app.state.config.AUTOMATIC1111_CFG_SCALE = AUTOMATIC1111_CFG_SCALE
app.state.config.AUTOMATIC1111_SAMPLER = AUTOMATIC1111_SAMPLER
app.state.config.AUTOMATIC1111_SCHEDULER = AUTOMATIC1111_SCHEDULER
app.state.config.COMFYUI_BASE_URL = COMFYUI_BASE_URL
app.state.config.COMFYUI_API_KEY = COMFYUI_API_KEY
app.state.config.COMFYUI_WORKFLOW = COMFYUI_WORKFLOW
app.state.config.COMFYUI_WORKFLOW_NODES = COMFYUI_WORKFLOW_NODES

app.state.config.IMAGE_SIZE = IMAGE_SIZE
app.state.config.IMAGE_STEPS = IMAGE_STEPS


########################################
#
# AUDIO
#
########################################

app.state.config.STT_OPENAI_API_BASE_URL = AUDIO_STT_OPENAI_API_BASE_URL
app.state.config.STT_OPENAI_API_KEY = AUDIO_STT_OPENAI_API_KEY
app.state.config.STT_ENGINE = AUDIO_STT_ENGINE
app.state.config.STT_MODEL = AUDIO_STT_MODEL

app.state.config.WHISPER_MODEL = WHISPER_MODEL
app.state.config.WHISPER_VAD_FILTER = WHISPER_VAD_FILTER
app.state.config.DEEPGRAM_API_KEY = DEEPGRAM_API_KEY

app.state.config.AUDIO_STT_AZURE_API_KEY = AUDIO_STT_AZURE_API_KEY
app.state.config.AUDIO_STT_AZURE_REGION = AUDIO_STT_AZURE_REGION
app.state.config.AUDIO_STT_AZURE_LOCALES = AUDIO_STT_AZURE_LOCALES

app.state.config.TTS_OPENAI_API_BASE_URL = AUDIO_TTS_OPENAI_API_BASE_URL
app.state.config.TTS_OPENAI_API_KEY = AUDIO_TTS_OPENAI_API_KEY
app.state.config.TTS_ENGINE = AUDIO_TTS_ENGINE
app.state.config.TTS_MODEL = AUDIO_TTS_MODEL
app.state.config.TTS_VOICE = AUDIO_TTS_VOICE
app.state.config.TTS_API_KEY = AUDIO_TTS_API_KEY
app.state.config.TTS_SPLIT_ON = AUDIO_TTS_SPLIT_ON


app.state.config.TTS_AZURE_SPEECH_REGION = AUDIO_TTS_AZURE_SPEECH_REGION
app.state.config.TTS_AZURE_SPEECH_OUTPUT_FORMAT = AUDIO_TTS_AZURE_SPEECH_OUTPUT_FORMAT


app.state.faster_whisper_model = None
app.state.speech_synthesiser = None
app.state.speech_speaker_embeddings_dataset = None


########################################
#
# TASKS
#
########################################


app.state.config.TASK_MODEL = TASK_MODEL
app.state.config.TASK_MODEL_EXTERNAL = TASK_MODEL_EXTERNAL


app.state.config.ENABLE_SEARCH_QUERY_GENERATION = ENABLE_SEARCH_QUERY_GENERATION
app.state.config.ENABLE_RETRIEVAL_QUERY_GENERATION = ENABLE_RETRIEVAL_QUERY_GENERATION
app.state.config.ENABLE_AUTOCOMPLETE_GENERATION = ENABLE_AUTOCOMPLETE_GENERATION
app.state.config.ENABLE_TAGS_GENERATION = ENABLE_TAGS_GENERATION
app.state.config.ENABLE_TITLE_GENERATION = ENABLE_TITLE_GENERATION


app.state.config.TITLE_GENERATION_PROMPT_TEMPLATE = TITLE_GENERATION_PROMPT_TEMPLATE
app.state.config.TAGS_GENERATION_PROMPT_TEMPLATE = TAGS_GENERATION_PROMPT_TEMPLATE
app.state.config.IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE = (
    IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE
)

app.state.config.TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE = (
    TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE
)
app.state.config.QUERY_GENERATION_PROMPT_TEMPLATE = QUERY_GENERATION_PROMPT_TEMPLATE
app.state.config.AUTOCOMPLETE_GENERATION_PROMPT_TEMPLATE = (
    AUTOCOMPLETE_GENERATION_PROMPT_TEMPLATE
)
app.state.config.AUTOCOMPLETE_GENERATION_INPUT_MAX_LENGTH = (
    AUTOCOMPLETE_GENERATION_INPUT_MAX_LENGTH
)


########################################
#
# WEBUI
#
########################################

app.state.MODELS = {}


class RedirectMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Check if the request is a GET request
        if request.method == "GET":
            path = request.url.path
            query_params = dict(parse_qs(urlparse(str(request.url)).query))

            # Check for the specific watch path and the presence of 'v' parameter
            if path.endswith("/watch") and "v" in query_params:
                video_id = query_params["v"][0]  # Extract the first 'v' parameter
                encoded_video_id = urlencode({"youtube": video_id})
                redirect_url = f"/?{encoded_video_id}"
                return RedirectResponse(url=redirect_url)

        # Proceed with the normal flow of other requests
        response = await call_next(request)
        return response


# Add the middleware to the app
app.add_middleware(RedirectMiddleware)
app.add_middleware(SecurityHeadersMiddleware)


@app.middleware("http")
async def commit_session_after_request(request: Request, call_next):
    response = await call_next(request)
    # log.debug("Commit session after request")
    Session.commit()
    return response


@app.middleware("http")
async def check_url(request: Request, call_next):
    start_time = int(time.time())
    request.state.token = get_http_authorization_cred(
        request.headers.get("Authorization")
    )

    request.state.enable_api_key = app.state.config.ENABLE_API_KEY
    response = await call_next(request)
    process_time = int(time.time()) - start_time
    response.headers["X-Process-Time"] = str(process_time)
    return response


@app.middleware("http")
async def inspect_websocket(request: Request, call_next):
    if (
        "/ws/socket.io" in request.url.path
        and request.query_params.get("transport") == "websocket"
    ):
        upgrade = (request.headers.get("Upgrade") or "").lower()
        connection = (request.headers.get("Connection") or "").lower().split(",")
        # Check that there's the correct headers for an upgrade, else reject the connection
        # This is to work around this upstream issue: https://github.com/miguelgrinberg/python-engineio/issues/367
        if upgrade != "websocket" or "upgrade" not in connection:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"detail": "Invalid WebSocket upgrade request"},
            )
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOW_ORIGIN,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.mount("/ws", socket_app)


app.include_router(openai.router, prefix="/openai", tags=["openai"])


app.include_router(pipelines.router, prefix="/api/v1/pipelines", tags=["pipelines"])
app.include_router(tasks.router, prefix="/api/v1/tasks", tags=["tasks"])
app.include_router(images.router, prefix="/api/v1/images", tags=["images"])

app.include_router(audio.router, prefix="/api/v1/audio", tags=["audio"])
app.include_router(retrieval.router, prefix="/api/v1/retrieval", tags=["retrieval"])

app.include_router(configs.router, prefix="/api/v1/configs", tags=["configs"])

app.include_router(auths.router, prefix="/api/v1/auths", tags=["auths"])
# Register before users so /users/invitations is not captured by /users/{user_id}.
app.include_router(invitations.router, prefix="/api/v1", tags=["invitations"])
app.include_router(users.router, prefix="/api/v1/users", tags=["users"])


app.include_router(chats.router, prefix="/api/v1/chats", tags=["chats"])

app.include_router(models.router, prefix="/api/v1/models", tags=["models"])
app.include_router(knowledge.router, prefix="/api/v1/knowledge", tags=["knowledge"])
app.include_router(prompts.router, prefix="/api/v1/prompts", tags=["prompts"])
app.include_router(tools.summary_router, prefix="/api/v1", tags=["tools"])
app.include_router(tools.router, prefix="/api/v1/tools", tags=["tools"])

app.include_router(memories.router, prefix="/api/v1/memories", tags=["memories"])
app.include_router(folders.router, prefix="/api/v1/folders", tags=["folders"])
app.include_router(groups.router, prefix="/api/v1/groups", tags=["groups"])
app.include_router(
    organizations.router, prefix="/api/v1/organizations", tags=["organizations"]
)
app.include_router(usage.router, prefix="/api/v1/usage", tags=["usage"])
app.include_router(
    automations.router, prefix="/api/v1/automations", tags=["automations"]
)
app.include_router(artifacts.router, prefix="/api/v1/chats", tags=["artifacts"])
app.include_router(shares.router, prefix="/api/v1/shares", tags=["shares"])
for _exc in (StarletteHTTPException, RequestValidationError):
    app.add_exception_handler(_exc, artifacts.artifact_link_exception_handler)
app.include_router(tool_runner.router, prefix="/api/v1/chats", tags=["tool-runner"])
app.include_router(secrets.router, prefix="/api/v1/secrets", tags=["secrets"])
app.include_router(
    preferences.router, prefix="/api/v1/preferences", tags=["preferences"]
)
app.include_router(skills.router, prefix="/api/v1/skills", tags=["skills"])
app.include_router(files.router, prefix="/api/v1/files", tags=["files"])
app.include_router(functions.router, prefix="/api/v1/functions", tags=["functions"])
app.include_router(
    evaluations.router, prefix="/api/v1/evaluations", tags=["evaluations"]
)
app.include_router(utils.router, prefix="/api/v1/utils", tags=["utils"])


try:
    audit_level = AuditLevel(AUDIT_LOG_LEVEL)
except ValueError as e:
    logger.error(f"Invalid audit level: {AUDIT_LOG_LEVEL}. Error: {e}")
    audit_level = AuditLevel.NONE

if audit_level != AuditLevel.NONE:
    app.add_middleware(
        AuditLoggingMiddleware,
        audit_level=audit_level,
        excluded_paths=AUDIT_EXCLUDED_PATHS,
        max_body_size=MAX_BODY_LOG_SIZE,
    )

# Added after the audit middleware so it wraps it: the audit log keeps plain bodies.
app.add_middleware(GZipJSONMiddleware)

##################################
#
# Chat Endpoints
#
##################################


@app.get("/api/models")
def get_models(
    request: Request,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    models = []
    for model in get_catalog_chat_models(request, organization_id):
        # Filter out filter pipelines
        if "pipeline" in model and model["pipeline"].get("type", None) == "filter":
            continue

        try:
            model_tags = [
                tag.get("name")
                for tag in model.get("info", {}).get("meta", {}).get("tags", [])
            ]
            tags = [tag.get("name") for tag in model.get("tags", [])]

            tags = list(set(model_tags + tags))
            model["tags"] = [{"name": tag} for tag in tags]
        except Exception as e:
            log.debug(f"Error processing model tags: {e}")
            model["tags"] = []
            pass

        models.append(model)

    model_order_list = request.app.state.config.MODEL_ORDER_LIST
    if model_order_list:
        model_order_dict = {model_id: i for i, model_id in enumerate(model_order_list)}
        # Sort models by order list priority, with fallback for those not in the list
        models.sort(
            key=lambda x: (model_order_dict.get(x["id"], float("inf")), x["name"])
        )

    log.debug(
        f"/api/models returned filtered models accessible to the user: {json.dumps([model['id'] for model in models])}"
    )
    return {"data": models}


@app.get("/api/models/base")
async def get_base_models(
    request: Request,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    if not (
        can_manage_public(user, organization_id)
        or can_create_private(user, organization_id, RESOURCE_MODEL)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access prohibited",
        )
    models = await get_all_base_models(request, user=user)
    return {"data": [listed_base_model(model) for model in models]}


def require_owned_chat(chat_id, user):
    """Refuse a request that names a saved chat the user does not own.

    Completions, outlets, and actions write into the chat and stream into
    every tab watching it, so only the owner may target a chat. A temporary
    chat has no saved id and is not checked. Returns the saved chat's access
    row, or None for a temporary chat.
    """
    if not chat_id or chat_id == "local":
        return None
    chat = Chats.get_chat_access_row(chat_id) if isinstance(chat_id, str) else None
    if not can_write_chat(user, chat):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    return chat


@dataclass
class PreparedChat:
    """The checked request: what the chat job needs from chat_completion."""

    model: dict
    metadata: dict
    direct: bool
    tasks: Optional[dict]
    turn: Optional[dict]
    # The saved reply the turn's user message follows.
    parent: Optional[dict] = None


def prepare_chat_completion(
    request: Request, form_data: dict, user, organization_id: str
) -> PreparedChat:
    """Check one chat completion request and prepare it for the job.

    Checks chat ownership, the model and its access, and usage caps, then for a
    turn builds the messages from the saved chat. Synchronous: each step reads
    the database, so the route runs this in a thread. Pops the request fields it
    uses from form_data and sets its metadata, and for a turn its messages.

    Raises HTTPException for the client. Any other error after the reply's
    message is known is recorded on that message, then re-raised.
    """
    # Before anything else: the error path below writes into this chat id.
    chat = require_owned_chat(form_data.get("chat_id"), user)
    # Skills, model access and spend follow the chat's organization, not the
    # one the browser has active.
    organization_id = chat_organization_id(chat, user, organization_id)

    model_item = form_data.pop("model_item", {})
    tasks = form_data.pop("background_tasks", None)
    direct = bool(model_item.get("direct", False))

    metadata = {}
    try:
        if not direct:
            model_id = form_data.get("model", None)
            model = remember_catalog_model(request, model_id)
            if model is None:
                raise Exception("Model not found")
            task_model = getattr(
                request.app.state.config, "TASK_MODEL_EXTERNAL", None
            )
            if task_model:
                remember_catalog_model(request, task_model)

            model_info = Models.get_model_by_id(model_id)

            # Check if user has access to the curated catalog model
            if not BYPASS_MODEL_ACCESS_CONTROL:
                check_model_access(user, model, organization_id)
        else:
            model = model_item
            model_info = None

        try:
            check_usage_caps(organization_id, user.id)
        except UsageLimitExceeded as e:
            chat_id = form_data.get("chat_id")
            if form_data.get("turn") and chat_id and chat_id != "local":
                from open_webui.utils.chat_turns import store_refused_turn

                store_refused_turn(chat_id, form_data["turn"], user, e.detail)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=e.detail
            ) from e

        # For Langfuse traces, so a failure shows which org to fix.
        org = (
            Organizations.get_organization_by_id(organization_id)
            if LANGFUSE_ENABLED and organization_id
            else None
        )
        metadata = {
            "user_id": user.id,
            "chat_id": form_data.pop("chat_id", None),
            "message_id": form_data.pop("id", None),
            "session_id": form_data.pop("session_id", None),
            "tool_ids": form_data.get("tool_ids", None),
            "tool_servers": form_data.pop("tool_servers", None),
            "files": form_data.get("files", None),
            "features": form_data.get("features", None),
            "variables": form_data.get("variables", None),
            "model": model,
            "direct": direct,
            "organization_id": organization_id,
            "organization_name": org.name if org else None,
            "usage_source": "chat",
            **(
                {"function_calling": "native"}
                if form_data.get("params", {}).get("function_calling") == "native"
                or (
                    model_info
                    and model_info.params.model_dump().get("function_calling")
                    == "native"
                )
                else {}
            ),
        }
        form_data["metadata"] = metadata

        turn = form_data.pop("turn", None)
        parent = None
        if turn:
            chat_id = metadata.get("chat_id")
            if not chat_id or chat_id == "local":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A turn requires a saved chat id.",
                )
            from open_webui.utils.chat_turns import (
                ChatRevisionConflict,
                prepare_completion_messages,
            )

            try:
                form_data["messages"], parent = prepare_completion_messages(
                    chat_id, turn, user
                )
            except ChatRevisionConflict as conflict:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "message": "Another user has edited the chat. Please try again.",
                        "revision": conflict.revision,
                    },
                ) from conflict
    except HTTPException:
        raise
    except Exception as e:
        log.debug(f"Error preparing chat completion: {e}")
        if metadata.get("chat_id") and metadata.get("message_id"):
            Chats.upsert_message_to_chat_by_id_and_message_id(
                metadata["chat_id"],
                metadata["message_id"],
                {
                    "error": {"content": str(e)},
                },
            )
        raise

    return PreparedChat(
        model=model,
        metadata=metadata,
        direct=direct,
        tasks=tasks,
        turn=turn,
        parent=parent,
    )


@app.post("/api/chat/completions")
async def chat_completion(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
    organization_id: str = Depends(get_active_organization_id),
):
    try:
        prepared = await asyncio.to_thread(
            prepare_chat_completion, request, form_data, user, organization_id
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    model, metadata, tasks = prepared.model, prepared.metadata, prepared.tasks
    if prepared.direct:
        request.state.direct = True
        request.state.model = model
    request.state.metadata = metadata

    if prepared.turn:
        from open_webui.utils.chat_realtime import emit_chat_turn

        try:
            await emit_chat_turn(
                user.id,
                metadata["chat_id"],
                metadata.get("session_id"),
                prepared.turn.get("user_message"),
                prepared.turn.get("assistant_message"),
            )
        except Exception:
            log.debug("chat turn emit failed", exc_info=True)

    async def run_chat_job():
        from open_webui.utils.chat_compaction import ContextBudget

        job_form_data = form_data
        job_metadata = metadata
        context_budget = (
            ContextBudget(metadata["chat_id"], metadata["message_id"], prepared.parent)
            if prepared.turn
            else ContextBudget()
        )
        clock = StageClock(
            "run_chat_job",
            chat_id=job_metadata.get("chat_id"),
            message_id=job_metadata.get("message_id"),
        )
        waiting_heartbeat = WaitingResponseHeartbeat(
            get_event_emitter(job_metadata),
            job_metadata.get("chat_id"),
            job_form_data.get("model"),
        )
        try:
            if LANGFUSE_ENABLED:
                begin_chat_trace(
                    user=user, metadata=job_metadata, form_data=job_form_data
                )
            clock.mark("langfuse_start")

            job_form_data, job_metadata, events = await process_chat_payload(
                request, job_form_data, user, job_metadata, model
            )
            clock.mark("process_chat_payload")

            messages = job_form_data["messages"]
            _, job_form_data["messages"] = await context_budget.fit(
                request, user, model, job_metadata, messages, messages,
                job_form_data.get("tools"),
            )

            await waiting_heartbeat.start()
            log_timing(
                "waiting_response_heartbeat_start",
                0.0,
                chat_id=job_metadata.get("chat_id"),
                message_id=job_metadata.get("message_id"),
                when="pre_provider_post",
            )
            clock.mark("waiting_response_start")

            response = await chat_completion_handler(request, job_form_data, user)
            clock.mark("chat_completion_handler")
            log_timing(
                "run_chat_job.until_stream_open",
                clock.elapsed(),
                chat_id=job_metadata.get("chat_id"),
                message_id=job_metadata.get("message_id"),
            )
            await process_chat_response(
                request,
                response,
                job_form_data,
                user,
                job_metadata,
                model,
                events,
                tasks,
                detach=False,
                waiting_heartbeat=waiting_heartbeat,
                context_budget=context_budget,
            )
        except asyncio.CancelledError:
            log.warning(
                "Chat job cancelled chat_id=%s message_id=%s",
                job_metadata.get("chat_id"),
                job_metadata.get("message_id"),
            )
            await waiting_heartbeat.stop(clear=True)
            event_emitter = get_event_emitter(job_metadata)
            if event_emitter:
                try:
                    await event_emitter(
                        {
                            "type": "status",
                            "data": {
                                "action": "web_search",
                                "description": "Cancelled",
                                "done": True,
                            },
                        }
                    )
                    await event_emitter(
                        {
                            "type": "chat:completion",
                            "data": {
                                "done": True,
                                "title": await asyncio.to_thread(
                                    Chats.get_chat_title_by_id, job_metadata.get("chat_id")
                                ),
                            },
                        }
                    )
                    await event_emitter({"type": "task-cancelled"})
                except Exception:
                    log.debug("Failed to emit cancel events", exc_info=True)
            if job_metadata.get("chat_id") and job_metadata.get("message_id"):
                from open_webui.utils.chat_realtime import save_final_reply

                await save_final_reply(
                    job_metadata["chat_id"], job_metadata["message_id"], {"done": True}
                )
                try:
                    await emit_chat_title_if_needed(
                        request,
                        job_form_data,
                        user,
                        job_metadata,
                        tasks=tasks,
                    )
                except Exception:
                    log.debug("Title generation after cancel failed", exc_info=True)
            if LANGFUSE_ENABLED:
                end_chat_trace(error="cancelled")
            raise
        except Exception as e:
            log.exception(
                "Chat job failed chat_id=%s message_id=%s",
                job_metadata.get("chat_id"),
                job_metadata.get("message_id"),
            )
            error_content = model_call_error_message(e)
            await waiting_heartbeat.stop(clear=True)
            event_emitter = get_event_emitter(job_metadata)
            if event_emitter:
                try:
                    await event_emitter(
                        {
                            "type": "chat:completion",
                            "data": {
                                "done": True,
                                "title": await asyncio.to_thread(
                                    Chats.get_chat_title_by_id, job_metadata.get("chat_id")
                                ),
                                "error": reply_error(error_content),
                            },
                        }
                    )
                except Exception:
                    log.debug("Failed to emit chat error event", exc_info=True)
            if job_metadata.get("chat_id") and job_metadata.get("message_id"):
                from open_webui.utils.chat_realtime import save_final_reply

                await save_final_reply(
                    job_metadata["chat_id"],
                    job_metadata["message_id"],
                    {"done": True, "error": reply_error(error_content)},
                )
            if LANGFUSE_ENABLED:
                end_chat_trace(error=e)

    # Return task_id immediately so Stop works during web search / payload prep.
    # Without a chat_id (raw API use), fall back to inline execution.
    if metadata.get("chat_id"):
        task_id, _ = create_task(run_chat_job(), id=metadata["chat_id"])
        return {"status": True, "task_id": task_id}

    await run_chat_job()
    return {"status": True}


# Alias for chat_completion (Legacy)
generate_chat_completions = chat_completion
generate_chat_completion = chat_completion


@app.post("/api/chat/completed")
async def chat_completed(
    request: Request, form_data: dict, user=Depends(get_verified_user)
):
    await asyncio.to_thread(require_owned_chat, form_data.get("chat_id"), user)
    try:
        model_item = form_data.pop("model_item", {})

        if model_item.get("direct", False):
            request.state.direct = True
            request.state.model = model_item

        return await chat_completed_handler(request, form_data, user)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@app.post("/api/chat/actions/{action_id}")
async def chat_action(
    request: Request, action_id: str, form_data: dict, user=Depends(get_verified_user)
):
    await asyncio.to_thread(require_owned_chat, form_data.get("chat_id"), user)
    try:
        model_item = form_data.pop("model_item", {})

        if model_item.get("direct", False):
            request.state.direct = True
            request.state.model = model_item

        return await chat_action_handler(request, action_id, form_data, user)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@app.post("/api/tasks/stop/{task_id}")
async def stop_task_endpoint(task_id: str, user=Depends(get_verified_user)):
    # A reply can be stopped by the owner of its chat, or a platform admin.
    chat_id = chat_id_for_task(task_id)
    chat = (
        await asyncio.to_thread(Chats.get_chat_access_row, chat_id) if chat_id else None
    )
    if user.role != "admin" and (chat is None or chat.user_id != user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task with ID {task_id} not found.",
        )
    try:
        result = await stop_task(task_id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@app.get("/api/tasks/chat/{chat_id}")
def list_tasks_by_chat_id_endpoint(chat_id: str, user=Depends(get_verified_user)):
    chat = Chats.get_chat_access_row(chat_id)
    if chat is None or chat.user_id != user.id:
        return {"task_ids": []}

    task_ids = list_task_ids_by_chat_id(chat_id)

    print(f"Task IDs for chat {chat_id}: {task_ids}")
    return {"task_ids": task_ids}


##################################
#
# Config Endpoints
#
##################################


@app.get("/api/app_config")
def get_app_config():
    onboarding = Users.get_num_users() == 0
    return {
        **({"onboarding": True} if onboarding else {}),
        "status": True,
        "name": app.state.WEBUI_NAME,
        "version": VERSION,
        "image_tag": WEBUI_IMAGE_TAG or None,
        "build_hash": WEBUI_BUILD_HASH,
        "help_email": WEBUI_HELP_EMAIL,
        "default_locale": str(DEFAULT_LOCALE),
        "oauth": {
            "providers": {
                name: config.get("name", name)
                for name, config in OAUTH_PROVIDERS.items()
            }
        },
        "features": {
            "auth": WEBUI_AUTH,
            "auth_trusted_header": bool(app.state.AUTH_TRUSTED_EMAIL_HEADER),
            "enable_ldap": app.state.config.ENABLE_LDAP,
            "enable_api_key": app.state.config.ENABLE_API_KEY,
            "enable_signup": app.state.config.ENABLE_SIGNUP,
            "enable_login_form": app.state.config.ENABLE_LOGIN_FORM,
            "enable_password_reset": auths.password_reset_enabled(app.state.config),
            "enable_websocket": ENABLE_WEBSOCKET_SUPPORT,
        },
    }


@app.get("/api/v1/user_config")
def get_user_config(user=Depends(get_verified_user)):
    return {
        "features": {
            "enable_direct_connections": app.state.config.ENABLE_DIRECT_CONNECTIONS,
            "enable_web_search": app.state.config.ENABLE_WEB_SEARCH,
            "enable_code_execution": app.state.config.ENABLE_CODE_EXECUTION,
            "enable_code_interpreter": app.state.config.ENABLE_CODE_INTERPRETER,
            "enable_image_generation": app.state.config.ENABLE_IMAGE_GENERATION,
            "enable_autocomplete_generation": app.state.config.ENABLE_AUTOCOMPLETE_GENERATION,
            "enable_community_sharing": app.state.config.ENABLE_COMMUNITY_SHARING,
            "enable_message_rating": app.state.config.ENABLE_MESSAGE_RATING,
            "enable_admin_export": ENABLE_ADMIN_EXPORT,
            "enable_admin_chat_access": ENABLE_ADMIN_CHAT_ACCESS,
            "enable_google_drive_integration": app.state.config.ENABLE_GOOGLE_DRIVE_INTEGRATION,
            "enable_onedrive_integration": app.state.config.ENABLE_ONEDRIVE_INTEGRATION,
            "enable_tool_runner": tool_runner_enabled(),
            "enable_feedback_email": not smtp_is_configured(app.state.config),
        },
        "default_models": app.state.config.DEFAULT_MODELS,
        "default_prompt_suggestions": app.state.config.DEFAULT_PROMPT_SUGGESTIONS,
        "user_count": Users.get_num_users(),
        "code": {
            "engine": app.state.config.CODE_EXECUTION_ENGINE,
        },
        "audio": {
            "tts": {
                "engine": app.state.config.TTS_ENGINE,
                "voice": app.state.config.TTS_VOICE,
                "split_on": app.state.config.TTS_SPLIT_ON,
            },
            "stt": {
                "engine": app.state.config.STT_ENGINE,
            },
        },
        "file": {
            "max_size": app.state.config.FILE_MAX_SIZE,
            "max_count": app.state.config.FILE_MAX_COUNT,
        },
        "permissions": {**app.state.config.USER_PERMISSIONS},
        "google_drive": {
            "client_id": GOOGLE_DRIVE_CLIENT_ID.value,
            "api_key": GOOGLE_DRIVE_API_KEY.value,
        },
        "onedrive": {"client_id": ONEDRIVE_CLIENT_ID.value},
        "license_metadata": app.state.LICENSE_METADATA,
        **(
            {"active_entries": app.state.USER_COUNT} if user.role == "admin" else {}
        ),
    }


class UrlForm(BaseModel):
    url: str


@app.get("/api/webhook")
async def get_webhook_url(user=Depends(get_admin_user)):
    return {
        "url": app.state.config.WEBHOOK_URL,
    }


@app.post("/api/webhook")
async def update_webhook_url(form_data: UrlForm, user=Depends(get_admin_user)):
    app.state.config.WEBHOOK_URL = form_data.url
    app.state.WEBHOOK_URL = app.state.config.WEBHOOK_URL
    return {"url": app.state.config.WEBHOOK_URL}


@app.get("/api/version")
async def get_app_version(user=Depends(get_verified_user)):
    return {
        "version": VERSION,
    }


@app.get("/api/version/updates")
async def get_app_latest_release_version(user=Depends(get_verified_user)):
    # This fork is not Open WebUI; never check upstream releases.
    return {"current": VERSION, "latest": VERSION}


@app.get("/api/changelog")
async def get_app_changelog(user=Depends(get_verified_user)):
    return {key: CHANGELOG[key] for idx, key in enumerate(CHANGELOG) if idx < 5}


############################
# OAuth Login & Callback
############################

# SessionMiddleware is used by authlib for oauth
if len(OAUTH_PROVIDERS) > 0:
    app.add_middleware(
        SessionMiddleware,
        secret_key=WEBUI_SECRET_KEY,
        session_cookie="oui-session",
        same_site=WEBUI_SESSION_COOKIE_SAME_SITE,
        https_only=WEBUI_SESSION_COOKIE_SECURE,
    )


@app.get("/oauth/{provider}/login")
async def oauth_login(provider: str, request: Request):
    return await oauth_manager.handle_login(request, provider)


# OAuth login logic is as follows:
# 1. Attempt to find a user with matching subject ID, tied to the provider
# 2. If OAUTH_MERGE_ACCOUNTS_BY_EMAIL is true, find a user with the email address provided via OAuth
#    - This is considered insecure in general, as OAuth providers do not always verify email addresses
# 3. If there is no user, and ENABLE_OAUTH_SIGNUP is true, create a user
#    - Email addresses are considered unique, so we fail registration if the email address is already taken
@app.get("/oauth/{provider}/callback")
async def oauth_callback(provider: str, request: Request, response: Response):
    return await oauth_manager.handle_callback(request, provider, response)


@app.get("/manifest.json")
async def get_manifest_json():
    if app.state.EXTERNAL_PWA_MANIFEST_URL:
        return requests.get(app.state.EXTERNAL_PWA_MANIFEST_URL).json()
    else:
        return {
            "name": app.state.WEBUI_NAME,
            "short_name": app.state.WEBUI_NAME,
            "description": "Weather Skills — download and view forecasts and observational data.",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#343541",
            "orientation": "natural",
            "icons": [
                {
                    "src": "/static/logo.png",
                    "type": "image/png",
                    "sizes": "512x512",
                    "purpose": "any",
                },
                {
                    "src": "/static/logo.png",
                    "type": "image/png",
                    "sizes": "512x512",
                    "purpose": "maskable",
                },
            ],
        }


@app.get("/opensearch.xml")
async def get_opensearch_xml():
    xml_content = rf"""
    <OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/" xmlns:moz="http://www.mozilla.org/2006/browser/search/">
    <ShortName>{app.state.WEBUI_NAME}</ShortName>
    <Description>Search {app.state.WEBUI_NAME}</Description>
    <InputEncoding>UTF-8</InputEncoding>
    <Image width="16" height="16" type="image/x-icon">{app.state.config.WEBUI_URL}/static/favicon.png</Image>
    <Url type="text/html" method="get" template="{app.state.config.WEBUI_URL}/?q={"{searchTerms}"}"/>
    <moz:SearchForm>{app.state.config.WEBUI_URL}</moz:SearchForm>
    </OpenSearchDescription>
    """
    return Response(content=xml_content, media_type="application/xml")


@app.get("/health")
async def healthcheck():
    return {"status": True}


@app.get("/health/db")
def healthcheck_with_db():
    # A plain def runs in the threadpool: on the event loop a slow database
    # would also stall /health, failing liveness as well as readiness. Its own
    # session, closed here, so no transaction is left open on the worker.
    with get_db() as db:
        db.execute(text("SELECT 1;")).all()
    return {"status": True}


app.mount("/static", ImageCachedStaticFiles(directory=STATIC_DIR), name="static")


# Only code-interpreter plot images are fetched from the cache; uploads kept
# elsewhere under CACHE_DIR are not served. The <img> request carries the
# sign-in cookie.
@app.get("/cache/images/{name}")
def get_cache_image(name: str, user=Depends(get_verified_user)):
    path = CACHE_DIR / "images" / name
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return FileResponse(path)


def swagger_ui_html(*args, **kwargs):
    return get_swagger_ui_html(
        *args,
        **kwargs,
        swagger_js_url="/static/swagger-ui/swagger-ui-bundle.js",
        swagger_css_url="/static/swagger-ui/swagger-ui.css",
        swagger_favicon_url="/static/swagger-ui/favicon.png",
    )


applications.get_swagger_ui_html = swagger_ui_html

if os.path.exists(FRONTEND_BUILD_DIR):
    mimetypes.add_type("text/javascript", ".js")
    pyodide_dir = FRONTEND_BUILD_DIR / "pyodide"
    if pyodide_dir.is_dir():
        app.mount(
            "/pyodide",
            PyodidePackageStaticFiles(
                directory=pyodide_dir,
                cache_dir=CACHE_DIR / "pyodide",
            ),
            name="pyodide-packages",
        )
    app.mount(
        "/",
        SPAStaticFiles(directory=FRONTEND_BUILD_DIR, html=True),
        name="spa-static-files",
    )
else:
    log.warning(
        f"Frontend build directory not found at '{FRONTEND_BUILD_DIR}'. Serving API only."
    )
